# 更新日志

## 2.2.0

### 修复
- `/下载` 下载非图片文件时用 `Image` 组件发送，PDF/zip 必然失败；改为按扩展名分流到 `File` 组件
- 收藏夹名含空格会被拆错；现在支持 `"我的 网站"` 与 `「我的 网站」` 两种引号写法
- `overlay_cache` 无上限增长（只剩手动清理）；现在最多保留 100 张
- 代理配置只传 `server`，丢掉了 socks5 协议与用户名密码；现在支持 `socks5://user:pass@host:port`

### 新增
- `screenshot_scale` 配置：缩小截图以降低体积与发送耗时
- `core/health.py`：记录被吞掉的异常，`/浏览器状态` 显示近期错误
- LLM 工具 `browser_wait`（等元素/加载状态）、`browser_new_tab`、`browser_download`（共 19 个）
- 收藏夹超过 30 条自动分页
- GitHub Actions 回归测试

### 测试
- 回归测试从 16 项扩展到 25 项，覆盖上述全部改动

## 2.1.0 — 相对上游 v2.0.0 的改造

### 重构
- 拆分 `core/browser.py` / `operate.py` / `supervisor.py` 为
  `pool.py`（上下文池）、`session.py`（会话/标签页）、`actions.py`（动作）、
  `commands.py`（指令层）、`render.py`、`fonts.py`
- 移除「安装浏览器」指令与内核下载功能，内核路径由 `PLAYWRIGHT_BROWSERS_PATH` 固定

### 指令
- 指令集整体重命名并补充别名（访问/搜索/点击/填充表单/滑动/缩放/标签页/收藏等 45 条）
- 新增：`/放大` `/缩小` `/缩放` `/拖动` `/滑到最底` `/回到最顶` `/页面信息`

### 页面加载判定
- 不再"有文字就截图"：要求可见内容 + 无在途请求 + 图片加载完 + 内容指纹稳定
- 内容指纹使用哈希，能识别"等长替换"的骨架屏
- 新增配置 `page_wait`（最长等待）与 `hidden_wait`（入场遮罩等待）

### 截图
- 新增 `screenshot_format=auto`：文字页用无损 PNG，图片页自动转 JPEG
- 修复临时缩放不还原、纯图片页误判、长轮询页面截图卡顿
- 修复文件名扩展名与实际格式不符

### 安全
- 只允许 http/https，`file://` 默认拦截（`allow_file_url` 可显式开启）
- 修复配置代理导致 `ValidationError` 无法建上下文
- 按键工具带白名单校验

### LLM 工具
- 由 9 个扩展为 16 个，新增坐标点击、按键、标签页列表/切换、前进、截图回传
- `browser_screenshot` 通过 `CallToolResult` 回传图片，支持多模态模型

### 字体与渲染
- 收藏夹图片改用 Noto Sans SC 可变字体（OFL），2 倍像素密度输出，仅保留最近 20 张
- 刻度数字使用 Bold + 半透明白底，修正左上角标签重叠

### 稳定性
- 会话回收跳过使用中的会话，修复并发 `TargetClosedError`
- `zoom_factor` 配置项真正生效
- `_reply` 失败时返回真实错误而非"正在访问…"
