"""Draw ReWii's icon: a game disc inside a "re-" arrow on a blue tile.

    uv run python tools/make_icon.py

Writes ``packaging/icon.png`` (1024 px) and ``packaging/icon.ico`` (Windows, 16-256 px).
Drawn at 4x and scaled down for smooth edges; needs only Pillow.
"""
from __future__ import annotations

import math
from pathlib import Path

from PIL import Image, ImageDraw

S = 4096                                    # drawing size; the PNG is S / 4
OUT = Path(__file__).resolve().parent.parent / "packaging"
TOP, BOTTOM = (70, 170, 245), (14, 84, 190)
PALE = (205, 228, 250)


def tile() -> Image.Image:
    grad = Image.new("RGB", (1, S))
    for y in range(S):
        t = y / (S - 1)
        grad.putpixel((0, y), tuple(int(a + (b - a) * t) for a, b in zip(TOP, BOTTOM)))
    mask = Image.new("L", (S, S), 0)
    ImageDraw.Draw(mask).rounded_rectangle((160, 160, S - 160, S - 160), radius=900, fill=255)
    im = Image.new("RGBA", (S, S), (0, 0, 0, 0))
    im.paste(grad.resize((S, S)), (0, 0), mask)
    return im


def arrow_ring(d: ImageDraw.ImageDraw, c: int, r: int, w: int, start: float, end: float) -> None:
    """A clockwise arc from ``start`` to ``end`` degrees with an arrowhead at the end."""
    d.arc((c - r, c - r, c + r, c + r), start, end, fill="white", width=w)
    a = math.radians(end)
    mid = r - w / 2
    tip = (c + mid * math.cos(a), c + mid * math.sin(a))
    tang, norm = (-math.sin(a), math.cos(a)), (math.cos(a), math.sin(a))
    length, half = w * 1.5, w * 1.2
    d.polygon([(tip[0] + tang[0] * length, tip[1] + tang[1] * length),
               (tip[0] + norm[0] * half, tip[1] + norm[1] * half),
               (tip[0] - norm[0] * half, tip[1] - norm[1] * half)], fill="white")


def draw() -> Image.Image:
    im = tile()
    d = ImageDraw.Draw(im)
    c = S // 2
    arrow_ring(d, c, 1420, 250, 125, 385)
    for r, fill in ((760, "white"), (590, PALE), (215, "white"), (110, BOTTOM)):
        d.ellipse((c - r, c - r, c + r, c + r), fill=fill)
    return im.resize((1024, 1024), Image.LANCZOS)


def main() -> None:
    icon = draw()
    icon.save(OUT / "icon.png", optimize=True)
    # classic bitmaps, not PNG: Windows Explorer and the taskbar often show nothing for
    # small PNG-compressed icon entries
    icon.save(OUT / "icon.ico", sizes=[(n, n) for n in (16, 24, 32, 48, 64, 128, 256)], bitmap_format="bmp")
    print("wrote", OUT / "icon.png", "and", OUT / "icon.ico")


if __name__ == "__main__":
    main()
