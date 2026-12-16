import hashlib
import struct
import zipfile

import pytest

from fakedisc import make_gc_iso
from rewii.core import forwarder as F
from rewii.core import gcforwarder as GC
from rewii.core.channels import build_channel, channel_problem
from rewii.core.config import Settings
from rewii.core.layout import DriveLayout

CERTS = bytes(2560)  # a stand-in certificate chain (the builders only embed it)


@pytest.fixture
def certs(monkeypatch):
    monkeypatch.setattr("rewii.core.nus.cert_chain", lambda: CERTS)


@pytest.fixture
def nin():
    # any libogc DOL with an argv area works as a stand-in for Nintendont
    return F.asset("ConfUsbLoaderFat.dol") + b"$$Version:6.510\0"


@pytest.fixture
def drive(tmp_path):
    lay = DriveLayout(tmp_path / "usb")
    lay.root.mkdir(parents=True, exist_ok=True)  # the drive is plugged in
    lay.ensure_dirs()
    game = lay.gc_game_file("GC TEST", "GTST01")
    game.parent.mkdir(parents=True)
    make_gc_iso(game)
    return lay, game


def _texts(banner: bytes) -> dict:
    body = banner[0x640:]
    f = GC._u8_files(body)
    o, s = f["banner.bin"]
    raw = GC._imd5_unwrap(body[o : o + s])
    ff = GC._u8_files(raw)
    o2, s2 = ff["banner.brlyt"]
    lyt = raw[o2 : o2 + s2]
    out = {}
    _m, _b, _v, size, hsz, nsec = struct.unpack(">4sHHIHH", lyt[:16])
    assert size == len(lyt)
    p = hsz
    for _ in range(nsec):
        kind, ssz = struct.unpack(">4sI", lyt[p : p + 8])
        if kind == b"txt1":
            name = lyt[p + 0x0C : p + 0x1C].split(b"\0")[0].decode()
            ln = struct.unpack(">H", lyt[p + 0x4C : p + 0x4E])[0]
            toff = struct.unpack(">I", lyt[p + 0x58 : p + 0x5C])[0]
            out[name] = lyt[p + toff : p + toff + ln].decode("utf-16-be").rstrip("\0")
        p += ssz
    return out


def test_gc_banner_from_disc(drive):
    _lay, game = drive
    gb = GC.read_gc_banner(game)
    assert gb.name == "GC TEST" and gb.company == "TESTCO."
    assert gb.rgba[:4] == bytes((255, 0, 0, 255))


def test_rgb5a3_roundtrip():
    import os

    px = bytes(b if i % 4 != 3 else 255 for i, b in enumerate(os.urandom(8 * 8 * 4)))
    back = GC.rgb5a3_decode(GC.rgb5a3_encode(px, 8, 8), 8, 8)
    assert all(abs(a - b) <= 8 for a, b in zip(px, back))


def test_banner_structure_preserved():
    banner = GC.build_gc_banner(
        "Kirby Air Ride", None, publisher="Nintendo", year="2003", game_id="GKYE01", synopsis="Race!"
    )
    imet = bytearray(banner[0x40:0x640])
    md5 = bytes(imet[0x5F0:0x600])
    imet[0x5F0:0x600] = bytes(16)
    assert hashlib.md5(imet).digest() == md5
    assert imet[0x5C : 0x5C + 28].decode("utf-16-be") == "Kirby Air Ride"
    t = _texts(banner)
    assert t["T_name"] == "Kirby Air Ride" and t["T_coder"] == "Nintendo" and t["T_PF"] == "GameCube"
    # same files, same order, same uncompressed sizes as the template
    tpl = F.asset("gc_banner_template.bnr")[0x640:]
    a, b = GC._u8_files(tpl), GC._u8_files(banner[0x640:])
    assert list(a) == list(b)
    for name in ("banner.bin", "icon.bin"):
        ra = GC._imd5_unwrap(tpl[a[name][0] : sum(a[name])])
        rb = GC._imd5_unwrap(banner[0x640:][b[name][0] : sum(b[name])])
        assert len(ra) == len(rb)
    assert tpl[a["sound.bin"][0] : sum(a["sound.bin"])] == banner[0x640:][b["sound.bin"][0] : sum(b["sound.bin"])]


def test_long_text_is_truncated_not_grown():
    banner = GC.build_gc_banner("X" * 300, None, synopsis="y" * 5000)
    t = _texts(banner)
    assert len(t["T_name"]) == 49 and len(t["T_long_descripti"]) < 1200


def test_titles_with_emoji_fit_their_fixed_size_fields():
    """Characters outside the basic plane take four UTF-16 bytes each: the text is cut by
    bytes (it used to be cut by characters and overflow, crashing the build)."""
    banner = GC.build_gc_banner("\U0001f3ae" * 300, None, synopsis="\U0001f600" * 5000)
    t = _texts(banner)
    assert t["T_name"] == "\U0001f3ae" * 24 and set(t["T_long_descripti"]) == {"\U0001f600"}
    assert GC._utf16("a\U0001f3aeb", 4) == "a".encode("utf-16-be")  # never half a character
    assert GC._utf16("ab", 80) == "ab".encode("utf-16-be")


def test_make_gc_channel(drive, tmp_path, certs, nin):
    lay, game = drive
    (lay.root / "nincfg.bin").write_bytes(
        GC.build_nin_cfg("/old.iso", "GOLD", None)[:8] + struct.pack(">III", 1 << 3 | 1 << 5, 0x10, 1) + bytes(528)
    )
    ci = GC.make_gc_channel(
        game, lay.root, tmp_path / "out", nintendont=nin, publisher="Pub", year="2001", cert_chain=CERTS
    )
    assert ci.channel_id == "GTST" and F.verify_wad(ci.path) == (True, "ok")
    assert F.channel_game_id(ci.path) == "GTST01"
    r = F.verify_unpack(ci.path.read_bytes())
    raw = F.read_argv_raw(r["contents"][1])
    a0, cfg = raw.split(b"\0", 1)
    assert a0 == b"usb:/apps/Nintendont/boot.dol"
    magic, ver, config, video, lang = struct.unpack(">5I", cfg[:20])
    assert (magic, ver) == (GC.NIN_MAGIC, GC.NIN_CFG_VERSION)
    assert config & GC.CFG_AUTO_BOOT and config & GC.CFG_USB and config & (1 << 5)  # inherited force-wide
    assert (video, lang) == (0x10, 1)
    assert cfg[20:60].split(b"\0")[0] == b"/games/GC TEST [GTST01]/game.iso"
    assert cfg[536:540] == b"GTST"
    from libWiiPy.title import wad as W

    w = W.WAD()
    w.load(ci.path.read_bytes())
    tmd = w.get_tmd_data()
    assert struct.unpack(">Q", tmd[0x184:0x18C])[0] == GC.IOS58
    assert struct.unpack(">I", tmd[0x1D8:0x1DC])[0] == 3


def test_gc_channel_rules(drive, tmp_path, certs, nin):
    lay, game = drive
    assert channel_problem("gc", 1, "GTST01", True)
    assert channel_problem("gc", 0, "GTST01", False)
    assert channel_problem("gc", 0, "GTST01", True) is None
    outside = make_gc_iso(tmp_path / "elsewhere.iso")
    with pytest.raises(F.ForwarderError):
        GC.make_gc_channel(outside, lay.root, tmp_path / "o", nintendont=nin, cert_chain=CERTS)
    s = Settings()
    ci = build_channel(game, s, layout=lay, nintendont=nin)
    assert ci.style == "original"


def test_old_nintendont_refused(drive, monkeypatch):
    lay, _ = drive
    d = lay.app_dir("Nintendont")
    d.mkdir(parents=True)
    (d / "boot.dol").write_bytes(b"x" * 100 + b"$$Version:5.400")
    with pytest.raises(GC.NintendontMissing):
        GC.get_nintendont_dol(lay.root, allow_download=False)
    (d / "boot.dol").write_bytes(b"x" * 100 + b"$$Version:6.510")
    assert GC.get_nintendont_dol(lay.root, allow_download=False).endswith(b"6.510")


def test_osc_repacked_zip_accepted_by_binary_hash(tmp_path):
    from rewii.core import osc

    dol = b"DOLDATA"
    z = tmp_path / "a.zip"
    with zipfile.ZipFile(z, "w") as zf:
        zf.writestr("apps/X/boot.dol", dol)
    app = osc.App(slug="X", name="X", archive_hash="0" * 32, binary_hash=hashlib.md5(dol).hexdigest())
    assert osc._archive_ok(app, z)
    app.binary_hash = "1" * 32
    assert not osc._archive_ok(app, z)


def test_gc_channel_uses_cheat_file(drive, tmp_path, certs, nin):
    lay, game = drive
    (lay.root / "codes").mkdir()
    (lay.root / "codes" / "GTST01.gct").write_bytes(b"\x00\xd0\xc0\xde" * 2)
    ci = GC.make_gc_channel(game, lay.root, tmp_path / "out", nintendont=nin, cert_chain=CERTS)
    cfg = F.read_argv_raw(F.verify_unpack(ci.path.read_bytes())["contents"][1]).split(b"\0", 1)[1]
    config = struct.unpack(">I", cfg[8:12])[0]
    assert config & GC.CFG_CHEATS and config & GC.CFG_CHEAT_PATH
    assert cfg[275:300].split(b"\0")[0] == b"/codes/GTST01.gct"


# --------------------------------------------------------------------------- moved games
@pytest.fixture
def gc_env(drive, tmp_path, monkeypatch, nin):
    """A drive with a GameCube game and a library; channel builds work offline."""
    from test_wad import CERTS as VALID_CERTS  # parseable, so the WAD scan can read the channels

    monkeypatch.setattr("rewii.core.nus.cert_chain", lambda: VALID_CERTS)
    monkeypatch.setattr(GC, "get_nintendont_dol", lambda layout, allow_download=True: nin)
    s = Settings()
    lay, game = drive
    return s, lay, game


def test_renamed_gamecube_game_gets_its_channel_rebuilt(gc_env):
    from rewii.core import channels as CH
    from rewii.core import games as G

    s, lay, game = gc_env
    ci = build_channel(game, s, layout=lay, title="GC Test")
    assert ci.path.parent == lay.wad  # straight into wad/
    assert CH.find_moved_gamecube_channels(lay) == []  # the channel finds its game
    assert F.gamecube_channel_path(ci.path) == ("GTST01", "/games/GC TEST [GTST01]/game.iso")

    g = next(x for x in G.scan_drive(lay) if x.game_id == "GTST01")
    g.path.parent.rename(lay.gc_games / "Renamed Game [GTST01]")  # the game's folder is renamed
    moved = CH.find_moved_gamecube_channels(lay)
    assert [m.game_id for m in moved] == ["GTST01"] and moved[0].can_rebuild
    assert [p.parent for p in moved[0].wads] == [lay.wad]
    from rewii.core import health as H

    found = {f.id: f for f in H.check(lay)}
    assert found["gc_channel_moved"].fix_id == "rebuild_gc_channels"  # the drive check says so too

    built, problems = CH.rebuild_moved_channels(s, lay, moved)
    assert problems == [] and len(built) == 1
    new = built[0]
    assert new.channel_id == ci.channel_id  # same ID: reinstalling replaces it
    assert F.gamecube_channel_path(new.path)[1] == "/games/Renamed Game [GTST01]/game.iso"
    # exactly one channel for the game is left in wad/
    assert [p.name for p in lay.wad.glob("*.wad")] == [new.path.name]
    assert CH.find_moved_gamecube_channels(lay) == []


def test_channel_for_a_removed_game_is_reported_not_rebuilt(gc_env):
    from rewii.core import channels as CH
    from rewii.core import games as G

    s, lay, game = gc_env
    build_channel(game, s, layout=lay)
    G.remove_game(lay, next(x for x in G.scan_drive(lay) if x.game_id == "GTST01"))
    moved = CH.find_moved_gamecube_channels(lay)
    assert len(moved) == 1 and not moved[0].can_rebuild
    built, problems = CH.rebuild_moved_channels(s, lay, moved)
    assert built == [] and "isn't on the drive any more" in problems[0]


def test_cli_fix_layout_rebuilds_moved_channels(gc_env, capsys, monkeypatch):
    from rewii import __main__ as entry
    from rewii import cli

    s, lay, game = gc_env
    monkeypatch.setattr(Settings, "load", classmethod(lambda cls, path=None: s))
    monkeypatch.setattr(cli, "_titles", lambda settings: {"GTST01": "Proper Title"}.get)
    monkeypatch.setattr(cli, "_title_db", lambda settings: None)
    ci = build_channel(game, s, layout=lay)
    # the game ends up loose in games/ (as some other tool might leave it); fix-layout moves it
    # into a folder named after its proper title - not where the channel looks
    loose = lay.gc_games / "loose.iso"
    game.rename(loose)
    game.parent.rmdir()
    assert entry.main(["games", "fix-layout", "--drive", str(lay.root)]) == 0
    out = capsys.readouterr().out
    assert "Proper Title [GTST01]" in out
    assert "rebuilt channel" in out and ci.channel_id in out
    # and when the game goes back to where the channel looks, nothing needs rebuilding
    capsys.readouterr()
    assert not __import__("rewii.core.channels", fromlist=["x"]).find_moved_gamecube_channels(lay)


def test_gc_channel_gets_the_case_and_disc_art_for_its_tile(gc_env, monkeypatch):
    """The tile's case comes from GameTDB's full cover and its disc from the disc art,
    fetched (or taken from the cache) along with the front cover."""
    import io

    from PIL import Image

    from rewii.core import channels as CH

    def png(color, size=(160, 224)):
        buf = io.BytesIO()
        Image.new("RGB", size, color).save(buf, "PNG")
        return buf.getvalue()

    asked, seen = [], {}
    monkeypatch.setattr(CH, "cover_for_channel", lambda gid, lang="EN": png((200, 30, 40)))
    monkeypatch.setattr(CH, "art_for_channel", lambda gid, kind, lang="EN": asked.append(kind) or png((9, 9, 9)))
    real = GC.make_gc_channel

    def spy(*a, **k):
        seen.update(k)
        return real(*a, **k)

    monkeypatch.setattr(GC, "make_gc_channel", spy)
    s, lay, game = gc_env
    build_channel(game, s, layout=lay)
    assert asked == ["coverfullHQ", "disc"] and seen["full_png"] and seen["disc_png"]


def test_art_for_channel_uses_the_cache_then_gametdb(monkeypatch, tmp_path):
    from rewii.core import channels as CH
    from rewii.core import covers

    monkeypatch.setattr(covers, "cache_path", lambda gid, kind: tmp_path / kind / f"{gid}.png")
    monkeypatch.setattr(
        covers,
        "cached_cover_path",
        lambda gid, kind: covers.cache_path(gid, kind) if covers.cache_path(gid, kind).is_file() else None,
    )
    calls = []
    monkeypatch.setattr(covers, "download_cover", lambda gid, kind, lang="EN": calls.append(kind) or (b"PNG", "US"))
    assert CH.art_for_channel("GTST01", "disc") == b"PNG" and calls == ["disc"]
    assert CH.art_for_channel("GTST01", "disc") == b"PNG" and calls == ["disc"]  # cached now

    def offline(*a, **k):
        raise OSError("offline")

    monkeypatch.setattr(covers, "download_cover", offline)
    assert CH.art_for_channel("GTST01", "coverfullHQ") is None  # a tile without it, not a failure
