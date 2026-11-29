"""字体加载。

内置 **Noto Sans SC**（Google "Noto" 系列，即 "No Tofu"——不缺字形），
采用 SIL Open Font License 1.1，可随本项目自由再分发，许可证见
`resource/OFL-NotoSansSC.txt`。

仓库里只放一个可变字体文件即可覆盖三个字重：

    resource/NotoSansSC-VF.ttf     wght 轴 100~900

注意：可变字体的默认实例是 Thin(100)，**必须显式设置字重**，
否则渲染出来会异常纤细。

若没有可变字体，会依次尝试同目录的静态字体、目录内任意字体，
最后退回 Pillow 内置位图字体（能跑但不好看）。
"""

from __future__ import annotations

from pathlib import Path

from PIL import ImageFont

# 字重 -> 可变字体实例名
_VF_INSTANCES = {"light": "Light", "regular": "Regular", "bold": "Bold"}
# 实例名失败时的轴值兜底（wght）
_VF_AXES = {"light": 300, "regular": 400, "bold": 700}

_VF_NAMES = (
    "NotoSansSC-VF.ttf",
    "NotoSansSC[wght].ttf",
    "NotoSansSC-VariableFont_wght.ttf",
    "NotoSansSC.ttf",
)

# 静态字体候选（文件名, TTC 字面索引）
_STATIC: dict[str, tuple[tuple[str, int], ...]] = {
    "regular": (
        ("NotoSansSC-Regular.otf", 0),
        ("NotoSansSC-Regular.ttf", 0),
    ),
    "bold": (
        ("NotoSansSC-Bold.otf", 0),
        ("NotoSansSC-Bold.ttf", 0),
        ("NotoSansSC-Regular.otf", 0),
        ("NotoSansSC-Regular.ttf", 0),
    ),
    "light": (
        ("NotoSansSC-Light.otf", 0),
        ("NotoSansSC-Light.ttf", 0),
        ("NotoSansSC-Regular.otf", 0),
        ("NotoSansSC-Regular.ttf", 0),
    ),
}

_cache: dict[tuple[str, str, int], ImageFont.FreeTypeFont] = {}


def _apply_weight(font: ImageFont.FreeTypeFont, weight: str) -> None:
    name = _VF_INSTANCES.get(weight, "Regular")
    try:
        font.set_variation_by_name(name)
        return
    except Exception:
        pass
    try:
        font.set_variation_by_axes([_VF_AXES.get(weight, 400)])
    except Exception:
        pass


def load_font(resource_dir: Path, size: int, weight: str = "regular"):
    """按字重加载字体；失败时逐级回退，最终保证返回可用字体。"""
    resource_dir = Path(resource_dir)
    size = max(1, int(size))
    key = (str(resource_dir), weight, size)
    cached = _cache.get(key)
    if cached is not None:
        return cached

    # 1) 可变字体
    for name in _VF_NAMES:
        path = resource_dir / name
        if not path.exists():
            continue
        try:
            font = ImageFont.truetype(str(path), size)
        except Exception:
            continue
        _apply_weight(font, weight)
        _cache[key] = font
        return font

    # 2) 静态字体
    for name, index in _STATIC.get(weight, _STATIC["regular"]):
        path = resource_dir / name
        if not path.exists():
            continue
        try:
            font = ImageFont.truetype(str(path), size, index=index)
        except Exception:
            continue
        _cache[key] = font
        return font

    # 3) 目录内任意字体
    try:
        for path in sorted(resource_dir.glob("*.tt[fc]")):
            try:
                font = ImageFont.truetype(str(path), size, index=0)
            except Exception:
                continue
            _cache[key] = font
            return font
    except Exception:
        pass

    # 4) 兜底
    return ImageFont.load_default()
