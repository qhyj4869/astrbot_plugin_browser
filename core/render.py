"""列表图片渲染。

`CommandService` 是普通类，拿不到 AstrBot `Star` 上的 t2i 能力，
早期实现里调用的 `text_to_image` 实际不存在（异常被吞掉，一直退化成纯文本）。
这里用 Pillow 直接绘制，保证「标题 + 网址」一定以图片形式回传。

清晰度：按 2 倍像素密度渲染（scale=2）。聊天窗口常会把图片放大显示，
1 倍尺寸的图放大后就发虚，2 倍原生渲染在缩放后依然锐利。
"""

from __future__ import annotations

import time
import uuid
from pathlib import Path

from PIL import Image, ImageDraw, ImageFont

from .fonts import load_font


class ListRenderer:
    """把若干「名称 / 网址」条目渲染成一张 PNG。"""

    BG = (255, 255, 255)
    HEADER_BG = (243, 246, 250)
    STRIPE_BG = (249, 250, 252)
    TITLE_COLOR = (18, 22, 28)
    NAME_COLOR = (16, 20, 26)
    URL_COLOR = (100, 108, 120)
    FOOT_COLOR = (140, 148, 160)
    LINE_COLOR = (230, 234, 240)

    def __init__(self, data_dir: Path, resource_dir: Path) -> None:
        self.out_dir = Path(data_dir) / "render_cache"
        self.out_dir.mkdir(parents=True, exist_ok=True)
        self.resource_dir = Path(resource_dir)

    # ---------------- 字体 ----------------

    def _font(self, size: int, weight: str = "regular"):
        return load_font(self.resource_dir, size, weight)

    # ---------------- 工具 ----------------

    @staticmethod
    def _shrink(draw: ImageDraw.ImageDraw, text: str, font, max_width: float) -> str:
        """超宽时截断并补省略号。"""
        if not text:
            return ""
        try:
            if draw.textlength(text, font=font) <= max_width:
                return text
        except Exception:
            return text
        ell = "…"
        cut = text
        while cut and draw.textlength(cut + ell, font=font) > max_width:
            cut = cut[:-1]
        return (cut + ell) if cut else ell

    # 渲染缓存只保留最近若干张，避免无限增长
    KEEP_RENDERS = 20

    def _prune(self) -> None:
        try:
            files = sorted(
                self.out_dir.glob("list_*.png"), key=lambda p: p.stat().st_mtime
            )
            for old in files[: -self.KEEP_RENDERS]:
                try:
                    old.unlink()
                except OSError:
                    pass
        except Exception:
            pass

    # ---------------- 渲染 ----------------

    def render_list(
        self,
        title: str,
        rows: list[tuple[str, str]],
        *,
        width: int = 900,
        footer: str = "",
        scale: int = 2,
    ) -> Path:
        """渲染「序号. 名称 / 网址」列表，返回 PNG 路径。

        width 为逻辑宽度，实际输出 width * scale 像素。
        """
        s = max(1, int(scale))
        rows = list(rows)

        pad = 28 * s
        header_h = 74 * s
        row_h = 62 * s
        footer_h = 42 * s if footer else 0
        W = width * s

        height = pad + header_h + row_h * len(rows) + footer_h + pad
        height = max(height, 180 * s)

        img = Image.new("RGB", (W, height), self.BG)
        draw = ImageDraw.Draw(img)

        f_title = self._font(30 * s, "bold")
        f_name = self._font(22 * s, "bold")
        f_url = self._font(19 * s, "regular")
        f_foot = self._font(17 * s, "light")

        # 标题栏
        draw.rectangle([0, 0, W, header_h], fill=self.HEADER_BG)
        draw.text((pad, 20 * s), title, font=f_title, fill=self.TITLE_COLOR)
        draw.line([(0, header_h), (W, header_h)], fill=self.LINE_COLOR, width=s)

        y = header_h + 12 * s
        text_width = W - pad * 2
        for i, (name, url) in enumerate(rows):
            if i % 2 == 1:
                draw.rectangle(
                    [0, y - 4 * s, W, y + row_h - 10 * s], fill=self.STRIPE_BG
                )
            head = f"{i + 1}. {name}"
            draw.text(
                (pad, y),
                self._shrink(draw, head, f_name, text_width),
                font=f_name,
                fill=self.NAME_COLOR,
            )
            draw.text(
                (pad + 6 * s, y + 30 * s),
                self._shrink(draw, url, f_url, text_width - 6 * s),
                font=f_url,
                fill=self.URL_COLOR,
            )
            y += row_h

        if footer:
            draw.text(
                (pad, height - pad - 12 * s),
                footer,
                font=f_foot,
                fill=self.FOOT_COLOR,
            )

        name = f"list_{time.strftime('%Y%m%d_%H%M%S')}_{uuid.uuid4().hex[:6]}.png"
        path = self.out_dir / name
        img.save(path, format="PNG")
        self._prune()
        return path
