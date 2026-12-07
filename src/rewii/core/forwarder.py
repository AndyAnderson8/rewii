"""Game channels ("forwarder" WADs): put a game on the Wii Menu.

The channel is self-contained: it carries its own copy of Configurable USB Loader
(CFG, GPLv2, by oggzee) built in "direct start" mode, with the game ID patched in.
When the channel is opened it boots straight into the game from the USB drive.
It needs no loader installed on the drive, only a cIOS (d2x, slot 249).

Loading screen styles (Settings.forwarder_style):
  * ``cover``   - a loading screen with the cover art and the title (see splash_png),
                  in full colour, in a section of its own that CFG is pointed at
                  (see SPLASH_ADDR), with a 16:9 copy for a widescreen Wii; CFG prints
                  nothing over it but errors (see patch_intro)
  * ``black``   - a plain black screen until the game starts
                  (``intro=0`` is passed to CFG through the DOL's argv area)
  * ``original`` - CFG's own start-up screen, untouched (what CRAP/WiiGSC channels show)

Replaces CRAP / WiiGSC.
"""

from __future__ import annotations

import hashlib
import io
import os
import re
import struct
import time
from dataclasses import dataclass
from importlib import resources
from pathlib import Path, PurePosixPath
from typing import BinaryIO, Optional
from collections.abc import Sequence

from .disc import DiscError, aes_cbc_decrypt, aes_cbc_encrypt, common_key, open_disc, parse_header, read_wii_file
from .errors import ReWiiError
from .fileops import align, part_path
from .ids import id_in_brackets
from .layout import safe_name

STYLES = ("cover", "black", "original")

#: Why ReWii refuses a channel (one wording everywhere: the Games list, channel building)
BRICK_MESSAGE = "{} is known to brick the Wii Menu as a channel, so ReWii won't make one"
DISC2_MESSAGE = "make the channel for disc 1 (Nintendont switches to disc 2 by itself)"

# Games whose banners brick the Wii Menu when installed as a channel
# (wii.hacks.guide/wiigsc). Matched on the first 3 characters of the game ID.
BANNER_BRICK_IDS = {
    "SSQ": "Mario Party 9",
    "SBL": "A Boy and His Blob",
}

# CFG's built-in intro4 splash (640x480 PNG) inside ConfUsbLoader*.dol. It is found by
# its dimensions and exact byte length, so a different DOL fails with an error instead of
# being patched in the wrong place.
_SPLASH_LEN = 32080

#: Where the "cover" style's picture goes. CFG's own slot is too small for a full-colour
#: picture (and its PNG decoder refuses palette PNGs), so the picture gets a DOL section
#: of its own here, and CFG's code is pointed at it (:func:`patch_intro`). This is the
#: 512 KB CFG leaves unused between its heap (0x80004000-0x80A00000, ``mem_init`` in
#: mem.c) and its code (0x80A80000). CFG draws the picture first thing, before it loads
#: anything else, and the NAND loader that starts the channel runs at 0x81330000.
SPLASH_ADDR = 0x80A00000
SPLASH_MAX = 0x80000
#: The few instructions that pick the 4:3 or the 16:9 picture (:func:`patch_intro`), in a
#: code section of their own at the end of that gap; the pictures go before them.
SPLASH_CODE = SPLASH_ADDR + SPLASH_MAX - 0x40
#: On a Wii set to 16:9, CFG shows its 640 pixel wide picture across 678 of the TV's 720
#: (``Video_SetMode`` in video.c), and the TV spreads those over a screen a third wider
#: than a 4:3 one. A 4:3 picture keeps its shape squeezed to this width.
SPLASH_WIDE_WIDTH = round(640 * 640 / 678 * 3 / 4)

# Ticket / TMD layout used when building and checking channels
TIK_KEY_INDEX = 0x1F1  # which common key encrypts the title key: 0 common, 1 Korean, 2 vWii
TIK_FAKESIGN_PAD = 0x1F2  # unused bytes after it: brute-forced for the fakesign
TMD_FAKESIGN_PAD = 0x1D4  # unused bytes in the TMD header
MAX_BANNER_SIZE = 16 * 1024 * 1024
MAX_TMD_BYTES = 1024 * 1024


class ForwarderError(ReWiiError):
    pass


class BannerBrickRisk(ForwarderError):
    pass


def asset(name: str) -> bytes:
    return resources.files("rewii.assets.forwarder").joinpath(name).read_bytes()


#: First letters a game channel's title ID may start with, in order of preference.
#: The first is the usual convention ('U' + ID chars 2-4 for Wii games, as CRAP did);
#: the others are used only when that ID already belongs to another game. None of them
#: is a letter Nintendo uses for channels (H system, W WiiWare, C/E/F/J/L/M/N/P/Q/X
#: Virtual Console, R/S disc channels), and the Wii and GameCube sets don't overlap.
WII_PREFIXES = ("U", "V", "Y", "Z")
GC_PREFIXES = ("G", "K", "O", "T")


def default_channel_id(game_id: str, platform: str = "wii") -> str:
    """The usual title ID of a game's channel: 'U' (Wii) or 'G' (GameCube) + the game
    ID's 2nd-4th characters. Games that share those characters would clash, so channels
    built through :func:`rewii.core.channels.build_channel` get a registered, unique ID
    instead (see :class:`rewii.core.channels.ChannelIdRegistry`)."""
    return (GC_PREFIXES if platform == "gc" else WII_PREFIXES)[0] + game_id[1:4].upper()


def brick_risk(game_id: str) -> Optional[str]:
    return BANNER_BRICK_IDS.get(game_id[:3].upper())


# --------------------------------------------------------------------------- DOL patching
def _dol_sections(dol: bytes | bytearray) -> list[tuple[int, int, int]]:
    offs = struct.unpack(">18I", dol[0:0x48])
    addrs = struct.unpack(">18I", dol[0x48:0x90])
    sizes = struct.unpack(">18I", dol[0x90:0xD8])
    return [(offs[i], addrs[i], sizes[i]) for i in range(18)]


def _dol_file_offset(dol: bytes | bytearray, addr: int) -> int:
    for off, a, s in _dol_sections(dol):
        if s and a <= addr < a + s:
            return off + addr - a
    raise ForwarderError("address not in DOL")


def patch_game_id(dol: bytearray, game_id: str) -> None:
    hits = [m.start() for m in re.finditer(b"#GAMEID", dol)]
    if len(hits) != 1:
        raise ForwarderError(f"expected one #GAMEID placeholder in the loader, found {len(hits)}")
    # keep the '#', overwrite the 6 ID bytes (CFG compares "#GAMEID" then uses buf+1)
    dol[hits[0] + 1 : hits[0] + 7] = game_id.encode("ascii")


def _add_section(d: bytearray, addr: int, blob: bytes, *, code: bool = False) -> None:
    """Append ``blob`` to the DOL as a new data (or ``code``) section loaded at ``addr``."""
    secs = _dol_sections(d)
    free = next((i for i in (range(7) if code else range(7, 18)) if secs[i][2] == 0), None)
    if free is None:
        raise ForwarderError("no free DOL section")
    blob += bytes((-len(blob)) % 32)
    file_off = (len(d) + 0x1F) & ~0x1F
    d += bytes(file_off - len(d)) + blob
    struct.pack_into(">I", d, free * 4, file_off)
    struct.pack_into(">I", d, 0x48 + free * 4, addr)
    struct.pack_into(">I", d, 0x90 + free * 4, len(blob))


def add_argv(dol: bytes, args: Sequence[str | bytes]) -> bytes:
    """Give a libogc DOL a command line, the way the Homebrew Channel does.

    libogc's crt0 has a ``__argv`` struct right after the entry branch, flagged by
    the magic "_arg". We store the argument strings in a new data section placed
    after the program's BSS and point the struct at it; libogc's __CheckARGV then
    moves them into the heap at startup.
    """
    d = bytearray(dol)
    entry = struct.unpack(">I", d[0xE0:0xE4])[0]
    e_off = _dol_file_offset(d, entry)
    if d[e_off + 4 : e_off + 8] != b"_arg":
        raise ForwarderError("loader has no argv support")
    secs = _dol_sections(d)
    bss_addr, bss_size = struct.unpack(">II", d[0xD8:0xE0])
    end = max([a + s for _o, a, s in secs if s] + [bss_addr + bss_size])
    addr = (end + 0x1F) & ~0x1F
    cmd = b"".join((a if isinstance(a, bytes) else a.encode("utf-8")) + b"\0" for a in args)
    _add_section(d, addr, cmd + bytes(0x100))  # with room for argv pointers
    # struct __argv { argvMagic, commandLine, length, argc, argv, endARGV }
    struct.pack_into(">III", d, e_off + 8, 0x5F617267, addr, len(cmd))
    return bytes(d)


def read_argv_raw(dol: bytes) -> bytes:
    """The raw command-line buffer injected by add_argv (b"" if none)."""
    entry = struct.unpack(">I", dol[0xE0:0xE4])[0]
    e_off = _dol_file_offset(dol, entry)
    magic, addr, length = struct.unpack(">III", dol[e_off + 8 : e_off + 20])
    if magic != 0x5F617267:
        return b""
    off = _dol_file_offset(dol, addr)
    return dol[off : off + length]


def read_argv(dol: bytes) -> list[str]:
    """Inverse of add_argv for text arguments (for verification)."""
    return [a.decode() for a in read_argv_raw(dol).split(b"\0")[:-1]]


def _png_end(dol: bytes, o: int) -> int:
    """Offset just past the IEND chunk of the PNG starting at ``o``."""
    p = o + 8
    while p + 8 <= len(dol):
        ln, typ = struct.unpack(">I4s", dol[p : p + 8])
        p += 12 + ln
        if typ == b"IEND":
            break
    return p


def _pngs_640x480(dol: bytes) -> list[tuple[int, int]]:
    """(start, end) of every 640x480 PNG embedded in the loader."""
    out = []
    for m in re.finditer(rb"\x89PNG\r\n\x1a\n", dol):
        o = m.start()
        if struct.unpack(">II", dol[o + 16 : o + 24]) == (640, 480):
            out.append((o, _png_end(dol, o)))
    return out


def _find_splash(dol: bytes | bytearray) -> int:
    """File offset of CFG's intro splash PNG (the 640x480 PNG of the known size)."""
    for o, end in _pngs_640x480(bytes(dol)):
        if end - o == _SPLASH_LEN:
            return o
    raise ForwarderError("could not find the loader's splash image")


def _file_to_addr(dol: bytes | bytearray, off: int) -> int:
    for o, a, s in _dol_sections(dol):
        if s and o <= off < o + s:
            return a + off - o
    raise ForwarderError("offset not in DOL")


def _intro_refs(dol: bytes | bytearray, addr: int) -> list[int]:
    """File offsets of the ``lis rX,hi`` / ``addi rX,rX,lo`` pairs in the code that load
    ``addr``."""
    hits = []
    for off, _a, size in _dol_sections(dol)[:7]:  # the text sections
        for i in range(off, off + size - 4, 4):
            w1, w2 = struct.unpack_from(">II", dol, i)
            rd = (w1 >> 21) & 31
            if w1 >> 26 != 15 or (w1 >> 16) & 31 or w2 >> 26 != 14 or (w2 >> 21) & 31 != rd or (w2 >> 16) & 31 != rd:
                continue
            lo = w2 & 0xFFFF
            if ((w1 & 0xFFFF) << 16) + (lo - 0x10000 if lo & 0x8000 else lo) & 0xFFFFFFFF == addr:
                hits.append(i)
    return hits


def _ppc(op: int, rd: int, ra: int, imm: int) -> int:
    """A PowerPC D-form instruction (``addi``, ``lis``, ``lwz``...)."""
    return (op << 26) | (rd << 21) | (ra << 16) | (imm & 0xFFFF)


def _ha(addr: int) -> int:
    """The high half for a ``lis`` that an ``addi``/``lwz`` with the low half completes."""
    return ((addr + 0x8000) >> 16) & 0xFFFF


def _branch(src: int, dst: int, link: bool = False) -> int:
    return 0x48000000 | ((dst - src) & 0x03FFFFFC) | int(link)


_NOP = 0x60000000
_LI_R0_1 = 0x38000001
#: ``lwz r0,16(r3)`` / ``cmpwi cr7,r0,3`` and ``lwz r0,12(r3)`` / ``cmpwi cr7,r0,1``:
#: the month and day of a ``struct tm``, compared with April and 1
_APRIL = (0x80030010, 0x2F800003)
_FIRST = (0x8003000C, 0x2F800001)


def _video_wide_addr(dol: bytes | bytearray) -> int:
    """Where CFG keeps the Wii's 16:9 setting: ``video_wide = CONF_GetAspectRatio()`` in
    ``Video_SetMode``, stored just before the ``li rX,678`` that widens the picture."""
    found = set()
    for off, _a, size in _dol_sections(dol)[:7]:
        for i in range(off, off + size - 4, 4):
            w = struct.unpack_from(">I", dol, i)[0]
            if w & 0xFC1FFFFF != 0x380002A6:  # li rX,678
                continue
            for j in range(i - 4, max(off, i - 48), -4):
                lis, stw = struct.unpack_from(">II", dol, j - 8)[0], struct.unpack_from(">I", dol, j)[0]
                base = (stw >> 16) & 31
                # bl CONF_GetAspectRatio; lis rB,hi; (one more); stw r3,lo(rB)
                if stw >> 21 == (36 << 5) | 3 and lis >> 16 == (15 << 10) | (base << 5):
                    if struct.unpack_from(">I", dol, j - 12)[0] >> 26 == 18:
                        lo = stw & 0xFFFF
                        found.add(((lis & 0xFFFF) << 16) + (lo - 0x10000 if lo & 0x8000 else lo) & 0xFFFFFFFF)
                    break
    if len(found) != 1:
        raise ForwarderError("the loader's widescreen setting wasn't recognised")
    return found.pop()


def patch_intro(dol: bytearray, narrow: int, wide: int) -> None:
    """Point CFG's start-up picture at ours, and have it draw the picture with ``intro=0``.

    ``Gui_DrawIntro`` (gui.c) loads the picture's address in one place, as a ``lis r3`` /
    ``addi r3`` pair. The ``addi`` becomes a call to a few instructions of our own (at
    :data:`SPLASH_CODE`) that give it ``narrow``, or ``wide`` on a Wii set to 16:9: CFG
    stretches whatever it is given over the whole screen.

    With ``intro=0`` CFG leaves its console off, so it prints nothing over the picture
    (its version, the IOS it loads, then the game's details) but errors. That setting
    also makes ``Gui_DrawIntro`` return before it draws anything: that return is taken
    out. And on 1 April CFG draws a joke picture over the middle of the screen: never.

    Anything else than exactly one place for each patch (a different DOL) is an error
    rather than a guess."""
    hits = _intro_refs(dol, _file_to_addr(dol, _find_splash(dol)))
    if len(hits) != 1:
        raise ForwarderError(f"expected one reference to the loader's start-up picture, found {len(hits)}")
    i = hits[0]
    # ...; li r0,1; lis r9,hi; stw r0,lo(r9) (__console_disable = 1); b <return>; bl VIDEO_WaitVSync; lis r3
    (ret,) = struct.unpack_from(">I", dol, i - 8)
    if ret & 0xFC000003 != 0x48000000 or ret & 0x02000000 or struct.unpack_from(">I", dol, i - 20)[0] != _LI_R0_1:
        raise ForwarderError("the loader's start-up code wasn't recognised")
    fool = [j for j in range(i, i + 0x100, 4) if struct.unpack_from(">5I", dol, j)[::3] == (_APRIL[0], _FIRST[0])]
    if len(fool) != 1 or struct.unpack_from(">I", dol, fool[0] + 4)[0] != _APRIL[1]:
        raise ForwarderError("the loader's start-up code wasn't recognised")
    bne = struct.unpack_from(">I", dol, fool[0] + 8)[0]
    if bne >> 26 != 16 or bne & 3:
        raise ForwarderError("the loader's start-up code wasn't recognised")
    jump = bne & 0xFFFC
    jump -= 0x10000 if jump & 0x8000 else 0

    flag = _video_wide_addr(dol)
    code = [
        _ppc(15, 3, 0, _ha(flag)),  # lis r3,video_wide@ha
        _ppc(32, 3, 3, flag),  # lwz r3,video_wide@l(r3)
        0x2C030000,  # cmpwi r3,0
        _ppc(15, 3, 0, _ha(narrow)),
        _ppc(14, 3, 3, narrow),
        0x4D820020,  # beqlr: 4:3
        _ppc(15, 3, 0, _ha(wide)),
        _ppc(14, 3, 3, wide),
        0x4E800020,  # blr
    ]
    at = _file_to_addr(dol, i + 4)
    struct.pack_into(">I", dol, i + 4, _branch(at, SPLASH_CODE, link=True))
    struct.pack_into(">I", dol, i - 8, _NOP)
    struct.pack_into(">I", dol, fool[0] + 8, _branch(0, jump))
    _add_section(dol, SPLASH_CODE, struct.pack(f">{len(code)}I", *code), code=True)


def _black_png() -> bytes:
    """A black 640x480 PNG the loader can read: full colour, because its PNG decoder (PNGU)
    refuses palette images (and then shows whatever was in memory)."""
    from PIL import Image

    buf = io.BytesIO()
    Image.new("RGB", (640, 480), (0, 0, 0)).save(buf, "PNG", optimize=True)
    return buf.getvalue()


def blank_backgrounds(dol: bytearray, splash: int) -> int:
    """Replace CFG's other built-in 640x480 backgrounds with black. Returns count."""
    n = 0
    black = _black_png()
    for o, end in _pngs_640x480(bytes(dol)):
        if o != splash and end - o >= len(black):
            dol[o:end] = black + bytes(end - o - len(black))
            n += 1
    return n


SPLASH_BG = (16, 20, 26)  # the screen's background: near-black, a little blue
#: The cover's height on the loading screen (of 480)
SPLASH_COVER_HEIGHT = 300
SPLASH_TEXT = (236, 238, 242)
SPLASH_DIM = (140, 148, 160)
SPLASH_LINE = (60, 68, 80)


def _font(size: int):
    """Pillow's built-in scalable font (no font file to ship); its tiny bitmap font if
    FreeType isn't there."""
    from PIL import ImageFont

    try:
        return ImageFont.load_default(size=size)
    except (OSError, TypeError, AttributeError):
        return ImageFont.load_default()


def _wrap(draw, text: str, font, width: int, max_lines: int) -> list[str]:
    """``text`` broken into lines no wider than ``width`` px; the last one cut with "…"."""
    lines: list[str] = []
    for word in text.split():
        if lines and draw.textlength(f"{lines[-1]} {word}", font=font) <= width:
            lines[-1] += f" {word}"
        else:
            lines.append(word)
    if len(lines) > max_lines:
        lines = lines[:max_lines]
        while lines[-1] and draw.textlength(lines[-1] + "…", font=font) > width:
            lines[-1] = lines[-1][:-1]
        lines[-1] = lines[-1].rstrip() + "…"
    return lines


def fit_png(canvas, budget: int, keep: Sequence[tuple[int, int, int]] = ()) -> bytes:
    """``canvas`` as a full-colour PNG (the Wii loaders' PNG decoders refuse palette
    PNGs) of at most ``budget`` bytes: as it is if it fits, else with fewer colours (still
    saved as full colour, which compresses better). The colours in ``keep`` (a background,
    text shades) stay exact."""
    from PIL import Image

    def save(img) -> bytes:
        buf = io.BytesIO()
        img.save(buf, "PNG", optimize=True)
        return buf.getvalue()

    data = save(canvas)
    for colors in (192, 96, 48, 24, 12):
        if len(data) <= budget:
            return data
        fixed = list(dict.fromkeys(keep))[:64]
        q = canvas.quantize(colors=colors, method=Image.Quantize.MAXCOVERAGE, dither=Image.Dither.NONE)
        pal = (q.getpalette() or [])[: 3 * colors] + [v for c in fixed for v in c]
        pal_img = Image.new("P", (1, 1))
        pal_img.putpalette(pal + [0] * (768 - len(pal)))
        data = save(canvas.quantize(palette=pal_img, dither=Image.Dither.NONE).convert("RGB"))
    if len(data) <= budget:
        return data
    raise ForwarderError("cover image too big to embed")


def _splash(cover_png: bytes | None, title: str, details: str, scale: int):
    """The loading screen drawn at ``scale`` times 640x480 (drawn big and then made
    smaller, the text and the cover's edges come out sharper)."""
    from PIL import Image, ImageDraw

    cover = Image.open(io.BytesIO(cover_png)).convert("RGBA") if cover_png else None
    back = SPLASH_BG if title else (0, 0, 0)
    s = scale
    canvas = Image.new("RGB", (640 * s, 480 * s), back)
    text_x, top, bottom = 48, 90, 390  # the text's band without a cover
    if cover is not None:
        height = SPLASH_COVER_HEIGHT if title else 400
        width = max(1, round(cover.width * height / cover.height))
        img = cover.resize((width * s, height * s), Image.Resampling.LANCZOS)
        img = Image.alpha_composite(Image.new("RGBA", img.size, (*back, 255)), img).convert("RGB")
        x = 48 if title else (640 - width) // 2
        top = (480 - height) // 2  # in the middle of the screen
        canvas.paste(img, (x * s, top * s))
        text_x, bottom = x + width + 36, top + height
    if title:
        draw = ImageDraw.Draw(canvas)
        width = (640 - 40 - text_x) * s
        big, small = _font(30 * s), _font(18 * s)
        y = top - 4  # the title starts level with the top of the cover
        for line in _wrap(draw, title, big, width, 4):
            draw.text((text_x * s, y * s), line, font=big, fill=SPLASH_TEXT)
            y += 38
        if details:
            line = _wrap(draw, details, small, width, 1)[0]
            draw.text((text_x * s, (y + 4) * s), line, font=small, fill=SPLASH_DIM)
        # "Loading…" on the line that ends level with the bottom of the cover
        draw.text((text_x * s, (bottom - 26) * s), "Loading…", font=small, fill=SPLASH_DIM)
        draw.line([(text_x * s, (bottom - 1) * s), ((640 - 40) * s, (bottom - 1) * s)], fill=SPLASH_LINE, width=2 * s)
    return canvas, back


def splash_images(cover_png: bytes | None, *, title: str = "", details: str = ""):
    """The 4:3 and 16:9 pictures of :func:`splash_pngs`, and their background colour."""
    from PIL import Image

    big, back = _splash(cover_png, " ".join(title.split()), details, 2)
    wide = Image.new("RGB", (640, 480), back)
    wide.paste(big.resize((SPLASH_WIDE_WIDTH, 480), Image.Resampling.LANCZOS), ((640 - SPLASH_WIDE_WIDTH) // 2, 0))
    return big.resize((640, 480), Image.Resampling.LANCZOS), wide, back


def splash_pngs(cover_png: bytes | None, *, title: str = "", details: str = "") -> tuple[bytes, bytes]:
    """The "cover" loading screen as full-colour 640x480 PNGs (CFG's PNG decoder refuses
    palette PNGs): one for a 4:3 TV, and the same squeezed into the middle
    :data:`SPLASH_WIDE_WIDTH` pixels for a Wii set to 16:9.

    Laid out like a game's loading screen, in the middle of the screen: the cover art on
    the left; the game's title, ``details`` (publisher and year) and "Loading…" on the
    right. It is a still picture (the loader shows it while it starts the game), so it
    has no progress bar that could only ever look stuck. Without a title, the cover is
    shown on its own, centred. Every cover gets the same size
    (:data:`SPLASH_COVER_HEIGHT`), so all channels look alike."""
    narrow, wide, _back = splash_images(cover_png, title=title, details=details)
    return fit_png(narrow, 1 << 30), fit_png(wide, 1 << 30)


def splash_png(cover_png: bytes | None, budget: int = SPLASH_MAX, *, title: str = "", details: str = "") -> bytes:
    """The 4:3 loading screen of :func:`splash_pngs`, at most ``budget`` bytes (with
    fewer colours if it has to be: the background and the text's shades stay exact)."""
    narrow, _wide, back = splash_images(cover_png, title=title, details=details)
    shades = [
        tuple(round(b + (i - b) * k / 7) for b, i in zip(back, ink))
        for ink in (SPLASH_TEXT, SPLASH_DIM, SPLASH_LINE)
        for k in range(8)
    ]
    return fit_png(narrow, budget, shades)  # type: ignore[arg-type]


def build_loader_dol(
    game_id: str,
    fat: bool = True,
    style: str = "cover",
    cover_png: bytes | None = None,
    title: str = "",
    details: str = "",
) -> bytes:
    if style not in STYLES:
        raise ForwarderError(f"style must be one of {STYLES}")
    dol = bytearray(asset("ConfUsbLoaderFat.dol" if fat else "ConfUsbLoader.dol"))
    patch_game_id(dol, game_id)
    fix_usb_reads(dol)
    if style == "cover":
        blank_backgrounds(dol, _find_splash(dol))  # first: it would blank the new picture too
        narrow, wide = splash_pngs(cover_png, title=title, details=details)
        narrow = _pad(narrow, 32)
        if len(narrow) + len(wide) > SPLASH_CODE - SPLASH_ADDR:  # 640x480 pictures can't really get this big
            raise ForwarderError("cover image too big to embed")
        patch_intro(dol, SPLASH_ADDR, SPLASH_ADDR + len(narrow))
        _add_section(dol, SPLASH_ADDR, narrow + wide)
    elif style == "black":
        blank_backgrounds(dol, _find_splash(bytes(dol)))
    return add_argv(bytes(dol), loader_args(fat, style))


_WUSB = 0x57555342  # "WUSB": libogc's DEVICE_TYPE_WII_USB, first word of a DISC_INTERFACE
_NOP = 0x60000000


def _ret_gt_zero(dol: bytes | bytearray, at: int) -> Optional[tuple[int, int, int, int]]:
    """In the function at file offset ``at``: the file offsets of ``srawi rT,rS,31``,
    ``subf rT,rS,rT`` and ``srwi r3,rT,31`` (GCC's ``return ret > 0;``, other
    instructions may sit between them), and rS. None if they aren't there."""
    words = [struct.unpack_from(">I", dol, at + 4 * i)[0] for i in range(48)]
    for i, w in enumerate(words):
        if w == 0x4E800020:  # blr: the end of the function
            return None
        if w >> 26 != 31 or (w >> 1) & 0x3FF != 824 or (w >> 11) & 31 != 31:  # srawi rT,rS,31
            continue
        rs, rt = (w >> 21) & 31, (w >> 16) & 31
        subf = (31 << 26) | (rt << 21) | (rs << 16) | (rt << 11) | (40 << 1)
        srwi = (21 << 26) | (rt << 21) | (3 << 16) | (1 << 11) | (31 << 6) | (31 << 1)
        try:
            j = words.index(subf, i + 1)
            k = words.index(srwi, j + 1)
        except ValueError:
            return None
        # rS must still hold the result where the subf was (the read function restores
        # registers with lmw right after it)
        return at + 4 * i, at + 4 * j, at + 4 * k, rs
    return None


def fix_usb_reads(dol: bytearray) -> None:
    """Make the loader's USB driver understand d2x cIOS.

    The loader's FAT driver (``__io_usb_ReadSectors`` and ``__io_usb_WriteSectors`` in
    usbstorage.c) counts a sector read or write as done when the cIOS returns more than
    0, which is what Hermes' cIOS 222 returns. d2x cIOS returns 0 when it worked and 1
    when it didn't (``ret = !USBStorage_Read_Sectors(...)`` in its ehci module). So on
    d2x every read looked failed: the loader found the drive's partition (that code
    checks ``ret < 0``) but couldn't mount it, and stopped with "Invalid partition:
    'FAT1'". Both now check ``ret == 0``."""
    found = []
    pat = struct.pack(">II", _WUSB, 0x203)  # the read-write interface (CANREAD | CANWRITE | WII_USB)
    i = dol.find(pat)
    while i >= 0:
        if i % 4 == 0:
            _st, _ins, read, write = struct.unpack_from(">4I", dol, i + 8)
            found += [read, write]
        i = dol.find(pat, i + 4)
    patched = 0
    for addr in dict.fromkeys(found):
        try:
            at = _dol_file_offset(dol, addr)
        except ForwarderError:
            continue
        hit = _ret_gt_zero(dol, at)
        if hit is None:
            continue
        a, b, c, rs = hit
        struct.pack_into(">I", dol, a, (31 << 26) | (rs << 21) | (3 << 16) | (26 << 1))  # cntlzw r3,rS
        struct.pack_into(
            ">I", dol, b, (21 << 26) | (3 << 21) | (3 << 16) | (27 << 11) | (5 << 6) | (31 << 1)
        )  # srwi r3,r3,5
        struct.pack_into(">I", dol, c, _NOP)
        patched += 1
    if patched != 2:
        raise ForwarderError(f"the loader's USB driver wasn't recognised ({patched} of 2 checks found)")


#: The cIOS the loader runs the game with: d2x in slot 249, as wii.hacks.guide installs it.
LOADER_IOS = "249"


def loader_args(fat: bool, style: str) -> list[str]:
    """The settings the loader is started with (CFG reads ``name=value`` arguments before
    it loads an IOS). Without ``ios`` the FAT build (CFG's "-222" build) would ask for
    Hermes' cIOS 222, which a Wii set up with today's guide doesn't have: on a real Wii
    the channel then stops with "Custom IOS 222 could not be loaded"."""
    args = ["rewii", f"ios={LOADER_IOS}", "partition=FAT1" if fat else "partition=WBFS1"]
    if style != "original":  # "cover" draws its picture all the same (see patch_intro)
        args.append("intro=0")
    return args


# --------------------------------------------------------------------------- WAD building
def _pad(b: bytes, a: int) -> bytes:
    return b + bytes(align(len(b), a) - len(b))


def fakesign(blob: bytes, brute_off: int) -> bytes:
    """Zero the RSA signature and brute-force 2 bytes until SHA1(body) starts with 00.

    ``brute_off`` must point at bytes nothing reads (``TIK_FAKESIGN_PAD`` /
    ``TMD_FAKESIGN_PAD``): whatever value makes the hash fit is left there."""
    b = bytearray(blob)
    b[4:0x104] = bytes(0x100)
    for v in range(0x10000):
        b[brute_off : brute_off + 2] = struct.pack(">H", v)
        if hashlib.sha1(b[0x140:]).digest()[0] == 0:
            return bytes(b)
    raise ForwarderError("fakesign failed")


@dataclass
class ChannelInfo:
    game_id: str
    title: str
    channel_id: str
    style: str
    path: Path
    size: int


def build_wad(
    banner: bytes,
    dol: bytes,
    game_id: str,
    *,
    cert_chain: bytes,
    channel_id: str | None = None,
    ios: int | None = None,
    access_rights: int | None = None,
    title_version: int | None = None,
) -> bytes:
    """Build a fakesigned channel WAD: content 0 ``banner``, content 1 ``dol``,
    content 2 the NAND loader that boots it. Nothing here touches the network:
    ``cert_chain`` is Nintendo's certificate chain (:func:`rewii.core.nus.cert_chain`).

    Used for both kinds of channel. ``channel_id`` defaults to the Wii forwarder
    ID for ``game_id``; ``ios`` and ``access_rights`` override the TMD template's
    values (GameCube channels need IOS58 and AHB access for Nintendont).
    ``title_version`` sets the channel's version, which the Wii compares when a
    newer WAD of the same channel is installed."""
    ck = common_key(0)
    # a disc's opening.bnr has IMET at 0x40, a channel banner (with build header) at 0x80
    if b"IMET" not in (banner[0x40:0x44], banner[0x80:0x84]):
        raise ForwarderError("game banner has an unexpected format")
    nand = asset("nand_loader.app")
    contents = [banner, dol, nand]
    chan_id = channel_id or default_channel_id(game_id)
    if not re.fullmatch(r"[A-Z0-9]{4}", chan_id):
        raise ForwarderError(f"invalid channel ID {chan_id!r}")
    tid = struct.pack(">I", 0x00010001) + chan_id.encode("ascii")

    tik = bytearray(asset("ticket_template.tik"))
    tik[0x1DC:0x1E4] = tid
    # The contents are encrypted with a title key wrapped by the normal common key,
    # so the ticket must say so. (The template, like CRAP's tickets, has a leftover
    # brute-force value here, and brute-forcing this byte again would point about a
    # third of all channels at the Korean or vWii key.)
    tik[TIK_KEY_INDEX] = 0
    tkey = aes_cbc_decrypt(ck, tid + bytes(8), bytes(tik[0x1BF:0x1CF]))
    tik_signed = fakesign(bytes(tik), TIK_FAKESIGN_PAD)

    tmd = bytearray(asset("tmd_template.tmd"))
    if ios is not None:
        struct.pack_into(">Q", tmd, 0x184, ios)
    tmd[0x18C:0x194] = tid
    if access_rights is not None:
        struct.pack_into(">I", tmd, 0x1D8, access_rights)
    if title_version is not None:
        if not 0 <= title_version <= 0xFFFF:
            raise ForwarderError(f"invalid title version {title_version}")
        struct.pack_into(">H", tmd, 0x1DC, title_version)
    if struct.unpack(">H", tmd[0x1DE:0x1E0])[0] != len(contents):
        raise ForwarderError("TMD template has unexpected content count")
    for i, data in enumerate(contents):
        rec = 0x1E4 + 36 * i
        tmd[rec + 8 : rec + 16] = struct.pack(">Q", len(data))
        tmd[rec + 16 : rec + 36] = hashlib.sha1(data).digest()
    tmd_signed = fakesign(bytes(tmd), TMD_FAKESIGN_PAD)

    cert = cert_chain
    trailer = _pad(b"CMiiUT" + str(int(time.time())).encode(), 0x40)
    enc = []
    for i, data in enumerate(contents):
        iv = struct.pack(">H", i) + bytes(14)
        enc.append(_pad(aes_cbc_encrypt(tkey, iv, _pad(data, 16)), 64))
    blob = b"".join(enc)
    hdr = struct.pack(
        ">I2sHIIIIII", 0x20, b"Is", 0, len(cert), 0, len(tik_signed), len(tmd_signed), len(blob), len(trailer)
    )
    return _pad(hdr, 64) + _pad(cert, 64) + _pad(tik_signed, 64) + _pad(tmd_signed, 64) + blob + _pad(trailer, 64)


def save_channel(wad: bytes, out_dir: Path, title: str, channel_id: str, game_id: str) -> Path:
    """Write a freshly built channel WAD as ``Title - CHAN - GAMEID.wad`` and
    check it by unpacking it again. A WAD that fails the check is deleted."""
    out_dir = Path(out_dir)
    out_dir.mkdir(parents=True, exist_ok=True)
    out = out_dir / f"{safe_name(title)} - {channel_id} - {game_id}.wad"
    tmp = part_path(out)
    try:
        with open(tmp, "wb") as f:  # usually straight onto the USB drive
            f.write(wad)
            f.flush()
            os.fsync(f.fileno())
        ok, msg = verify_wad(tmp)
        if ok and verify_unpack(wad)["key_index"] != 0:
            ok, msg = False, "ticket does not use the standard common key"
        if not ok:
            raise ForwarderError(f"built channel failed verification: {msg}")
        tmp.replace(out)
    finally:
        tmp.unlink(missing_ok=True)
    return out


def make_channel(
    game_path: Path,
    out_dir: Path,
    *,
    style: str = "cover",
    fat: bool = True,
    cover_png: bytes | None = None,
    title: str | None = None,
    details: str = "",
    cert_chain: bytes,
    channel_id: str | None = None,
) -> ChannelInfo:
    """Build a channel WAD for a Wii game image (WBFS/ISO/CISO).

    ``channel_id`` is the 4-character title ID to give the channel (default: the
    usual 'U' + ID characters 2-4; pass a unique one from
    :func:`rewii.core.channels.assign_channel_id`).

    ``title`` (e.g. from GameTDB) is only used for the output file name. Works
    offline: the cover art and the certificate chain are passed in (see
    :func:`rewii.core.channels.build_channel`, which fetches them).
    """
    try:
        with open_disc(game_path) as d:
            gid, disc_title, platform, *_ = parse_header(d.read(0, 0x60))
            title = title or disc_title
            if platform != "wii":
                raise ForwarderError("Channels can only be made for Wii games")
            risk = brick_risk(gid)
            if risk:
                raise BannerBrickRisk(BRICK_MESSAGE.format(risk))
            try:
                banner = read_wii_file(d, "opening.bnr", MAX_BANNER_SIZE)
            except DiscError as e:
                raise ForwarderError(f"could not read the game's banner: {e}") from e
    except DiscError as e:
        raise ForwarderError(f"{Path(game_path).name} can't be read: {e}") from e
    dol = build_loader_dol(gid, fat=fat, style=style, cover_png=cover_png, title=title, details=details)
    chan = channel_id or default_channel_id(gid)
    wad = build_wad(banner, dol, gid, cert_chain=cert_chain, channel_id=chan)
    out = save_channel(wad, out_dir, title, chan, gid)
    return ChannelInfo(gid, title, chan, style, out, len(wad))


# --------------------------------------------------------------------------- verify
def ticket_common_key(index: int) -> bytes:
    """The common key a ticket's key-index byte selects: 1 is the Korean key, 2
    the vWii key, and everything else the normal key. "Everything else" is on
    purpose: tickets fakesigned by CRAP-era tools carry a random value in this
    byte and are still decrypted with the normal key."""
    return common_key(index if index in (1, 2) else 0)


def _title_key(tik: bytes) -> bytes:
    """The key a WAD's contents are encrypted with, unwrapped from its ticket."""
    return aes_cbc_decrypt(ticket_common_key(tik[TIK_KEY_INDEX]), tik[0x1DC:0x1E4] + bytes(8), tik[0x1BF:0x1CF])


def verify_unpack(data: bytes) -> dict:
    """Independently re-parse a WAD ReWii has just built, to check it (no libWiiPy,
    on purpose: a second implementation catches mistakes the first can't see).

    This is the build verifier, not a general WAD reader - everything else
    reads WADs through :mod:`rewii.core.wad`.

    Returns ``title_id``, the decrypted ``contents``, ``hashes_ok``,
    ``fakesigned`` and the ticket's raw ``key_index`` byte."""
    hsz, _t, _v, csz, _r, tsz, msz, _dsz, _fsz = struct.unpack(">I2sHIIIIII", data[:0x20])
    pos = align(hsz, 64)
    pos = align(pos + csz, 64)  # certificate chain: not needed
    tik = data[pos : pos + tsz]
    pos = align(pos + tsz, 64)
    tmd = data[pos : pos + msz]
    pos = align(pos + msz, 64)
    if len(tik) < 0x2A4 or len(tmd) < 0x1E4:
        raise ForwarderError("WAD is too short")
    key_index = tik[TIK_KEY_INDEX]
    tid = tik[0x1DC:0x1E4]
    tkey = _title_key(tik)
    n = struct.unpack(">H", tmd[0x1DE:0x1E0])[0]
    if len(tmd) < 0x1E4 + 36 * n:
        raise ForwarderError("WAD content table is cut short")
    contents, ok = [], True
    for i in range(n):
        rec = 0x1E4 + 36 * i
        idx = struct.unpack(">H", tmd[rec + 4 : rec + 6])[0]
        size = struct.unpack(">Q", tmd[rec + 8 : rec + 16])[0]
        encsz = align(size, 16)
        if pos + encsz > len(data):
            raise ForwarderError("WAD content is cut short")
        dec = aes_cbc_decrypt(tkey, struct.pack(">H", idx) + bytes(14), data[pos : pos + encsz])[:size]
        pos += align(encsz, 64)
        ok &= hashlib.sha1(dec).digest() == tmd[rec + 16 : rec + 36]
        contents.append(dec)
    fake = hashlib.sha1(tik[0x140:]).digest()[0] == 0 and hashlib.sha1(tmd[0x140:]).digest()[0] == 0
    return dict(
        title_id=tid[4:].decode("ascii", "replace"),
        contents=contents,
        hashes_ok=ok,
        fakesigned=fake,
        key_index=key_index,
    )


def verify_wad(path: Path) -> tuple[bool, str]:
    try:
        r = verify_unpack(Path(path).read_bytes())
    except Exception as e:
        return False, f"unreadable: {e}"
    if not r["hashes_ok"]:
        return False, "content hashes do not match"
    if not r["fakesigned"]:
        return False, "signature check failed"
    return True, "ok"


MAX_LOADER_DOL = 16 * 1024 * 1024  # a forwarder's loader is 1-2 MB; anything huge isn't one


@dataclass
class WadHeader:
    """What a WAD's small header, ticket and TMD say - read without touching its contents."""

    title_id: str  # 16 hex digits
    ios: int  # TMD system version (low word = IOS number)
    access_rights: int
    num_contents: int

    @property
    def title_ascii(self) -> str:
        return bytes.fromhex(self.title_id[8:]).decode("ascii", "replace")

    @property
    def is_channel(self) -> bool:
        return self.title_id[:8] == "00010001"

    @property
    def looks_like_gamecube_channel(self) -> bool:
        """IOS58 + AHB access: how ReWii builds GameCube channels (a cheap first filter)."""
        from .gcforwarder import IOS58, TMD_ACCESS_AHB_DVD

        return self.is_channel and self.ios == IOS58 and self.access_rights == TMD_ACCESS_AHB_DVD


def _read_prelude(f: BinaryIO) -> Optional[tuple[bytes, bytes, int]]:
    """A WAD file's ticket and TMD, and the offset its contents start at - reading only
    the first few KiB. None if the file isn't a readable WAD."""
    head = f.read(0x20)
    if len(head) < 0x20:
        return None
    hsz, _t, _v, csz, _r, tsz, msz, _dsz, _fsz = struct.unpack(">I2sHIIIIII", head)
    if hsz != 0x20 or tsz > 0x10000 or msz > MAX_TMD_BYTES:
        return None
    pos = align(align(hsz, 64) + csz, 64)  # past the certificate chain
    f.seek(pos)
    tik = f.read(tsz)
    pos = align(pos + tsz, 64)
    f.seek(pos)
    tmd = f.read(msz)
    if len(tik) < 0x2A4 or len(tmd) < 0x1E4:
        return None
    return tik, tmd, align(pos + msz, 64)


def read_wad_header(path: Path) -> Optional[WadHeader]:
    """The few fields ReWii needs to sort WADs, from the first few KiB of the file.
    None if it isn't a readable WAD."""
    try:
        with open(path, "rb") as f:
            prelude = _read_prelude(f)
    except OSError:
        return None
    if prelude is None:
        return None
    tik, tmd, _pos = prelude
    return WadHeader(
        tik[0x1DC:0x1E4].hex(),
        struct.unpack(">Q", tmd[0x184:0x18C])[0],
        struct.unpack(">I", tmd[0x1D8:0x1DC])[0],
        struct.unpack(">H", tmd[0x1DE:0x1E0])[0],
    )


def read_wad_content(path: Path, position: int, max_size: int = MAX_LOADER_DOL) -> Optional[bytes]:
    """Decrypt ONE content of a WAD file (the ``position``-th in the TMD), reading only
    the header, ticket, TMD and that content - not the whole file. None if the WAD has
    no such content or it is larger than ``max_size``. Raises ForwarderError/OSError
    for files that aren't readable WADs."""
    with open(path, "rb") as f:
        prelude = _read_prelude(f)
        if prelude is None:
            raise ForwarderError("not a readable WAD file")
        tik, tmd, pos = prelude
        n = struct.unpack(">H", tmd[0x1DE:0x1E0])[0]
        if len(tmd) < 0x1E4 + 36 * n:
            raise ForwarderError("WAD content table is cut short")
        if not 0 <= position < n:
            return None
        for i in range(position + 1):
            rec = 0x1E4 + 36 * i
            idx = struct.unpack(">H", tmd[rec + 4 : rec + 6])[0]
            size = struct.unpack(">Q", tmd[rec + 8 : rec + 16])[0]
            encsz = align(size, 16)
            if i < position:
                pos += align(encsz, 64)
                continue
            if size > max_size:
                return None
            f.seek(pos)
            enc = f.read(encsz)
            if len(enc) < encsz:
                raise ForwarderError("WAD content is cut short")
            return aes_cbc_decrypt(_title_key(tik), struct.pack(">H", idx) + bytes(14), enc)[:size]
    return None


NIN_CFG_MAGIC = b"\x01\x07\x0c\xf6"


def gamecube_channel_path(path: Path) -> Optional[tuple[str, str]]:
    """``(game_id, game path on the drive)`` for a GameCube channel ReWii built (the path
    Nintendont is told to boot, e.g. ``/games/Title [GKYE01]/game.iso``); None for any
    other WAD. Only WADs that look like ReWii GameCube channels are decrypted at all."""
    hdr = read_wad_header(Path(path))
    if hdr is None or not hdr.looks_like_gamecube_channel:
        return None
    try:
        dol = read_wad_content(Path(path), 1)
        if dol is None:
            return None
        raw = read_argv_raw(dol)
        j = raw.find(NIN_CFG_MAGIC)
        if j < 0:
            return None
        game_path = raw[j + 20 : j + 275].split(b"\0")[0].decode("utf-8", "replace")
        gid = _game_id_from_loader(dol)
        return (gid, game_path) if gid and game_path else None
    except Exception:  # noqa: BLE001 - not one of our GameCube channels
        return None


def channel_game_id(path: Path) -> Optional[str]:
    """Which game a ReWii/CRAP channel boots (reads the patched loader, the WAD's
    second content - only that one is read and decrypted). None if it isn't one."""
    try:
        dol = read_wad_content(Path(path), 1)
        return _game_id_from_loader(dol) if dol is not None else None
    except Exception:  # noqa: BLE001 - whatever it is, it isn't one of our channels
        return None


def _game_id_from_loader(dol: bytes) -> Optional[str]:
    try:
        raw = read_argv_raw(dol)  # GameCube channel: Nintendont autoboot config
        j = raw.find(NIN_CFG_MAGIC)
        if j >= 0:
            # the game's path: ".../Title [GAMEID]/game.iso" (a "[Europe]" in the title isn't the ID)
            path = raw[j + 20 : j + 275].split(b"\0", 1)[0].decode("utf-8", "replace")
            return id_in_brackets(PurePosixPath(path).parent.name)
        i = dol.find(b"CFGUSB")
        if i > 12 and dol[i - 12 : i - 11] == b"#":
            return dol[i - 11 : i - 5].decode("ascii")
    except Exception:  # noqa: BLE001 - whatever it is, it isn't one of our channels
        return None
    return None
