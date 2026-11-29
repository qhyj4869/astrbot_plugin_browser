"""会话级浏览器上下文。

每个聊天会话（群 / 私聊）拥有独立的 BrowserContext，互不干扰。
包含标签页池、当前页指针、独立 cookies、空闲时间戳与休眠调度。
"""

from __future__ import annotations

import asyncio
import time
from typing import TYPE_CHECKING

from astrbot.api import logger

if TYPE_CHECKING:
    from playwright.async_api import BrowserContext, Page


class Tab:
    """单个标签页的包装，带休眠状态与最近活跃时间。"""

    __slots__ = (
        "page",
        "created_at",
        "last_active",
        "sleeping",
        "index_hint",
        "_inflight",
    )

    def __init__(self, page: Page, index_hint: int = 0) -> None:
        self.page = page
        self.created_at = time.time()
        self.last_active = time.time()
        self.sleeping = False
        self.index_hint = index_hint
        self._inflight: set = set()

    # ---------------- 网络在途请求 ----------------

    def track_network(self) -> None:
        """统计在途网络请求，用于判断页面是否还在加载。

        WebSocket 不计入：长连接会一直挂着，永远等不到「加载完」。
        """
        page = self.page

        def on_request(req) -> None:
            try:
                if req.resource_type == "websocket":
                    return
            except Exception:
                return
            self._inflight.add(req)

        def on_done(req) -> None:
            self._inflight.discard(req)

        try:
            page.on("request", on_request)
            page.on("requestfinished", on_done)
            page.on("requestfailed", on_done)
        except Exception:
            pass

    def reset_network(self) -> None:
        self._inflight.clear()

    @property
    def pending_requests(self) -> int:
        return len(self._inflight)

    @property
    def url(self) -> str:
        try:
            return self.page.url
        except Exception:
            return ""

    def touch(self) -> None:
        self.last_active = time.time()

    async def sleep_state(self) -> None:
        """休眠：暂停媒体、冻结定时器与动画，降低内存与 CPU 占用。"""
        if self.sleeping:
            return
        try:
            await self.page.evaluate(
                """
                (() => {
                    document.querySelectorAll('video,audio').forEach(v => v.pause());
                    if (!window.__ab_sleep) {
                        window.__ab_setInterval = window.setInterval;
                        window.__ab_raf = window.requestAnimationFrame;
                        window.setInterval = () => 0;
                        window.requestAnimationFrame = () => 0;
                        window.__ab_sleep = true;
                    }
                })()
                """
            )
        except Exception:
            # 页面可能已关闭或处于导航中，忽略
            pass
        self.sleeping = True

    async def wake(self) -> None:
        """唤醒：恢复定时器与动画。"""
        if not self.sleeping:
            return
        try:
            await self.page.evaluate(
                """
                (() => {
                    if (window.__ab_sleep) {
                        if (window.__ab_setInterval) window.setInterval = window.__ab_setInterval;
                        if (window.__ab_raf) window.requestAnimationFrame = window.__ab_raf;
                        window.__ab_sleep = false;
                    }
                })()
                """
            )
        except Exception:
            pass
        self.sleeping = False


class BrowserSession:
    """一个聊天会话的浏览器上下文。"""

    def __init__(
        self,
        key: str,
        context: BrowserContext,
        *,
        max_tabs: int = 5,
    ) -> None:
        self.key = key
        self.context = context
        self.max_tabs = max(1, max_tabs)

        self.tabs: list[Tab] = []
        self.current: Tab | None = None

        self.created_at = time.time()
        self.last_active = time.time()

        self._lock = asyncio.Lock()
        # 正在使用该会话的操作计数。回收时必须避开 active > 0 的会话，
        # 否则会在操作中途销毁上下文，抛出 TargetClosedError。
        self.active = 0

    # ---------------- 状态 ----------------

    def begin_use(self) -> None:
        self.active += 1

    def end_use(self) -> None:
        self.active = max(0, self.active - 1)

    @property
    def lock(self) -> asyncio.Lock:
        return self._lock

    def touch(self) -> None:
        self.last_active = time.time()

    @property
    def idle_seconds(self) -> float:
        return time.time() - self.last_active

    @property
    def page(self) -> Page | None:
        return self.current.page if self.current else None

    # ---------------- 生命周期 ----------------

    async def new_tab(self, url: str | None = None, *, timeout: float = 30.0) -> Tab:
        """新建标签页并设为当前页；超出上限时关闭最旧的。"""
        await self._evict_if_needed()

        page = await self.context.new_page()
        tab = Tab(page, index_hint=len(self.tabs))
        tab.track_network()

        # 关闭事件：从池中移除
        page.on(
            "close",
            lambda _p: self._remove_tab_by_page(_p),
        )

        if url:
            try:
                await asyncio.wait_for(
                    page.goto(url, wait_until="domcontentloaded"), timeout
                )
            except asyncio.TimeoutError:
                logger.warning(f"[{self.key}] 打开 {url} 超时")
            except Exception as e:
                logger.warning(f"[{self.key}] 打开 {url} 失败: {e}")

        self.tabs.append(tab)
        await self.switch_to(tab)
        return tab

    async def _evict_if_needed(self) -> None:
        """标签页超过上限时，关闭最久未活跃的（保留当前页）。"""
        while len(self.tabs) >= self.max_tabs:
            candidates = [t for t in self.tabs if t is not self.current]
            if not candidates:
                break
            oldest = min(candidates, key=lambda t: t.last_active)
            await self.close_tab_obj(oldest, reason="超出标签页数量上限")

    async def switch_to(self, tab: Tab) -> None:
        if self.current is tab:
            tab.touch()
            return
        if self.current is not None:
            await self.current.sleep_state()
        self.current = tab
        await tab.wake()
        tab.touch()

    async def switch_to_index(self, index: int) -> Tab | None:
        if 0 <= index < len(self.tabs):
            tab = self.tabs[index]
            await self.switch_to(tab)
            return tab
        return None

    async def close_tab_obj(self, tab: Tab, *, reason: str = "") -> str:
        """关闭指定 tab，并从池中清理。"""
        title = ""
        try:
            title = await asyncio.wait_for(tab.page.title(), 5)
        except Exception:
            title = tab.url

        try:
            if not tab.page.is_closed():
                await tab.page.close()
        except Exception:
            pass

        self._remove_tab_by_page(tab.page)

        if reason:
            logger.info(f"[{self.key}] 关闭标签页【{title}】({reason})")
        return title

    def _remove_tab_by_page(self, page: Page) -> None:
        """页面被关闭时同步清理池。"""
        for i, tab in enumerate(self.tabs):
            if tab.page is page:
                self.tabs.pop(i)
                break
        if self.current is not None and self.current.page is page:
            # 当前页被关掉，切到最后一个可用页
            self.current = self.tabs[-1] if self.tabs else None
            if self.current is not None:
                self.current.sleeping = False

    async def close_all(self) -> None:
        for tab in list(self.tabs):
            try:
                if not tab.page.is_closed():
                    await tab.page.close()
            except Exception:
                pass
        self.tabs.clear()
        self.current = None

    async def dispose(self) -> None:
        """销毁整个会话上下文。"""
        try:
            await self.close_all()
        finally:
            try:
                await self.context.close()
            except Exception:
                pass

    # ---------------- 休眠 ----------------

    async def sleep_idle_tabs(self, idle_threshold: float) -> int:
        """让闲置超过阈值的非当前标签页进入休眠，返回休眠数量。"""
        count = 0
        now = time.time()
        for tab in self.tabs:
            if tab is self.current:
                continue
            if tab.sleeping:
                continue
            if now - tab.last_active > idle_threshold:
                await tab.sleep_state()
                count += 1
        return count

    async def ensure_page(self, *, timeout: float = 30.0) -> Page:
        """确保存在可用页面。"""
        if self.current is not None and not self.current.page.is_closed():
            return self.current.page
        # 当前页失效，尝试回退到其它可用页
        for tab in reversed(self.tabs):
            if not tab.page.is_closed():
                self.current = tab
                return tab.page
        tab = await self.new_tab(timeout=timeout)
        return tab.page

    def snapshot(self) -> dict:
        """用于指令展示的会话快照。"""
        return {
            "key": self.key,
            "tabs": [
                {
                    "index": i,
                    "title": t.url,
                    "sleeping": t.sleeping,
                    "current": t is self.current,
                }
                for i, t in enumerate(self.tabs)
            ],
            "idle_seconds": round(self.idle_seconds, 1),
        }
