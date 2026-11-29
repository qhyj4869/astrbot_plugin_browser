# 贡献指南

## 开发环境

```bash
pip install playwright pillow psutil
python -m playwright install chromium
```

把仓库放进 AstrBot 的 `data/plugins/` 下，或在能 `import astrbot` 的 Python 环境里直接跑测试。

## 提交前必须通过回归测试

```bash
python tests/regression.py      # 16 项，必须全绿且退出码为 0
```

测试会用到本地 `file://` 页面，脚本内部已把 `allow_file_url` 设为 true，不会影响线上配置。

## 代码约定

- 不引入新的重型依赖；浏览器能力统一走 `core/actions.py`
- 所有会碰页面的动作都应由 `BrowserActions` 的公开方法提供，并加入
  `_TRACKED_ACTION_NAMES`（会话引用计数，避免被回收误杀）
- 网络请求一律经过 `resolve_url()`，不要绕过协议白名单
- 面向用户的报错要具体，不要用"操作失败"这类无信息文案

## 字体政策（重要）

**仓库只允许包含 SIL OFL 等可再分发字体。**

- 当前内置 `resource/NotoSansSC-VF.ttf`（Noto Sans SC 可变字体，OFL 1.1）
- 不要提交 Microsoft YaHei、楷体_GB2312 等系统专有字体，`.gitignore` 已拦截
- 新增字重优先复用现有可变字体（`core/fonts.py` 里按 light/regular/bold 设置实例）

## 不要提交的东西

- `browsers/`（浏览器内核，体积大且有独立分发条款）
- `__pycache__/`、各类缓存目录
- 任何专有字体文件
