"""A "cover art" channel is never made without the cover art."""

import pytest

from rewii.core import channels as CH
from rewii.core.config import Settings


def test_no_cover_art_means_no_cover_channel(tmp_path, monkeypatch):
    from fakedisc import make_wii_iso

    monkeypatch.setattr(CH, "cover_for_channel", lambda *a, **k: None)
    monkeypatch.setattr(CH, "fetch_cert_chain", lambda: b"certs")
    made: list[object] = []
    monkeypatch.setattr(CH, "make_channel", lambda *a, **k: made.append(k))
    iso = make_wii_iso(tmp_path / "a.iso", "RAAE01", "Alpha")
    with pytest.raises(CH.ForwarderError, match="no cover art"):
        CH.build_channel(iso, Settings(forwarder_style="cover"), out_dir=tmp_path / "wad")
    with pytest.raises(CH.ForwarderError, match="no cover art"):
        CH.loading_screen_preview("RAAE01", "Alpha", Settings())
    assert made == []


@pytest.mark.parametrize("style", ["black", "original", "cover"])
def test_the_loader_can_read_every_picture_in_a_channel(style):
    """CFG's PNG decoder refuses palette PNGs and then shows whatever is in memory (seen on
    a real Wii as black and white stripes), so every picture in the loader must be full colour."""
    import struct

    from rewii.core import forwarder as F

    dol = F.build_loader_dol("RMCE01", fat=True, style=style, cover_png=_cover(), title="Mario Kart Wii")
    for o, _end in F._pngs_640x480(dol):
        color_type = dol[o + 25]
        assert color_type != 3, f"palette PNG at {o:#x}"
        assert struct.unpack(">II", dol[o + 16 : o + 24]) == (640, 480)


def _cover() -> bytes:
    import io

    from PIL import Image

    buf = io.BytesIO()
    Image.new("RGB", (300, 420), (200, 30, 40)).save(buf, "PNG")
    return buf.getvalue()


@pytest.mark.parametrize("fat", [True, False])
def test_the_cover_screen_has_its_own_section_and_the_loader_reads_it_from_there(fat):
    """The full-colour cover screen doesn't fit the loader's 32 KB picture slot, so it is put
    in a DOL section of its own, in memory the loader never uses, with a 16:9 copy, and the
    loader's one reference to its start-up picture asks a few instructions of ours which."""
    import io
    import struct

    from PIL import Image

    from rewii.core import forwarder as F

    stock = F.asset("ConfUsbLoaderFat.dol" if fat else "ConfUsbLoader.dol")
    old = F._file_to_addr(stock, F._find_splash(stock))
    (ref,) = F._intro_refs(stock, old)  # the only place the code loads its address

    dol = F.build_loader_dol("RMCE01", fat=fat, style="cover", cover_png=_cover(), title="Mario Kart Wii")
    assert F._intro_refs(dol, old) == []
    lis, bl = struct.unpack_from(">II", dol, ref)
    assert lis == struct.unpack_from(">I", stock, ref)[0]
    assert bl >> 26 == 18 and bl & 3 == 1  # bl
    target = F._file_to_addr(dol, ref + 4) + ((bl & 0x03FFFFFC) - (0x04000000 if bl & 0x02000000 else 0))
    assert target == F.SPLASH_CODE
    secs = {a: (o, s) for o, a, s in F._dol_sections(dol) if s}
    off, size = secs[F.SPLASH_ADDR]
    assert F.SPLASH_ADDR + size <= F.SPLASH_CODE
    code_off, code_size = secs[F.SPLASH_CODE]
    assert F.SPLASH_CODE + code_size <= F._dol_sections(stock)[0][1]  # before the loader's own code
    assert [i for i, (o, a, s) in enumerate(F._dol_sections(dol)) if a == F.SPLASH_CODE][0] < 7  # a code section
    code = struct.unpack(f">{code_size // 4}I", dol[code_off : code_off + code_size])
    flag = F._video_wide_addr(stock)
    assert flag == 0x80C4D21C and code[0] & 0xFFFF == F._ha(flag)  # video_wide in this build

    def pic(addr):
        o = off + addr - F.SPLASH_ADDR
        assert dol[o : o + 8] == b"\x89PNG\r\n\x1a\n" and dol[o + 25] == 2  # full colour
        return Image.open(io.BytesIO(dol[o:]))

    def addr(hi, lo):
        return ((hi & 0xFFFF) << 16) + ((lo & 0xFFFF) - (0x10000 if lo & 0x8000 else 0))

    narrow, wide = pic(addr(code[3], code[4])), pic(addr(code[6], code[7]))
    assert narrow.size == wide.size == (640, 480)
    assert narrow.getpixel((48 + 100, 240)) == (200, 30, 40)  # the cover, not blanked
    assert narrow.getpixel((20, 240)) == F.SPLASH_BG
    # 16:9: the same, squeezed into the middle
    edge = (640 - F.SPLASH_WIDE_WIDTH) // 2
    assert wide.getpixel((edge + 50, 240)) == (200, 30, 40) and wide.getpixel((edge - 1, 240)) == F.SPLASH_BG
    assert wide.getpixel((edge + 25, 240)) == F.SPLASH_BG  # the cover's left edge moved in too
    # nothing else moved: the code and data sections are the stock ones apart from the patch
    assert [s for s in F._dol_sections(dol)[:8] if s[2]][0] == F._dol_sections(stock)[0]
    assert F._dol_sections(dol)[7] == F._dol_sections(stock)[7]


@pytest.mark.parametrize("fat", [True, False])
def test_the_cover_screen_has_nothing_printed_over_it(fat):
    """``intro=0`` keeps CFG's console off (no version, IOS or game details over the
    picture, only errors), and the return it makes Gui_DrawIntro take is gone. The
    April Fools picture is never drawn."""
    import struct

    from rewii.core import forwarder as F

    stock = F.asset("ConfUsbLoaderFat.dol" if fat else "ConfUsbLoader.dol")
    dol = F.build_loader_dol("RMCE01", fat=fat, style="cover", cover_png=_cover(), title="Mario Kart Wii")
    assert "intro=0" in F.read_argv(dol)
    (ref,) = F._intro_refs(stock, F._file_to_addr(stock, F._find_splash(stock)))
    assert (
        struct.unpack_from(">I", stock, ref - 8)[0] >> 26 == 18 and struct.unpack_from(">I", dol, ref - 8)[0] == F._NOP
    )
    # against "Loader default" (the same loader with every patch all styles get)
    plain = F.build_loader_dol("RMCE01", fat=fat, style="original")
    text_off, _a, text_size = F._dol_sections(stock)[0]
    argv = F._dol_file_offset(stock, struct.unpack_from(">I", stock, 0xE0)[0]) + 8  # add_argv's
    changed = [
        i
        for i in range(text_off, text_off + text_size, 4)
        if plain[i : i + 4] != dol[i : i + 4] and not argv <= i < argv + 12
    ]
    assert len(changed) == 3  # the return, the address and the April Fools test
    fool = changed[2]
    assert struct.unpack_from(">I", stock, fool - 8)[0] == F._APRIL[0]
    was, now = struct.unpack_from(">I", stock, fool)[0], struct.unpack_from(">I", dol, fool)[0]
    assert was >> 26 == 16 and now >> 26 == 18 and (now & 0xFFFC) == (was & 0xFFFC)  # bne -> b, same place


def test_a_loader_it_doesnt_know_is_refused():
    from rewii.core import forwarder as F

    dol = bytearray(F.asset("ConfUsbLoaderFat.dol"))
    F.patch_intro(dol, F.SPLASH_ADDR, F.SPLASH_ADDR + 0x100)
    with pytest.raises(F.ForwarderError, match="found 0"):
        F.patch_intro(dol, F.SPLASH_ADDR, F.SPLASH_ADDR + 0x100)  # the reference has gone: nothing to point
    dol = bytearray(F.asset("ConfUsbLoaderFat.dol"))
    dol[:] = dol.replace(bytes.fromhex("380002a6"), bytes.fromhex("380002a7"))  # li r0,679: no widescreen setting
    with pytest.raises(F.ForwarderError, match="widescreen"):
        F.patch_intro(dol, F.SPLASH_ADDR, F.SPLASH_ADDR + 0x100)
