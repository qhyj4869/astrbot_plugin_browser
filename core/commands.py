"""命令实现层。

把 AstrBot 事件转换为浏览器动作，统一处理：
- 会话隔离
- 禁词过滤
- 结果消息与截图回传
"""

from __future__ import annotations

import asyncio
import re
import time
from pathlib import Path
from typing import TYPE_CHECKING

from astrbot.api import logger
from astrbot.core.message.components import File, Image, Plain
from astrbot.core.platform import AstrMessageEvent

from .actions import ActionResult, BrowserActions
from .favorite import FavoriteManager
from .health import Health
from .pool import BrowserPool
from .ticks_overlay import TickOverlay

if TYPE_CHECKING:
    from .render import ListRenderer
    from .session import BrowserSession


def split_pair(raw: str) -> list[str]:
    """按第一个空白拆分，但支持带空格的名字。

    兼容 `"我的 网站" url`、`「我的 网站」 url` 这类写法。
    """
    raw = (raw or "").strip()
    if not raw:
        return []
    quotes = {'"': '"', "'": "'", "「": "」", "“": "”"}
    head = raw[0]
    if head in quotes and quotes[head] in raw[1:]:
        end = raw.index(quotes[head], 1)
        return [raw[1:end].strip(), raw[end + 1 :].strip()]
    return raw.split(maxsplit=1)


class CommandService:
    """所有聊天命令的实现。"""

    def __init__(
        self,
        config,
        pool: BrowserPool,
        actions: BrowserActions,
        fav: FavoriteManager,
        overlay: TickOverlay,
        data_dir: Path,
        renderer: "ListRenderer | None" = None,
    ) -> None:
        self.config = config
        self.pool = pool
        self.actions = actions
        self.fav = fav
        self.overlay = overlay
        self.data_dir = data_dir
        self.renderer = renderer

    # ================= 基础工具 =================

    @staticmethod
    def session_key(event: AstrMessageEvent) -> str:
        """会话唯一键：platform:type:session_id"""
        try:
            return event.unified_msg_origin
        except Exception:
            return f"fallback:{id(event)}"

    @staticmethod
    def raw_args(event: AstrMessageEvent, *names: str) -> str:
        """取出指令名之后的原始文本（保留空格）。"""
        try:
            text = (event.get_message_str() or "").strip()
        except Exception:
            text = (getattr(event, "message_str", "") or "").strip()
        text = text.lstrip("/／").strip()
        ordered = sorted(names, key=len, reverse=True)
        for name in ordered:
            if text == name:
                return ""
            if text.startswith(name + " "):
                return text[len(name):].strip()
        # 消息里可能仍带唤醒词前缀，退化为按首次出现位置截取
        for name in ordered:
            idx = text.find(name)
            if idx >= 0:
                return text[idx + len(name):].strip()
        return text

    def _banned(self, text: str) -> bool:
        words = self.config.get("banned_words") or []
        low = text.lower()
        return any(str(w).lower() in low for w in words if str(w))

    async def _session(self, event: AstrMessageEvent) -> BrowserSession:
        return await self.pool.get_session(self.session_key(event))

    async def _send(self, event: AstrMessageEvent, text: str) -> None:
        await event.send(event.plain_result(text))

    # ---------------- 参数解析 ----------------

    @staticmethod
    def _to_int(value, default: int | None = None) -> int | None:
        if value is None:
            return default
        m = re.search(r"-?\d+", str(value))
        if not m:
            return default
        try:
            return int(m.group())
        except (TypeError, ValueError):
            return default

    @staticmethod
    def _to_float(value, default: float | None = None) -> float | None:
        if value is None:
            return default
        m = re.search(r"-?\d+(?:\.\d+)?", str(value))
        if not m:
            return default
        try:
            return float(m.group())
        except (TypeError, ValueError):
            return default

    def _pick(self, event: AstrMessageEvent, value, *names: str) -> str:
        """优先用解析出的参数，否则回退到原始消息文本。"""
        text = str(value).strip() if value is not None else ""
        return text or self.raw_args(event, *names)

    async def _reply(
        self,
        event: AstrMessageEvent,
        result: ActionResult,
        *,
        shots: int = 1,
        full_page: bool = False,
        zoom: float | None = None,
        prefix: str = "",
    ) -> None:
        """统一回传：文本 + 截图。"""
        sess = await self._session(event)
        chain = []

        # 失败时必须回传真实错误，不能被 prefix（如「正在访问...」）盖掉
        if not result.ok:
            await self._send(event, result.message or "操作失败")
            return

        msg = prefix or (result.message or "")
        if msg:
            chain.append(Plain(msg + "\n"))

        for _ in range(max(0, shots)):
            shot = await self.actions.screenshot(sess, full_page=full_page, zoom=zoom)
            if not shot.ok or not shot.path:
                if not chain:
                    await self._send(event, "截图失败")
                break
            path = shot.path
            if self.config.get("enable_overlay", True):
                try:
                    path = self.overlay.overlay_on_background(Path(path))
                except Exception:
                    logger.exception("叠加刻度失败，使用原图")
            chain.append(Image.fromFileSystem(path))

        if chain:
            await event.send(event.chain_result(chain))

    async def _guard_banned(self, event: AstrMessageEvent, *texts: str) -> bool:
        """命中禁词则回消息并返回 True。"""
        for t in texts:
            if t and self._banned(t):
                await self._send(event, "内容包含禁词，已阻止")
                return True
        return False

    # ================= 生命周期 =================

    async def start(self, event: AstrMessageEvent) -> None:
        try:
            await self.pool.start()
        except Exception as e:
            await self._send(event, f"启动浏览器失败：{e}")
            return
        sess = await self._session(event)
        await sess.ensure_page()
        await self._reply(event, ActionResult(True, "浏览器已启动"))

    async def close_browser(self, event: AstrMessageEvent) -> None:
        key = self.session_key(event)
        stopped = await self.pool.close_session(key)
        if stopped:
            await self._send(event, "已关闭本会话的浏览器")
        else:
            await self._send(event, "本会话没有打开浏览器")

    async def status(self, event: AstrMessageEvent) -> None:
        stats = self.pool.stats()
        lines = [
            f"浏览器内核：{stats['browser_type']}",
            f"运行状态：{'已启动' if self.pool.is_started else '未启动'}",
            f"活跃会话：{len(stats['sessions'])}/{stats['max_sessions']}",
            f"截图缓存：{stats['screenshots']} 个文件",
        ]
        for s in stats["sessions"]:
            lines.append(f"  · {s['key']}  标签页 {s['tabs']}  闲置 {s['idle']}s")
        lines.append(Health.summary())
        await self._send(event, "\n".join(lines))

    async def clear_shots(self, event: AstrMessageEvent) -> None:
        n = 0
        if self.pool.screenshot_dir.exists():
            n = sum(1 for f in self.pool.screenshot_dir.iterdir() if f.is_file())
        self.pool.clear_screenshots()
        self.overlay.clear_cache()
        await self._send(event, f"已清理 {n} 个截图")

    # ================= 导航 =================

    async def visit(self, event: AstrMessageEvent, url: str | None = None) -> None:
        url = self._pick(event, url, "访问")
        if not url:
            await self._send(event, "用法：/访问 example.com")
            return
        if url in {"首页", "主页", "home", "首页面"}:
            await self.home(event)
            return
        if await self._guard_banned(event, url):
            return
        sess = await self._session(event)
        r = await self.actions.goto(sess, url)
        await self._reply(event, r, prefix="正在访问...")

    async def home(self, event: AstrMessageEvent) -> None:
        sess = await self._session(event)
        await self._reply(event, await self.actions.home(sess))

    async def back(self, event: AstrMessageEvent) -> None:
        sess = await self._session(event)
        await self._reply(event, await self.actions.back(sess))

    async def forward(self, event: AstrMessageEvent) -> None:
        sess = await self._session(event)
        await self._reply(event, await self.actions.forward(sess))

    async def reload(self, event: AstrMessageEvent) -> None:
        sess = await self._session(event)
        await self._reply(event, await self.actions.reload(sess))

    async def search(self, event: AstrMessageEvent) -> None:
        keyword = self.raw_args(event, "搜索").strip()
        if not keyword:
            await self._send(event, "用法：/搜索 关键词")
            return
        if await self._guard_banned(event, keyword):
            return
        engine = str(self.config.get("default_search_engine", "必应搜索"))
        tpl = self.fav.get(engine)
        if not tpl:
            await self._send(event, f"搜索模板不存在：{engine}")
            return
        now = time.time()
        try:
            url = tpl.format(
                keyword=keyword.replace(" ", "+"),
                timestamp_s=int(now),
                timestamp_ms=int(now * 1000),
            )
        except KeyError as e:
            await self._send(event, f"搜索模板缺少参数：{e}")
            return
        sess = await self._session(event)
        r = await self.actions.goto(sess, url)
        await self._reply(event, r, prefix=f"正在搜索「{keyword}」...")

    # ================= 截图 =================

    async def shot(self, event: AstrMessageEvent, zoom: str | None = None) -> None:
        z = self._to_float(self._pick(event, zoom, "当前截图", "截图"), None)
        await self._reply(event, ActionResult(True, ""), zoom=z)

    async def full_shot(self, event: AstrMessageEvent, zoom: str | None = None) -> None:
        z = self._to_float(self._pick(event, zoom, "整页截图", "整页"), None)
        await self._reply(event, ActionResult(True, ""), full_page=True, zoom=z)

    # ================= 交互 =================

    async def click(
        self, event: AstrMessageEvent, x: str | None = None, y: str | None = None
    ) -> None:
        raw = self.raw_args(event, "点击")
        px = self._to_int(x) if x is not None else self._to_int(raw)
        py = self._to_int(y) if y is not None else None
        if py is None:
            nums = [int(t) for t in re.findall(r"-?\d+", raw)]
            if len(nums) >= 2:
                px, py = nums[0], nums[1]
        if px is None or py is None:
            await self._send(event, "用法：/点击 <X> <Y>，例如 /点击 320 480")
            return
        sess = await self._session(event)
        await self._reply(event, await self.actions.click_xy(sess, px, py))

    async def click_sel(self, event: AstrMessageEvent, selector: str | None = None) -> None:
        selector = self._pick(event, selector, "点选").strip()
        if not selector:
            await self._send(event, "用法：/点选 <CSS选择器>，例如 /点选 #submit")
            return
        sess = await self._session(event)
        await self._reply(event, await self.actions.click_selector(sess, selector))

    async def click_txt(self, event: AstrMessageEvent) -> None:
        text = self.raw_args(event, "点文").strip()
        if not text:
            await self._send(event, "用法：/点文 <页面上的文字>，例如 /点文 登录")
            return
        sess = await self._session(event)
        await self._reply(event, await self.actions.click_text(sess, text))

    async def input_text(self, event: AstrMessageEvent) -> None:
        text = self.raw_args(event, "输入").strip()
        if not text:
            await self._send(event, "用法：/输入 <文本>，以「回车」结尾则提交")
            return
        if await self._guard_banned(event, text):
            return
        enter = text.endswith("回车")
        if enter:
            text = text[: -len("回车")].strip()
        sess = await self._session(event)
        await self._reply(event, await self.actions.fill(sess, text, press_enter=enter))

    async def fill_sel(self, event: AstrMessageEvent) -> None:
        raw = self.raw_args(event, "填充表单", "填表").strip()
        parts = split_pair(raw)
        if len(parts) < 2:
            await self._send(
                event,
                "用法：/填充表单 <CSS选择器> <文本>\n例如：/填充表单 #kw 人工智能",
            )
            return
        selector, text = parts[0], parts[1].strip()
        if await self._guard_banned(event, text):
            return
        sess = await self._session(event)
        await self._reply(event, await self.actions.fill(sess, text, selector=selector))

    async def copy(self, event: AstrMessageEvent) -> None:
        """无参数 → 提取页面文本；带文本 → 写入页面剪贴板。"""
        text = self.raw_args(event, "复制").strip()
        sess = await self._session(event)
        if text:
            if await self._guard_banned(event, text):
                return
            r = await self.actions.set_clipboard(sess, text)
            await self._send(event, r.message)
            return
        r = await self.actions.copy_text(sess)
        await self._send(event, r.message)

    async def paste(self, event: AstrMessageEvent) -> None:
        text = self.raw_args(event, "粘贴").strip()
        if not text:
            await self._send(event, "用法：/粘贴 <文本>")
            return
        if await self._guard_banned(event, text):
            return
        sess = await self._session(event)
        await self._reply(event, await self.actions.paste_text(sess, text))

    async def scroll_dir(
        self, event: AstrMessageEvent, direction: str, distance: str | None = None
    ) -> None:
        raw = self._pick(event, distance, "滑动")
        px = self._to_int(raw, 800) or 800
        px = max(50, min(px, 20000))
        sess = await self._session(event)
        await self._reply(event, await self.actions.scroll(sess, direction, px))

    async def scroll(self, event: AstrMessageEvent, args: str = "") -> None:
        """兼容旧调用：从一段文本里解析方向与距离。"""
        direction, distance = "下", 800
        for tok in args.split():
            if tok in {"上", "下", "左", "右"}:
                direction = tok
            elif tok.isdigit():
                distance = int(tok)
        sess = await self._session(event)
        await self._reply(event, await self.actions.scroll(sess, direction, distance))

    async def scroll_to(self, event: AstrMessageEvent, where: str = "底") -> None:
        sess = await self._session(event)
        await self._reply(event, await self.actions.scroll_to(sess, where.strip()))

    async def swipe(
        self,
        event: AstrMessageEvent,
        sx: str | None = None,
        sy: str | None = None,
        ex: str | None = None,
        ey: str | None = None,
    ) -> None:
        nums = [int(t) for t in re.findall(r"-?\d+", self.raw_args(event, "拖动"))]
        vals: list[int | None] = [self._to_int(sx), self._to_int(sy), self._to_int(ex), self._to_int(ey)]
        for i in range(4):
            if vals[i] is None and i < len(nums):
                vals[i] = nums[i]
        if any(v is None for v in vals):
            await self._send(event, "用法：/拖动 <起始X> <起始Y> <结束X> <结束Y>")
            return
        sess = await self._session(event)
        await self._reply(event, await self.actions.swipe(sess, *vals))  # type: ignore[arg-type]

    # ---------------- 缩放 ----------------

    async def _zoom_apply(
        self, event: AstrMessageEvent, percent: str | None, *, mode: str
    ) -> None:
        raw = self._pick(event, percent, "放大", "缩小", "缩放")
        pct = self._to_float(raw, None)
        sess = await self._session(event)
        cur = await self.actions.get_zoom(sess)

        if mode == "放大":
            ratio = (pct if pct and pct > 0 else 125.0) / 100.0
            target = cur * ratio
        elif mode == "缩小":
            ratio = (pct if pct and pct > 0 else 80.0) / 100.0
            target = cur * ratio
        else:  # 缩放：绝对值
            target = (pct if pct and pct > 0 else 100.0) / 100.0

        target = max(0.1, min(target, 5.0))
        r = await self.actions.set_zoom(sess, target)
        if not r.ok:
            await self._send(event, r.message)
            return
        await self._reply(
            event,
            ActionResult(True, f"缩放已设为 {target * 100:.0f}%（{cur * 100:.0f}% → {target * 100:.0f}%）"),
        )

    async def zoom_in(self, event: AstrMessageEvent, percent: str | None = None) -> None:
        await self._zoom_apply(event, percent, mode="放大")

    async def zoom_out(self, event: AstrMessageEvent, percent: str | None = None) -> None:
        await self._zoom_apply(event, percent, mode="缩小")

    async def zoom_set(self, event: AstrMessageEvent, percent: str | None = None) -> None:
        await self._zoom_apply(event, percent, mode="缩放")

    # ================= 内容 =================

    async def read(self, event: AstrMessageEvent, limit: str | None = None) -> None:
        n = self._to_int(self._pick(event, limit, "读取网页", "读取"), 3000) or 3000
        n = max(200, min(n, 20000))
        sess = await self._session(event)
        r = await self.actions.read_text(sess, limit=n)
        await self._send(event, r.message)

    async def links(self, event: AstrMessageEvent) -> None:
        sess = await self._session(event)
        r = await self.actions.read_links(sess)
        await self._send(event, r.message)

    async def info(self, event: AstrMessageEvent) -> None:
        sess = await self._session(event)
        r = await self.actions.page_info(sess)
        await self._send(event, r.message)

    # ================= 标签页 =================

    async def tabs(self, event: AstrMessageEvent) -> None:
        sess = await self._session(event)
        if not sess.tabs:
            await self._send(event, "暂无标签页")
            return
        await self._send(event, await self.actions.tab_summary(sess))

    async def switch_tab(self, event: AstrMessageEvent, index: str | None = None) -> None:
        n = self._to_int(self._pick(event, index, "切换标签", "切换"), 1) or 1
        sess = await self._session(event)
        tab = await sess.switch_to_index(n - 1)
        if tab is None:
            await self._send(event, f"无效的标签页序号 {n}")
            return
        await self._reply(event, ActionResult(True, f"已切换到第 {n} 个标签页"))

    async def close_tab(self, event: AstrMessageEvent) -> None:
        sess = await self._session(event)
        raw = self.raw_args(event, "关闭标签", "关标签", "关闭标签页")
        nums = [int(n) for n in re.findall(r"\d+", raw)]
        if not nums:
            if sess.current is None:
                await self._send(event, "没有可关闭的标签页")
                return
            title = await sess.close_tab_obj(sess.current)
            await self._send(event, f"已关闭标签页【{title}】")
            return
        closed = []
        for n in sorted(set(nums), reverse=True):
            if 1 <= n <= len(sess.tabs):
                tab = sess.tabs[n - 1]
                title = await sess.close_tab_obj(tab)
                closed.append(f"{n}. {title}")
        if closed:
            await self._send(event, "已关闭：\n" + "\n".join(closed))
        else:
            await self._send(event, "无效的标签页序号")

    async def new_tab(self, event: AstrMessageEvent, url: str | None = None) -> None:
        url = self._pick(event, url, "新建标签").strip() or None
        if url:
            resolved, err = self.actions.resolve_url(url)
            if err or not resolved:
                await self._send(event, err or "网址无效")
                return
            url = resolved
        if url and await self._guard_banned(event, url):
            return
        sess = await self._session(event)
        tab = await sess.new_tab(url=url)
        if url:
            await self.actions.apply_default_zoom(sess)
        try:
            title = await asyncio.wait_for(tab.page.title(), 5)
        except Exception:
            title = tab.url
        await self._reply(event, ActionResult(True, f"已新建标签页：{title}"))

    # 图片扩展名：其余一律按文件发送
    IMAGE_SUFFIXES = {".jpg", ".jpeg", ".png", ".gif", ".webp", ".bmp"}

    @classmethod
    def _media_component(cls, path: str):
        """图片走 Image，其它文件走 File——否则 PDF/zip 会被当图片发送而失败。"""
        suffix = Path(path).suffix.lower()
        if suffix in cls.IMAGE_SUFFIXES:
            return Image.fromFileSystem(path)
        return File(name=Path(path).name, file=path)

    # ================= 下载 =================

    async def download(self, event: AstrMessageEvent, url: str | None = None) -> None:
        url = self._pick(event, url, "下载").strip()
        if not url:
            await self._send(event, "用法：/下载 <文件网址>")
            return
        if await self._guard_banned(event, url):
            return
        sess = await self._session(event)
        r = await self.actions.download_url(sess, url)
        if r.ok and r.path:
            try:
                await event.send(
                    event.chain_result(
                        [Plain(r.message + "\n"), self._media_component(r.path)]
                    )
                )
                return
            except Exception as exc:
                Health.record("下载回传", exc)
        await self._send(event, r.message)

    # ================= 收藏夹 =================

    async def fav_list(self, event: AstrMessageEvent) -> None:
        data = self.fav.dump()
        if not data:
            await self._send(event, "收藏夹为空")
            return
        rows = list(data.items())

        # 超过 30 条分页，避免生成过高的长图（部分聊天平台显示异常）
        per_page = 30
        pages = [rows[i : i + per_page] for i in range(0, len(rows), per_page)]

        if self.renderer is not None:
            try:
                images = []
                for index, page_rows in enumerate(pages, 1):
                    title = (
                        "收藏夹"
                        if len(pages) == 1
                        else f"收藏夹（{index}/{len(pages)}）"
                    )
                    path = self.renderer.render_list(
                        title, page_rows, footer=f"共 {len(rows)} 条收藏"
                    )
                    images.append(Image.fromFileSystem(str(path)))
                await event.send(event.chain_result(images))
                return
            except Exception as exc:
                Health.record("收藏夹渲染", exc)
                logger.exception("收藏夹渲染图片失败，回退为文本")

        lines = [f"{i}. {k}: {v}" for i, (k, v) in enumerate(rows, 1)]
        await self._send(event, "收藏夹：\n" + "\n".join(lines))

    async def fav_add(self, event: AstrMessageEvent) -> None:
        raw = self.raw_args(event, "添加收藏", "收藏").strip()
        parts = split_pair(raw)
        if len(parts) < 2:
            await self._send(
                event, "用法：/添加收藏 <名称> <网址>\n例如：/添加收藏 百度 https://baidu.com"
            )
            return
        name, url = parts[0].strip(), parts[1].strip()
        if self.fav.add(name, url):
            await self._send(event, f"已收藏：{name}")
        else:
            await self._send(event, f"{name} 已存在，可用 /修改收藏 {name} <新网址>")

    async def fav_update(self, event: AstrMessageEvent) -> None:
        raw = self.raw_args(event, "修改收藏", "改收藏").strip()
        parts = split_pair(raw)
        if len(parts) < 2:
            await self._send(event, "用法：/修改收藏 <名称> <新网址>")
            return
        name, url = parts[0].strip(), parts[1].strip()
        if self.fav.update(name, url):
            await self._send(event, f"已更新收藏：{name}")
        else:
            await self._send(event, f"{name} 不存在，可用 /添加收藏 添加")

    async def fav_rename(self, event: AstrMessageEvent) -> None:
        raw = self.raw_args(event, "命名收藏", "重命名收藏").strip()
        parts = split_pair(raw)
        if len(parts) < 2:
            await self._send(event, "用法：/命名收藏 <旧名> <新名>")
            return
        old, new = parts[0].strip(), parts[1].strip()
        if self.fav.rename(old, new):
            await self._send(event, f"已重命名：{old} -> {new}")
        else:
            await self._send(event, "重命名失败：旧名不存在或新名冲突")

    async def fav_del(self, event: AstrMessageEvent) -> None:
        parts = split_pair(self.raw_args(event, "删除收藏", "取消收藏"))
        name = parts[0] if parts else ""
        if not name:
            await self._send(event, "用法：/删除收藏 <名称>")
            return
        if self.fav.remove(name):
            await self._send(event, f"已删除收藏：{name}")
        else:
            await self._send(event, f"{name} 不在收藏夹中")

    async def fav_open(self, event: AstrMessageEvent) -> None:
        parts = split_pair(self.raw_args(event, "打开收藏"))
        name = parts[0] if parts else ""
        if not name:
            await self._send(event, "用法：/打开收藏 <收藏名称>")
            return
        tpl = self.fav.get(name)
        if not tpl:
            await self._send(event, f"收藏夹中没有：{name}")
            return
        url = (
            tpl.replace("{keyword}", "")
            .replace("{timestamp_s}", "")
            .replace("{timestamp_ms}", "")
        )
        sess = await self._session(event)
        await self._reply(event, await self.actions.goto(sess, url), prefix=f"正在打开 {name}...")

    # ================= 刻度 =================

    async def toggle_overlay(
        self, event: AstrMessageEvent, mode: str | None = None
    ) -> None:
        text = self._pick(event, mode, "刻度查看", "刻度").strip()
        if "关" in text or text.lower() in {"off", "false", "0"}:
            on = False
        elif "开" in text or text.lower() in {"on", "true", "1"}:
            on = True
        else:
            # 无参数：在配置值上取反
            on = not bool(self.config.get("enable_overlay", True))
        self.config["enable_overlay"] = on
        try:
            self.config.save_config()
        except Exception:
            pass
        await self._send(event, f"截图刻度已{'开启' if on else '关闭'}")

    # ================= 帮助 =================

    HELP = """📖 浏览器插件指令

【生命周期】
  /启动浏览器          /关闭浏览器        /浏览器状态
  /清理截图缓存

【导航】
  /访问 example.com    /搜索 关键词       /访问首页
  /刷新页面            /后退页面          /前进页面

【截图】
  /当前截图 [缩放%]    /整页截图 [缩放%]

【交互】
  /点击 320 480        /点选 <CSS选择器>  /点文 登录
  /输入 文本[回车]     /填充表单 <CSS> 文本
  /复制                /复制 要写入剪贴板的文本
  /粘贴 文本
  /向上滑动 [像素]     /向下滑动 [像素]
  /向左滑动 [像素]     /向右滑动 [像素]
  /滑到最底            /回到最顶
  /放大 [百分比]       /缩小 [百分比]     /缩放 百分比

【内容】
  /读取网页 [字数]     /复制链接          /页面信息

【标签页】
  /所有标签            /切换标签 编号
  /新建标签 [网址]     /关闭标签 [编号]

【收藏】
  /看收藏夹            /添加收藏 名称 网址
  /修改收藏 名称 网址  /命名收藏 旧名 新名
  /删除收藏 名称       /打开收藏 名称

【其他】
  /下载 <文件网址>
  /刻度查看 开|关
  /浏览器帮助

💡 带刻度的截图可直接读出坐标，再用 /点击 X Y 操作。"""

    async def help(self, event: AstrMessageEvent) -> None:
        await self._send(event, self.HELP)
