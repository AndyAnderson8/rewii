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
    in a DOL section of its own, in memory the loader never uses, and the loader's one
    reference to its start-up picture is pointed there."""
    import struct

    from rewii.core import forwarder as F

    stock = F.asset("ConfUsbLoaderFat.dol" if fat else "ConfUsbLoader.dol")
    old = F._file_to_addr(stock, F._find_splash(stock))
    assert len(F._intro_refs(stock, old)) == 1  # the only place the code loads its address

    dol = F.build_loader_dol("RMCE01", fat=fat, style="cover", cover_png=_cover(), title="Mario Kart Wii")
    assert F._intro_refs(dol, old) == [] and len(F._intro_refs(dol, F.SPLASH_ADDR)) == 1
    (off, size), *_ = [(o, s) for o, a, s in F._dol_sections(dol) if a == F.SPLASH_ADDR]
    assert size <= F.SPLASH_MAX
    pic = dol[off : off + size]
    assert pic[:8] == b"\x89PNG\r\n\x1a\n" and struct.unpack(">II", pic[16:24]) == (640, 480)
    assert pic[25] == 2  # full colour
    import io

    from PIL import Image

    im = Image.open(io.BytesIO(pic))
    assert im.getpixel((48 + 100, F.SPLASH_BAND // 2)) == (200, 30, 40)  # the cover, not blanked
    # nothing else moved: the code and data sections are the stock ones apart from the patch
    assert [s for s in F._dol_sections(dol)[:8]] == [s for s in F._dol_sections(stock)[:8]]
    # the section sits in the gap between the loader's heap and its code
    assert 0x80A00000 <= F.SPLASH_ADDR and F.SPLASH_ADDR + size <= F._dol_sections(stock)[0][1]


def test_a_loader_without_exactly_one_reference_to_its_picture_is_refused():
    from rewii.core import forwarder as F

    dol = bytearray(F.asset("ConfUsbLoaderFat.dol"))
    F.point_intro_at(dol, F.SPLASH_ADDR)
    with pytest.raises(F.ForwarderError, match="found 0"):
        F.point_intro_at(dol, F.SPLASH_ADDR)  # the reference has gone: nothing to point
