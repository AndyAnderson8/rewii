"""Make ReWii Sync's pictures and fonts: source/assets.c, source/assets.h and the Homebrew
Channel icon (apps/ReWiiSync/icon.png).

Run it again after changing the logo or the fonts, then commit what it writes (the Wii
build doesn't need Python):

    python sync/tools/mkassets.py

Needs Pillow and DejaVu Sans (Bitstream Vera license, see README.md).
"""

from __future__ import annotations

from pathlib import Path

from PIL import Image, ImageDraw, ImageFont

HERE = Path(__file__).resolve().parent
SYNC = HERE.parent
LOGO = SYNC.parent / "packaging" / "icon.png"
FONT_DIR = Path("/usr/share/fonts/truetype/dejavu")

# name -> (file, pixel size)
FONTS = {
    "font_body": ("DejaVuSans.ttf", 17),
    "font_bold": ("DejaVuSans-Bold.ttf", 17),
    "font_small": ("DejaVuSans.ttf", 14),
    "font_small_bold": ("DejaVuSans-Bold.ttf", 14),
    "font_name": ("DejaVuSans-Bold.ttf", 18),
    "font_heading": ("DejaVuSans-Bold.ttf", 21),
    "font_title": ("DejaVuSans-Bold.ttf", 28),
}
FIRST, LAST = 32, 255  # Latin-1, so "·" and accented names work
LOGO_SIZE = 52


def c_bytes(data: bytes) -> str:
    rows = [", ".join(str(b) for b in data[i : i + 24]) for i in range(0, len(data), 24)]
    return ",\n    ".join(rows)


def font_c(name: str, path: Path, size: int) -> str:
    f = ImageFont.truetype(str(path), size)
    ascent, descent = f.getmetrics()
    pad = size
    glyphs, pixels = [], bytearray()
    for code in range(FIRST, LAST + 1):
        ch = chr(code) if code < 127 or code > 160 else "?"
        im = Image.new("L", (size * 3, size * 3), 0)
        ImageDraw.Draw(im).text((pad, pad + ascent), ch, font=f, fill=255, anchor="ls")
        box = im.getbbox()
        adv = round(f.getlength(ch))
        if box is None:  # space
            glyphs.append((0, 0, 0, 0, adv, len(pixels)))
            continue
        crop = im.crop(box)
        glyphs.append((crop.width, crop.height, box[0] - pad, box[1] - (pad + ascent), adv, len(pixels)))
        pixels += crop.tobytes()
    rows = ",\n    ".join("{%d, %d, %d, %d, %d, %d}" % g for g in glyphs)
    return (
        f"static const u8 {name}_px[] = {{\n    {c_bytes(bytes(pixels))}\n}};\n"
        f"static const glyph {name}_glyphs[] = {{\n    {rows}\n}};\n"
        f"const font {name} = {{{ascent}, {descent}, {FIRST}, {LAST}, {name}_glyphs, {name}_px}};\n"
    )


def logo(size: int) -> Image.Image:
    return Image.open(LOGO).convert("RGBA").resize((size, size), Image.LANCZOS)


def pointer() -> Image.Image:
    """An arrow pointer for the Wii Remote: white with a dark edge and a soft shadow."""
    k = 4  # drawn large, then shrunk for smooth edges
    pts = [(2, 2), (2, 26), (8, 20), (12, 30), (16, 28), (12, 19), (20, 19)]
    big = Image.new("RGBA", (26 * k, 34 * k), (0, 0, 0, 0))
    d = ImageDraw.Draw(big)
    d.polygon([((x + 1.5) * k, (y + 2) * k) for x, y in pts], fill=(0, 0, 0, 90))
    d.polygon([(x * k, y * k) for x, y in pts], fill=(255, 255, 255, 255), outline=(18, 18, 18, 255), width=int(1.6 * k))
    return big.resize((26, 34), Image.LANCZOS)


def image_c(name: str, im: Image.Image) -> str:
    return (
        f"static const u8 {name}_px[] = {{\n    {c_bytes(im.tobytes())}\n}};\n"
        f"const image {name} = {{{im.width}, {im.height}, {name}_px}};\n"
    )


def hbc_icon() -> None:
    """128x48, like other Homebrew Channel icons: the logo and the name on ReWii's dark grey."""
    im = Image.new("RGBA", (128, 48), (0, 0, 0, 0))
    d = ImageDraw.Draw(im)
    d.rounded_rectangle((0, 0, 127, 47), radius=8, fill=(30, 30, 30, 255))
    im.alpha_composite(logo(40), (4, 4))
    bold = ImageFont.truetype(str(FONT_DIR / "DejaVuSans-Bold.ttf"), 17)
    small = ImageFont.truetype(str(FONT_DIR / "DejaVuSans.ttf"), 13)
    d.text((49, 6), "ReWii", font=bold, fill=(255, 255, 255, 255))
    d.text((50, 26), "Sync", font=small, fill=(70, 166, 242, 255))
    im.save(SYNC / "apps" / "ReWiiSync" / "icon.png", optimize=True)


def main() -> None:
    lg = logo(LOGO_SIZE)
    out = [
        "// Made by tools/mkassets.py from packaging/icon.png and DejaVu Sans. Don't edit.",
        '#include "assets.h"',
        "",
        image_c("logo", lg),
        image_c("logo_small", logo(24)),
        image_c("pointer", pointer()),
    ]
    for name, (file, size) in FONTS.items():
        out.append(font_c(name, FONT_DIR / file, size))
    (SYNC / "source" / "assets.c").write_text("\n".join(out))
    header = [
        "// Made by tools/mkassets.py. Don't edit.",
        "#ifndef REWII_SYNC_ASSETS_H",
        "#define REWII_SYNC_ASSETS_H",
        "#include <gccore.h>",
        "",
        "typedef struct { u16 w, h; const u8 *rgba; } image;",
        "// one character: size of its picture, where it goes from the pen (y from the",
        "// baseline), how far the pen moves, and where its picture starts in px",
        "typedef struct { u8 w, h; s8 x, y; u8 adv; u32 off; } glyph;",
        "typedef struct { u8 ascent, descent, first, last; const glyph *g; const u8 *px; } font;",
        "",
        "extern const image logo, logo_small, pointer;",
        *[f"extern const font {n};" for n in FONTS],
        "",
        "#endif",
        "",
    ]
    (SYNC / "source" / "assets.h").write_text("\n".join(header))
    hbc_icon()


if __name__ == "__main__":
    main()
