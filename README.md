<div align="center">

# astrbot_plugin_browser

_✨ AstrBot 浏览器对接插件 · 个人自用改造版 ✨_

[![License](https://img.shields.io/badge/License-MIT-green.svg)](./LICENSE)
[![Python](https://img.shields.io/badge/Python-3.10%2B-blue.svg)](https://www.python.org/)
[![AstrBot](https://img.shields.io/badge/AstrBot-4.x-orange.svg)](https://github.com/AstrBotDevs/AstrBot)
![屎山浓度](https://img.shields.io/badge/%E5%B1%8E%E5%B1%B1%E6%B5%93%E5%BA%A6-%E9%AB%98-red)

</div>

---

> ## ⚠️ 屎山预警：不要轻易使用
>
> **这是一个个人折腾出来的改造版插件。它能跑，但不保证任何东西。**
>
> **它是怎么变成屎山的：**
>
> - 3.8k 行 Python 是「边测边堆」出来的，前后重构过三轮，仍有已知缺陷（下面全部列出）
> - **从未在真实 AstrBot 对话链路里端到端验证过**——所有验证都是脚本直接调库，
>   「唤醒词 → 过滤器 → 参数注入 → LLM function calling」这一层至今空白
> - 只有 **25 项回归测试**，覆盖率不到一半；firefox / webkit 内核一行都没测
> - 作者**不提供支持、不承诺修复、不保证向后兼容**，可能随时弃坑
>
> **如果你符合下面任何一条，请关掉这个页面：**
>
> - 要放到生产环境、多人长期使用
> - 只想让 bot 截个图（用官方能力更省心）
> - 不能接受 cookies 明文落盘、单实例几百 MB 内存
> - 需要稳定性承诺或合规审计
>
> 上游项目已不可访问，不存在可回退的原版。

## 适合谁 / 不适合谁

| 适合 | 不适合 |
| --- | --- |
| 自己折腾、能读代码、出问题能自己改 | 指望装上就稳定可用 |
| 需要会话隔离 + 截图回传的定制场景 | 只想搜个网页（官方检索能力足够） |
| 想让**多模态**模型自己看图操作页面 | 用纯文本模型（图片它看不见，白费 token） |

## 已验证 / 未验证

**以下是我真正跑过的**（脚本级验证，**不代表真实对话中可用**）：

- 加载判定：慢站、纯图片页、持续轮询页
- 缩放读写、临时缩放还原、`zoom_factor` 生效
- 配置代理后能正常创建上下文
- 并发回收不会销毁正在使用的会话
- 36 条指令调用路径无异常
- 19 个 LLM 工具（含坐标点击、按键、标签页、等待、下载、截图回传）

**以下完全未经验证**：

- 真实 AstrBot 的消息分发与参数注入
- `browser_screenshot` 的图片能否真正送达多模态模型
- firefox / webkit 内核
- 多会话高并发、长时间运行（内存 / 句柄泄漏）
- 任何非 Windows 环境

## 已知问题

| 严重度 | 问题 | 影响 |
| --- | --- | --- |
| 🔴 | 真实对话链路未验证 | 可能装上就没反应，或工具根本不触发 |
| 🟡 | `BrowserSession.lock` 定义了但从未使用 | 同一会话并发操作顺序不可控（不会崩，但可能串页） |
| 🟡 | firefox / webkit 未测 | 切换内核可能直接报错 |
| 🟢 | 内存保护依赖 `psutil` | 缺失时「内存超阈值回收」静默失效 |
| 🟢 | 无头环境剪贴板基本不可用 | `/复制 文本` 大概率被浏览器拒绝 |
| 🟢 | 需要 Chromium 内核（约 740 MB） | 磁盘占用大，且不可随仓库分发 |

## 它到底能干什么

让 bot 在后台操控一个**真实浏览器**：每个聊天会话独立上下文与 cookies，每个动作回传一张截图；同时把这些能力封装成 19 个工具，让大模型能自己上网。

内核由 [Playwright](https://playwright.dev/) 驱动，理论支持 chromium / firefox / webkit（**只测过 chromium**）。

## 安装

1. 把仓库放进 AstrBot 的 `data/plugins/` 下
2. 安装依赖：

```bash
pip install playwright pillow psutil
python -m playwright install chromium
```

3. 如果内核不在默认位置，把 `PLAYWRIGHT_BROWSERS_PATH` 指向内核目录
   （插件会优先使用 `data/plugin_data/astrbot_plugin_browser/browsers`）
4. 重启或重载插件

> 本版**已移除**「安装浏览器」指令与内核下载功能，内核需自行准备。

## 指令速查（45 条）

所有指令以 `/` 开头，`/浏览器帮助` 可随时查看。

### 生命周期

| 指令 | 别名 | 说明 |
| --- | --- | --- |
| `/启动浏览器` | `/启动` | 启动本会话浏览器 |
| `/关闭浏览器` | | 关闭本会话上下文（cookies 存盘） |
| `/浏览器状态` | `/状态` | 内核、会话、标签页、截图缓存 |
| `/清理截图缓存` | `/清屏` `/清空截图` | 清截图与刻度合成缓存 |

### 导航

| 指令 | 别名 | 说明 |
| --- | --- | --- |
| `/访问 example.com` | | 打开网页，自动补 `https://`；只允许 http/https |
| `/搜索 关键词` | | 用配置的搜索引擎搜索 |
| `/访问首页` | `/首页` | 打开默认首页 |
| `/刷新页面` | `/刷新` | 重新加载 |
| `/后退页面` | `/后退` | 返回上一页 |
| `/前进页面` | `/前进` | 前进下一页 |

### 截图

| 指令 | 别名 | 说明 |
| --- | --- | --- |
| `/当前截图 [缩放%]` | `/截图` | 截当前视口，缩放仅本次生效 |
| `/整页截图 [缩放%]` | `/整页` | 截整页长图 |

### 交互

| 指令 | 别名 | 说明 |
| --- | --- | --- |
| `/点击 X Y` | | 按坐标点击（配合刻度读数） |
| `/点选 <CSS>` | | 按选择器点击第一个可见元素 |
| `/点文 登录` | | 按页面文字点击 |
| `/输入 文本` | | 填第一个可见输入框 |
| `/输入 文本回车` | | 以「回车」结尾则提交 |
| `/填充表单 <CSS> <文本>` | `/填表` | 填指定输入框 |
| `/复制` | | 提取当前选区或整页文本 |
| `/复制 文本` | | 把文本写入页面剪贴板（大概率被拒） |
| `/粘贴 文本` | | 插入到当前焦点 |
| `/向上滑动 [像素]` | | 向上滚动，默认 800 |
| `/向下滑动 [像素]` | | 向下滚动 |
| `/向左滑动 [像素]` `/向右滑动 [像素]` | | 横向滚动 |
| `/滑到最底` | `/滑到底` | 滚到页面底部 |
| `/回到最顶` | `/回到顶部` | 滚到页面顶部 |
| `/放大 [百分比]` | | 相对当前放大，默认 125% |
| `/缩小 [百分比]` | | 相对当前缩小，默认 80% |
| `/缩放 百分比` | | 绝对缩放 |
| `/拖动 x1 y1 x2 y2` | | 按住拖拽 |

### 内容

| 指令 | 别名 | 说明 |
| --- | --- | --- |
| `/读取网页 [字数]` | `/读取` | 从 DOM 抽正文，默认 3000 字 |
| `/复制链接` | `/复制网址` `/链接` | 列出页面所有 http(s) 链接 |
| `/页面信息` | `/信息` | 当前标题与网址 |

### 标签页

| 指令 | 别名 | 说明 |
| --- | --- | --- |
| `/所有标签` | `/标签页` | 列出标签页，`*` 为当前页 |
| `/切换标签 N` | `/切换` | 切到第 N 个标签页 |
| `/新建标签 [网址]` | | 新建标签页 |
| `/关闭标签 [N]` | `/关标签` `/关闭标签页` | 关闭第 N 个；不带参数关当前 |

### 收藏夹

| 指令 | 别名 | 说明 |
| --- | --- | --- |
| `/看收藏夹` | `/查看收藏` `/收藏夹` | 渲染成图片回传 |
| `/添加收藏 名称 网址` | `/收藏` | 新增 |
| `/修改收藏 名称 网址` | `/改收藏` | 改网址 |
| `/命名收藏 旧名 新名` | `/重命名收藏` | 重命名 |
| `/删除收藏 名称` | `/取消收藏` | 删除 |
| `/打开收藏 名称` | | 打开对应站点 |

### 其他

| 指令 | 别名 | 说明 |
| --- | --- | --- |
| `/下载 <网址>` | | 用带 cookies 的上下文下载并回传（图片发图片，其它发文件） |
| `/刻度查看 开\|关` | `/刻度` | 开关截图刻度 |
| `/浏览器帮助` | `/帮助` | 指令速查 |

## LLM 工具（19 个）

| 工具 | 作用 | 返回 |
| --- | --- | --- |
| `browser_open` | 打开网址 | 文本 |
| `browser_search` | 搜索并返回结果正文 | 文本 |
| `browser_read` | 读当前页正文 | 文本 |
| `browser_click` | 按**文字**点击 | 文本 |
| `browser_click_selector` | 按 CSS 点击 | 文本 |
| `browser_click_at` | 按**坐标**点击 | 文本 |
| `browser_fill` | 填表，可回车提交 | 文本 |
| `browser_press_key` | 按键（Enter/Escape/Tab/Control+A…） | 文本 |
| `browser_links` | 列出链接 | 文本 |
| `browser_scroll` | 滚动 | 文本 |
| `browser_info` | 标题与网址 | 文本 |
| `browser_back` | 返回上一页 | 文本 |
| `browser_forward` | 前进下一页 | 文本 |
| `browser_tabs` | 列出标签页 | 文本 |
| `browser_switch_tab` | 切换标签页 | 文本 |
| `browser_screenshot` | 截取当前页面 | **图片** |
| `browser_wait` | 等元素出现 / 等加载状态 | 文本 |
| `browser_new_tab` | 新建标签页 | 文本 |
| `browser_download` | 用带 cookies 的上下文下载文件 | 文本 |

要点：

- 18 个文本工具靠 DOM 抽取工作，**纯文本模型即可**
- `browser_screenshot` 通过 `CallToolResult` + `ImageContent` 回传图片，
  **只有多模态模型才能真的看到**；纯文本模型只会收到一段缓存路径说明

## 配置项（22 项）

| 字段 | 类型 | 默认 | 说明 |
| --- | --- | --- | --- |
| `browser_type` | string | `chromium` | 内核：chromium / firefox / webkit（**只测过 chromium**） |
| `headless` | bool | `true` | 无头模式 |
| `locale` | string | `zh-CN` | 页面语言 |
| `user_agent` | string | `""` | 留空用默认 |
| `proxy` | string | `""` | 形如 `http://127.0.0.1:7890`，留空直连 |
| `viewport_size` | object | `1920×1400` | 截图尺寸 |
| `zoom_factor` | float | `1.0` | 页面默认缩放比 |
| `timeout` | int | `30` | 访问超时（秒） |
| `page_wait` | int | `12` | 导航后最多等多久再截图，慢站调大，0 表示不等 |
| `default_url` | string | `https://www.baidu.com` | `/访问首页` 的目标 |
| `default_search_engine` | string | `必应搜索` | 取自收藏夹中的搜索模板 |
| `banned_words` | list | 见下 | 命中即拦截搜索词、网址、输入文本 |
| `allow_file_url` | bool | `false` | 是否允许 `file://` 读本机文件（**有泄露风险**） |
| `screenshot_format` | string | `auto` | `auto`：文字页 PNG、图片页转 JPEG |
| `screenshot_quality` | int | `85` | 仅 JPEG 生效 |
| `screenshot_scale` | float | `1.0` | 截图缩放比例，调小可显著降低体积与发送耗时 |
| `enable_overlay` | bool | `true` | 截图叠加坐标刻度 |
| `screenshot_ttl` | int | `300` | 截图保留秒数 |
| `hidden_wait` | int | `5` | 入场遮罩最长等待秒数 |
| `max_sessions` | int | `3` | 最大并发会话 |
| `max_pages` | int | `5` | 单会话标签页上限 |
| `supervisor.session_idle_timeout` | int | `900` | 会话闲置回收（秒） |
| `supervisor.tab_sleep_timeout` | int | `120` | 非当前标签页休眠（秒） |
| `supervisor.max_memory_percent` | int | `92` | 内存超阈值回收最旧会话 |
| `supervisor.monitor_interval` | float | `15.0` | 维护循环周期（秒） |

默认违禁词：`pornhub`、`色情`、`成人`、`赌博`、`暴力`、`政治`、`反动`、`恐怖`、`谣言`、`诈骗`、`病毒`

## 收藏夹文件

`favorite.json`，格式 `名称 -> 网址模板`：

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

> 名称带空格时用引号包起来，例如 `/添加收藏 "我的 网站" https://example.com`。

## 数据目录

```
data/plugin_data/astrbot_plugin_browser/
├── browsers/          Playwright 内核（PLAYWRIGHT_BROWSERS_PATH）
├── cookies/           按会话持久化的 cookies（明文本地存储）
├── downloads/         下载的文件
├── overlay_cache/     刻度叠加缓存
├── render_cache/      列表图片（只保留最近 20 张）
└── screenshot_cache/  截图（按 TTL 清理）
```

## 加载判定（少数还算用心的部分）

截图时机不是「见到几个字就截」，而是三个条件同时满足：

| 条件 | 说明 |
| --- | --- |
| 有可见内容 | 正文 ≥ 20 字，或存在图片/视频 |
| 没有在加载 | 无在途网络请求、无未加载完的图片 |
| 内容不再变 | 正文**内容指纹** + DOM 节点数连续 0.7s 不变（少字页面放宽到 2.5s） |

最长等 `page_wait` 秒。长轮询站点会一直挂着请求，所以「内容已稳定但请求未停」会再宽限 3 秒就放行。

**但截图本身不等网络**：页面已有内容时立即截，避免轮询站点每次截图都卡几秒。

## 近期改进

- `/下载` 回传改成按类型分流：图片用 `Image`，其它文件用 `File`（原来一律当图片发，PDF/zip 必失败）
- 收藏夹超过 30 条自动分页，避免生成过高的长图
- 收藏名支持引号包裹（`"我的 网站"` / `「我的 网站」`）
- 代理支持 `socks5://` 与 `user:pass@` 认证写法
- 新增 `screenshot_scale`，可缩小截图降低体积
- `overlay_cache` 增加容量上限（100 张），不再无限增长
- 关键失败点接入 `core/health.py`，`/浏览器状态` 会显示近期异常
- 新增 3 个工具：`browser_wait` / `browser_new_tab` / `browser_download`
- 回归测试从 16 项扩到 25 项，并加了 GitHub Actions

## 代码结构

```
main.py              插件入口：45 条指令 + 19 个 LLM 工具 + 内核路径
_conf_schema.json    配置面板定义（21 项）
core/pool.py         上下文池、LRU 回收、cookies、维护循环
core/session.py      会话与标签页、休眠唤醒、在途请求统计
core/actions.py      导航、加载判定、点击、填表、滚动、缩放、下载
core/commands.py     指令实现层与参数解析
core/favorite.py     收藏夹读写
core/render.py       收藏夹图片渲染（Pillow，2 倍像素密度）
core/fonts.py        Noto Sans SC 可变字体按字重加载
core/ticks_overlay.py 截图刻度叠加
tests/regression.py  回归测试（25 项）
```

**总计约 3.8k 行 Python + 510 行测试。**

## 开发与测试

```bash
pip install playwright pillow psutil
python -m playwright install chromium

# 在能 import astrbot 的环境里跑
python tests/regression.py
```

覆盖 25 项：加载判定、缩放、`zoom_factor`、代理、并发回收、36 条指令、19 个工具。
失败会以非 0 退出码结束。

**再次强调：这个测试只验证到「脚本直接调库」这一层，不代表真实对话可用。**

## 许可证

- 本项目代码：MIT（[LICENSE](./LICENSE)），上游 Copyright (c) 2025 Zhalslar
- 内置字体 Noto Sans SC：SIL OFL 1.1（[resource/OFL-NotoSansSC.txt](./resource/OFL-NotoSansSC.txt)）
- 第三方组件与「不包含项」：[NOTICE](./NOTICE)
- 修改记录：[CHANGELOG.md](./CHANGELOG.md)

## 致谢

- 本仓库：[qhyj4869/astrbot_plugin_browser](https://github.com/qhyj4869/astrbot_plugin_browser)
- 原作者：Zhalslar
- 原仓库：<https://github.com/Zhalslar/astrbot_plugin_browser>（已不可访问）
- 原始许可：MIT · Copyright (c) 2025 Zhalslar

> 本仓库基于上述 MIT 项目改造。使用中遇到的问题均属本仓库改动所致，与原作者无关。
