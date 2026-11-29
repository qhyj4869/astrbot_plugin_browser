"""AstrBot 浏览器插件。

以会话隔离的方式操控真实浏览器：每个聊天会话拥有独立的浏览器上下文与 cookies。
支持按坐标/选择器/文字点击、表单填写、内容提取、剪贴板、下载、标签页管理，
并向外暴露一组 LLM 工具供大模型自主浏览。
"""

from __future__ import annotations

import asyncio
import os
from pathlib import Path

from astrbot.api import logger
from astrbot.api.event import filter
from astrbot.api.star import Context, Star, StarTools
from astrbot.core.config.astrbot_config import AstrBotConfig
from astrbot.core.platform import AstrMessageEvent

from .core.actions import BrowserActions
from .core.commands import CommandService
from .core.favorite import FavoriteManager
from .core.pool import BrowserPool
from .core.render import ListRenderer
from .core.ticks_overlay import TickOverlay


class BrowserPlugin(Star):
    def __init__(self, context: Context, config: AstrBotConfig):
        super().__init__(context)
        self.config = config
        self.data_dir = Path(StarTools.get_data_dir("astrbot_plugin_browser"))
        self.resource_dir = Path(__file__).resolve().parent / "resource"
        self.favorite_file: Path = Path(__file__).parent / "favorite.json"

        self.pool: BrowserPool | None = None
        self.actions: BrowserActions | None = None
        self.cmd: CommandService | None = None
        self.renderer: ListRenderer | None = None

    # ================= 生命周期 =================

    async def initialize(self):
        # 浏览器内核固定放在插件数据目录，避免污染宿主机全局缓存。
        browsers_dir = self.data_dir / "browsers"
        browsers_dir.mkdir(parents=True, exist_ok=True)
        os.environ.setdefault("PLAYWRIGHT_BROWSERS_PATH", str(browsers_dir))

        self.fav = FavoriteManager(self.favorite_file)
        self.overlay = TickOverlay(self.data_dir, self.resource_dir)
        self.renderer = ListRenderer(self.data_dir, self.resource_dir)

        self.pool = BrowserPool(self.config.copy(), self.data_dir)
        self.actions = BrowserActions(self.config, self.pool.screenshot_dir)
        self.cmd = CommandService(
            self.config,
            self.pool,
            self.actions,
            self.fav,
            self.overlay,
            self.data_dir,
            renderer=self.renderer,
        )
        logger.info("[browser] 插件已加载")

    async def terminate(self):
        pool = getattr(self, "pool", None)
        if pool is not None:
            try:
                await pool.stop()
            except Exception:
                logger.exception("[browser] 关闭浏览器池失败")
        overlay = getattr(self, "overlay", None)
        if overlay is not None:
            try:
                overlay.clear_cache()
            except Exception:
                pass

    # ================= 内部 =================

    @property
    def _cmd(self) -> CommandService:
        if self.cmd is None:
            raise RuntimeError("插件尚未初始化")
        return self.cmd

    # ================= 生命周期 =================

    @filter.command("启动浏览器", alias={"启动"})
    async def cmd_start(self, event: AstrMessageEvent):
        """启动浏览器"""
        await self._cmd.start(event)

    @filter.command("关闭浏览器")
    async def cmd_close(self, event: AstrMessageEvent):
        """关闭本会话浏览器"""
        await self._cmd.close_browser(event)

    @filter.command("浏览器状态", alias={"状态"})
    async def cmd_status(self, event: AstrMessageEvent):
        """查看浏览器运行状态"""
        await self._cmd.status(event)

    @filter.command("清理截图缓存", alias={"清屏", "清空截图"})
    async def cmd_clear(self, event: AstrMessageEvent):
        """清理截图缓存"""
        await self._cmd.clear_shots(event)

    # ================= 导航 =================

    @filter.command("访问")
    async def cmd_visit(self, event: AstrMessageEvent, url: str | None = None):
        """访问网页，例如 /访问 example.com"""
        await self._cmd.visit(event, url)

    @filter.command("搜索")
    async def cmd_search(self, event: AstrMessageEvent):
        """搜索关键词，例如 /搜索 天气"""
        await self._cmd.search(event)

    @filter.command("访问首页", alias={"首页"})
    async def cmd_home(self, event: AstrMessageEvent):
        """回到首页（默认百度）"""
        await self._cmd.home(event)

    @filter.command("刷新页面", alias={"刷新"})
    async def cmd_reload(self, event: AstrMessageEvent):
        """刷新当前页面"""
        await self._cmd.reload(event)

    @filter.command("后退页面", alias={"后退"})
    async def cmd_back(self, event: AstrMessageEvent):
        """后退到上一页"""
        await self._cmd.back(event)

    @filter.command("前进页面", alias={"前进"})
    async def cmd_forward(self, event: AstrMessageEvent):
        """前进到下一页"""
        await self._cmd.forward(event)

    # ================= 截图 =================

    @filter.command("当前截图", alias={"截图"})
    async def cmd_shot(self, event: AstrMessageEvent, zoom: str | None = None):
        """截取当前视口，可带缩放百分比"""
        await self._cmd.shot(event, zoom)

    @filter.command("整页截图", alias={"整页"})
    async def cmd_full_shot(self, event: AstrMessageEvent, zoom: str | None = None):
        """截取整页长图，可带缩放百分比"""
        await self._cmd.full_shot(event, zoom)

    # ================= 交互 =================

    @filter.command("点击")
    async def cmd_click(
        self, event: AstrMessageEvent, x: str | None = None, y: str | None = None
    ):
        """按坐标点击，例如 /点击 320 480"""
        await self._cmd.click(event, x, y)

    @filter.command("点选")
    async def cmd_click_sel(self, event: AstrMessageEvent, selector: str | None = None):
        """按 CSS 选择器点击，例如 /点选 #submit"""
        await self._cmd.click_sel(event, selector)

    @filter.command("点文")
    async def cmd_click_text(self, event: AstrMessageEvent):
        """按页面文字点击，例如 /点文 登录"""
        await self._cmd.click_txt(event)

    @filter.command("输入")
    async def cmd_input(self, event: AstrMessageEvent):
        """输入文本，例如 /输入 你好"""
        await self._cmd.input_text(event)

    @filter.command("填充表单", alias={"填表"})
    async def cmd_fill(self, event: AstrMessageEvent):
        """填充表单，例如 /填充表单 #q 你好"""
        await self._cmd.fill_sel(event)

    @filter.command("复制")
    async def cmd_copy(self, event: AstrMessageEvent):
        """不带参数提取页面文本；带文本则写入页面剪贴板"""
        await self._cmd.copy(event)

    @filter.command("粘贴")
    async def cmd_paste(self, event: AstrMessageEvent):
        """把文本粘贴到当前输入框，例如 /粘贴 你好"""
        await self._cmd.paste(event)

    @filter.command("向上滑动")
    async def cmd_scroll_up(self, event: AstrMessageEvent, distance: str | None = None):
        """向上滑动，例如 /向上滑动 500"""
        await self._cmd.scroll_dir(event, "上", distance)

    @filter.command("向下滑动")
    async def cmd_scroll_down(
        self, event: AstrMessageEvent, distance: str | None = None
    ):
        """向下滑动，例如 /向下滑动 800"""
        await self._cmd.scroll_dir(event, "下", distance)

    @filter.command("向左滑动")
    async def cmd_scroll_left(
        self, event: AstrMessageEvent, distance: str | None = None
    ):
        """向左滑动，默认 800 像素"""
        await self._cmd.scroll_dir(event, "左", distance)

    @filter.command("向右滑动")
    async def cmd_scroll_right(
        self, event: AstrMessageEvent, distance: str | None = None
    ):
        """向右滑动，默认 800 像素"""
        await self._cmd.scroll_dir(event, "右", distance)

    @filter.command("滑到最底", alias={"滑到底"})
    async def cmd_scroll_bottom(self, event: AstrMessageEvent):
        """滚动到页面最底部"""
        await self._cmd.scroll_to(event, "底")

    @filter.command("回到最顶", alias={"回到顶部"})
    async def cmd_scroll_top(self, event: AstrMessageEvent):
        """滚动到页面最顶部"""
        await self._cmd.scroll_to(event, "顶")

    @filter.command("放大")
    async def cmd_zoom_in(self, event: AstrMessageEvent, percent: str | None = None):
        """放大页面，例如 /放大 150（相对当前）"""
        await self._cmd.zoom_in(event, percent)

    @filter.command("缩小")
    async def cmd_zoom_out(self, event: AstrMessageEvent, percent: str | None = None):
        """缩小页面，例如 /缩小 80（相对当前）"""
        await self._cmd.zoom_out(event, percent)

    @filter.command("缩放")
    async def cmd_zoom_set(self, event: AstrMessageEvent, percent: str | None = None):
        """直接设置缩放，例如 /缩放 125"""
        await self._cmd.zoom_set(event, percent)

    @filter.command("拖动")
    async def cmd_swipe(
        self,
        event: AstrMessageEvent,
        sx: str | None = None,
        sy: str | None = None,
        ex: str | None = None,
        ey: str | None = None,
    ):
        """按住拖动，例如 /拖动 100 500 100 100"""
        await self._cmd.swipe(event, sx, sy, ex, ey)

    # ================= 内容 =================

    @filter.command("读取网页", alias={"读取"})
    async def cmd_read(self, event: AstrMessageEvent, limit: str | None = None):
        """读取网页正文，例如 /读取网页 3000"""
        await self._cmd.read(event, limit)

    @filter.command("复制链接", alias={"复制网址", "链接"})
    async def cmd_links(self, event: AstrMessageEvent):
        """提取当前页面所有链接"""
        await self._cmd.links(event)

    @filter.command("页面信息", alias={"信息"})
    async def cmd_info(self, event: AstrMessageEvent):
        """查看当前页面标题与网址"""
        await self._cmd.info(event)

    # ================= 标签页 =================

    @filter.command("所有标签", alias={"标签页"})
    async def cmd_tabs(self, event: AstrMessageEvent):
        """列出所有标签页"""
        await self._cmd.tabs(event)

    @filter.command("切换标签", alias={"切换"})
    async def cmd_switch_tab(self, event: AstrMessageEvent, index: str | None = None):
        """切换标签页，例如 /切换标签 2"""
        await self._cmd.switch_tab(event, index)

    @filter.command("新建标签")
    async def cmd_new_tab(self, event: AstrMessageEvent, url: str | None = None):
        """新建标签页，可带网址"""
        await self._cmd.new_tab(event, url)

    @filter.command("关闭标签", alias={"关标签", "关闭标签页"})
    async def cmd_close_tab(self, event: AstrMessageEvent):
        """关闭标签页，例如 /关闭标签 2 或 /关闭标签（关当前）"""
        await self._cmd.close_tab(event)

    # ================= 下载 =================

    @filter.command("下载")
    async def cmd_download(self, event: AstrMessageEvent, url: str | None = None):
        """下载文件，例如 /下载 https://example.com/a.pdf"""
        await self._cmd.download(event, url)

    # ================= 收藏夹 =================

    @filter.command("看收藏夹", alias={"查看收藏", "收藏夹"})
    async def cmd_fav_list(self, event: AstrMessageEvent):
        """查看收藏夹（渲染为图片）"""
        await self._cmd.fav_list(event)

    @filter.command("添加收藏", alias={"收藏"})
    async def cmd_fav_add(self, event: AstrMessageEvent):
        """添加收藏，例如 /添加收藏 百度 https://baidu.com"""
        await self._cmd.fav_add(event)

    @filter.command("修改收藏", alias={"改收藏"})
    async def cmd_fav_update(self, event: AstrMessageEvent):
        """修改收藏网址，例如 /修改收藏 百度 https://www.baidu.com"""
        await self._cmd.fav_update(event)

    @filter.command("命名收藏", alias={"重命名收藏"})
    async def cmd_fav_rename(self, event: AstrMessageEvent):
        """重命名收藏，例如 /命名收藏 旧名 新名"""
        await self._cmd.fav_rename(event)

    @filter.command("删除收藏", alias={"取消收藏"})
    async def cmd_fav_del(self, event: AstrMessageEvent):
        """删除收藏，例如 /删除收藏 百度"""
        await self._cmd.fav_del(event)

    @filter.command("打开收藏")
    async def cmd_fav_open(self, event: AstrMessageEvent):
        """打开收藏的网站，例如 /打开收藏 百度"""
        await self._cmd.fav_open(event)

    # ================= 其他 =================

    @filter.command("刻度查看", alias={"刻度"})
    async def cmd_overlay(self, event: AstrMessageEvent, mode: str | None = None):
        """开关截图刻度，例如 /刻度查看 开"""
        await self._cmd.toggle_overlay(event, mode)

    @filter.command("浏览器帮助", alias={"帮助"})
    async def cmd_help(self, event: AstrMessageEvent):
        """显示指令帮助"""
        await self._cmd.help(event)

    # ================= LLM 工具 =================

    @filter.llm_tool(name="browser_open")
    async def tool_open(self, event: AstrMessageEvent, url: str):
        """在浏览器中打开指定网址，返回页面标题与地址。

        Args:
            url(string): 要打开的网址
        """
        sess = await self._cmd._session(event)
        r = await self.actions.goto(sess, url)
        if not r.ok:
            return r.message
        info = await self.actions.page_info(sess)
        return f"{r.message}\n{info.message}"

    @filter.llm_tool(name="browser_search")
    async def tool_search(self, event: AstrMessageEvent, keyword: str):
        """在浏览器中搜索关键词，并返回搜索结果页的正文内容。

        Args:
            keyword(string): 搜索关键词
        """
        sess = await self._cmd._session(event)
        engine = str(self.config.get("default_search_engine", "必应搜索"))
        tpl = self.fav.get(engine)
        if not tpl:
            return f"搜索模板不存在：{engine}"
        import time

        now = time.time()
        try:
            url = tpl.format(
                keyword=keyword.replace(" ", "+"),
                timestamp_s=int(now),
                timestamp_ms=int(now * 1000),
            )
        except KeyError as e:
            return f"搜索模板缺少参数：{e}"
        r = await self.actions.goto(sess, url)
        if not r.ok:
            return r.message
        text = await self.actions.read_text(sess, limit=2500)
        return text.message

    @filter.llm_tool(name="browser_read")
    async def tool_read(self, event: AstrMessageEvent, limit: int = 3000):
        """读取当前网页的正文文本。

        Args:
            limit(number): 最多返回的字符数
        """
        sess = await self._cmd._session(event)
        r = await self.actions.read_text(sess, limit=limit)
        return r.message

    @filter.llm_tool(name="browser_click")
    async def tool_click(self, event: AstrMessageEvent, text: str):
        """点击当前页面中显示指定文字的元素（链接或按钮）。

        Args:
            text(string): 要点击的元素上显示的文字
        """
        sess = await self._cmd._session(event)
        r = await self.actions.click_text(sess, text)
        if not r.ok:
            return r.message
        info = await self.actions.page_info(sess)
        return f"{r.message}\n{info.message}"

    @filter.llm_tool(name="browser_click_selector")
    async def tool_click_selector(self, event: AstrMessageEvent, selector: str):
        """用 CSS 选择器点击页面元素。

        Args:
            selector(string): CSS 选择器
        """
        sess = await self._cmd._session(event)
        r = await self.actions.click_selector(sess, selector)
        if not r.ok:
            return r.message
        info = await self.actions.page_info(sess)
        return f"{r.message}\n{info.message}"

    @filter.llm_tool(name="browser_fill")
    async def tool_fill(
        self,
        event: AstrMessageEvent,
        text: str,
        selector: str = "",
        submit: bool = False,
    ):
        """向页面输入框填写文本。

        Args:
            text(string): 要填写的文本
            selector(string): 输入框的 CSS 选择器，留空则自动查找第一个可见输入框
            submit(boolean): 填写后是否按回车提交
        """
        sess = await self._cmd._session(event)
        r = await self.actions.fill(
            sess, text, selector=selector or None, press_enter=submit
        )
        return r.message

    @filter.llm_tool(name="browser_links")
    async def tool_links(self, event: AstrMessageEvent):
        """列出当前页面中的所有链接及其文字。"""
        sess = await self._cmd._session(event)
        r = await self.actions.read_links(sess)
        return r.message

    @filter.llm_tool(name="browser_scroll")
    async def tool_scroll(self, event: AstrMessageEvent, direction: str = "下"):
        """滚动当前网页。

        Args:
            direction(string): 滚动方向，可选 上/下/左/右
        """
        sess = await self._cmd._session(event)
        r = await self.actions.scroll(sess, direction)
        return r.message

    @filter.llm_tool(name="browser_info")
    async def tool_info(self, event: AstrMessageEvent):
        """查看当前网页的标题和网址。"""
        sess = await self._cmd._session(event)
        r = await self.actions.page_info(sess)
        return r.message

    @filter.llm_tool(name="browser_back")
    async def tool_back(self, event: AstrMessageEvent):
        """返回上一个页面。"""
        sess = await self._cmd._session(event)
        r = await self.actions.back(sess)
        return r.message

    @filter.llm_tool(name="browser_screenshot")
    async def tool_screenshot(self, event: AstrMessageEvent, full_page: bool = False):
        """截取当前网页画面并以图片形式返回，可直接查看页面外观、布局与图片内容。

        Args:
            full_page(boolean): 是否截取整页长图，默认只截当前视口
        """
        sess = await self._cmd._session(event)
        r = await self.actions.screenshot(sess, full_page=full_page)
        if not r.ok or not r.path:
            return r.message

        try:
            import base64

            import mcp.types as mcp_types
        except Exception:
            return "当前环境缺少 mcp 依赖，无法把截图作为图片返回"

        path = Path(r.path)
        mime = "image/png" if path.suffix.lower() == ".png" else "image/jpeg"
        try:
            data = base64.b64encode(path.read_bytes()).decode()
        except Exception as e:
            return f"读取截图失败: {e}"
        return mcp_types.CallToolResult(
            content=[mcp_types.ImageContent(type="image", data=data, mimeType=mime)]
        )

    @filter.llm_tool(name="browser_click_at")
    async def tool_click_at(self, event: AstrMessageEvent, x: int, y: int):
        """按页面坐标点击元素。坐标可从 browser_screenshot 的截图上读出（左上角为 0,0）。

        Args:
            x(number): 横坐标（像素）
            y(number): 纵坐标（像素）
        """
        sess = await self._cmd._session(event)
        r = await self.actions.click_xy(sess, int(x), int(y))
        if not r.ok:
            return r.message
        info = await self.actions.page_info(sess)
        return f"{r.message}\n{info.message}"

    @filter.llm_tool(name="browser_press_key")
    async def tool_press_key(self, event: AstrMessageEvent, key: str):
        """按下键盘按键，用于关闭弹窗、切换焦点、翻页等。常用：Enter / Escape / Tab / ArrowDown / PageDown / Control+A。

        Args:
            key(string): 按键名，支持组合键如 Control+A
        """
        sess = await self._cmd._session(event)
        r = await self.actions.press_key(sess, key)
        return r.message

    @filter.llm_tool(name="browser_tabs")
    async def tool_tabs(self, event: AstrMessageEvent):
        """列出当前所有标签页，行首的 * 表示当前所在标签页。"""
        sess = await self._cmd._session(event)
        return await self.actions.tab_summary(sess)

    @filter.llm_tool(name="browser_switch_tab")
    async def tool_switch_tab(self, event: AstrMessageEvent, index: int):
        """切换到指定标签页，编号从 1 开始（以 browser_tabs 的输出为准）。

        Args:
            index(number): 标签页编号，从 1 开始
        """
        sess = await self._cmd._session(event)
        sess.begin_use()
        try:
            tab = await sess.switch_to_index(int(index) - 1)
            if tab is None:
                return f"无效的标签页序号 {index}"
            info = await self.actions.page_info(sess)
        finally:
            sess.end_use()
        return f"已切换到第 {index} 个标签页\n{info.message}"

    @filter.llm_tool(name="browser_forward")
    async def tool_forward(self, event: AstrMessageEvent):
        """前进到下一页（与 browser_back 相对）。"""
        sess = await self._cmd._session(event)
        r = await self.actions.forward(sess)
        return r.message

    @filter.llm_tool(name="browser_wait")
    async def tool_wait(self, event: AstrMessageEvent, selector: str = "", state: str = "load", timeout: int = 15):
        """等待页面变化：等待某个元素出现，或等待页面进入指定加载状态。

        Args:
            selector(string): CSS 选择器，留空则等待页面加载状态
            state(string): 加载状态，可选 load / domcontentloaded / networkidle
            timeout(number): 最长等待秒数，默认 15
        """
        sess = await self._cmd._session(event)
        r = await self.actions.wait_for(
            sess, selector=selector or None, timeout=timeout, state=state or None
        )
        return r.message

    @filter.llm_tool(name="browser_new_tab")
    async def tool_new_tab(self, event: AstrMessageEvent, url: str = ""):
        """新建标签页，可带网址并切换过去。

        Args:
            url(string): 要打开的网址，留空则开空白页
        """
        sess = await self._cmd._session(event)
        target = None
        if url:
            target, err = self.actions.resolve_url(url)
            if err or not target:
                return err or "网址无效"
        tab = await sess.new_tab(url=target)
        try:
            title = await asyncio.wait_for(tab.page.title(), 5)
        except Exception:
            title = tab.url
        return f"已新建标签页：{title}"

    @filter.llm_tool(name="browser_download")
    async def tool_download(self, event: AstrMessageEvent, url: str):
        """用浏览器上下文（带 cookies）下载文件并保存到服务器。

        Args:
            url(string): 文件网址（http/https）
        """
        sess = await self._cmd._session(event)
        r = await self.actions.download_url(sess, url)
        return r.message
