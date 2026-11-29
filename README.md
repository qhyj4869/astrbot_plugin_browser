<div align="center">

# astrbot_plugin_browser

_✨ AstrBot 浏览器对接插件 ✨_

[![License](https://img.shields.io/badge/License-MIT-green.svg)](./LICENSE)
[![Python](https://img.shields.io/badge/Python-3.10%2B-blue.svg)](https://www.python.org/)
[![AstrBot](https://img.shields.io/badge/AstrBot-4.x-orange.svg)](https://github.com/AstrBotDevs/AstrBot)

</div>

> **⚠️ 本仓库是修改版（fork）**
>
> 本仓库：<https://github.com/qhyj4869/astrbot_plugin_browser>
>
> 基于 [Zhalslar/astrbot_plugin_browser](https://github.com/Zhalslar/astrbot_plugin_browser)（MIT）大幅改造：
> 重写指令集、重做页面加载判定、新增多模态与坐标/按键/标签页工具、字体改为 Noto Sans SC 等。
> 原项目版权归原作者；第三方组件许可见 [NOTICE](./NOTICE)，修改记录见 [CHANGELOG](./CHANGELOG.md)。

## 🤝 介绍

让 bot 在后台操控一个**真实浏览器**：导航、点击、填表、滑动、缩放、标签页、下载、收藏……每个动作都会回传一张当前页面截图。

内核由 [Playwright](https://playwright.dev/) 驱动，支持 chromium / firefox / webkit。

### 核心特性

- **会话隔离** —— 每个群聊 / 私聊各自独立的浏览器上下文与 cookies
- **截图回传** —— 操作后自动附带截图（文字页无损 PNG，图片页自动转 JPEG），可叠加坐标刻度便于精确点击
- **自动降载** —— 会话闲置、标签页闲置、内存过高都会自动回收
- **cookies 持久化** —— 会话被回收后再用，登录态仍在
- **LLM 工具** —— 10 个 `browser_*` 工具，可让模型自主浏览网页
- **违禁词拦截** —— 搜索词、链接、输入文本统一过滤

## 💿 安装

1. 在 AstrBot 插件市场搜索 `astrbot_plugin_browser` 安装，或把本目录放进 `data/plugins/`
2. 在插件配置面板选择浏览器类型（默认 `chromium`）
3. 确保运行环境已具备 Playwright 内核：插件会把内核路径固定指向
   `data/plugin_data/astrbot_plugin_browser/browsers`

> **本版本已移除「安装浏览器」指令与下载功能。** 内核需在部署环境自行准备，
> 例如在托管该插件的 Python 环境中执行一次：
>
> ```bash
> set PLAYWRIGHT_BROWSERS_PATH=<astrbot>/data/plugin_data/astrbot_plugin_browser/browsers
> python -m playwright install chromium
> ```
>
> 之后插件启动时会自动复用该目录，不会再写入宿主机全局缓存。

**Docker 环境**：镜像可能缺少系统库，进入容器后先补依赖，再按上面的方式准备内核。

```bash
docker exec -it <container-id> bash
playwright install-deps
```

## 🕹️ 指令速查

所有指令都以 `/` 开头。发送 `/浏览器帮助` 可随时查看。

> **关于空格**：指令名与参数之间用一个空格分隔，例如 `/访问 example.com`。
> 指令名本身不会被误判：`/访问首页` 与 `/访问 网页` 是两条独立指令。

### 生命周期

| 指令 | 说明 |
| --- | --- |
| `/启动浏览器` | 启动本会话浏览器（别名 `/启动`） |
| `/关闭浏览器` | 关闭本会话上下文，cookies 会写盘；下次访问自动重建 |
| `/浏览器状态` | 查看内核、启动状态、活跃会话数、标签页数、截图缓存（别名 `/状态`） |
| `/清理截图缓存` | 删除全部截图文件与刻度合成缓存（别名 `/清屏`、`/清空截图`） |

### 导航

| 指令 | 说明 |
| --- | --- |
| `/访问 example.com` | 打开网页；省略协议头会自动补 `https://` |
| `/搜索 关键词` | 用配置的默认搜索引擎搜索 |
| `/访问首页` | 打开 `default_url`（默认百度，别名 `/首页`） |
| `/刷新页面` | 重新加载当前页（别名 `/刷新`） |
| `/后退页面` | 返回上一页（别名 `/后退`） |
| `/前进页面` | 前进下一页（别名 `/前进`） |

### 截图

| 指令 | 说明 |
| --- | --- |
| `/当前截图 [缩放%]` | 截取当前视口（别名 `/截图`） |
| `/整页截图 [缩放%]` | 截取整页长图（别名 `/整页`） |

`[缩放%]` 是**本次截图临时使用**的缩放，例如 `/整页截图 50` 会先临时缩放到 50% 再截，适合长页面。

### 交互

#### `/点击 X Y` —— 怎么用？

按**像素坐标**点击。坐标来自带刻度的截图：开启 `enable_overlay` 后，截图边缘会画出刻度尺与坐标数字，直接读出目标点的 X、Y 即可。

```
1) /当前截图            机器人回一张带刻度的图
2) 看图，目标按钮在 x≈320, y≈480
3) /点击 320 480        点击该位置，并回传新截图
```

> 坐标是**视口坐标**（截图左上角为 0,0）。如果页面滚动过，请以当前截图为准。
> 嫌坐标麻烦？用 `/点文 文字` 或 `/点选 CSS` 更省事。

| 指令 | 说明 |
| --- | --- |
| `/点击 320 480` | 按坐标点击 |
| `/点选 #submit` | 按 CSS 选择器点击第一个可见元素 |
| `/点文 登录` | 按页面可见文字点击（自动回退匹配链接 / 按钮） |
| `/输入 你好` | 填入第一个可见输入框 |
| `/输入 你好回车` | 以「回车」结尾则输入后按回车提交 |
| `/填充表单 #kw 人工智能` | 向指定选择器的输入框填入文本 |
| `/复制` | 提取当前选中内容（无选中则整页可见文本）并回传 |
| `/复制 要写入剪贴板的文本` | 把该文本写入页面剪贴板（页面需授予权限） |
| `/粘贴 你好` | 把文本插入当前焦点元素 |
| `/向上滑动 500` | 向上滚动 500 像素（默认 800） |
| `/向下滑动 800` | 向下滚动 800 像素（默认 800） |
| `/向左滑动` / `/向右滑动` | 横向滚动，默认 800 像素 |
| `/滑到最底` | 直接滚到页面底部（别名 `/滑到底`） |
| `/回到最顶` | 直接滚到页面顶部（别名 `/回到顶部`） |
| `/放大 150` | 在当前缩放基础上放大到 150%（默认 125%） |
| `/缩小 80` | 在当前缩放基础上缩小到 80%（默认 80%） |
| `/缩放 125` | 直接把缩放设为 125%（绝对值） |
| `/拖动 100 500 100 100` | 按住从 (100,500) 拖到 (100,100)，用于滑块 / 拖拽组件 |

#### `/填充表单` —— 怎么用？

格式：`/填充表单 <CSS选择器> <要填的文本>`

CSS 选择器就是浏览器 F12 里看到的定位表达式：

| 目标 | 写法 |
| --- | --- |
| id 为 `kw` 的输入框 | `/填充表单 #kw 人工智能` |
| class 为 `search-input` | `/填充表单 .search-input 人工智能` |
| name 属性 | `/填充表单 input[name="q"] 人工智能` |
| 第 2 个文本框 | `/填充表单 input[type=text]:nth-of-type(2) 你好` |

填完不会自动提交；需要提交就用 `/输入 文本回车`，或再 `/点文 搜索`。

#### `/放大` `/缩小` 的百分比

- 默认相对当前：`/放大` = ×1.25，`/缩小` = ×0.8
- 带数字则按该百分比**相对当前**缩放：`/放大 200` = 当前 ×2
- `/缩放 N` 是**绝对值**：把页面直接设为 N%
- 范围统一限制在 10% ~ 500%

### 内容

| 指令 | 说明 |
| --- | --- |
| `/读取网页 [字数]` | 提取网页**正文文本**（默认 3000 字，范围 200~20000） |
| `/复制链接` | 列出页面所有 http(s) 链接及其文字（别名 `/复制网址`、`/链接`） |
| `/页面信息` | 查看当前页面标题与网址（别名 `/信息`） |

#### `/读取网页` 是什么？

它不是截图，也不做 OCR，而是**从 DOM 里抽正文**：依次尝试 `article` → `main` → `#content` → `.content` → `.article` → `body`，取第一个内容超过 200 字的内文，压缩多余空行后回传纯文本。

用途：让机器人「读」一篇文章、规则页、公告；配合 LLM 时是最高效的取材方式（比识图准确且省 token）。

局限：纯图片文字、Canvas 绘制的文字、需要登录才显示的内容，它读不到。

### 标签页

| 指令 | 说明 |
| --- | --- |
| `/所有标签` | 列出全部标签页，`*` 为当前页，`[休眠]` 为已休眠（别名 `/标签页`） |
| `/切换标签 2` | 切换到**第 2 个**标签页（编号从 1 开始，以 `/所有标签` 显示的顺序为准） |
| `/新建标签 [网址]` | 新建标签并切换过去 |
| `/关闭标签 2` | 关闭第 2 个标签页 |
| `/关闭标签 2 5` | 一次关闭多个 |
| `/关闭标签` | 不带编号则关闭当前页 |

### 收藏夹

| 指令 | 说明 |
| --- | --- |
| `/看收藏夹` | 把收藏渲染成**图片**（标题 + 网址）回传（别名 `/查看收藏`、`/收藏夹`） |
| `/添加收藏 名称 网址` | 新增（别名 `/收藏`） |
| `/修改收藏 名称 新网址` | 改网址（别名 `/改收藏`） |
| `/命名收藏 旧名 新名` | 重命名（别名 `/重命名收藏`） |
| `/删除收藏 名称` | 删除（别名 `/取消收藏`） |
| `/打开收藏 名称` | 打开该收藏对应的站点 |

收藏夹渲染使用随包的 **Noto Sans SC**（Google Noto 系列，"No Tofu"，不缺字形）：标题与收藏名为 Bold、网址为 Regular、页脚为 Light。字体为可变字体（`resource/NotoSansSC-VF.ttf`，一个文件覆盖 wght 100~900），采用 SIL Open Font License 1.1，许可证见 `resource/OFL-NotoSansSC.txt`。图片按 **2 倍像素密度**输出（逻辑宽 900 → 实际 1800px），聊天窗口放大显示时依然锐利，不会发虚。

### 其他

| 指令 | 说明 |
| --- | --- |
| `/下载 <文件网址>` | 用带 cookies 的上下文下载文件并回传，存到 `downloads/` |
| `/刻度查看 开` / `关` | 开关截图刻度叠加，立即写回配置（别名 `/刻度`） |
| `/浏览器帮助` | 显示指令速查（别名 `/帮助`） |

## 📌 指令变更对照

旧版指令已重命名，常用旧名保留为别名，可直接继续用：

| 旧指令 | 现指令 |
| --- | --- |
| `/安装浏览器` | **已移除** |
| `/启动`、`/状态`、`/清屏` | `/启动浏览器`、`/浏览器状态`、`/清理截图缓存`（旧名仍可用） |
| `/截图`、`/整页` | `/当前截图`、`/整页截图`（旧名仍可用） |
| `/滚动 下 800`、`/滚到 底` | `/向下滑动 800`、`/滑到最底` |
| `/滑动 x1 y1 x2 y2` | `/拖动 x1 y1 x2 y2` |
| `/收藏`、`/改收藏`、`/取消收藏` | `/添加收藏`、`/修改收藏`、`/删除收藏`（旧名仍可用） |
| `/重命名收藏` | `/命名收藏`（旧名仍可用） |
| `/打开 百度` | `/打开收藏 百度` |
| `/标签页`、`/切换 N`、`/关标签 N` | `/所有标签`、`/切换标签 N`、`/关闭标签 N`（旧名仍可用） |
| `/复制`（提取文本） | 语义扩展：`/复制` 无参仍提取文本；带参则写入剪贴板 |

## 🤖 模型能力要求（多模态 / OCR / 工具）

**结论：日常使用不需要多模态模型，也不需要 OCR；但如果用的是多模态模型，可以让它直接“看”页面。** 插件有两条通道：

### 通道 A：用户指令（人看图）

你发 `/访问`、`/点击`，机器人回截图给你看。**看图的是你，不是模型**，所以模型只要能正常对话即可。

### 通道 B：LLM 工具（模型自主浏览）

| 工具 | 作用 | 返回 |
| --- | --- | --- |
| `browser_open` | 打开网址 | 文本 |
| `browser_search` | 搜索并返回结果正文 | 文本 |
| `browser_read` | 读当前页正文 | 文本 |
| `browser_click` | 按**文字**点击 | 文本 |
| `browser_click_selector` | 按 CSS 点击 | 文本 |
| `browser_fill` | 填表，可回车提交 | 文本 |
| `browser_links` | 列出链接 | 文本 |
| `browser_scroll` | 滚动 | 文本 |
| `browser_info` | 标题与网址 | 文本 |
| `browser_back` | 返回上一页 | 文本 |
| `browser_screenshot` | 截取当前页面 | **图片** |
| `browser_click_at` | 按**坐标**点击（配合截图做视觉定位） | 文本 |
| `browser_press_key` | 按键：Enter / Escape / Tab / ArrowDown / Control+A | 文本 |
| `browser_tabs` | 列出所有标签页 | 文本 |
| `browser_switch_tab` | 切换标签页（编号从 1 开始） | 文本 |
| `browser_forward` | 前进到下一页 | 文本 |

关键点：

- **15 个文本工具**靠 DOM 抽取工作，纯文本模型即可，准确且省 token
- **`browser_screenshot` 是唯一返回图片的工具**，走 AstrBot 的 `CallToolResult` + `ImageContent` 通道，
  框架会缓存图片并交给模型查看——**只有多模态模型才能真正看到它**

所以：

- ✅ 必须有：支持 **function calling / tool call** 的模型
- 🟡 可选：**视觉能力**（仅当你想让模型自己看页面截图时）

> 纯文本模型调用 `browser_screenshot` 时，图片变成一段缓存路径说明，模型看不到内容。
> 这种场景请改用 `browser_read` / `browser_links` 等文本工具。

### 什么时候才需要多模态或 OCR？

| 场景 | 现状 | 建议 |
| --- | --- | --- |
| 普通网页取正文 | `/读取网页` 直接抽 DOM | 不需要视觉 |
| 纯图片网站、扫描件、海报文字 | DOM 里没有文字 | 需要视觉（`browser_screenshot` + 多模态模型）或 OCR |
| Canvas / WebGL 渲染的内容 | DOM 抓不到 | 需要视觉或 OCR |
| 验证码 | 插件不处理 | 需人工或专用识别 |
| 让模型「看着截图找按钮」 | 有 `browser_screenshot`，但工具层没有按坐标点击 | 看图定位后仍建议用 `/点文`、`/点选` 更稳 |

实践建议：

1. **首选 DOM 工具**（已内置）：准确、省 token、无需视觉模型
2. **多模态**只在必须"看图"时才有价值；且要求平台支持把图片作为工具结果传回模型
3. **OCR** 是最后手段：比 DOM 抽取慢、易错，且中文排版识别常需调优

> 当前版本的截图只发给**聊天窗口**（给人看），不会作为工具结果回传给模型。
> 如果你的模型是多模态的、并希望它直接看图，可以提需求，我再加一个返回图片的工具。

## ⚙️ 配置项

| 字段 | 类型 | 默认 | 说明 |
| --- | --- | --- | --- |
| `browser_type` | string | `chromium` | 内核：chromium / firefox / webkit |
| `headless` | bool | `true` | 无头模式，后台运行 |
| `locale` | string | `zh-CN` | 浏览器语言，影响 `Accept-Language` |
| `user_agent` | string | `""` | 自定义 UA，留空用默认 |
| `proxy` | string | `""` | HTTP 代理，如 `http://127.0.0.1:7890` |
| `timeout` | int | `30` | 访问超时（秒），页面多久无响应就放弃 |
| `page_wait` | int | `12` | **页面加载等待（秒）**：导航后最多等页面多久再截图，慢站点调大，0 表示不等 |
| `viewport_size` | object | `1920×1400` | 视口宽高，决定截图尺寸 |
| `zoom_factor` | float | `1.0` | 页面默认缩放比 |
| `screenshot_format` | string | `auto` | `auto`：文本页用无损 PNG（更清晰且往往更小），过大才退回 JPEG；`png` / `jpeg` 为强制 |
| `screenshot_quality` | int | `85` | 仅 JPEG 生效，质量 0~100 |
| `enable_overlay` | bool | `true` | 截图叠加坐标刻度 |
| `screenshot_ttl` | int | `300` | 截图保留秒数 |
| `hidden_wait` | int | `5` | 检测到「内容已渲染但被入场遮罩隐藏」时最多等几秒，0 表示不等 |
| `default_url` | string | `https://www.baidu.com` | `/访问首页` 的目标 |
| `default_search_engine` | string | `必应搜索` | 可选必应 / 谷歌 / 百度 / B站 / 抖音 / github |
| `banned_words` | list | 见下 | 命中即拦截搜索词、链接、输入文本 |
| `allow_file_url` | bool | `false` | 是否允许 `/访问 file://` 打开本机文件；默认关闭（群聊里任何人都能借此读取宿主文件） |
| `max_sessions` | int | `3` | 最大并发会话，超出回收最久未用者 |
| `max_pages` | int | `5` | 单会话最大标签页 |
| `supervisor.session_idle_timeout` | int | `900` | 会话闲置回收（秒） |
| `supervisor.tab_sleep_timeout` | int | `120` | 非当前标签页休眠（秒） |
| `supervisor.max_memory_percent` | int | `92` | 内存超阈值回收最旧会话 |
| `supervisor.monitor_interval` | float | `15.0` | 维护循环周期（秒） |

默认违禁词：`pornhub`、`色情`、`成人`、`赌博`、`暴力`、`政治`、`反动`、`恐怖`、`谣言`、`诈骗`、`病毒`

> **标签页休眠**：非当前标签页闲置超时后，插件暂停其 `<video>/<audio>`，
> 并用桩函数替换 `setInterval` 与 `requestAnimationFrame` 以降低 CPU / 内存，切回时自动恢复。

## 📁 收藏夹文件

`data/plugins/astrbot_plugin_browser/favorite.json`，格式 `名称 -> 网址模板`：

```json
{
  "必应搜索": "https://cn.bing.com/search?q={keyword}",
  "deepseek": "https://chat.deepseek.com"
}
```

| 占位符 | 含义 |
| --- | --- |
| `{keyword}` | 搜索关键词 |
| `{timestamp_s}` | 秒级时间戳 |
| `{timestamp_ms}` | 毫秒级时间戳 |

出厂自带约 60 条常用站点与搜索引擎。

## 📂 数据目录

```
data/plugin_data/astrbot_plugin_browser/
├── browsers/          Playwright 内核（PLAYWRIGHT_BROWSERS_PATH）
├── cookies/           按会话持久化的 cookies
├── downloads/         下载的文件
├── overlay_cache/     刻度叠加合成缓存
├── render_cache/      收藏夹等列表图片（只保留最近 20 张）
└── screenshot_cache/  截图临时文件（按 TTL 清理）
```

## ⚠️ 注意事项

- **慢站点会等**：导航后不是「见到几个字就截图」，而是要等内容稳定（见下节）。慢站点可调大 `page_wait`
- **不要指望无头窗口**：无头模式没有可见窗口，用 `/浏览器状态` 确认运行情况
- **修改内核配置后需重启会话**：`browser_type`、`proxy` 等在新建上下文时生效，必要时 `/关闭浏览器` 后重开
- **内存占用**：默认 1920×1400 视口 + 3 会话偏高，按机器性能下调
- **超时与错误页**：导航落入浏览器错误页（DNS 失败、连接被拒）时会重置为 `about:blank` 并给出可读提示
- **剪贴板可能被拒**：无头浏览器常无剪贴板权限，`/复制 文本` 失败时改用 `/粘贴` 直接输入
- **只允许 http/https**：`file://`、`data:` 等协议默认被拦截，需要读本地文件才把 `allow_file_url` 打开

## ⏳ 什么时候才截图（加载判定）

拿到截图的时间点，直接影响你看到的是完整页面还是半成品。判定逻辑：

| 要求 | 说明 |
| --- | --- |
| 有可见内容 | 正文 ≥ 20 字，或页面里有图片 |
| 没在加载 | 没有在途网络请求、没有未加载完的图片 |
| 内容不再变 | 正文**内容指纹**与 DOM 节点数连续 `0.7s` 不变（骨架屏这类少字页面放宽到 `2.5s`） |

三点全满足才截图，最长等 `page_wait` 秒（默认 12）。几个细节：

- 只比「文字长度」不够：骨架屏换成正式内容常常等长（如 `PHASE-2 内容` → `PHASE-3 内容`），所以用内容指纹
- 长轮询站点请求永不结束，因此「内容已稳定、但请求没停」再宽限 3 秒就放行，避免死等
- 少数站点会用遮罩盖住整页、过很久才淡入（如 srmz.cn 约 28 秒），这类由 `hidden_wait` 控制，等不到会明确告诉你「稍后再 /当前截图」

判定偏严，是宁可多等几秒也不给你一张空白图。

**但截图本身不等网络**：页面已有内容时，`/当前截图`、`/点击` 后的回图都立即执行，
不会因为站点挂着一堆轮询请求而卡住；只有页面还是白屏、或图片没加载完时才等待。

## 🧱 代码结构

```
main.py              插件入口：指令注册、LLM 工具、内核路径初始化
_conf_schema.json    配置面板定义
core/pool.py         BrowserPool：上下文池、LRU 回收、cookies 持久化、维护循环
core/session.py      BrowserSession / Tab：标签页、休眠与唤醒、在途请求统计
core/actions.py      BrowserActions：导航、加载判定、点击、填表、滚动、缩放、下载
core/commands.py     CommandService：指令实现与参数解析
core/favorite.py     FavoriteManager：收藏夹读写
core/render.py       ListRenderer：收藏夹图片渲染（Pillow）
core/fonts.py        字体加载：Noto Sans SC 可变字体按字重取用（OFL 许可），逐级回退
core/ticks_overlay.py 截图刻度叠加（Bold 坐标标签 + 半透明白底）
resource/            Noto Sans SC 可变字体 + OFL 许可证 + 刻度底图
```

> 旧版的 `core/browser.py`、`core/operate.py`、`core/supervisor.py` 已拆分合并进上述模块；
> `core/downloader.py`（安装浏览器）已按需求删除。

## 🧪 开发与测试

仓库自带一份不需要启动 AstrBot 的回归测试，把插件当纯库来验证核心行为：

```bash
pip install playwright pillow psutil
python -m playwright install chromium

# 在 AstrBot 的 Python 环境里跑（需要能 import astrbot）
python tests/regression.py
```

覆盖 16 项：加载判定（慢站/纯图片页/轮询页）、缩放与临时缩放还原、
`zoom_factor`、代理配置、并发回收不误杀会话、36 条指令、以及全部新增
LLM 工具（坐标点击、按键、标签页、前进、截图回传）。

失败会以非 0 退出码结束，可直接用于 CI。

## 👥 致谢

- 原作者：[Zhalslar](https://github.com/Zhalslar)
- 原仓库：<https://github.com/Zhalslar/astrbot_plugin_browser>

## 📄 许可证

- 本项目代码：MIT（见 [LICENSE](./LICENSE)），原项目 Copyright (c) 2025 Zhalslar
- 内置字体 Noto Sans SC：SIL OFL 1.1（见 [resource/OFL-NotoSansSC.txt](./resource/OFL-NotoSansSC.txt)）
- 第三方组件与不包含项：见 [NOTICE](./NOTICE)
