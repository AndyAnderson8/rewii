"""GameCube game channels: a Wii Menu channel that boots a GameCube game in Nintendont.

How it works (all self-contained in the WAD):
  * content 1 is Nintendont's own boot.dol with a command line injected into its
    libogc argv area: argv[0] = "usb:/apps/Nintendont/boot.dol",
    argv[1] = a NIN_CFG struct with AUTO_BOOT + USB + the game's path. This is the
    same mechanism USB Loader GX and WiiFlow use to start GameCube games.
  * the TMD grants AHB access (Nintendont needs it) and asks for IOS58.
  * content 0 (the Wii Menu banner) is built from USB Loader GX's GameCube banner
    template: the game's box art (else its own disc banner picture) becomes the
    channel picture, and the title / publisher / year / description fill the
    template's fixed-size text slots in place. The Wii Menu tile is made from scratch
    with box art (the case and disc in 3D, see gctile); without it, it is the
    template's, with the disc's banner picture (one pane hidden, one fade held).

Loading screen styles (Nintendont's background while it starts the game):
  * ``original`` - Nintendont's own light grey, with the box art and the title in a band
                   along the bottom, under the progress lines Nintendont prints
                   (nintendont_card_png); Nintendont's untouched screen without box art
  * ``cover``    - the very picture a Wii channel shows (forwarder.splash_png)
  * ``black``    - black
On ``cover`` and ``black`` Nintendont's progress lines are hidden and its errors are
white (set_nintendont_screen), as on a Wii channel. On a 16:9 Wii Nintendont draws the
picture squeezed into the middle of the screen itself, so it keeps its shape.
"""

from __future__ import annotations

import hashlib
import io
import re
import struct
import zipfile
from dataclasses import dataclass
from pathlib import Path
from typing import Optional

from . import lz77 as fast_lz77
from .disc import open_disc, parse_fst, parse_header
from .disc import DiscError
from .layout import DriveLayout
from .forwarder import (
    _dol_sections,
    DISC2_MESSAGE,
    ChannelInfo,
    ForwarderError,
    add_argv,
    asset,
    build_wad,
    default_channel_id,
    save_channel,
)

NIN_MAGIC = 0x01070CF6
NIN_CFG_VERSION = 0x0B  # Nintendont v6.509+
NIN_CFG_SIZE = 548
NIN_MIN_VERSION = (6, 509)
CFG_CHEATS = 1 << 0
CFG_MEMCARDEMU = 1 << 3
CFG_CHEAT_PATH = 1 << 4
CFG_AUTO_BOOT = 1 << 7
CFG_USB = 1 << 10
NIN_LAN_AUTO = 0xFFFFFFFF
NIN_APP_DIR = "usb:/apps/Nintendont/boot.dol"
TMD_ACCESS_AHB_DVD = 0x3  # AHB access + DVD video
IOS58 = 0x000000010000003A


class NintendontMissing(ForwarderError):
    pass


MAX_GC_BANNER = 1024 * 1024  # a real opening.bnr is 6.5-8 KiB


# --------------------------------------------------------------------------- Nintendont
def nintendont_version(dol: bytes) -> Optional[tuple[int, int]]:
    m = re.search(rb"\$\$Version:(\d+)\.(\d+)", dol)
    return (int(m.group(1)), int(m.group(2))) if m else None


def get_nintendont_dol(layout: DriveLayout | Path | None = None, allow_download: bool = True) -> bytes:
    """Nintendont's boot.dol: from the Open Shop Channel (cached), else the drive's copy."""
    candidates: list[bytes] = []
    if allow_download:
        try:
            from . import osc

            app = osc.find_app(osc.fetch_index(), "Nintendont")
            if app:
                z = osc.download_archive(app)
                with zipfile.ZipFile(z) as zf:
                    name = next(n for n in zf.namelist() if n.lower().endswith("nintendont/boot.dol"))
                    candidates.append(zf.read(name))
        except Exception:
            pass
    if layout is not None:
        for p in DriveLayout.of(layout).nintendont_dols:
            if p.is_file():
                candidates.append(p.read_bytes())
                break
    for dol in candidates:
        v = nintendont_version(dol)
        if v and v >= NIN_MIN_VERSION:
            return dol
    raise NintendontMissing(
        "ReWii needs Nintendont v6.509 or newer. Connect to the internet once, or "
        "install Nintendont on the drive from the Homebrew section."
    )


def build_nin_cfg(game_path: str, game_id: str, base: bytes | None = None, cheat_path: str | None = None) -> bytes:
    """NIN_CFG for autobooting ``game_path`` (path on the USB drive without 'usb:',
    e.g. '/games/Title [GKYE01]/game.iso'). Settings are inherited from ``base``
    (the drive's nincfg.bin) when given."""
    if len(game_path.encode()) >= 255:
        raise ForwarderError("game path is too long for Nintendont")
    cfg = bytearray(NIN_CFG_SIZE)
    config, video, lang, maxpads, mcblocks, vscale, voffset = CFG_MEMCARDEMU, 0, NIN_LAN_AUTO, 4, 2, 0, 0
    if base and len(base) >= 544 and struct.unpack(">I", base[:4])[0] == NIN_MAGIC:
        config, video, lang = struct.unpack(">III", base[8:20])
        maxpads = struct.unpack(">I", base[532:536])[0] or 4
        mcblocks, vscale, voffset = base[540], base[541], base[542]
        config &= ~(CFG_CHEATS | CFG_CHEAT_PATH)  # cheat path is per game; not carried over
    config |= CFG_AUTO_BOOT | CFG_USB
    if cheat_path:
        if len(cheat_path.encode()) >= 255:
            raise ForwarderError("cheat path is too long for Nintendont")
        config |= CFG_CHEATS | CFG_CHEAT_PATH
        cfg[275 : 275 + len(cheat_path.encode())] = cheat_path.encode()
    struct.pack_into(">IIIII", cfg, 0, NIN_MAGIC, NIN_CFG_VERSION, config, video, lang)
    p = game_path.encode()
    cfg[20 : 20 + len(p)] = p
    struct.pack_into(">I", cfg, 532, min(maxpads, 4))
    cfg[536:540] = game_id[:4].encode("ascii")
    cfg[540], cfg[541], cfg[542] = mcblocks, vscale, voffset
    return bytes(cfg)


def build_gc_dol(
    nintendont: bytes, game_path: str, game_id: str, base_cfg: bytes | None = None, cheat_path: str | None = None
) -> bytes:
    cfg = build_nin_cfg(game_path, game_id, base_cfg, cheat_path)
    return add_argv(nintendont, [NIN_APP_DIR.encode(), cfg])


# --------------------------------------------------------------------------- Nintendont's screen
#: Nintendont's side bars on a 16:9 Wii (RGBA, loaded by ``lis``/``ori`` in ClearScreen)
NIN_BAR = 0xDEDFE0FF
NIN_GREY = (222, 223, 224)


def _nintendont_background(dol: bytes) -> tuple[int, int]:
    """(start, end) of Nintendont's background picture, the one 640x480 PNG in it."""
    from .forwarder import _pngs_640x480

    found = _pngs_640x480(dol)
    if len(found) != 1:
        raise ForwarderError(f"expected one background picture in Nintendont, found {len(found)}")
    return found[0]


def nintendont_slot(dol: bytes) -> int:
    """How big a background picture Nintendont has room for in its own slot."""
    start, end = _nintendont_background(dol)
    return end - start


#: Where a background too big for Nintendont's slot goes: memory nothing has used yet
#: when Nintendont reads the picture, first thing in ``Initialise()`` (global.c). Its
#: heap grows up from the end of its BSS (0x8021B020 in 6.510) and has only the screen
#: buffers and the font by then; the channel's NAND loader runs at 0x81330000.
NIN_PIC_ADDR = 0x81000000
NIN_PIC_MAX = 0x100000


def _background_ref(dol: bytes | bytearray) -> Optional[tuple[int, int]]:
    """File offsets of the ``lis rX,hi`` / ``addi r3,rX,lo`` (a few instructions apart)
    that give ``GRRLIB_LoadTexturePNG`` the background's address, or None if there isn't
    exactly one such pair, or Nintendont's heap could reach :data:`NIN_PIC_ADDR` (a
    different build)."""
    from .forwarder import _file_to_addr

    start, _end = _nintendont_background(bytes(dol))
    addr = _file_to_addr(dol, start)
    bss, bss_size = struct.unpack_from(">II", dol, 0xD8)
    if bss + bss_size + 0x800000 > NIN_PIC_ADDR:
        return None
    off, _a, size = _dol_sections(dol)[0]
    hits = []
    for i in range(off, off + size - 4, 4):
        w1 = struct.unpack_from(">I", dol, i)[0]
        if w1 >> 26 != 15 or (w1 >> 16) & 31 or w1 & 0xFFFF != ((addr + 0x8000) >> 16) & 0xFFFF:
            continue
        rx = (w1 >> 21) & 31
        for j in range(i + 4, min(i + 16, off + size), 4):
            w2 = struct.unpack_from(">I", dol, j)[0]
            if w2 >> 26 == 14 and (w2 >> 16) & 31 == rx and (w2 >> 21) & 31 == 3 and w2 & 0xFFFF == addr & 0xFFFF:
                hits.append((i, j))
                break
    return hits[0] if len(hits) == 1 else None


def nintendont_room(dol: bytes) -> int:
    """How big a background picture Nintendont can be given: its own slot, or with the
    picture moved (:func:`set_nintendont_screen`) :data:`NIN_PIC_MAX`."""
    return NIN_PIC_MAX if _background_ref(dol) is not None else nintendont_slot(dol)


def _bar_refs(dol: bytes | bytearray) -> list[int]:
    """File offsets of the ``ori`` that completes NIN_BAR after its ``lis`` (a few
    instructions apart)."""
    off, _a, size = _dol_sections(dol)[0]
    hits = []
    for i in range(off, off + size - 4, 4):
        w1 = struct.unpack_from(">I", dol, i)[0]
        if w1 >> 26 != 15 or (w1 >> 16) & 31 or w1 & 0xFFFF != NIN_BAR >> 16:
            continue
        rd = (w1 >> 21) & 31
        for j in range(i + 4, min(i + 48, off + size), 4):
            w2 = struct.unpack_from(">I", dol, j)[0]
            if w2 >> 26 == 24 and (w2 >> 21) & 31 == rd and (w2 >> 16) & 31 == rd:  # ori rd,rd,lo
                if w2 & 0xFFFF == NIN_BAR & 0xFFFF:
                    hits.append(i)
                break
    return hits


def _sda_base(dol: bytes | bytearray) -> Optional[int]:
    """The value libogc's start-up code gives r13 (``lis r13,hi`` / ``ori r13,r13,lo``)."""
    off, _a, size = _dol_sections(dol)[0]
    for i in range(off, min(off + 0x400, off + size - 4), 4):
        w1, w2 = struct.unpack_from(">II", dol, i)
        if w1 >> 16 == (15 << 10) | (13 << 5) and w2 >> 16 == (24 << 10) | (13 << 5) | 13:
            return ((w1 & 0xFFFF) << 16) | (w2 & 0xFFFF)
    return None


def _is_mr(w: int, rd: int) -> bool:
    return w >> 26 == 31 and (w >> 1) & 0x3FF == 444 and (w >> 16) & 31 == rd and (w >> 21) & 31 == (w >> 11) & 31


def _quiet_print(dol: bytes | bytearray) -> Optional[tuple[int, list[int]]]:
    """Where and how to make Nintendont's PrintFormat skip its progress lines, or None if
    its code isn't the one this knows (nothing is changed then).

    PrintFormat is ``vsnprintf(astr, 2048, ...)`` then ``GRRLIB_PrintfTTF(x, y, myFont,
    astr, size, colour)``; the seven instructions between the two calls set up the second
    (``lis rB``, ``addi r6,r1,8``, ``lwz r5,myFont(rB)`` and four ``mr``). They become::

        lwz r5,myFont-SDA(r13)   (one instruction instead of two: r13 is libogc's small
                                  data base, which never changes)
        addi r6,r1,8
        srawi r8,rC,31           (colour: 0 for black, -1, white, for maroon errors)
        and r6,r6,r8             (black: no text, and GRRLIB_PrintfTTF returns on NULL)
        mr r7,rS ; mr r4,rY ; mr r3,rX

    The font renderer ignores the colour's alpha, so a clear colour wouldn't do."""
    sda = _sda_base(dol)
    off, _a, size = _dol_sections(dol)[0]
    hits = []
    for i in range(off, off + size - 36, 4):
        if struct.unpack_from(">I", dol, i)[0] != 0x38800800:  # li r4,0x800
            continue
        words = [struct.unpack_from(">I", dol, i + 4 * k)[0] for k in range(16)]
        calls = [k for k, w in enumerate(words) if w >> 26 == 18 and w & 3 == 1]  # bl
        if len(calls) < 2 or calls[0] > 8 or calls[1] - calls[0] != 8:
            continue
        body = words[calls[0] + 1 : calls[1]]
        lis = [w for w in body if w >> 26 == 15 and not (w >> 16) & 31]
        if len(lis) != 1 or 0x38C10008 not in body:  # addi r6,r1,8: the text
            continue
        base = (lis[0] >> 21) & 31
        lwz = [w for w in body if w >> 26 == 32 and (w >> 21) & 31 == 5 and (w >> 16) & 31 == base]
        movs = {rd: [w for w in body if _is_mr(w, rd)] for rd in (8, 7, 4, 3)}
        if len(lwz) != 1 or any(len(m) != 1 for m in movs.values()) or sda is None:
            continue
        lo = lwz[0] & 0xFFFF
        font = ((lis[0] & 0xFFFF) << 16) + (lo - 0x10000 if lo & 0x8000 else lo)
        if not -0x8000 <= font - sda < 0x8000:
            continue
        colour = (movs[8][0] >> 21) & 31
        hits.append(
            (
                i + 4 * (calls[0] + 1),
                [
                    (32 << 26) | (5 << 21) | (13 << 16) | ((font - sda) & 0xFFFF),  # lwz r5,d(r13)
                    0x38C10008,  # addi r6,r1,8
                    (31 << 26) | (colour << 21) | (8 << 16) | (31 << 11) | (824 << 1),  # srawi r8,rC,31
                    (31 << 26) | (6 << 21) | (6 << 16) | (8 << 11) | (28 << 1),  # and r6,r6,r8
                    movs[7][0],
                    movs[4][0],
                    movs[3][0],
                ],
            )
        )
    return hits[0] if len(hits) == 1 else None


def set_nintendont_screen(dol: bytes, png: bytes, bar: tuple[int, int, int], *, quiet: bool = False) -> bytes:
    """Nintendont with ``png`` (640x480, full colour) as its background, and its side bars
    on a 16:9 Wii in ``bar``. The picture goes in the background's own slot if it fits, so
    nothing else in Nintendont moves; else in a section of its own at
    :data:`NIN_PIC_ADDR`, and the one place Nintendont loads its address from is
    pointed there.

    ``quiet`` hides the lines Nintendont prints over the picture (:func:`_quiet_print`):
    its progress lines are black (0x000000FF) and aren't drawn; its errors are maroon
    (0x800000FF) and, like any colour with a red of 128 or more, are drawn white."""
    from .forwarder import _add_section

    start, end = _nintendont_background(dol)
    d = bytearray(dol)
    if len(png) <= end - start:
        d[start:end] = png + bytes(end - start - len(png))
    else:
        ref = _background_ref(dol)
        if ref is None or len(png) > NIN_PIC_MAX:
            raise ForwarderError("loading screen too big for Nintendont")
        for at, half in zip(ref, (((NIN_PIC_ADDR + 0x8000) >> 16) & 0xFFFF, NIN_PIC_ADDR & 0xFFFF)):
            struct.pack_into(">I", d, at, (struct.unpack_from(">I", d, at)[0] & 0xFFFF0000) | half)
        _add_section(d, NIN_PIC_ADDR, png)
    rgba = (bar[0] << 24) | (bar[1] << 16) | (bar[2] << 8) | 0xFF
    for i in _bar_refs(dol):  # cosmetic: a Nintendont built differently keeps grey bars
        rd = (struct.unpack_from(">I", d, i)[0] >> 21) & 31
        struct.pack_into(">I", d, i, (15 << 26) | (rd << 21) | (rgba >> 16))
        for j in range(i + 4, i + 48, 4):
            w2 = struct.unpack_from(">I", d, j)[0]
            if w2 >> 26 == 24 and (w2 >> 21) & 31 == rd:
                struct.pack_into(">I", d, j, (w2 & 0xFFFF0000) | (rgba & 0xFFFF))
                break
    if quiet and (fix := _quiet_print(dol)) is not None:
        at, words = fix
        struct.pack_into(f">{len(words)}I", d, at, *words)
    return bytes(d)


def _font(size: int):
    from .forwarder import _font as f

    return f(size)


#: Where Nintendont prints, in its 640x480 frame: three lines at the top left (y 34 to
#: about 94) and messages centred on y = 232 (212 to 272). On a 16:9 Wii it draws the
#: background squeezed into the middle 480 pixels but its text at the same places, so the
#: "Loader default" screen's card goes below all of it, in this band, on either kind of TV.
NIN_CARD_TOP, NIN_CARD_BOTTOM = 290, 450


def nintendont_card_png(cover_png: bytes, budget: int, *, title: str = "", details: str = "") -> bytes:
    """The "Loader default" GameCube loading screen with box art: Nintendont's own light
    grey, with the box art and the game's title and details in a band along the bottom,
    under the lines Nintendont prints."""
    from PIL import Image, ImageDraw, ImageFilter

    from .forwarder import _wrap, fit_png

    back = NIN_GREY
    ink, dim = (48, 48, 52), (110, 110, 116)
    canvas = Image.new("RGB", (640, 480), back)
    cover = Image.open(io.BytesIO(cover_png)).convert("RGBA")
    h = NIN_CARD_BOTTOM - NIN_CARD_TOP
    img = cover.resize((max(1, min(220, int(cover.width * h / cover.height))), h), Image.Resampling.LANCZOS)
    x, y = 40, NIN_CARD_TOP
    shadow = Image.new("L", (640, 480), 0)
    ImageDraw.Draw(shadow).rectangle((x + 4, y + 6, x + img.width + 4, y + h + 6), fill=100)
    canvas.paste((60, 60, 64), (0, 0), shadow.filter(ImageFilter.GaussianBlur(6)))
    shades = [_mix(back, (60, 60, 64), k / 8) for k in range(9)]
    canvas.paste(img.convert("RGB"), (x, y), img)
    draw = ImageDraw.Draw(canvas)
    tx = x + img.width + 28
    width = 600 - tx
    ty = y + 2
    for text_line in _wrap(draw, " ".join(title.split()), _font(26), width, 2):
        draw.text((tx, ty), text_line, font=_font(26), fill=ink)
        ty += 32
    if details:
        draw.text((tx, ty + 4), _wrap(draw, details, _font(17), width, 1)[0], font=_font(17), fill=dim)
    # text edges blend into the background: keep those shades exact, so a palette
    # fitted to the cover can't tint them
    shades += [_mix(back, c, k / 7) for c in (ink, dim) for k in range(8)]
    return fit_png(canvas, budget, shades)


def _mix(a, b, t: float) -> tuple[int, int, int]:
    return tuple(round(x + (y - x) * t) for x, y in zip(a, b))  # type: ignore[return-value]


def nintendont_screen(style: str, cover_png: bytes | None, budget: int, *, title: str = "", details: str = ""):
    """(png, side bar colour) of a GameCube channel's loading screen, or None for
    Nintendont's untouched screen."""
    from PIL import Image

    from .forwarder import SPLASH_BG, fit_png, splash_png

    if style == "black":
        return fit_png(Image.new("RGB", (640, 480), (0, 0, 0)), budget), (0, 0, 0)
    if style == "cover":
        if cover_png is None:
            raise ForwarderError("no cover art for the cover art loading screen")
        return splash_png(cover_png, budget, title=title, details=details), SPLASH_BG
    if cover_png is None:
        return None
    return nintendont_card_png(cover_png, budget, title=title, details=details), NIN_GREY


# --------------------------------------------------------------------------- GC disc banner
@dataclass
class GcBanner:
    rgba: bytes  # 96x32 RGBA
    name: str = ""
    company: str = ""
    full_name: str = ""
    full_company: str = ""
    description: str = ""


def rgb5a3_decode(data: bytes, w: int, h: int) -> bytes:
    out = bytearray(w * h * 4)
    i = 0
    for ty in range(0, h, 4):
        for tx in range(0, w, 4):
            for y in range(4):
                for x in range(4):
                    v = struct.unpack_from(">H", data, i)[0]
                    i += 2
                    if v & 0x8000:
                        r, g, b, a = (v >> 10) & 31, (v >> 5) & 31, v & 31, 255
                        r, g, b = r * 255 // 31, g * 255 // 31, b * 255 // 31
                    else:
                        a = ((v >> 12) & 7) * 255 // 7
                        r, g, b = ((v >> 8) & 15) * 17, ((v >> 4) & 15) * 17, (v & 15) * 17
                    px, py = tx + x, ty + y
                    if px < w and py < h:
                        o = (py * w + px) * 4
                        out[o : o + 4] = bytes((r, g, b, a))
    return bytes(out)


def rgb5a3_encode(rgba: bytes, w: int, h: int) -> bytes:
    out = bytearray()
    for ty in range(0, h, 4):
        for tx in range(0, w, 4):
            for y in range(4):
                for x in range(4):
                    px, py = tx + x, ty + y
                    if px < w and py < h:
                        r, g, b, a = rgba[(py * w + px) * 4 : (py * w + px) * 4 + 4]
                    else:
                        r = g = b = a = 0
                    if a >= 0xE0:
                        v = 0x8000 | ((r >> 3) << 10) | ((g >> 3) << 5) | (b >> 3)
                    else:
                        v = ((a >> 5) << 12) | ((r >> 4) << 8) | ((g >> 4) << 4) | (b >> 4)
                    out += struct.pack(">H", v)
    return bytes(out)


def read_gc_banner(game_path: Path) -> Optional[GcBanner]:
    """The GameCube disc's opening.bnr (BNR1/BNR2): 96x32 picture + names."""
    with open_disc(game_path) as d:
        gid, _t, plat, *_ = parse_header(d.read(0, 0x60))
        if plat != "gc":
            raise ForwarderError("not a GameCube game")
        try:
            files, _ = parse_fst(d.read, 0)
        except Exception:
            return None
        f = next((x for x in files if x.path.lower() == "opening.bnr"), None)
        if f is None or f.size < 0x1820 or f.size > MAX_GC_BANNER:  # size comes from the disc
            return None
        data = d.read(f.offset, f.size)
    if data[:3] != b"BNR":
        return None
    enc = "shift_jis" if gid[3:4] == "J" else "cp1252"

    def s(a: int, n: int) -> str:
        return data[a : a + n].split(b"\0")[0].decode(enc, "replace").strip()

    base = 0x1820
    return GcBanner(
        rgb5a3_decode(data[0x20:0x1820], 96, 32),
        s(base, 0x20),
        s(base + 0x20, 0x20),
        s(base + 0x40, 0x40),
        s(base + 0x80, 0x40),
        s(base + 0xC0, 0x80).replace("\n", " "),
    )


# --------------------------------------------------------------------------- Wii banner from template
def _imd5_unwrap(data: bytes) -> bytes:
    if data[:4] != b"IMD5":
        raise ForwarderError("banner part has no IMD5 header")
    body = data[0x20:]
    from libWiiPy.archive import lz77

    return lz77.decompress_lz77(body) if body[:4] == b"LZ77" else body


def _imd5_wrap(raw: bytes) -> bytes:
    comp = fast_lz77.compress(raw)  # libWiiPy's takes ~6 s per part
    return b"IMD5" + struct.pack(">I", len(comp)) + bytes(8) + hashlib.md5(comp).digest() + comp


def _u8_files(u8: bytes) -> dict[str, tuple[int, int]]:
    """name -> (offset, size) for every file in a U8 archive (names are unique here)."""
    root_off, hdr_size, data_off = struct.unpack(">III", u8[4:16])
    n = struct.unpack(">I", u8[root_off + 8 : root_off + 12])[0]
    strtab = root_off + n * 12
    out = {}
    for i in range(1, n):
        typ_name, off, size = struct.unpack(">III", u8[root_off + i * 12 : root_off + i * 12 + 12])
        if typ_name >> 24 == 0:
            no = strtab + (typ_name & 0xFFFFFF)
            name = u8[no : u8.index(b"\0", no)].decode()
            out[name] = (off, size)
    return out


def _u8_replace(u8: bytes, new: dict[str, bytes]) -> bytes:
    """Rebuild a flat U8 archive with some files replaced, keeping its node table,
    string table, file order and 32-byte data alignment exactly as they were."""
    root_off, hdr_size, data_off = struct.unpack(">III", u8[4:16])
    n = struct.unpack(">I", u8[root_off + 8 : root_off + 12])[0]
    strtab = root_off + n * 12
    head = bytearray(u8[:data_off])
    body = bytearray()
    for i in range(1, n):
        e = root_off + i * 12
        typ_name, off, size = struct.unpack(">III", u8[e : e + 12])
        if typ_name >> 24:
            continue
        no = strtab + (typ_name & 0xFFFFFF)
        name = u8[no : u8.index(b"\0", no)].decode()
        data = new.get(name, u8[off : off + size])
        if body:
            body += bytes((-(data_off + len(body))) % 32)
        struct.pack_into(">II", head, e + 4, data_off + len(body), len(data))
        body += data
    return bytes(head + body)


def _tpl_image(u8: bytearray, files: dict, name: str) -> tuple[int, int, int, int]:
    """(data offset in archive, width, height, format) of a TPL's first image."""
    off, _size = files[name]
    tbl = struct.unpack(">I", u8[off + 8 : off + 12])[0]
    ih = struct.unpack(">I", u8[off + tbl : off + tbl + 4])[0]
    h, w, fmt, doff = struct.unpack(">HHII", u8[off + ih : off + ih + 12])
    return off + doff, w, h, fmt


def _set_tpl(u8: bytearray, files: dict, name: str, img) -> None:
    doff, w, h, fmt = _tpl_image(u8, files, name)
    if fmt != 5:
        raise ForwarderError(f"{name}: unexpected texture format")
    rgba = img.convert("RGBA").resize((w, h)).tobytes()
    enc = rgb5a3_encode(rgba, w, h)
    u8[doff : doff + len(enc)] = enc


def _utf16(text: str, max_bytes: int) -> bytes:
    """``text`` as UTF-16-BE cut to at most ``max_bytes`` - by bytes, since a character
    outside the basic plane (emoji...) takes four, and never through the middle of one."""
    out = b""
    for ch in text:
        enc = ch.encode("utf-16-be", "replace")
        if len(out) + len(enc) > max_bytes:
            break
        out += enc
    return out


def _set_text(u8: bytearray, files: dict, layout: str, pane: str, text: str) -> None:
    """Write ``text`` into a txt1 pane's existing buffer (never grows the layout)."""
    off, size = files[layout]
    lyt = u8[off : off + size]
    _m, _b, _v, _sz, hsz, nsec = struct.unpack(">4sHHIHH", lyt[:16])
    p = hsz
    for _ in range(nsec):
        kind, ssz = struct.unpack(">4sI", lyt[p : p + 8])
        if kind == b"txt1" and lyt[p + 0x0C : p + 0x1C].split(b"\0")[0].decode() == pane:
            _len, maxlen = struct.unpack(">HH", lyt[p + 0x4C : p + 0x50])
            toff = struct.unpack(">I", lyt[p + 0x58 : p + 0x5C])[0]
            enc = _utf16(text, maxlen - 2) + b"\0\0"
            buf = enc + bytes(maxlen - len(enc))
            a = off + p + toff
            u8[a : a + maxlen] = buf
            struct.pack_into(">H", u8, off + p + 0x4C, len(enc))
            return
        p += ssz
    raise ForwarderError(f"text pane {pane} not found")


def _lyt_pane(u8: bytes | bytearray, files: dict, layout: str, pane: str) -> int:
    """Offset in the archive of a pane's section in a layout."""
    off, _size = files[layout]
    _m, _b, _v, _sz, hsz, nsec = struct.unpack(">4sHHIHH", u8[off : off + 16])
    p = off + hsz
    for _ in range(nsec):
        kind, ssz = struct.unpack(">4sI", u8[p : p + 8])
        if kind in (b"pan1", b"pic1", b"txt1") and u8[p + 0x0C : p + 0x1C].split(b"\0")[0].decode() == pane:
            return p
        p += ssz
    raise ForwarderError(f"pane {pane} not found")


def _set_pane_size(u8: bytearray, files: dict, layout: str, pane: str, w: float, h: float) -> None:
    struct.pack_into(">2f", u8, _lyt_pane(u8, files, layout, pane) + 0x44, w, h)


def _hide_pane(u8: bytearray, files: dict, layout: str, pane: str) -> None:
    u8[_lyt_pane(u8, files, layout, pane) + 8] &= 0xFE  # the "visible" flag


def _hold_alpha(u8: bytearray, files: dict, anim: str, pane: str, alpha: float = 255.0) -> int:
    """Make a pane's alpha animation keep ``alpha`` throughout (every key's value set in
    place). Returns how many keys were changed."""
    off, _size = files[anim]
    pai = off + struct.unpack(">H", u8[off + 0x0C : off + 0x0E])[0]  # header size
    n, eoff = struct.unpack(">HI", u8[pai + 0x0E : pai + 0x14])
    changed = 0
    for i in range(n):
        ent = pai + struct.unpack(">I", u8[pai + eoff + 4 * i : pai + eoff + 4 * i + 4])[0]
        if u8[ent : ent + 20].split(b"\0")[0].decode() != pane:
            continue
        for t in range(u8[ent + 20]):
            tag = ent + struct.unpack(">I", u8[ent + 24 + 4 * t : ent + 28 + 4 * t])[0]
            if u8[tag : tag + 4] != b"RLVC":
                continue
            for k in range(u8[tag + 4]):
                a = tag + struct.unpack(">I", u8[tag + 8 + 4 * k : tag + 12 + 4 * k])[0]
                target, kind = u8[a + 1], u8[a + 2]
                nkeys = struct.unpack(">H", u8[a + 4 : a + 6])[0]
                keys = a + struct.unpack(">I", u8[a + 8 : a + 12])[0]
                if target != 0x10 or kind != 2:  # pane alpha, hermite keys (frame, value, slope)
                    continue
                for q in range(nkeys):
                    struct.pack_into(">2f", u8, keys + 12 * q + 4, alpha, 0.0)
                    changed += 1
    return changed


def _new_tpl(tpl: bytes, img) -> bytes:
    """``tpl`` (one RGB5A3 image) with ``img`` in it, at ``img``'s size."""
    tbl = struct.unpack(">I", tpl[8:12])[0]
    ih = struct.unpack(">I", tpl[tbl : tbl + 4])[0]
    _h, _w, fmt, doff = struct.unpack(">HHII", tpl[ih : ih + 12])
    if fmt != 5:
        raise ForwarderError("unexpected texture format")
    w, h = img.size
    out = bytearray(tpl[:doff])
    struct.pack_into(">HH", out, ih, h, w)
    return bytes(out) + rgb5a3_encode(img.convert("RGBA").tobytes(), w, h)


def box_art(cover_png: bytes, w: int, h: int):
    """The box art for a ``w`` x ``h`` picture: the cover whole, in the middle, over a
    blurred and darkened copy of itself that fills the rest."""
    from PIL import Image, ImageEnhance, ImageFilter

    cover = Image.open(io.BytesIO(cover_png)).convert("RGB")
    s = max(w / cover.width, h / cover.height)
    fill = cover.resize((round(cover.width * s), round(cover.height * s)), Image.Resampling.LANCZOS)
    fill = fill.crop(
        ((fill.width - w) // 2, (fill.height - h) // 2, (fill.width - w) // 2 + w, (fill.height - h) // 2 + h)
    )
    fill = ImageEnhance.Brightness(fill.filter(ImageFilter.GaussianBlur(max(2, w // 24)))).enhance(0.45)
    s = h / cover.height
    front = cover.resize((max(1, round(cover.width * s)), h), Image.Resampling.LANCZOS)
    fill.paste(front, ((w - front.width) // 2, 0))
    return fill.convert("RGBA")


def _image_on_black(rgba_img, w: int, h: int):
    from PIL import Image

    canvas = Image.new("RGBA", (w, h), (0, 0, 0, 255))
    scale = min(w / rgba_img.width, h / rgba_img.height)
    img = rgba_img.resize(
        (max(1, round(rgba_img.width * scale)), max(1, round(rgba_img.height * scale))), Image.Resampling.LANCZOS
    )
    canvas.alpha_composite(img.convert("RGBA"), ((w - img.width) // 2, (h - img.height) // 2))
    return canvas


def build_gc_banner(
    title: str,
    banner: GcBanner | None,
    *,
    publisher: str = "",
    year: str = "",
    game_id: str = "",
    synopsis: str = "",
    cover_png: bytes | None = None,
    full_png: bytes | None = None,
    disc_png: bytes | None = None,
) -> bytes:
    """Channel banner (content 0) for a GameCube game. With ``cover_png`` (the box art) the
    banner shows it, 4:3, and the Wii Menu tile is the game's case and disc in 3D
    (:mod:`gctile`: the case from ``full_png``, GameTDB's full cover, the disc from
    ``disc_png``). Without it, both show the disc's own banner picture (else the
    template's own picture) in the template's sizes."""
    from PIL import Image

    tpl = bytearray(asset("gc_banner_template.bnr"))
    i = tpl.find(b"IMET")
    if i != 0x80:
        raise ForwarderError("banner template is not a channel banner")
    head, imet, body = tpl[:0x40], bytearray(tpl[0x40:0x640]), tpl[0x640:]
    files_outer = _u8_files(bytes(body))

    def part(name: str) -> bytes:
        o, n = files_outer[name]
        return bytes(body[o : o + n])

    pic = Image.frombytes("RGBA", (96, 32), banner.rgba) if banner is not None else None

    # --- banner.bin: picture + text slots
    raw = bytearray(_imd5_unwrap(part("banner.bin")))
    files = _u8_files(bytes(raw))
    if cover_png is not None:
        # the picture above the title, 4:3 instead of 128x48 (at the layout's 1.5x scale it
        # still ends above the title); its shadow is the same size
        for pane in ("HBPic", "HBPicSha"):
            _set_pane_size(raw, files, "banner.brlyt", pane, 128, 96)
        o, n = files["HBPic.tpl"]
        raw = bytearray(
            _u8_replace(bytes(raw), {"HBPic.tpl": _new_tpl(bytes(raw[o : o + n]), box_art(cover_png, 128, 96))})
        )
        files = _u8_files(bytes(raw))
    elif pic is not None:
        _set_tpl(raw, files, "HBPic.tpl", _image_on_black(pic, 128, 48))
    texts = {
        "T_name": title,
        "T_short_descript": "GameCube game · starts in Nintendont",
        "T_PF": "GameCube",
        "T_Coded_by": "Publisher",
        "T_coder": publisher,
        "T_Released": "Released:",
        "T_release_date": year,
        "T_versiontext": "Game ID:",
        "T_version": game_id,
        "T_long_descripti": synopsis,
    }
    for pane, text in texts.items():
        _set_text(raw, files, "banner.brlyt", pane, text)
    banner_raw = bytes(raw)

    # --- icon.bin: the Wii Menu tile
    if cover_png is not None:
        from .gctile import tile

        icon_raw = tile(cover_png, full_png, disc_png)
    else:
        icon_raw = _template_icon(part("icon.bin"), pic)

    # --- IMET: names, and the sizes of the parts unpacked
    name = _utf16(title, 80)
    for lang in range(10):
        a = 0x5C + lang * 84
        imet[a : a + 84] = name + bytes(84 - len(name))
    struct.pack_into(">II", imet, 0x4C, len(icon_raw), len(banner_raw))
    imet[0x5F0:0x600] = bytes(16)
    imet[0x5F0:0x600] = hashlib.md5(bytes(imet)).digest()
    parts = {"banner.bin": _imd5_wrap(banner_raw), "icon.bin": _imd5_wrap(icon_raw)}
    return bytes(head) + bytes(imet) + _u8_replace(bytes(body), parts)


def _template_icon(icon_bin: bytes, pic) -> bytes:
    """The template's tile (unpacked) with the disc's own banner picture (or its own) on it."""
    raw = bytearray(_imd5_unwrap(icon_bin))
    files = _u8_files(bytes(raw))
    # the template's tile fades between the picture and a "homebrew" logo: the logo goes
    # and the picture stays
    _hide_pane(raw, files, "icon.brlyt", "P_HBLogo")
    if not _hold_alpha(raw, files, "icon.brlan", "P_Iconpng"):
        raise ForwarderError("banner template: the tile's fade wasn't found")
    if pic is not None:
        _set_tpl(raw, files, "Iconpng.tpl", _image_on_black(pic, 128, 96))
    return bytes(raw)


# --------------------------------------------------------------------------- WAD
def make_gc_channel(
    game_path: Path,
    layout: DriveLayout | Path,
    out_dir: Path,
    *,
    title: str | None = None,
    publisher: str = "",
    year: str = "",
    synopsis: str = "",
    nintendont: bytes,
    cert_chain: bytes,
    channel_id: str | None = None,
    style: str = "original",
    cover_png: bytes | None = None,
    full_png: bytes | None = None,
    disc_png: bytes | None = None,
) -> ChannelInfo:
    """Build a channel for a GameCube game that is already on the drive at ``game_path``.

    ``cover_png`` is the game's box art, for the banner, the Wii Menu tile and the loading
    screen (``style``, see the module's docstring). ``full_png`` (the full cover: back,
    spine and front) and ``disc_png`` (the disc's label) make the tile's case and disc;
    without them the case has a plain spine and the tile shows no disc.

    ``channel_id``: the 4-character title ID to use (default: the usual 'G' + ID
    characters 2-4; ``channels.build_channel`` passes a unique registered one).

    ``nintendont`` is Nintendont's boot.dol (:func:`get_nintendont_dol`) and
    ``cert_chain`` Nintendo's certificate chain; nothing here touches the network.

    The banner comes from ReWii's template, not from the game, so the banner-brick
    list for Wii channels does not apply here."""
    layout = DriveLayout.of(layout)
    game_path, drive_root = Path(game_path), layout.root
    try:
        with open_disc(game_path) as d:
            gid, disc_title, plat, disc_no, _v = parse_header(d.read(0, 0x60))
    except DiscError as e:
        raise ForwarderError(f"{game_path.name} can't be read: {e}") from e
    if plat != "gc":
        raise ForwarderError("not a GameCube game")
    try:
        rel = "/" + game_path.resolve().relative_to(drive_root.resolve()).as_posix()
    except ValueError as e:
        raise ForwarderError("the game must be on the Wii's USB drive (put it there first)") from e
    if disc_no:
        raise ForwarderError(DISC2_MESSAGE)
    title = title or disc_title
    gb = read_gc_banner(game_path)
    if not publisher and gb:
        publisher = gb.full_company or gb.company
    if not synopsis and gb:
        synopsis = gb.description
    base_cfg = None
    p = layout.nintendont_cfg
    if p.is_file():
        base_cfg = p.read_bytes()
    gct = layout.codes / f"{gid}.gct"
    details = " · ".join(x for x in (publisher, year) if x)
    if style != "original" or cover_png is not None:
        try:
            slot = nintendont_room(nintendont)
        except ForwarderError:
            if style != "original":
                raise ForwarderError(
                    "this Nintendont's loading screen can't be changed: choose Loader default"
                ) from None
            slot = 0  # an unfamiliar Nintendont: keep its own screen
        screen = nintendont_screen(style, cover_png, slot, title=title, details=details) if slot else None
        if screen is not None:
            nintendont = set_nintendont_screen(nintendont, *screen, quiet=style != "original")
    dol = build_gc_dol(nintendont, rel, gid, base_cfg, f"/{layout.codes.name}/{gid}.gct" if gct.is_file() else None)
    banner = build_gc_banner(
        title,
        gb,
        publisher=publisher,
        year=year,
        game_id=gid,
        synopsis=synopsis,
        cover_png=cover_png,
        full_png=full_png,
        disc_png=disc_png,
    )
    chan = channel_id or default_channel_id(gid, "gc")
    wad = build_wad(
        banner, dol, gid, cert_chain=cert_chain, channel_id=chan, ios=IOS58, access_rights=TMD_ACCESS_AHB_DVD
    )
    out = save_channel(wad, out_dir, title, chan, gid)
    return ChannelInfo(gid, title, chan, style, out, len(wad))
