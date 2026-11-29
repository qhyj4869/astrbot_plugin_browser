"""浏览器上下文池。

统一持有 Playwright Browser 实例，为每个聊天会话分配独立的 BrowserContext，
并负责：
- 会话上下文的按需创建与缓存
- 闲置会话自动回收
- 标签页自动休眠
- 截图缓存自动清理
- cookies 按会话持久化
"""

from __future__ import annotations

import asyncio
import json
import shutil
import time
from pathlib import Path
from typing import TYPE_CHECKING, Any

from astrbot.api import logger

from .session import BrowserSession

if TYPE_CHECKING:
    from playwright.async_api import Browser, BrowserContext, Playwright


class BrowserPool:
    """会话隔离的浏览器池。"""

    def __init__(self, config: dict, data_dir: Path) -> None:
        self.config = config
        self.data_dir = data_dir

        # 配置解析（带兜底）
        self.browser_type: str = str(config.get("browser_type", "chromium"))
        self.max_sessions: int = max(1, int(config.get("max_sessions", 3)))
        self.max_tabs: int = max(1, int(config.get("max_pages", 5)))

        sup = config.get("supervisor") or {}
        self.session_idle_timeout: float = float(sup.get("session_idle_timeout", 900))
        self.tab_sleep_timeout: float = float(sup.get("tab_sleep_timeout", 120))
        self.monitor_interval: float = float(sup.get("monitor_interval", 15))
        self.max_memory_percent: float = float(sup.get("max_memory_percent", 92))

        self.screenshot_ttl: float = float(config.get("screenshot_ttl", 300))
        self.screenshot_dir: Path = data_dir / "screenshot_cache"
        self.cookie_dir: Path = data_dir / "cookies"

        self._playwright: Playwright | None = None
        self._browser: Browser | None = None

        self._sessions: dict[str, BrowserSession] = {}
        self._lru: list[str] = []

        self._global_lock = asyncio.Lock()
        self._monitor_task: asyncio.Task | None = None
        self._closed = False

        try:
            self._timeout = max(float(config.get("timeout", 30)), 1.0)
        except (TypeError, ValueError):
            self._timeout = 30.0

    # ================= 生命周期 =================

    @property
    def is_started(self) -> bool:
        return self._browser is not None and not self._closed

    async def start(self) -> None:
        """启动 playwright 与 browser，并拉起维护协程。"""
        async with self._global_lock:
            if self._browser is not None:
                return
            try:
                from playwright.async_api import async_playwright
            except ModuleNotFoundError as e:
                raise RuntimeError(
                    "缺少 playwright 运行时，请在部署环境中安装："
                    "pip install playwright 并执行 python -m playwright install "
                    f"{self.browser_type}"
                ) from e

            self.screenshot_dir.mkdir(parents=True, exist_ok=True)
            self.cookie_dir.mkdir(parents=True, exist_ok=True)

            self._playwright = await async_playwright().start()
            launcher = getattr(self._playwright, self.browser_type)
            try:
                self._browser = await launcher.launch(
                    headless=bool(self.config.get("headless", True)),
                    args=self._launch_args(),
                )
            except Exception as e:
                await self._stop_playwright()
                raise RuntimeError(
                    f"启动 {self.browser_type} 失败：{e}。"
                    "请确认内核已安装到 PLAYWRIGHT_BROWSERS_PATH 指向的目录。"
                ) from e
            self._closed = False

        if self._monitor_task is None or self._monitor_task.done():
            self._monitor_task = asyncio.create_task(self._monitor_loop())

        logger.info(f"[BrowserPool] 已启动 {self.browser_type}")

    async def _stop_playwright(self) -> None:
        """释放 playwright 本体（启动失败后的清理）。"""
        if self._playwright is not None:
            try:
                await self._playwright.stop()
            except Exception:
                pass
            self._playwright = None

    def _launch_args(self) -> list[str]:
        return [
            "--mute-audio",
            "--disable-gpu",
            "--disable-dev-shm-usage",
            "--disable-background-networking",
            "--disable-background-timer-throttling",
            "--disable-renderer-backgrounding",
            "--disable-extensions",
            "--disable-features=Translate,BackForwardCache",
        ]

    async def stop(self) -> None:
        """关闭所有会话与浏览器。"""
        async with self._global_lock:
            if self._closed:
                return
            self._closed = True

            if self._monitor_task and not self._monitor_task.done():
                self._monitor_task.cancel()
                try:
                    await self._monitor_task
                except asyncio.CancelledError:
                    pass
            self._monitor_task = None

            for key, sess in list(self._sessions.items()):
                try:
                    await self._save_cookies(sess)
                except Exception:
                    pass
                try:
                    await sess.dispose()
                except Exception:
                    pass
            self._sessions.clear()
            self._lru.clear()

            if self._browser is not None:
                try:
                    await self._browser.close()
                except Exception:
                    pass
                self._browser = None

            if self._playwright is not None:
                try:
                    await self._playwright.stop()
                except Exception:
                    pass
                self._playwright = None

            self.cleanup_screenshots(force=True)
            logger.info("[BrowserPool] 已关闭")

    # ================= 会话获取 =================

    async def get_session(self, key: str) -> BrowserSession:
        """获取（或创建）指定会话的上下文。"""
        if self._closed:
            raise RuntimeError("浏览器池已关闭")
        if self._browser is None:
            await self.start()

        async with self._global_lock:
            sess = self._sessions.get(key)
            if sess is not None:
                sess.touch()
                self._lru_remove(key)
                self._lru.append(key)
                return sess

            # 超出上限：回收最久未用的**空闲**会话。
            # 正在被使用的会话不能动，否则会在操作中途销毁上下文。
            while len(self._sessions) >= self.max_sessions and self._lru:
                victim = next(
                    (
                        k
                        for k in self._lru
                        if k in self._sessions and self._sessions[k].active == 0
                    ),
                    None,
                )
                if victim is None:
                    logger.warning(
                        "[BrowserPool] 所有会话都在使用中，临时超出最大会话数"
                    )
                    break
                logger.info(f"[BrowserPool] 会话数达上限，回收 {victim}")
                await self._drop_session(victim, force=True)

            context = await self._new_context(key)
            sess = BrowserSession(key, context, max_tabs=self.max_tabs)
            self._sessions[key] = sess
            self._lru.append(key)
            return sess

    def _proxy_arg(self) -> dict | None:
        """把配置里的代理字符串转成 Playwright 需要的字典。

        配置项是字符串（如 http://127.0.0.1:7890 或 socks5://u:p@host:1080），
        而 new_context 只接受 {"server": ...} 形式的对象，直接传字符串会抛
        ValidationError；带认证的写法还需要拆出 username / password。
        """
        raw = self.config.get("proxy")
        if isinstance(raw, dict):
            server = str(raw.get("server") or "").strip()
            return raw if server else None
        if not raw:
            return None
        server = str(raw).strip()
        if not server:
            return None

        try:
            from urllib.parse import unquote, urlsplit, urlunsplit

            parts = urlsplit(server)
            if parts.username:
                host = parts.hostname or ""
                if parts.port:
                    host = f"{host}:{parts.port}"
                proxy = {"server": urlunsplit((parts.scheme, host, parts.path, "", ""))}
                proxy["username"] = unquote(parts.username)
                if parts.password:
                    proxy["password"] = unquote(parts.password)
                return proxy
        except Exception:
            pass

        return {"server": server}

    async def _new_context(self, key: str) -> BrowserContext:
        assert self._browser is not None
        context = await self._browser.new_context(
            viewport=self.config.get("viewport_size") or {"width": 1280, "height": 800},
            user_agent=self.config.get("user_agent") or None,
            proxy=self._proxy_arg(),
            locale=str(self.config.get("locale", "zh-CN")),
        )
        # 恢复该会话的 cookies
        await self._load_cookies(key, context)
        return context

    async def _drop_session(self, key: str, *, force: bool = False) -> bool:
        """回收一个会话。默认跳过正在使用中的会话，返回是否真的回收了。"""
        sess = self._sessions.get(key)
        if sess is None:
            self._lru_remove(key)
            return False
        if not force and sess.active > 0:
            logger.info(f"[BrowserPool] 会话 {key} 使用中，暂不回收")
            return False

        self._sessions.pop(key, None)
        self._lru_remove(key)
        try:
            await self._save_cookies(sess)
        except Exception:
            pass
        try:
            await sess.dispose()
        except Exception:
            pass
        return True

    def _lru_remove(self, key: str) -> None:
        if key in self._lru:
            self._lru.remove(key)

    # ================= cookies =================

    def _cookie_file(self, key: str) -> Path:
        # 会话 key 可能含冒号等字符，做安全化处理
        safe = "".join(c if c.isalnum() or c in "-_" else "_" for c in key)
        return self.cookie_dir / f"{safe}.json"

    async def _save_cookies(self, sess: BrowserSession) -> None:
        try:
            cookies = await sess.context.cookies()
        except Exception:
            return
        if not cookies:
            return
        path = self._cookie_file(sess.key)
        path.parent.mkdir(parents=True, exist_ok=True)
        try:
            path.write_text(
                json.dumps(cookies, ensure_ascii=False, indent=2), encoding="utf-8"
            )
        except Exception as e:
            logger.warning(f"[BrowserPool] 保存 cookies 失败: {e}")

    async def _load_cookies(self, key: str, context: BrowserContext) -> None:
        path = self._cookie_file(key)
        if not path.exists():
            return
        try:
            raw = json.loads(path.read_text(encoding="utf-8"))
        except Exception as e:
            logger.warning(f"[BrowserPool] 读取 cookies 失败: {e}")
            return
        if not isinstance(raw, list) or not raw:
            return

        cooked = [
            {k: v for k, v in c.items() if v is not None}
            for c in raw
            if isinstance(c, dict)
        ]
        try:
            await context.add_cookies(cooked)
            return
        except Exception:
            pass
        # 逐条降级，跳过坏 cookie
        for ck in cooked:
            try:
                await context.add_cookies([ck])
            except Exception:
                continue

    async def flush_cookies(self, key: str) -> None:
        sess = self._sessions.get(key)
        if sess:
            await self._save_cookies(sess)

    # ================= 维护循环 =================

    async def _monitor_loop(self) -> None:
        while True:
            try:
                await asyncio.sleep(self.monitor_interval)
                if self._closed:
                    break
                await self._maintain()
            except asyncio.CancelledError:
                break
            except Exception:
                logger.exception("[BrowserPool] 维护循环异常")

    async def _maintain(self) -> None:
        # 1. 标签页休眠
        for sess in list(self._sessions.values()):
            try:
                n = await sess.sleep_idle_tabs(self.tab_sleep_timeout)
                if n:
                    logger.debug(f"[BrowserPool] {sess.key} 休眠了 {n} 个标签页")
            except Exception:
                pass

        # 2. 闲置会话回收（使用中的跳过）
        for key in list(self._lru):
            sess = self._sessions.get(key)
            if sess is None or sess.active > 0:
                continue
            if sess.idle_seconds > self.session_idle_timeout:
                logger.info(
                    f"[BrowserPool] 会话 {key} 闲置 {sess.idle_seconds:.0f}s，回收"
                )
                await self._drop_session(key)

        # 3. 内存保护
        if self._sessions:
            try:
                import psutil

                percent = psutil.virtual_memory().percent
                if percent > self.max_memory_percent:
                    victim = next(
                        (
                            k
                            for k in self._lru
                            if k in self._sessions
                            and self._sessions[k].active == 0
                        ),
                        None,
                    )
                    if victim is not None:
                        logger.warning(
                            f"[BrowserPool] 内存占用 {percent:.1f}% 过高，回收最旧会话 {victim}"
                        )
                        await self._drop_session(victim, force=True)
            except Exception:
                pass

        # 4. 截图清理
        self.cleanup_screenshots()

    # ================= 截图缓存 =================

    def cleanup_screenshots(self, *, force: bool = False) -> int:
        """清理过期的截图文件，返回删除数量。"""
        if not self.screenshot_dir.exists():
            return 0
        now = time.time()
        removed = 0
        try:
            for f in self.screenshot_dir.iterdir():
                if not f.is_file():
                    continue
                try:
                    age = now - f.stat().st_mtime
                except OSError:
                    continue
                if force or age > self.screenshot_ttl:
                    try:
                        f.unlink()
                        removed += 1
                    except OSError:
                        pass
        except OSError:
            pass
        return removed

    def clear_screenshots(self) -> None:
        if self.screenshot_dir.exists():
            shutil.rmtree(self.screenshot_dir, ignore_errors=True)
        self.screenshot_dir.mkdir(parents=True, exist_ok=True)

    # ================= 观测 =================

    def stats(self) -> dict[str, Any]:
        sessions = []
        for key in self._lru:
            sess = self._sessions.get(key)
            if not sess:
                continue
            sessions.append(
                {
                    "key": key,
                    "tabs": len(sess.tabs),
                    "idle": round(sess.idle_seconds, 1),
                }
            )
        shots = 0
        if self.screenshot_dir.exists():
            shots = sum(1 for f in self.screenshot_dir.iterdir() if f.is_file())
        return {
            "browser_type": self.browser_type,
            "sessions": sessions,
            "max_sessions": self.max_sessions,
            "screenshots": shots,
        }

    async def close_session(self, key: str) -> bool:
        """关闭会话（用户显式请求，即使正在使用也照关）。"""
        if key not in self._sessions:
            return False
        await self._drop_session(key, force=True)
        return True
