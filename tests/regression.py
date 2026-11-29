"""回归测试。

把插件当作一个纯库来验证核心行为，不需要启动 AstrBot：

    python tests/regression.py

前置条件：
    pip install playwright pillow psutil
    python -m playwright install chromium     # 或把内核放到 PLAYWRIGHT_BROWSERS_PATH
运行环境需要能 import astrbot（即装在 AstrBot 的 Python 环境里跑）。

退出码：0 全部通过，1 有失败项。
"""

from __future__ import annotations

import asyncio
import importlib
import json
import pathlib
import shutil
import sys
import tempfile
import time
import traceback

PLUGIN_ROOT = pathlib.Path(__file__).resolve().parent.parent
PKG = PLUGIN_ROOT.name
sys.path.insert(0, str(PLUGIN_ROOT.parent))

RESULTS: list[tuple[str, bool, str]] = []


def check(name: str, ok: bool, detail: str = "") -> None:
    RESULTS.append((name, bool(ok), detail))


def load_config() -> dict:
    """从 _conf_schema.json 的默认值生成配置，避免依赖本机 data/config。"""
    schema = json.loads((PLUGIN_ROOT / "_conf_schema.json").read_text(encoding="utf-8-sig"))

    def defaults(items: dict) -> dict:
        out = {}
        for key, meta in items.items():
            if meta.get("type") == "object":
                out[key] = defaults(meta.get("items") or {})
            else:
                out[key] = meta.get("default")
        return out

    cfg = defaults(schema)
    cfg.setdefault("supervisor", {})
    cfg["supervisor"]["monitor_interval"] = 3600  # 测试期间关掉维护循环
    cfg["allow_file_url"] = True  # 用本地 file:// 页面做夹具
    cfg["page_wait"] = 12
    return cfg


MODULES = {
    name: importlib.import_module(f"{PKG}.core.{name}")
    for name in ("pool", "actions", "commands", "favorite", "ticks_overlay", "render", "session")
}
MAIN = importlib.import_module(f"{PKG}.main")

BrowserPool = MODULES["pool"].BrowserPool
BrowserActions = MODULES["actions"].BrowserActions
CommandService = MODULES["commands"].CommandService
FavoriteManager = MODULES["favorite"].FavoriteManager
TickOverlay = MODULES["ticks_overlay"].TickOverlay
ListRenderer = MODULES["render"].ListRenderer
split_pair = MODULES["commands"].split_pair
BrowserPlugin = MAIN.BrowserPlugin


class FakeEvent:
    """模拟 AstrBot 事件，用于直接调用指令层。"""

    def __init__(self, msg: str = "") -> None:
        self._msg = msg
        self.sent: list = []
        self.unified_msg_origin = "regression:group:test"

    def get_message_str(self) -> str:
        return self._msg

    def plain_result(self, text):
        return ("plain", text)

    def chain_result(self, chain):
        return ("chain", list(chain))

    def image_result(self, path):
        return ("image", str(path))

    async def send(self, payload):
        self.sent.append(payload)


def write_fixtures(base: pathlib.Path) -> None:
    (base / "static.html").write_text(
        '<!doctype html><meta charset="utf-8"><title>STATIC</title>'
        '<h1 id="h">测试页</h1><p>正文内容用于读取验证，长度足够触发正文抽取。</p>'
        '<button id="btn" onclick="document.getElementById(\'h\').innerText=\'已点击\'">点我</button>',
        encoding="utf-8",
    )
    # 渐进渲染：文字长度相同但内容不同，用于验证内容指纹
    (base / "slow.html").write_text(
        '<!doctype html><meta charset="utf-8"><h1 id="s">PHASE-1</h1><script>'
        'setTimeout(()=>s.textContent="PHASE-2 内容",2000);'
        'setTimeout(()=>s.textContent="PHASE-3 内容",4000);'
        'setTimeout(()=>{const d=document.createElement("div");d.textContent="FINAL-CONTENT";'
        'document.body.appendChild(d)},6000)</script>',
        encoding="utf-8",
    )
    # 持续轮询：验证截图不会被在途请求拖慢
    (base / "polling.html").write_text(
        '<!doctype html><meta charset="utf-8"><h1>轮询页</h1><script>'
        'setInterval(()=>fetch(location.href+"?t="+Date.now()).catch(()=>{}),800)</script>',
        encoding="utf-8",
    )
    # 纯图片页：无文字
    (base / "pic.png").write_bytes(
        (PLUGIN_ROOT / "resource" / "ticks_overlay.png").read_bytes()
        if (PLUGIN_ROOT / "resource" / "ticks_overlay.png").exists()
        else b"\x89PNG\r\n\x1a\n"
    )
    (base / "image.html").write_text(
        '<!doctype html><meta charset="utf-8"><body style="margin:0">'
        '<img src="pic.png" style="width:600px"></body>',
        encoding="utf-8",
    )
    (base / "tab1.html").write_text(
        '<!doctype html><meta charset="utf-8"><title>TAB-ONE</title><h1>one</h1>', encoding="utf-8"
    )
    (base / "tab2.html").write_text(
        '<!doctype html><meta charset="utf-8"><title>TAB-TWO</title><h1>two</h1>', encoding="utf-8"
    )
    (base / "click.html").write_text(
        '<!doctype html><meta charset="utf-8"><title>CLICK</title><body style="margin:0">'
        '<button style="position:absolute;left:100px;top:100px;width:80px;height:40px" '
        'onclick="document.title=\'CLICKED\'">X</button></body>',
        encoding="utf-8",
    )
    (base / "key.html").write_text(
        '<!doctype html><meta charset="utf-8"><title>KEY</title><script>'
        'document.addEventListener("keydown",e=>{document.title="KEY:"+e.key})</script>',
        encoding="utf-8",
    )


def uri(path: pathlib.Path) -> str:
    return path.as_uri()


async def test_loading_policy(cfg, base) -> None:
    pool = BrowserPool(cfg, base / "data")
    acts = BrowserActions(cfg, pool.screenshot_dir)
    await pool.start()

    sess = await pool.get_session("t:slow")
    await acts.goto(sess, uri(base / "slow.html"))
    text = await sess.current.page.evaluate("() => document.body.innerText || ''")
    check("慢站等到最终内容", "FINAL-CONTENT" in text, "含 FINAL-CONTENT")

    sess = await pool.get_session("t:image")
    start = time.monotonic()
    await acts.goto(sess, uri(base / "image.html"))
    cost = time.monotonic() - start
    check("纯图片页不空等", cost < 5, f"{cost:.1f}s")

    sess = await pool.get_session("t:poll")
    await acts.goto(sess, uri(base / "polling.html"))
    start = time.monotonic()
    await acts.screenshot(sess)
    cost = time.monotonic() - start
    check("轮询页截图不卡", cost < 1.5, f"{cost:.1f}s")

    await acts.set_zoom(sess, 2.0)
    check("缩放读写", abs(await acts.get_zoom(sess) - 2.0) < 0.01)
    await acts.screenshot(sess, zoom=1.0)
    check("临时缩放截图后还原", abs(await acts.get_zoom(sess) - 2.0) < 0.01)

    await pool.stop()


async def test_default_zoom(cfg, base) -> None:
    zoomed = dict(cfg)
    zoomed["zoom_factor"] = 1.5
    pool = BrowserPool(zoomed, base / "data")
    acts = BrowserActions(zoomed, pool.screenshot_dir)
    await pool.start()
    sess = await pool.get_session("t:zoom")
    await acts.goto(sess, uri(base / "static.html"))
    check("zoom_factor 生效", abs(await acts.get_zoom(sess) - 1.5) < 0.01)
    await pool.stop()


async def test_proxy(cfg, base) -> None:
    proxied = dict(cfg)
    proxied["proxy"] = "http://127.0.0.1:7890"
    pool = BrowserPool(proxied, base / "data")
    await pool.start()
    try:
        await pool.get_session("t:proxy")
        ok, detail = True, ""
    except Exception as exc:  # noqa: BLE001
        ok, detail = False, str(exc)[:80]
    check("配置代理可建上下文", ok, detail)
    await pool.stop()


async def test_eviction(cfg, base) -> None:
    limited = dict(cfg)
    limited["max_sessions"] = 1
    pool = BrowserPool(limited, base / "data")
    acts = BrowserActions(limited, pool.screenshot_dir)
    await pool.start()
    busy = await pool.get_session("evict:a")
    await acts.goto(busy, uri(base / "static.html"))
    errors: list[str] = []

    async def keep_using():
        for _ in range(5):
            try:
                await acts.screenshot(busy)
            except Exception as exc:  # noqa: BLE001
                errors.append(str(exc)[:60])
            await asyncio.sleep(0.15)

    async def open_new():
        try:
            other = await pool.get_session("evict:b")
            await acts.goto(other, uri(base / "static.html"))
        except Exception as exc:  # noqa: BLE001
            errors.append(str(exc)[:60])

    await asyncio.gather(keep_using(), open_new())
    check("并发回收不杀使用中会话", not errors, f"错误 {len(errors)}")
    await pool.stop()


async def test_commands(cfg, base) -> None:
    pool = BrowserPool(cfg, base / "data")
    acts = BrowserActions(cfg, pool.screenshot_dir)
    fav_file = base / "favorite.json"
    shutil.copy(PLUGIN_ROOT / "favorite.json", fav_file)
    cmd = CommandService(
        cfg,
        pool,
        acts,
        FavoriteManager(fav_file),
        TickOverlay(base / "data", PLUGIN_ROOT / "resource"),
        base / "data",
        renderer=ListRenderer(base / "data", PLUGIN_ROOT / "resource"),
    )
    await pool.start()
    static = uri(base / "static.html")
    cases = [
        ("start", lambda e: cmd.start(e)),
        ("status", lambda e: cmd.status(e)),
        ("visit", lambda e: cmd.visit(e, static)),
        ("shot", lambda e: cmd.shot(e)),
        ("full_shot", lambda e: cmd.full_shot(e)),
        ("click", lambda e: cmd.click(e, "100", "100")),
        ("click_sel", lambda e: cmd.click_sel(e, "#btn")),
        ("click_txt", lambda e: cmd.click_txt(e)),
        ("input_text", lambda e: cmd.input_text(e)),
        ("fill_sel", lambda e: cmd.fill_sel(e)),
        ("copy", lambda e: cmd.copy(e)),
        ("paste", lambda e: cmd.paste(e)),
        ("scroll_dir", lambda e: cmd.scroll_dir(e, "下", "200")),
        ("scroll_to", lambda e: cmd.scroll_to(e, "底")),
        ("swipe", lambda e: cmd.swipe(e, "10", "10", "40", "40")),
        ("zoom_in", lambda e: cmd.zoom_in(e, "150")),
        ("zoom_out", lambda e: cmd.zoom_out(e, "80")),
        ("zoom_set", lambda e: cmd.zoom_set(e, "125")),
        ("read", lambda e: cmd.read(e, "200")),
        ("links", lambda e: cmd.links(e)),
        ("info", lambda e: cmd.info(e)),
        ("tabs", lambda e: cmd.tabs(e)),
        ("new_tab", lambda e: cmd.new_tab(e, None)),
        ("switch_tab", lambda e: cmd.switch_tab(e, "1")),
        ("close_tab", lambda e: cmd.close_tab(e)),
        ("download_invalid", lambda e: cmd.download(e, "not-a-url")),
        ("fav_list", lambda e: cmd.fav_list(e)),
        ("fav_add", lambda e: cmd.fav_add(e)),
        ("fav_update", lambda e: cmd.fav_update(e)),
        ("fav_rename", lambda e: cmd.fav_rename(e)),
        ("fav_del", lambda e: cmd.fav_del(e)),
        ("fav_open", lambda e: cmd.fav_open(e)),
        ("toggle_overlay", lambda e: cmd.toggle_overlay(e, "开")),
        ("help", lambda e: cmd.help(e)),
        ("clear_shots", lambda e: cmd.clear_shots(e)),
        ("close_browser", lambda e: cmd.close_browser(e)),
    ]
    messages = {
        "fav_add": "添加收藏 测试站 https://example.com",
        "fav_update": "修改收藏 测试站 https://example.org",
        "fav_rename": "命名收藏 测试站 新名字",
        "fav_del": "删除收藏 新名字",
        "fav_open": "打开收藏 百度首页",
        "paste": "粘贴 内容",
        "fill_sel": "填充表单 #h 测试",
    }
    failed = []
    for name, call in cases:
        event = FakeEvent(messages.get(name, ""))
        try:
            await call(event)
        except Exception as exc:  # noqa: BLE001
            failed.append(f"{name}({type(exc).__name__})")
    check("全部指令无异常", not failed, ",".join(failed) or f"{len(cases)} 条通过")
    await pool.stop()


async def test_tools(cfg, base) -> None:
    pool = BrowserPool(cfg, base / "data")
    acts = BrowserActions(cfg, pool.screenshot_dir)
    cmd = CommandService(
        cfg,
        pool,
        acts,
        FavoriteManager(base / "favorite.json"),
        TickOverlay(base / "data", PLUGIN_ROOT / "resource"),
        base / "data",
        renderer=ListRenderer(base / "data", PLUGIN_ROOT / "resource"),
    )
    await pool.start()
    plugin = object.__new__(BrowserPlugin)
    plugin.config = cfg
    plugin.actions = acts
    plugin.cmd = cmd
    event = FakeEvent()

    # 工具内部按 event.unified_msg_origin 取会话，测试必须用同一个 key
    sess = await pool.get_session(event.unified_msg_origin)
    await acts.goto(sess, uri(base / "click.html"))
    await BrowserPlugin.tool_click_at(plugin, event, 140, 120)
    check("工具 click_at 坐标点击", await sess.current.page.title() == "CLICKED")

    await acts.goto(sess, uri(base / "key.html"))
    await BrowserPlugin.tool_press_key(plugin, event, "ArrowDown")
    check("工具 press_key 按键", "ArrowDown" in await sess.current.page.title())
    bad = await BrowserPlugin.tool_press_key(plugin, event, "'; rm -rf /")
    check("工具 press_key 拒绝非法键", "不支持" in str(bad))

    await sess.new_tab(url=uri(base / "tab1.html"))
    await sess.new_tab(url=uri(base / "tab2.html"))
    listing = await BrowserPlugin.tool_tabs(plugin, event)
    check("工具 tabs 列出标签页", "TAB-ONE" in listing and "TAB-TWO" in listing)

    await BrowserPlugin.tool_switch_tab(plugin, event, 2)
    check("工具 switch_tab 切换", "tab1.html" in sess.current.url)

    await acts.goto(sess, uri(base / "tab1.html"))
    await acts.goto(sess, uri(base / "tab2.html"))
    await acts.back(sess)
    await BrowserPlugin.tool_forward(plugin, event)
    check("工具 forward 前进", "tab2.html" in sess.current.url)

    shot = await BrowserPlugin.tool_screenshot(plugin, event, full_page=False)
    ok = type(shot).__name__ == "CallToolResult"
    mime = ""
    if ok:
        dump = shot.model_dump()
        mime = dump["content"][0].get("mimeType", "")
    check("工具 screenshot 返回图片", ok and mime.startswith("image/"), mime)

    await pool.stop()


async def test_improvements(cfg, base) -> None:
    """针对近期修复的专项检查。"""
    import threading
    import http.server
    import socketserver

    # 1) 带空格的收藏名
    got = split_pair('"我的 网站" https://example.com')
    check("引号包裹的收藏名解析", got == ["我的 网站", "https://example.com"], str(got))
    got2 = split_pair("「我的 网站」 https://example.com")
    check("中文引号收藏名解析", got2 == ["我的 网站", "https://example.com"], str(got2))

    # 2) 下载回传组件分流
    comp_pdf = CommandService._media_component("demo.pdf")
    comp_png = CommandService._media_component("shot.png")
    check("非图片走 File 组件", type(comp_pdf).__name__ == "File", type(comp_pdf).__name__)
    check("图片走 Image 组件", type(comp_png).__name__ == "Image", type(comp_png).__name__)

    # 3) socks5 + 认证代理解析
    proxied = dict(cfg)
    proxied["proxy"] = "socks5://user:pa%40ss@127.0.0.1:1080"
    arg = BrowserPool(proxied, base / "data")._proxy_arg() or {}
    check(
        "socks5 代理解析出认证信息",
        arg.get("username") == "user"
        and arg.get("password") == "pa@ss"
        and arg.get("server", "").startswith("socks5://127.0.0.1:1080"),
        str(arg),
    )

    # 4) wait_for 等元素出现
    pool = BrowserPool(cfg, base / "data")
    acts = BrowserActions(cfg, pool.screenshot_dir)
    await pool.start()
    sess = await pool.get_session("wait:1")
    (base / "late.html").write_text(
        '<!doctype html><meta charset="utf-8"><div id="a">已存在</div>'
        '<script>setTimeout(()=>{const d=document.createElement("div");d.id="late";'
        'd.textContent="迟到";document.body.appendChild(d)},1200)</script>',
        encoding="utf-8",
    )
    await acts.goto(sess, (base / "late.html").as_uri())
    ok = await acts.wait_for(sess, selector="#late", timeout=6)
    check("wait_for 等元素出现", ok.ok, ok.message[:40])
    miss = await acts.wait_for(sess, selector="#never", timeout=1)
    check("wait_for 超时返回失败", not miss.ok)

    # 5) 下载走 File 组件（真实 HTTP）
    served = base / "serve"
    served.mkdir(exist_ok=True)
    (served / "data.csv").write_text("a,b\n1,2\n", encoding="utf-8")

    class Handler(http.server.SimpleHTTPRequestHandler):
        def __init__(self, *args, **kwargs):
            super().__init__(*args, directory=str(served), **kwargs)

        def log_message(self, *args):
            pass

    server = socketserver.TCPServer(("127.0.0.1", 0), Handler)
    port = server.server_address[1]
    threading.Thread(target=server.serve_forever, daemon=True).start()

    cmd = CommandService(
        cfg,
        pool,
        acts,
        FavoriteManager(base / "favorite.json"),
        TickOverlay(base / "data", PLUGIN_ROOT / "resource"),
        base / "data",
        renderer=ListRenderer(base / "data", PLUGIN_ROOT / "resource"),
    )
    event = FakeEvent()
    await cmd.download(event, f"http://127.0.0.1:{port}/data.csv")
    kinds = []
    for payload in event.sent:
        if payload[0] == "chain":
            kinds.extend(type(c).__name__ for c in payload[1])
    check("下载 CSV 回传 File 组件", "File" in kinds, ",".join(kinds) or "无回传")
    server.shutdown()

    # 6) 收藏夹分页（60 条 → 2 张图）
    fav_file = base / "many.json"
    fav_file.write_text(
        "{" + ",".join(f'"站点{i}": "https://e.com/{i}"' for i in range(60)) + "}",
        encoding="utf-8",
    )
    cmd2 = CommandService(
        cfg,
        pool,
        acts,
        FavoriteManager(fav_file),
        TickOverlay(base / "data", PLUGIN_ROOT / "resource"),
        base / "data",
        renderer=ListRenderer(base / "data", PLUGIN_ROOT / "resource"),
    )
    event2 = FakeEvent()
    await cmd2.fav_list(event2)
    image_count = 0
    for payload in event2.sent:
        if payload[0] == "chain":
            image_count = len(payload[1])
    check("收藏夹超过 30 条自动分页", image_count == 2, f"{image_count} 张")

    await pool.stop()

async def main() -> int:
    base = pathlib.Path(tempfile.mkdtemp(prefix="browser_regression_"))
    try:
        write_fixtures(base)
        cfg = load_config()
        for coro in (
            test_loading_policy(cfg, base),
            test_default_zoom(cfg, base),
            test_proxy(cfg, base),
            test_eviction(cfg, base),
            test_commands(cfg, base),
            test_tools(cfg, base),
            test_improvements(cfg, base),
        ):
            try:
                await coro
            except Exception as exc:  # noqa: BLE001
                check(f"用例异常 {exc.__class__.__name__}", False, str(exc)[:80])
                traceback.print_exc()
    finally:
        shutil.rmtree(base, ignore_errors=True)

    width = max((len(name) for name, _, _ in RESULTS), default=10)
    print()
    for name, ok, detail in RESULTS:
        print(f"  {'PASS' if ok else 'FAIL'}  {name:<{width}}  {detail}")
    passed = sum(1 for _, ok, _ in RESULTS if ok)
    print(f"\n通过 {passed}/{len(RESULTS)}")
    return 0 if passed == len(RESULTS) else 1


if __name__ == "__main__":
    sys.exit(asyncio.run(main()))
