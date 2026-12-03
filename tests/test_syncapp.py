import io
import struct

import pytest

from rewii.core import forwarder as F
from rewii.core import health as H
from rewii.core import syncapp as S
from rewii.core.findings import Fix
from rewii.core.layout import DriveLayout

CERTS = bytes(2560)  # a stand-in certificate chain (the builders only embed it)


def meta(version: str) -> bytes:
    return f'<?xml version="1.0"?>\n<app version="1">\n  <name>ReWii Sync</name>\n  <version>{version}</version>\n</app>\n'.encode()


def icon() -> bytes:
    from PIL import Image

    buf = io.BytesIO()
    Image.new("RGBA", (128, 48), (0, 120, 215, 255)).save(buf, "PNG")
    return buf.getvalue()


def app(version: str = "0.1", dol: bytes = b"\0" * 0x100 + b"dol") -> S.SyncApp:
    return S.SyncApp({"boot.dol": dol, "meta.xml": meta(version), "icon.png": icon()})


@pytest.fixture
def lay(tmp_path):
    (tmp_path / "drive").mkdir()
    lay = DriveLayout(tmp_path / "drive")
    lay.ensure_dirs()
    return lay


def test_versions():
    assert app("0.1").version == "0.1" and app("0.1").title_version == 1
    assert app("1.2").title_version == 258
    assert S.older("0.1", "0.2") and S.older("0.9", "1.0") and not S.older("1.0", "1.0")
    assert S.older("", "0.1")  # unreadable counts as older
    for bad in ("1", "1.2.3", "256.0", "x.y"):
        with pytest.raises(S.SyncAppError):
            S.channel_version(bad)


def test_read_app(tmp_path):
    assert S.read_app(tmp_path) is None
    for name, data in app("0.3").files.items():
        (tmp_path / name).write_bytes(data)
    assert S.read_app(tmp_path) == app("0.3")
    (tmp_path / "meta.xml").write_bytes(meta("one"))  # no channel can be made without a version
    assert S.read_app(tmp_path) is None
    (tmp_path / "meta.xml").write_bytes(meta("0.3"))
    (tmp_path / "icon.png").unlink()
    assert S.read_app(tmp_path) is None


def test_versions_agree():
    """Sync's version is in two places: meta.xml (the Homebrew Channel, ReWii) and
    wiiinfo.h (what Sync writes in wii.json)."""
    import re
    from pathlib import Path

    sync = Path(__file__).resolve().parent.parent / "sync"
    meta_xml = (sync / "apps" / "ReWiiSync" / "meta.xml").read_text("utf-8")
    header = (sync / "source" / "wiiinfo.h").read_text("utf-8")
    (in_meta,) = re.findall(r"<version>(.*?)</version>", meta_xml)
    (in_header,) = re.findall(r'#define SYNC_VERSION "(.*?)"', header)
    assert in_meta == in_header


def test_channel_wad():
    from libWiiPy.title import wad as W

    from rewii.core.gcforwarder import IOS58

    data = S.build_channel(app("1.2"), CERTS)
    w = W.WAD()
    w.load(data)
    tmd = w.get_tmd_data()
    assert tmd[0x18C:0x194] == b"\x00\x01\x00\x01RWSY"
    assert struct.unpack(">Q", tmd[0x184:0x18C])[0] == IOS58
    assert struct.unpack(">H", tmd[0x1DC:0x1DE])[0] == 258
    r = F.verify_unpack(data)
    assert r["contents"][1] == app().files["boot.dol"]


def test_title_version_range():
    with pytest.raises(F.ForwarderError):
        F.build_wad(S.build_banner(), b"dol", "RWSY", cert_chain=CERTS, channel_id="RWSY", title_version=0x10000)


def wad_version(path) -> int:
    from libWiiPy.title import wad as W

    w = W.WAD()
    w.load(path.read_bytes())
    return struct.unpack(">H", w.get_tmd_data()[0x1DC:0x1DE])[0]


def test_put_on_drive(lay):
    ok, note = S.put_on_drive(lay, app("0.1"), CERTS)
    assert ok and note == "ReWii Sync 0.1 is on the drive."
    folder = lay.apps / "ReWiiSync"
    assert sorted(p.name for p in folder.iterdir()) == ["boot.dol", "channel.wad", "icon.png", "meta.xml"]
    assert S.drive_version(lay) == "0.1" and S.channel_current(lay, app("0.1"))
    assert S.put_on_drive(lay, app("0.1"), CERTS) == (True, "")  # nothing to do
    assert S.put_on_drive(lay, app("0.2"), CERTS) == (True, "ReWii Sync 0.2 is on the drive.")
    assert wad_version(folder / "channel.wad") == 2
    assert not S.channel_current(lay, app("0.1")) and not S.channel_current(lay, app("0.2", dol=b"other"))


def test_a_current_drive_needs_no_certificates(lay, monkeypatch):
    """Setting up a drive that already has this Sync and its channel works offline."""
    S.put_on_drive(lay, app("0.2"), CERTS)

    def offline() -> bytes:
        raise F.ForwarderError("no internet")

    monkeypatch.setattr("rewii.core.nus.cert_chain", offline)
    assert S.put_on_drive(lay, app("0.2")) == (True, "")


def test_a_newer_sync_on_the_drive_stays(lay):
    S.put_on_drive(lay, app("0.3", dol=b"\0" * 0x100 + b"new"), CERTS)
    (lay.apps / "ReWiiSync" / "channel.wad").unlink()
    ok, note = S.put_on_drive(lay, app("0.2"), CERTS)  # an older ReWii
    assert ok and note == "ReWii Sync 0.3 is on the drive."  # its channel, made from its own files
    assert S.drive_version(lay) == "0.3" and wad_version(lay.apps / "ReWiiSync" / "channel.wad") == 3
    (lay.apps / "ReWiiSync" / "icon.png").unlink()
    ok, note = S.put_on_drive(lay, app("0.2"), CERTS)
    assert not ok and "newer ReWii Sync (0.3) with files missing" in note and S.drive_version(lay) == "0.3"


def test_put_on_drive_problems(lay, monkeypatch):
    monkeypatch.setattr(S, "bundled", lambda: None)
    ok, note = S.put_on_drive(lay)
    assert not ok and "isn't part of this copy" in note

    def no_chain() -> bytes:
        raise F.ForwarderError("no certificates")

    monkeypatch.setattr("rewii.core.nus.cert_chain", no_chain)
    ok, note = S.put_on_drive(lay, app())
    assert not ok and note == "ReWii Sync is on the drive, but its channel couldn't be made: no certificates"
    assert S.drive_version(lay) == "0.1"
    from rewii.core import setup

    report = setup.SetupReport(setup.osc.StarterKitReport(), sync_note=note, sync_ok=False)
    assert report.lines()[1]  # the drive set-up says something went wrong


def test_drive_check(lay, monkeypatch):
    monkeypatch.setattr(S, "bundled", lambda: app("0.2"))

    def sync_findings():
        return [f for f in H.check_apps(lay) if f.id == "sync_app"]

    (f,) = sync_findings()
    assert f.fix_id == Fix.PUT_SYNC_ON_DRIVE and "isn't on the drive" in f.message
    S.put_on_drive(lay, app("0.1"), CERTS)
    (f,) = sync_findings()
    assert "(0.1) is older than this ReWii's (0.2)" in f.message
    S.put_on_drive(lay, app("0.2"), CERTS)
    assert sync_findings() == []
    (lay.apps / "ReWiiSync" / "channel.wad").unlink()
    (f,) = sync_findings()
    assert "channel on the drive is missing or out of date" in f.message
    # the app was updated but its channel couldn't be: the old channel is noticed
    import shutil

    shutil.rmtree(lay.apps / "ReWiiSync")
    S.put_on_drive(lay, app("0.1"), CERTS)
    (lay.apps / "ReWiiSync" / "channel.wad").rename(lay.root / "old.wad")
    monkeypatch.setattr("rewii.core.nus.cert_chain", lambda: (_ for _ in ()).throw(F.ForwarderError("offline")))
    S.put_on_drive(lay, app("0.2"))
    (lay.root / "old.wad").rename(lay.apps / "ReWiiSync" / "channel.wad")
    (f,) = sync_findings()
    assert "out of date" in f.message
    (lay.apps / "ReWiiSync" / "meta.xml").write_text("<app/>")
    (f,) = sync_findings()
    assert "has no version in its meta.xml" in f.message
    # a newer Sync from a newer ReWii: nothing to fix
    S.put_on_drive(lay, app("0.3"), CERTS)
    assert sync_findings() == []
    monkeypatch.setattr(S, "bundled", lambda: None)  # a checkout without Sync built: no finding
    assert sync_findings() == []


def test_banner():
    """The committed banner (sync/tools/mkbanner.py) is a channel banner the Wii Menu
    reads: IMET with the name and the parts' sizes, then the tile, banner and music."""
    import hashlib

    from rewii.core import gcforwarder as G

    bnr = S.build_banner()
    imet = bnr[0x40:0x640]
    assert imet[0x40:0x44] == b"IMET"
    md5 = imet[0x5F0:0x600]
    assert hashlib.md5(imet[:0x5F0] + bytes(16)).digest() == md5
    assert imet[0x5C : 0x5C + 20].decode("utf-16-be") == "ReWii Sync"
    outer = G._u8_files(bnr[0x640:])
    assert sorted(outer) == ["banner.bin", "icon.bin", "sound.bin"]
    sizes = struct.unpack(">3I", imet[0x4C:0x58])
    parts = {}
    for name in outer:
        o, n = outer[name]
        raw = bnr[0x640 + o : 0x640 + o + n]
        body = raw[0x20:]
        assert raw[:4] == b"IMD5" and hashlib.md5(body).digest() == raw[0x10:0x20]
        parts[name] = G._imd5_unwrap(raw)
    assert sizes == (len(parts["icon.bin"]), len(parts["banner.bin"]), len(parts["sound.bin"]))
    assert {"icon.brlyt", "icon.brlan"} <= set(G._u8_files(parts["icon.bin"]))
    assert {"banner.brlyt", "banner_Start.brlan", "banner_Loop.brlan"} <= set(G._u8_files(parts["banner.bin"]))
    bns = parts["sound.bin"]
    assert bns[:4] == b"BNS " and bns[0x20:0x24] == b"INFO"
    codec, loop, channels, _, rate = struct.unpack(">BBBBH", bns[0x28:0x2E])
    assert (codec, loop, channels, rate) == (0, 1, 1, 32000)
    # the channel's entry: its data offset (from DATA+8), then its coefficients' offset
    # (from INFO+8), as in the Wii's own banners (see the GameCube banner template)
    body = bns[0x28:]  # INFO+8, which the offsets count from
    (table,) = struct.unpack(">I", body[0x10:0x14])
    (entry,) = struct.unpack(">I", body[table : table + 4])
    data_off, coef_off, zero = struct.unpack(">III", body[entry : entry + 12])
    assert (data_off, coef_off, zero) == (0, 0x28, 0)
    coefs = struct.unpack(">16h", body[coef_off : coef_off + 32])
    _gain, ps = struct.unpack(">hH", body[coef_off + 32 : coef_off + 36])
    (data_at,) = struct.unpack(">I", bns[0x18:0x1C])
    assert any(coefs) and ps == bns[data_at + 8]  # the first frame's predictor and scale


def test_selftest_builds_the_channel(tmp_path, monkeypatch):
    """The packaged app's self-test builds Sync's channel with stub certificates."""
    from rewii.core import selftest

    monkeypatch.setattr(S, "bundled", lambda: app("1.2"))
    assert "ReWii Sync 1.2 and its channel WAD built and verified" in selftest.check_sync_channel(tmp_path)
