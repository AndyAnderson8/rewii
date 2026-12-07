"""GameCube channels: the loading screen put into Nintendont, and the box art banner."""

import io
import struct

import pytest
from PIL import Image

from fakedisc import make_gc_iso
from rewii.core import forwarder as F
from rewii.core import gcforwarder as GC
from rewii.core.layout import DriveLayout

CERTS = bytes(2560)
LIS = (15 << 26) | (3 << 21) | (GC.NIN_BAR >> 16)  # lis r3,0xdedf
ORI = (24 << 26) | (3 << 21) | (3 << 16) | (GC.NIN_BAR & 0xFFFF)  # ori r3,r3,0xe0ff


def _cover(color=(200, 30, 40)) -> bytes:
    buf = io.BytesIO()
    Image.new("RGB", (160, 224), color).save(buf, "PNG")
    return buf.getvalue()


def _background() -> bytes:
    """A 640x480 PNG about the size of Nintendont's (noise doesn't compress)."""
    import random

    rnd = random.Random(1)
    img = Image.new("RGB", (640, 480), GC.NIN_GREY)
    img.paste(Image.frombytes("RGB", (170, 170), bytes(rnd.randrange(256) for _ in range(170 * 170 * 3))), (300, 100))
    buf = io.BytesIO()
    img.save(buf, "PNG")
    return buf.getvalue()


@pytest.fixture
def nin() -> bytes:
    """A stand-in Nintendont: a libogc DOL with one 640x480 background and the code that
    loads the grey of its side bars, twice."""
    d = bytearray(F.asset("ConfUsbLoaderFat.dol"))
    for start, _end in F._pngs_640x480(bytes(d)):
        d[start] = 0  # not a PNG any more
    off, _a, size = F._dol_sections(d)[0]
    for at in (off + size - 64, off + size - 32):
        struct.pack_into(">III", d, at, LIS, 0x60000000, ORI)  # with a nop between
    # PrintFormat: vsnprintf(astr, 2048, ...), then GRRLIB_PrintfTTF(x, y, myFont, astr, size, colour)
    struct.pack_into(">10I", d, off + size - 160, 0x38800800, BL, *PRINT, BL)
    F._add_section(d, 0x81200000, _background())
    return bytes(d) + b"$$Version:6.510\0"


@pytest.fixture
def nin_ref(nin) -> bytes:
    """The stand-in Nintendont, with the code that hands its background to
    GRRLIB_LoadTexturePNG (``lis r9,hi``, a store, ``addi r3,r9,lo``, ``bl``) and its BSS
    where 6.510's is."""
    d = bytearray(nin)
    addr = F._file_to_addr(d, F._pngs_640x480(bytes(d))[0][0])
    off, _a, size = F._dol_sections(d)[0]
    lis = (15 << 26) | (9 << 21) | (((addr + 0x8000) >> 16) & 0xFFFF)
    addi = (14 << 26) | (3 << 21) | (9 << 16) | (addr & 0xFFFF)
    struct.pack_into(">4I", d, off + size - 256, lis, 0x906A7180, addi, BL)
    struct.pack_into(">II", d, 0xD8, 0x80197180, 0x83EA0)
    return bytes(d)


BL = 0x48000001  # bl (to itself: never run)
SDA = 0x80BE0740  # r13 in the stand-in (the CFG build it is made of)
FONT = SDA + 0x140
# 6.510's: lis r9; addi r6,r1,8; lwz r5,myFont(r9); mr r8,r28; mr r7,r29; mr r4,r30; mr r3,r31
PRINT = (
    0x3D200000 | ((FONT + 0x8000) >> 16),
    0x38C10008,
    0x80A90000 | (FONT & 0xFFFF),
    0x7F88E378,
    0x7FA7EB78,
    0x7FC4F378,
    0x7FE3FB78,
)
# lwz r5,0x140(r13); addi r6,r1,8; srawi r8,r28,31; and r6,r6,r8; mr r7,r29; mr r4,r30; mr r3,r31
QUIET = (0x80AD0140, 0x38C10008, 0x7F88FE70, 0x7CC64038, 0x7FA7EB78, 0x7FC4F378, 0x7FE3FB78)


def _print_code(dol: bytes) -> tuple[int, ...]:
    off, _a, size = F._dol_sections(dol)[0]
    return struct.unpack_from(">7I", dol, off + size - 160 + 8)


def _bars(dol: bytes) -> list[int]:
    off, _a, size = F._dol_sections(dol)[0]
    out = []
    for at in (off + size - 64, off + size - 32):
        hi, _nop, lo = struct.unpack_from(">III", dol, at)
        out.append(((hi & 0xFFFF) << 16) | (lo & 0xFFFF))
    return out


def _screen(dol: bytes) -> Image.Image:
    ((start, end),) = F._pngs_640x480(dol)
    return Image.open(io.BytesIO(dol[start:end])).convert("RGB")


def test_card_is_below_nintendonts_lines(nin):
    """ "Loader default" keeps Nintendont's lines, which it prints at the top left and
    centred on y = 232: the box art and title stay in the band below (the background is
    the same colour everywhere above it)."""
    png, _bar = GC.nintendont_screen("original", _cover(), GC.nintendont_slot(nin), title="A Long Game Title " * 4)
    img = Image.open(io.BytesIO(png)).convert("RGB")
    top = img.crop((0, 0, 640, 276))  # down to the bottom of the last line (y 272)
    assert top.getextrema() == tuple((c, c) for c in img.getpixel((5, 5)))


def test_cover_screen_is_the_wii_channels_picture(nin):
    """A GameCube channel's cover screen is the very picture a Wii channel shows."""
    args = dict(title="Super Smash Bros. Melee", details="Nintendo · 2001")
    png, bar = GC.nintendont_screen("cover", _cover(), GC.nintendont_slot(nin), **args)
    wii, _wide, back = F.splash_images(_cover(), **args)
    assert bar == back == F.SPLASH_BG
    assert Image.open(io.BytesIO(png)).convert("RGB").tobytes() == wii.tobytes()


def test_quiet_hides_the_progress_lines_and_keeps_errors():
    """``mask = colour >> 31`` (arithmetic) is the colour and ANDs the text pointer:
    Nintendont's black lines get no text, its maroon errors are drawn white."""
    BLACK, MAROON, RED, WHITE = 0x000000FF, 0x800000FF, 0xFF0000FF, 0xFFFFFFFF
    text = 0x816FFF08

    def call(colour: int) -> tuple[int, int]:
        mask = 0xFFFFFFFF if colour & 0x80000000 else 0
        return text & mask, mask

    assert call(BLACK) == (0, 0)  # NULL: GRRLIB_PrintfTTF returns without drawing
    assert call(MAROON) == call(RED) == call(WHITE) == (text, WHITE)


def test_print_code_found_once_or_left_alone(nin):
    assert GC._sda_base(nin) == SDA
    assert GC._quiet_print(nin) is not None
    assert GC._quiet_print(F.asset("ConfUsbLoaderFat.dol")) is None  # no PrintFormat: nothing patched
    d = bytearray(nin)  # a font pointer r13 can't reach: left alone
    off, _a, size = F._dol_sections(d)[0]
    struct.pack_into(">I", d, off + size - 160 + 8, 0x3D200000 | ((FONT + 0x18000) >> 16))
    assert GC._quiet_print(bytes(d)) is None


def test_screen_replaced_in_its_slot(nin):
    slot = GC.nintendont_slot(nin)
    png, bar = GC.nintendont_screen("cover", _cover(), slot, title="Game", details="Pub · 2001")
    out = GC.set_nintendont_screen(nin, png, bar)
    assert len(out) == len(nin) and GC.nintendont_slot(out) == len(png)
    assert F._pngs_640x480(out)[0][0] == F._pngs_640x480(nin)[0][0]  # same place
    assert _screen(out).getpixel((630, 470)) == F.SPLASH_BG
    rgba = (F.SPLASH_BG[0] << 24) | (F.SPLASH_BG[1] << 16) | (F.SPLASH_BG[2] << 8) | 0xFF
    assert _bars(nin) == [GC.NIN_BAR] * 2 and _bars(out) == [rgba] * 2
    with pytest.raises(F.ForwarderError):
        GC.set_nintendont_screen(nin, png + bytes(slot), bar)


def test_screen_styles(nin):
    slot = GC.nintendont_slot(nin)
    png, bar = GC.nintendont_screen("black", None, slot)
    assert bar == (0, 0, 0) and Image.open(io.BytesIO(png)).convert("RGB").getextrema() == ((0, 0),) * 3
    png, bar = GC.nintendont_screen("original", _cover(), slot, title="Game")
    img = Image.open(io.BytesIO(png))
    assert bar == GC.NIN_GREY and img.mode == "RGB" and img.size == (640, 480)  # full colour, as Nintendont needs
    assert img.getpixel((5, 5)) == GC.NIN_GREY and img.getpixel((90, 370)) == (200, 30, 40)
    assert GC.nintendont_screen("original", None, slot) is None  # Nintendont's own screen
    with pytest.raises(F.ForwarderError):
        GC.nintendont_screen("cover", None, slot)


def test_busy_cover_still_fits_the_slot(nin):
    """A cover full of detail is cut to fewer colours to fit, and the grey stays exact
    (a palette fitted to the cover used to tint the background)."""
    import random

    rnd = random.Random(2)
    busy = Image.frombytes("RGB", (40, 56), bytes(rnd.randrange(256) for _ in range(40 * 56 * 3)))
    buf = io.BytesIO()
    busy.resize((320, 448), Image.Resampling.BILINEAR).save(buf, "PNG")
    slot = GC.nintendont_slot(nin)
    for style in ("original", "cover"):
        png, _bar = GC.nintendont_screen(style, buf.getvalue(), slot, title="Busy")
        assert len(png) <= slot
    img = Image.open(io.BytesIO(GC.nintendont_screen("original", buf.getvalue(), slot)[0])).convert("RGB")
    assert img.getpixel((5, 5)) == GC.NIN_GREY


def test_fit_png_budget():
    img = Image.effect_noise((80, 60), 80).convert("RGB").resize((640, 480), Image.Resampling.BILINEAR)
    img = Image.blend(img, Image.linear_gradient("L").convert("RGB").resize((640, 480)), 0.5)
    assert len(F.fit_png(img, 1 << 24)) > 120_000  # too big as it is
    assert len(F.fit_png(img, 110_000)) <= 110_000
    with pytest.raises(F.ForwarderError):
        F.fit_png(img, 100)


@pytest.fixture
def drive(tmp_path):
    lay = DriveLayout(tmp_path / "usb")
    lay.root.mkdir(parents=True)
    lay.ensure_dirs()
    game = lay.gc_game_file("GC TEST", "GTST01")
    game.parent.mkdir(parents=True)
    make_gc_iso(game)
    return lay, game


def _channel_dol(path) -> bytes:
    return F.verify_unpack(path.read_bytes())["contents"][1]


@pytest.mark.parametrize("style", ["cover", "original", "black"])
def test_gc_channel_styles(drive, tmp_path, nin, style):
    lay, game = drive
    ci = GC.make_gc_channel(
        game, lay.root, tmp_path / style, nintendont=nin, cert_chain=CERTS, style=style, cover_png=_cover()
    )
    assert ci.style == style and F.verify_wad(ci.path) == (True, "ok")
    dol = _channel_dol(ci.path)
    corner = _screen(dol).getpixel((5, 5))
    assert corner == {"cover": F.SPLASH_BG, "original": GC.NIN_GREY, "black": (0, 0, 0)}[style]
    # Nintendont's own lines: black on its grey; hidden on the others, errors white
    assert _print_code(dol) == (PRINT if style == "original" else QUIET)


def test_unfamiliar_nintendont(drive, tmp_path):
    """A Nintendont whose background can't be found keeps its own screen by default, and
    the other styles say why they can't be made."""
    lay, game = drive
    odd = F.asset("ConfUsbLoaderFat.dol") + b"$$Version:6.510\0"  # three 640x480 pictures
    ci = GC.make_gc_channel(game, lay.root, tmp_path / "a", nintendont=odd, cert_chain=CERTS, cover_png=_cover())
    assert F.verify_wad(ci.path) == (True, "ok")
    with pytest.raises(F.ForwarderError, match="Loader default"):
        GC.make_gc_channel(game, lay.root, tmp_path / "b", nintendont=odd, cert_chain=CERTS, style="black")


def _part(banner: bytes, name: str) -> bytearray:
    body = banner[0x640:]
    o, n = GC._u8_files(body)[name]
    return bytearray(GC._imd5_unwrap(body[o : o + n]))


def _alphas(raw: bytearray, files: dict, pane: str) -> list[float]:
    """Every alpha key value of ``pane`` in icon.brlan (after the banner was built, they
    should all be 255)."""
    copy = bytearray(raw)
    n = GC._hold_alpha(copy, files, "icon.brlan", pane, 7.0)
    vals = []
    for i in range(0, len(raw) - 3, 4):
        if copy[i : i + 4] != raw[i : i + 4] and struct.unpack_from(">f", copy, i)[0] == 7.0:
            vals.append(struct.unpack_from(">f", raw, i)[0])
    assert n
    return vals


def test_box_art_banner_and_tile():
    banner = GC.build_gc_banner("Game", None, game_id="GTST01", cover_png=_cover())
    raw = _part(banner, "banner.bin")
    files = GC._u8_files(bytes(raw))
    for pane in ("HBPic", "HBPicSha"):
        p = GC._lyt_pane(raw, files, "banner.brlyt", pane)
        assert struct.unpack_from(">2f", raw, p + 0x44) == (128, 96)
    _doff, w, h, _fmt = GC._tpl_image(raw, files, "HBPic.tpl")
    assert (w, h) == (128, 96)

    icon = _part(banner, "icon.bin")
    files = GC._u8_files(bytes(icon))
    assert not icon[GC._lyt_pane(icon, files, "icon.brlyt", "P_HBLogo") + 8] & 1  # the homebrew logo is hidden
    p = GC._lyt_pane(icon, files, "icon.brlyt", "P_Iconpng")
    assert icon[p + 8] & 1 and struct.unpack_from(">2f", icon, p + 0x44) == (128, 96)
    assert set(_alphas(icon, files, "P_Iconpng")) == {255.0}  # the box art never fades out
    doff, w, h, _fmt = GC._tpl_image(icon, files, "Iconpng.tpl")
    mid = GC.rgb5a3_decode(bytes(icon[doff : doff + w * h * 2]), w, h)
    x, y = w // 2, h // 2
    i = 4 * (y * w + x)
    assert all(abs(a - b) <= 8 for a, b in zip(mid[i : i + 3], (200, 30, 40)))


def test_banner_without_cover_still_drops_the_homebrew_logo():
    icon = _part(GC.build_gc_banner("Game", None), "icon.bin")
    files = GC._u8_files(bytes(icon))
    assert not icon[GC._lyt_pane(icon, files, "icon.brlyt", "P_HBLogo") + 8] & 1
    assert set(_alphas(icon, files, "P_Iconpng")) == {255.0}


def test_a_screen_too_big_for_the_slot_gets_a_section_of_its_own(nin, nin_ref):
    """The Wii's picture in full colour is bigger than Nintendont's slot: it goes in a
    section of its own and Nintendont's one reference to its background points there,
    so a GameCube channel shows the very bytes a Wii channel does."""
    assert GC.nintendont_room(nin) == GC.nintendont_slot(nin)  # no reference found: the slot
    assert GC.nintendont_room(nin_ref) == GC.NIN_PIC_MAX
    big = F._black_png() + bytes(GC.nintendont_slot(nin))  # (a PNG reader stops at IEND)
    with pytest.raises(F.ForwarderError, match="too big"):
        GC.set_nintendont_screen(nin, big, F.SPLASH_BG)
    out = GC.set_nintendont_screen(nin_ref, big, F.SPLASH_BG, quiet=True)
    secs = {a: (o, s) for o, a, s in F._dol_sections(out) if s}
    o, size = secs[GC.NIN_PIC_ADDR]
    assert out[o : o + len(big)] == big and size == len(big) + (-len(big)) % 32
    off, _a, tsize = F._dol_sections(out)[0]
    lis, _stw, addi = struct.unpack_from(">3I", out, off + tsize - 256)
    assert (lis & 0xFFFF, addi & 0xFFFF) == (0x8100, 0x0000) and lis >> 16 == 0x3D20 and addi >> 16 == 0x3869
    assert _print_code(out) == QUIET
    # a Nintendont whose heap could reach the section keeps to its slot
    d = bytearray(nin_ref)
    struct.pack_into(">II", d, 0xD8, 0x80900000, 0x100000)
    assert GC.nintendont_room(bytes(d)) == GC.nintendont_slot(nin)


def test_gc_cover_channel_shows_the_wii_picture_in_full_colour(drive, tmp_path, nin_ref):
    lay, game = drive
    noise = Image.effect_noise((160, 224), 90).convert("RGB")  # too busy for the slot
    buf = io.BytesIO()
    noise.save(buf, "PNG")
    ci = GC.make_gc_channel(
        game, lay.root, tmp_path / "c", nintendont=nin_ref, cert_chain=CERTS, style="cover", cover_png=buf.getvalue()
    )
    dol = _channel_dol(ci.path)
    o, _size = {a: (o, s) for o, a, s in F._dol_sections(dol) if s}[GC.NIN_PIC_ADDR]
    wii = F.splash_pngs(buf.getvalue(), title="GC TEST", details="TESTCO.")[0]  # the disc banner's maker
    assert dol[o : o + len(wii)] == wii
