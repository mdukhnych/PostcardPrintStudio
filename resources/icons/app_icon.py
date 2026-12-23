"""Programmatic application icon generator for Qt runtime and Windows EXE (.ico)."""

from __future__ import annotations

from pathlib import Path

from PIL import Image, ImageDraw
from PySide6.QtGui import QIcon, QPixmap

from core.print_manager import pil_to_qimage


def render_app_icon_pil(size: int = 256) -> Image.Image:
    """Render a clean modern postcard studio icon."""
    img = Image.new("RGBA", (size, size), (0, 0, 0, 0))
    d = ImageDraw.Draw(img)
    pad = int(size * 0.08)
    r = int(size * 0.18)

    # Primary blue rounded tile
    d.rounded_rectangle([pad, pad, size - pad, size - pad], radius=r, fill=(37, 99, 235, 255))

    # Back postcard card (tilted/offset soft sky card)
    c1 = [int(size * 0.28), int(size * 0.22), int(size * 0.80), int(size * 0.68)]
    d.rounded_rectangle(c1, radius=int(size * 0.05), fill=(191, 219, 254, 255))

    # Front white postcard card
    c2 = [int(size * 0.20), int(size * 0.30), int(size * 0.72), int(size * 0.78)]
    d.rounded_rectangle(c2, radius=int(size * 0.05), fill=(255, 255, 255, 255))

    # Mountain/sun postcard artwork inside front card
    art = [int(size * 0.25), int(size * 0.36), int(size * 0.67), int(size * 0.64)]
    d.rounded_rectangle(art, radius=int(size * 0.03), fill=(219, 234, 254, 255))
    # Sun circle
    sx, sy, sr = int(size * 0.56), int(size * 0.44), int(size * 0.045)
    d.ellipse([sx - sr, sy - sr, sx + sr, sy + sr], fill=(245, 158, 11, 255))
    # Mountains
    d.polygon(
        [
            (int(size * 0.25), int(size * 0.64)),
            (int(size * 0.40), int(size * 0.46)),
            (int(size * 0.54), int(size * 0.64)),
        ],
        fill=(37, 99, 235, 255),
    )
    d.polygon(
        [
            (int(size * 0.44), int(size * 0.64)),
            (int(size * 0.57), int(size * 0.51)),
            (int(size * 0.67), int(size * 0.64)),
        ],
        fill=(16, 185, 129, 255),
    )
    # Text line hints on postcard bottom
    d.rounded_rectangle(
        [int(size * 0.26), int(size * 0.69), int(size * 0.55), int(size * 0.725)],
        radius=4,
        fill=(148, 163, 184, 255),
    )
    return img


def get_app_qicon() -> QIcon:
    icon = QIcon()
    for sz in (32, 64, 128):
        icon.addPixmap(QPixmap.fromImage(pil_to_qimage(render_app_icon_pil(sz))))
    return icon


def generate_windows_ico(output_path: str | Path) -> Path:
    target = Path(output_path)
    target.parent.mkdir(parents=True, exist_ok=True)
    img = render_app_icon_pil(256)
    img.save(target, format="ICO", sizes=[(16, 16), (32, 32), (48, 48), (64, 64), (128, 128), (256, 256)])
    return target
