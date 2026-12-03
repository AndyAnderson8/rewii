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
