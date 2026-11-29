"""浏览器动作集合。

面向 BrowserSession 的高层操作，命令层与 LLM 工具层共用。
所有方法都接受一个 BrowserSession 并返回 (成功与否, 结果文本或路径)。
"""

from __future__ import annotations

import asyncio
import functools
import re
import time
from pathlib import Path
from typing import TYPE_CHECKING, Any

from astrbot.api import logger

from .health import Health
from .session import BrowserSession

if TYPE_CHECKING:
    from playwright.async_api import Locator, Page


class ActionResult:
    """统一的动作结果。"""

    __slots__ = ("ok", "message", "path")

    def __init__(self, ok: bool, message: str = "", path: str | None = None) -> None:
        self.ok = ok
        self.message = message
        self.path = path

    def __repr__(self) -> str:
        return f"ActionResult(ok={self.ok}, message={self.message!r}, path={self.path!r})"


class BrowserActions:
    def __init__(self, config: dict, screenshot_dir: Path) -> None:
        self.config = config
        self.screenshot_dir = screenshot_dir
        try:
            self.timeout = max(float(config.get("timeout", 30)), 1.0)
        except (TypeError, ValueError):
            self.timeout = 30.0
        try:
            self.quality = max(0, min(int(config.get("screenshot_quality", 65)), 100))
        except (TypeError, ValueError):
            self.quality = 65

    def _page_wait(self) -> float:
        """导航后等待页面加载完的最长秒数。"""
        try:
            return max(0.0, float(self.config.get("page_wait", 12) or 0))
        except (TypeError, ValueError):
            return 12.0

    # ================= 导航 =================

    # 页面状态快照：正文长度 / 是否可见 / 是否 load 完成 / 节点数
    # - 不能用「是否有 img/svg」判断就绪：SPA 骨架屏本身就带一堆图标
    # - 不能依赖 load 事件：带长轮询的站点 load 永远不触发
    # - 不能只看 innerText：visibility:hidden 的文字也会被算进去，
    #   于是「内容已渲染但被入场遮罩藏着」的页面会被误判为已就绪
    _STATE_JS = """
    () => {
        const b = document.body;
        const txt = b ? (b.innerText || '').trim() : '';

        // 沿祖先链判断某个元素是否真的会被画出来
        const isHidden = (el) => {
            while (el && el !== document.documentElement) {
                let cs;
                try { cs = getComputedStyle(el); } catch (e) { el = el.parentElement; continue; }
                if (cs.display === 'none' || cs.visibility === 'hidden') return true;
                const op = parseFloat(cs.opacity);
                if (!isNaN(op) && op === 0) return true;
                el = el.parentElement;
            }
            return false;
        };

        let visible = true;
        // 注意要"任一可见即为可见"：不少站点同时存在隐藏的 #app/#root 占位容器，
        // 只看第一个匹配到的会把正常页面误判成被遮罩隐藏
        const containers = Array.from(
            document.querySelectorAll('main, article, [role=main], #app-mount-root, #root, #app')
        );
        if (containers.length) {
            visible = containers.some((el) => !isHidden(el));
        } else if (b) {
            // 没有任何常见容器（如百度这类页面），就以 body 自身为准
            visible = !isHidden(b);
        }

        // 内容指纹：只比长度会漏掉「等长替换」（骨架屏 PHASE-1 → PHASE-2 这类）
        let textHash = 0;
        try {
            const sample = txt.slice(0, 20000);
            for (let i = 0; i < sample.length; i++) {
                textHash = (textHash * 31 + sample.charCodeAt(i)) | 0;
            }
        } catch (e) { textHash = 0; }

        return {
            text: txt.length,
            text_hash: textHash,
            visible,
            complete: document.readyState === 'complete',
            nodes: document.querySelectorAll('*').length,
            // 「页面里有没有媒体」与「媒体有没有加载完」是两件事，不能混用
            media: document.querySelectorAll('img,video,canvas,picture').length,
            images_pending: (() => {
                try {
                    const imgs = Array.from(document.images).slice(0, 80);
                    return imgs.filter(
                        i => i.src && i.loading !== 'lazy' && (!i.complete || i.naturalWidth === 0)
                    ).length;
                } catch (e) { return 0; }
            })(),
        };
    }
    """

    # 正文达到这个长度才认为「渲染完成」，避免把「加载中…」当成页面内容
    READY_TEXT_MIN = 20
    # 内容连续这么久不再变化，才认为页面稳定下来
    SETTLE_WINDOW = 0.7
    # 仍有在途请求（长轮询等）时，内容稳定这么久后就不再干等
    PENDING_GRACE = 3.0
    # 弱内容（骨架屏、只有几个字）需要的稳定窗口，比正常页面长
    WEAK_SETTLE = 2.5
    POLL_INTERVAL = 0.2

    async def page_state(self, page: Page) -> dict:
        try:
            state = await page.evaluate(self._STATE_JS)
            return state if isinstance(state, dict) else {}
        except Exception:
            return {}

    async def wait_reveal(self, page: Page, timeout: float) -> bool:
        """内容已渲染但被入场遮罩隐藏时，等站点自己解开。

        少数站点（如 srmz.cn）用 visibility:hidden 盖住整页，且入场延迟很长
        （实测约 28 秒），期间按键、点击都无效，只能等它自己淡入。
        """
        timeout = max(0.0, float(timeout))
        if timeout <= 0:
            return False
        deadline = time.monotonic() + timeout
        while time.monotonic() < deadline:
            await asyncio.sleep(0.5)
            state = await self.page_state(page)
            if state.get("visible", True):
                return True
        return False

    def _hidden(self, state: dict) -> bool:
        return (
            not state.get("visible", True)
            and int(state.get("text") or 0) >= self.READY_TEXT_MIN
        )

    async def wait_loaded(self, sess: BrowserSession, timeout: float = 12.0) -> bool:
        """等待页面真正加载完，而不是「出现了几个字」。

        慢站点的典型表现：导航栏 3 秒就出来了，正文/图片还要几十秒。
        只看「有没有文字」会提前截图，所以这里同时要求：

        - 有可见内容（正文或图片）
        - 没有在途网络请求、没有未加载完的图片
        - 正文长度与 DOM 节点数在 SETTLE_WINDOW 内不再变化

        长轮询站点会一直挂着请求，因此「内容已稳定但请求未停」再宽限
        PENDING_GRACE 秒就放行，避免永远等下去。
        """
        page = await sess.ensure_page()
        timeout = max(0.0, float(timeout))
        deadline = time.monotonic() + timeout
        last_sig: tuple | None = None
        stable_since: float | None = None
        had_content = False

        while True:
            state = await self.page_state(page)
            text = int(state.get("text") or 0)
            nodes = int(state.get("nodes") or 0)
            imgs = int(state.get("images_pending") or 0)
            media = int(state.get("media") or 0)
            visible = bool(state.get("visible", True))
            tab = sess.current
            pending = tab.pending_requests if tab is not None else 0
            now = time.monotonic()

            # 「弱内容」：文字很少且页面里没有媒体。骨架屏、加载提示都属于这类，
            # 不能用同样短的稳定窗口，否则会截在半路。
            weak = text < self.READY_TEXT_MIN and media == 0
            has_content = visible and (
                text >= self.READY_TEXT_MIN or media > 0 or (weak and text > 0)
            )
            if has_content:
                had_content = True

            busy = pending > 0 or imgs > 0
            sig = (text, nodes, int(state.get("text_hash") or 0))

            if has_content:
                if sig == last_sig:
                    if stable_since is None:
                        stable_since = now
                    if busy:
                        need = self.PENDING_GRACE
                    else:
                        need = self.WEAK_SETTLE if weak else self.SETTLE_WINDOW
                    if now - stable_since >= need:
                        await asyncio.sleep(0.15)
                        return True
                else:
                    last_sig = sig
                    stable_since = None
            else:
                last_sig = None
                stable_since = None

            # 整页被遮罩藏着：交给上层去等它解锁，不在这里空耗
            if not visible and text >= self.READY_TEXT_MIN:
                return had_content

            if now >= deadline:
                return had_content

            await asyncio.sleep(self.POLL_INTERVAL)

    async def apply_default_zoom(self, sess: BrowserSession) -> None:
        """应用配置里的默认缩放比（每次导航后页面缩放都会重置，所以要重设）。"""
        try:
            zoom = float(self.config.get("zoom_factor", 1.0) or 1.0)
        except (TypeError, ValueError):
            return
        if abs(zoom - 1.0) < 0.01:
            return
        await self.set_zoom(sess, zoom)

    def resolve_url(self, url: str) -> tuple[str | None, str | None]:
        """校验并补全网址，返回 (url, 错误信息)。

        只放行 http/https。file:// 会让任意群成员借 `/访问` + `/读取网页`/截图
        读取宿主机上的本地文件，因此默认拦截，需要时用 allow_file_url 显式打开。
        """
        url = (url or "").strip()
        if not url:
            return None, "网址为空"
        if not re.match(r"^[a-zA-Z][a-zA-Z0-9+.-]*://", url):
            url = "https://" + url
        low = url.lower()
        if low.startswith(("http://", "https://")):
            return url, None
        if low.startswith("file://") and bool(self.config.get("allow_file_url", False)):
            return url, None
        scheme = url.split(":", 1)[0]
        return None, f"只允许访问 http/https 网址，已拦截 {scheme}://"

    async def goto(self, sess: BrowserSession, url: str) -> ActionResult:
        url, err = self.resolve_url(url)
        if err or not url:
            return ActionResult(False, err or "网址无效")
        page = await sess.ensure_page(timeout=self.timeout)
        if sess.current is not None:
            sess.current.reset_network()
        try:
            resp = await asyncio.wait_for(
                page.goto(url, wait_until="domcontentloaded"), self.timeout
            )
        except asyncio.TimeoutError:
            await self._recover_error_page(page)
            return ActionResult(False, f"打开 {url} 超时")
        except Exception as e:
            await self._recover_error_page(page)
            return ActionResult(False, f"打开失败: {e}")

        # 导航成功但落入浏览器错误页（DNS 解析失败、连接被拒等）
        if await self._is_error_page(page):
            await self._recover_error_page(page)
            return ActionResult(False, f"无法访问 {url}（域名解析失败或连接被拒绝）")
        if resp is not None and resp.status >= 400:
            return ActionResult(
                False, f"访问 {url} 返回 HTTP {resp.status}，页面已打开"
            )
        ready = await self.wait_loaded(sess, self._page_wait())
        state = await self.page_state(page)
        await self.apply_default_zoom(sess)

        revealed = False
        if self._hidden(state):
            revealed = await self.wait_reveal(
                page, float(self.config.get("hidden_wait", 5) or 0)
            )
            # 记下已经为这个页面等过遮罩，避免随后的截图再等一遍
            try:
                sess.hidden_waited_at = time.time()
            except Exception:
                pass
            if revealed:
                await self.wait_loaded(sess, 3.0)

        sess.touch()
        if self._hidden(state) and not revealed:
            return ActionResult(
                True,
                f"已打开 {url}（页面还在加载，正文尚未显示；稍后再发送 /当前截图）",
            )
        if revealed:
            return ActionResult(True, f"已打开 {url}（已等待入场动画结束）")
        if not ready:
            return ActionResult(
                True,
                f"已打开 {url}（等待 {self._page_wait():.0f} 秒仍未加载完，"
                "可调大「页面加载等待」或稍后再 /当前截图）",
            )
        return ActionResult(True, f"已打开 {url}")

    @staticmethod
    async def _is_error_page(page: Page) -> bool:
        try:
            return page.url.startswith(("chrome-error://", "about:neterror"))
        except Exception:
            return False

    @staticmethod
    async def _recover_error_page(page: Page) -> None:
        """把错误页替换为空页，避免后续读取到浏览器错误提示。"""
        try:
            if page.url.startswith(("chrome-error://", "about:neterror")):
                await asyncio.wait_for(page.goto("about:blank"), 5)
        except Exception:
            pass

    async def reload(self, sess: BrowserSession) -> ActionResult:
        page = await sess.ensure_page()
        if sess.current is not None:
            sess.current.reset_network()
        try:
            await asyncio.wait_for(page.reload(wait_until="domcontentloaded"), self.timeout)
        except asyncio.TimeoutError:
            return ActionResult(False, "刷新超时")
        except Exception as e:
            return ActionResult(False, f"刷新失败: {e}")
        await self.wait_loaded(sess, self._page_wait())
        await self.apply_default_zoom(sess)
        return ActionResult(True, "已刷新")

    async def back(self, sess: BrowserSession) -> ActionResult:
        page = await sess.ensure_page()
        if sess.current is not None:
            sess.current.reset_network()
        try:
            r = await asyncio.wait_for(page.go_back(wait_until="domcontentloaded"), self.timeout)
        except asyncio.TimeoutError:
            return ActionResult(False, "后退超时")
        except Exception as e:
            return ActionResult(False, f"后退失败: {e}")
        if r is None:
            return ActionResult(False, "已经是第一页")
        await self.wait_loaded(sess, min(self._page_wait(), 8.0))
        return ActionResult(True, "已后退")

    async def forward(self, sess: BrowserSession) -> ActionResult:
        page = await sess.ensure_page()
        if sess.current is not None:
            sess.current.reset_network()
        try:
            r = await asyncio.wait_for(page.go_forward(wait_until="domcontentloaded"), self.timeout)
        except asyncio.TimeoutError:
            return ActionResult(False, "前进超时")
        except Exception as e:
            return ActionResult(False, f"前进失败: {e}")
        if r is None:
            return ActionResult(False, "已经是最后一页")
        await self.wait_loaded(sess, min(self._page_wait(), 8.0))
        return ActionResult(True, "已前进")

    async def home(self, sess: BrowserSession) -> ActionResult:
        home = str(self.config.get("default_url") or "about:blank")
        return await self.goto(sess, home)

    # ================= 截图 =================

    async def screenshot(
        self, sess: BrowserSession, *, full_page: bool = False, zoom: float | None = None
    ) -> ActionResult:
        page = await sess.ensure_page()
        # 截图反映的是「当前屏幕」。页面已有内容就立即截，不再等网络或稳定；
        # 只有白屏、或图片还没加载完时才等——否则带轮询的站点每次截图都白等几秒。
        state = await self.page_state(page)
        text = int(state.get("text") or 0)
        media = int(state.get("media") or 0)
        imgs = int(state.get("images_pending") or 0)
        if (text == 0 and media == 0) or imgs > 0:
            await self.wait_loaded(sess, min(self._page_wait(), 8.0))
            state = await self.page_state(page)
        # 内容被入场遮罩藏着时，等它解开（刚打开时已经等过就不再重复等）
        if self._hidden(state):
            last = getattr(sess, "hidden_waited_at", 0.0) or 0.0
            if time.time() - last > 60:
                if await self.wait_reveal(
                    page, float(self.config.get("hidden_wait", 5) or 0)
                ):
                    await self.wait_loaded(sess, 2.0)
        # 临时缩放只作用于本次截图，截完必须还原，否则页面会一直停在该比例
        prev_zoom = await self.get_zoom(sess) if zoom else None
        try:
            if zoom:
                await self.set_zoom(sess, float(zoom))
            raw, ext = await self._capture(page, full_page)
            raw, ext = self._downscale(raw, ext)
        except Exception as e:
            Health.record("截图", e)
            return ActionResult(False, f"截图失败: {e}")
        finally:
            if prev_zoom is not None:
                try:
                    await self.set_zoom(sess, prev_zoom)
                except Exception:
                    pass

        import uuid
        from datetime import datetime

        self.screenshot_dir.mkdir(parents=True, exist_ok=True)
        name = f"{datetime.now():%Y%m%d_%H%M%S}_{uuid.uuid4().hex[:6]}.{ext}"
        path = self.screenshot_dir / name
        try:
            path.write_bytes(raw)
        except Exception as e:
            return ActionResult(False, f"截图写入失败: {e}")
        return ActionResult(True, "", str(path))

    def _downscale(self, raw: bytes, ext: str) -> tuple[bytes, str]:
        """按 screenshot_scale 缩小截图（1.0 表示不缩放）。"""
        try:
            scale = float(self.config.get("screenshot_scale", 1.0) or 1.0)
        except (TypeError, ValueError):
            return raw, ext
        if not 0.2 <= scale < 0.99:
            return raw, ext
        try:
            import io

            from PIL import Image as PILImage

            with PILImage.open(io.BytesIO(raw)) as img:
                size = (max(1, int(img.width * scale)), max(1, int(img.height * scale)))
                resized = img.resize(size, PILImage.LANCZOS)
            out = io.BytesIO()
            if ext == "png":
                resized.save(out, format="PNG")
            else:
                resized.convert("RGB").save(out, format="JPEG", quality=self.quality)
                ext = "jpg"
            return out.getvalue(), ext
        except Exception as exc:
            Health.record("截图缩放", exc)
            return raw, ext

    # PNG 超过这个体积就改用 JPEG，避免照片类页面图片过大
    AUTO_PNG_LIMIT = 500 * 1024

    async def _capture(self, page: Page, full_page: bool) -> tuple[bytes, str]:
        """按配置抓图，返回 (字节, 扩展名)。

        文本/UI 页面上 PNG 是无损的，而且实测比 JPEG 更小（本地测试页 23 KB vs 28 KB），
        所以 auto 模式先试 PNG；图片/视频类页面 PNG 会暴涨，超过阈值再退回 JPEG。
        """
        fmt = str(self.config.get("screenshot_format", "auto") or "auto").lower()

        if fmt == "png":
            return await page.screenshot(full_page=full_page, type="png"), "png"

        if fmt == "jpeg":
            raw = await page.screenshot(
                full_page=full_page, type="jpeg", quality=self.quality
            )
            return raw, "jpg"

        # auto
        png = await page.screenshot(full_page=full_page, type="png")
        if len(png) <= self.AUTO_PNG_LIMIT:
            return png, "png"
        jpg = await page.screenshot(
            full_page=full_page, type="jpeg", quality=self.quality
        )
        if len(jpg) < len(png):
            return jpg, "jpg"
        return png, "png"

    # ================= 点击 =================

    async def click_xy(self, sess: BrowserSession, x: int, y: int) -> ActionResult:
        page = await sess.ensure_page()
        try:
            await page.mouse.click(int(x), int(y), delay=100)
        except Exception as e:
            return ActionResult(False, f"点击失败: {e}")
        await asyncio.sleep(1.0)
        return ActionResult(True, f"已点击 ({x}, {y})")

    async def _first_visible(self, locator: Locator, limit: int = 8) -> Locator | None:
        try:
            count = min(await locator.count(), limit)
        except Exception:
            return None
        for i in range(count):
            item = locator.nth(i)
            try:
                if await item.is_visible():
                    return item
            except Exception:
                continue
        return None

    async def click_selector(self, sess: BrowserSession, selector: str) -> ActionResult:
        page = await sess.ensure_page()
        try:
            loc = page.locator(selector)
            target = await self._first_visible(loc)
            if target is None:
                return ActionResult(False, f"未找到可见元素：{selector}")
            await target.click(timeout=self.timeout * 1000)
        except Exception as e:
            return ActionResult(False, f"点击失败: {e}")
        await asyncio.sleep(1.0)
        return ActionResult(True, f"已点击 {selector}")

    async def click_text(self, sess: BrowserSession, text: str, *, exact: bool = False) -> ActionResult:
        page = await sess.ensure_page()
        try:
            loc = page.get_by_text(text, exact=exact)
            target = await self._first_visible(loc)
            if target is not None:
                await target.click(timeout=self.timeout * 1000)
                await asyncio.sleep(1.0)
                return ActionResult(True, f"已点击文本「{text}」")

            # 回退到按链接文字/按钮名匹配
            for factory in (
                lambda: page.get_by_role("link", name=text, exact=exact),
                lambda: page.get_by_role("button", name=text, exact=exact),
            ):
                target = await self._first_visible(factory())
                if target is not None:
                    await target.click(timeout=self.timeout * 1000)
                    await asyncio.sleep(1.0)
                    return ActionResult(True, f"已点击「{text}」")
        except Exception as e:
            return ActionResult(False, f"点击失败: {e}")
        return ActionResult(False, f"未找到文本「{text}」")

    # ================= 输入 =================

    async def fill(
        self,
        sess: BrowserSession,
        text: str,
        *,
        selector: str | None = None,
        press_enter: bool = False,
    ) -> ActionResult:
        page = await sess.ensure_page()
        target = None
        try:
            if selector:
                loc = page.locator(selector)
                target = await self._first_visible(loc)
                if target is None:
                    return ActionResult(False, f"未找到输入框：{selector}")
            else:
                for sel in (
                    "textarea",
                    "div[contenteditable='true']",
                    "input[type='text']:not([disabled])",
                    "input:not([disabled]):not([type='hidden'])",
                ):
                    target = await self._first_visible(page.locator(sel))
                    if target is not None:
                        break
                if target is None:
                    return ActionResult(False, "未找到可用的输入框")

            await target.click()
            await target.fill(text)
        except Exception as e:
            return ActionResult(False, f"输入失败: {e}")

        if press_enter:
            try:
                await page.keyboard.press("Enter")
            except Exception:
                pass
            await asyncio.sleep(1.0)
        return ActionResult(True, f"已输入「{text}」")

    async def type_text(self, sess: BrowserSession, text: str, *, press_enter: bool = False) -> ActionResult:
        """向当前焦点逐字输入。"""
        page = await sess.ensure_page()
        try:
            await page.keyboard.type(text, delay=20)
            if press_enter:
                await page.keyboard.press("Enter")
                await asyncio.sleep(1.0)
        except Exception as e:
            return ActionResult(False, f"输入失败: {e}")
        return ActionResult(True, f"已键入「{text}」")

    async def select_option(self, sess: BrowserSession, selector: str, value: str) -> ActionResult:
        page = await sess.ensure_page()
        try:
            loc = page.locator(selector).first
            await loc.select_option(value, timeout=self.timeout * 1000)
        except Exception as e:
            return ActionResult(False, f"选择失败: {e}")
        return ActionResult(True, f"已选择 {value}")

    # ================= 滚动 / 滑动 / 缩放 =================

    async def scroll(self, sess: BrowserSession, direction: str = "下", distance: int = 800) -> ActionResult:
        page = await sess.ensure_page()
        dx = dy = 0
        d = int(distance)
        if direction == "上":
            dy = -d
        elif direction == "下":
            dy = d
        elif direction == "左":
            dx = -d
        elif direction == "右":
            dx = d
        else:
            return ActionResult(False, f"无效方向：{direction}")
        try:
            await page.evaluate(f"window.scrollBy({dx}, {dy});")
        except Exception as e:
            return ActionResult(False, f"滚动失败: {e}")
        await asyncio.sleep(0.3)
        return ActionResult(True, f"已向{direction}滚动 {d}")

    async def scroll_to(self, sess: BrowserSession, where: str) -> ActionResult:
        page = await sess.ensure_page()
        js = {
            "顶": "window.scrollTo(0, 0);",
            "底": "window.scrollTo(0, document.body.scrollHeight);",
            "top": "window.scrollTo(0, 0);",
            "bottom": "window.scrollTo(0, document.body.scrollHeight);",
        }.get(where)
        if js is None:
            return ActionResult(False, f"无效位置：{where}")
        try:
            await page.evaluate(js)
        except Exception as e:
            return ActionResult(False, f"滚动失败: {e}")
        return ActionResult(True, f"已滚动到{where}")

    async def swipe(self, sess: BrowserSession, sx: int, sy: int, ex: int, ey: int) -> ActionResult:
        page = await sess.ensure_page()
        try:
            await page.mouse.move(int(sx), int(sy))
            await page.mouse.down()
            await page.mouse.move(int(ex), int(ey), steps=8)
            await page.mouse.up()
        except Exception as e:
            return ActionResult(False, f"滑动失败: {e}")
        await asyncio.sleep(1.0)
        return ActionResult(True, f"已滑动 ({sx},{sy}) -> ({ex},{ey})")

    async def get_zoom(self, sess: BrowserSession) -> float:
        """读取当前页面缩放比（1.0 表示 100%）。"""
        page = await sess.ensure_page()
        try:
            value = await page.evaluate(
                """
                () => {
                    if (!document.body) return 1;
                    const z = parseFloat(document.body.style.zoom);
                    return isNaN(z) ? 1 : z;
                }
                """
            )
            return max(0.1, min(float(value or 1), 5.0))
        except Exception:
            return 1.0

    async def set_zoom(self, sess: BrowserSession, scale: float) -> ActionResult:
        """设置页面缩放比，范围 0.1 ~ 5.0。"""
        page = await sess.ensure_page()
        scale = max(0.1, min(float(scale), 5.0))
        try:
            await page.evaluate(
                "(z) => { if (document.body) document.body.style.zoom = String(z); }",
                scale,
            )
        except Exception as e:
            return ActionResult(False, f"缩放失败: {e}")
        return ActionResult(True, f"已缩放至 {scale * 100:.0f}%")

    async def zoom(self, sess: BrowserSession, scale: float) -> ActionResult:
        return await self.set_zoom(sess, scale)

    async def set_clipboard(self, sess: BrowserSession, text: str) -> ActionResult:
        """把文本写入页面剪贴板。"""
        page = await sess.ensure_page()
        try:
            ok = await page.evaluate(
                """
                async (t) => {
                    try {
                        await navigator.clipboard.writeText(t);
                        return true;
                    } catch (e) {
                        return false;
                    }
                }
                """,
                text,
            )
        except Exception as e:
            return ActionResult(False, f"写入剪贴板失败: {e}")
        if ok:
            return ActionResult(True, f"已复制到剪贴板（{len(text)} 字）")
        return ActionResult(
            False, "浏览器拒绝了剪贴板写入（页面缺少权限），可改用 /粘贴 直接输入"
        )

    # ================= 内容提取 =================

    _TEXT_JS = """
    () => {
        const pick = (sel) => {
            const el = document.querySelector(sel);
            return el ? el.innerText : "";
        };
        const sels = ['article', 'main', '#content', '.content', '.article', 'body'];
        for (const s of sels) {
            const t = pick(s);
            if (t && t.trim().length > 200) return t;
        }
        return document.body ? document.body.innerText : "";
    }
    """

    async def read_text(self, sess: BrowserSession, limit: int = 4000) -> ActionResult:
        page = await sess.ensure_page()
        if await self._is_error_page(page):
            return ActionResult(False, "当前页面加载失败，没有可读取的内容")
        try:
            text = await page.evaluate(self._TEXT_JS)
        except Exception as e:
            # 页面处于空白/剥离上下文（如错误页残留）时给出可理解的提示
            if "Execution context" in str(e) or "Target closed" in str(e):
                return ActionResult(False, "当前页面不可读取，请先访问一个有效网址")
            return ActionResult(False, f"提取失败: {e}")
        text = re.sub(r"\n{3,}", "\n\n", (text or "").strip())
        if not text:
            return ActionResult(False, "页面没有可提取的文本")
        if len(text) > limit:
            text = text[:limit] + f"\n...(已截断，共 {len(text)} 字符)"
        return ActionResult(True, text)

    async def read_links(self, sess: BrowserSession, limit: int = 60) -> ActionResult:
        page = await sess.ensure_page()
        try:
            links = await page.evaluate(
                """
                () => Array.from(document.querySelectorAll('a[href]'))
                    .map(a => ({text: (a.innerText||'').trim(), href: a.href}))
                    .filter(x => x.text && x.href.startsWith('http'))
                """
            )
        except Exception as e:
            return ActionResult(False, f"提取链接失败: {e}")
        if not links:
            return ActionResult(False, "页面没有链接")
        lines = [f"{i+1}. {x['text'][:60]} -> {x['href']}" for i, x in enumerate(links[:limit])]
        return ActionResult(True, "\n".join(lines))

    async def page_info(self, sess: BrowserSession) -> ActionResult:
        page = await sess.ensure_page()
        try:
            title = await page.title()
            url = page.url
        except Exception as e:
            return ActionResult(False, f"获取页面信息失败: {e}")
        return ActionResult(True, f"标题：{title}\n网址：{url}")

    # ================= 剪贴板 =================

    async def copy_text(self, sess: BrowserSession, limit: int = 2000) -> ActionResult:
        """复制当前选区（无选区则复制整页可见文本）。"""
        page = await sess.ensure_page()
        try:
            text = await page.evaluate(
                """
                () => {
                    const sel = window.getSelection();
                    if (sel && sel.toString().trim()) return sel.toString();
                    return document.body ? document.body.innerText : '';
                }
                """
            )
        except Exception as e:
            return ActionResult(False, f"复制失败: {e}")
        text = (text or "").strip()
        if not text:
            return ActionResult(False, "没有可复制的文本")
        clipped = text[:limit]
        try:
            await page.evaluate(
                "t => navigator.clipboard.writeText(t).catch(() => {})", clipped
            )
        except Exception:
            pass
        tail = f"\n...(共 {len(text)} 字符)" if len(text) > limit else ""
        return ActionResult(True, clipped + tail)

    async def paste_text(self, sess: BrowserSession, text: str, *, press_enter: bool = False) -> ActionResult:
        """向当前焦点元素粘贴文本。"""
        page = await sess.ensure_page()
        try:
            await page.keyboard.insert_text(text)
            if press_enter:
                await page.keyboard.press("Enter")
                await asyncio.sleep(1.0)
        except Exception as e:
            return ActionResult(False, f"粘贴失败: {e}")
        return ActionResult(True, f"已粘贴「{text}」")

    # ================= 下载 =================

    async def download_url(
        self, sess: BrowserSession, url: str, *, filename: str | None = None
    ) -> ActionResult:
        """用浏览器上下文下载文件（带 cookies）。"""
        save_dir = self.screenshot_dir.parent / "downloads"
        save_dir.mkdir(parents=True, exist_ok=True)
        if not re.match(r"^[a-zA-Z][a-zA-Z0-9+.-]*://", url):
            url = "https://" + url
        if not url.lower().startswith(("http://", "https://")):
            return ActionResult(False, "只支持下载 http/https 文件")

        try:
            resp = await sess.context.request.get(url, timeout=self.timeout * 1000)
        except Exception as e:
            Health.record("下载", e)
            return ActionResult(False, f"下载失败: {e}")
        if not resp.ok:
            return ActionResult(False, f"下载失败：HTTP {resp.status}")

        name = filename
        if not name:
            from urllib.parse import unquote, urlparse

            name = Path(unquote(urlparse(url).path)).name or "download.bin"
        # 去掉路径分隔符，防目录穿越
        name = re.sub(r'[\\/:*?"<>|]', "_", name)
        path = save_dir / name
        try:
            path.write_bytes(await resp.body())
        except Exception as e:
            return ActionResult(False, f"写入失败: {e}")
        size = path.stat().st_size
        return ActionResult(True, f"已下载 {name}（{size} 字节）", str(path))

    async def press_key(self, sess: BrowserSession, key: str) -> ActionResult:
        """按下按键（Enter / Escape / Tab / ArrowDown / Control+A 等）。"""
        key = (key or "").strip()
        if not key:
            return ActionResult(False, "按键为空")
        if len(key) > 40 or not re.fullmatch(r"[A-Za-z0-9+\-_ ]+", key):
            return ActionResult(False, f"不支持的按键名：{key}")
        page = await sess.ensure_page()
        try:
            await page.keyboard.press(key)
        except Exception as e:
            return ActionResult(False, f"按键失败: {e}")
        await asyncio.sleep(0.4)
        return ActionResult(True, f"已按下 {key}")

    async def wait_for(
        self,
        sess: BrowserSession,
        *,
        selector: str | None = None,
        timeout: float | None = None,
        state: str | None = None,
    ) -> ActionResult:
        """等待元素出现，或等待页面进入指定加载状态。"""
        page = await sess.ensure_page()
        try:
            seconds = float(timeout if timeout is not None else self.timeout)
        except (TypeError, ValueError):
            seconds = self.timeout
        timeout_ms = int(max(0.1, min(seconds, 60.0)) * 1000)
        try:
            if selector:
                await page.wait_for_selector(selector, timeout=timeout_ms)
                return ActionResult(True, f"元素已出现：{selector}")
            await page.wait_for_load_state(state or "load", timeout=timeout_ms)
            return ActionResult(True, f"页面已进入 {state or 'load'} 状态")
        except Exception as e:
            return ActionResult(False, f"等待超时: {e}")

    async def tab_summary(self, sess: BrowserSession) -> str:
        """列出标签页，供指令与 LLM 工具复用。"""
        if not sess.tabs:
            return "暂无标签页"
        lines = []
        for i, tab in enumerate(sess.tabs):
            mark = "*" if tab is sess.current else " "
            sleep = " [休眠]" if tab.sleeping else ""
            try:
                title = await asyncio.wait_for(tab.page.title(), 3)
            except Exception:
                title = tab.url
            lines.append(f"{mark} {i + 1}. {title}{sleep}")
        return "\n".join(lines)

    async def click_download(self, sess: BrowserSession, selector: str) -> ActionResult:
        """点击会触发下载的元素并保存文件。"""
        page = await sess.ensure_page()
        save_dir = self.screenshot_dir.parent / "downloads"
        save_dir.mkdir(parents=True, exist_ok=True)
        try:
            async with page.expect_download(timeout=self.timeout * 1000) as info:
                loc = page.locator(selector)
                target = await self._first_visible(loc)
                if target is None:
                    return ActionResult(False, f"未找到元素：{selector}")
                await target.click()
            download = await info.value
            name = re.sub(r'[\\/:*?"<>|]', "_", download.suggested_filename or "download.bin")
            path = save_dir / name
            await download.save_as(str(path))
        except Exception as e:
            return ActionResult(False, f"下载失败: {e}")
        return ActionResult(True, f"已下载 {name}", str(path))

# ================= 会话使用计数 =================
# 浏览器池回收会话时，必须跳过正在被使用的会话，否则会在操作中途
# 关闭上下文并抛出 TargetClosedError。这里给会碰页面的动作统一打标记，
# 用引用计数（而非加锁）实现，嵌套调用天然安全，也不会产生锁序死锁。

_TRACKED_ACTION_NAMES = (
    "goto",
    "reload",
    "back",
    "forward",
    "home",
    "screenshot",
    "click_xy",
    "click_selector",
    "click_text",
    "fill",
    "type_text",
    "select_option",
    "scroll",
    "scroll_to",
    "swipe",
    "get_zoom",
    "set_zoom",
    "read_text",
    "read_links",
    "page_info",
    "copy_text",
    "paste_text",
    "download_url",
    "click_download",
    "press_key",
    "tab_summary",
    "wait_for",
)


def _track_session_use(method):
    @functools.wraps(method)
    async def wrapper(self, sess, *args, **kwargs):
        begin = getattr(sess, "begin_use", None)
        end = getattr(sess, "end_use", None)
        if begin is None:
            return await method(self, sess, *args, **kwargs)
        begin()
        try:
            return await method(self, sess, *args, **kwargs)
        finally:
            end()

    return wrapper


for _name in _TRACKED_ACTION_NAMES:
    _fn = getattr(BrowserActions, _name, None)
    if _fn is not None:
        setattr(BrowserActions, _name, _track_session_use(_fn))