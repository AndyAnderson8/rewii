import shutil

import pytest

from fakedisc import imet_banner, make_ciso, make_gc_iso, make_wii_iso
from rewii.core import disc as D
from rewii.core import forwarder as F
from rewii.core import games as G
from rewii.core.config import Settings
from rewii.core.layout import DriveLayout, game_folder_name, safe_name
from rewii.core.wbfs import WbfsPartition, write_wbfs

CERTS = bytes(2560)  # a stand-in certificate chain (the builders only embed it)


@pytest.fixture(autouse=True)
def private_cache(tmp_path, monkeypatch):
    """Keep the work folder for joins/conversions out of the real user cache."""
    from rewii.core import config

    monkeypatch.setattr(config, "cache_dir", lambda: tmp_path / "cache")
    (tmp_path / "cache").mkdir()


@pytest.fixture
def wii(tmp_path):
    return make_wii_iso(tmp_path / "game.iso")


@pytest.fixture
def lay(tmp_path):
    l = DriveLayout(tmp_path / "drive")
    l.root.mkdir(parents=True, exist_ok=True)  # the drive is plugged in
    l.ensure_dirs()
    return l


@pytest.fixture
def settings(tmp_path):
    s = Settings()
    return s


def test_sniff_and_info(wii, tmp_path):
    assert D.sniff_format(wii) == "ISO"
    i = D.disc_info(wii)
    assert (i.game_id, i.title, i.platform, i.region) == ("RTST01", "TEST GAME", "wii", "NTSC-K")
    gc = make_gc_iso(tmp_path / "gc.iso")
    assert D.disc_info(gc).platform == "gc"
    (tmp_path / "x.rvz").write_bytes(b"RVZ\x01" + bytes(100))
    with pytest.raises(D.NeedsConversion):
        D.open_disc(tmp_path / "x.rvz")


def test_partition_decrypt_and_fst(wii):
    with D.open_disc(wii) as d:
        assert D.read_wii_file(d, "opening.bnr") == imet_banner()
        assert D.read_wii_file(d, "data.bin") == b"\x5a" * 70000
        used = D.used_sectors(d)
        assert 3 < sum(used) < 20


def test_wbfs_roundtrip(wii, tmp_path):
    with D.open_disc(wii) as d:
        paths = write_wbfs(d, tmp_path / "RTST01.wbfs")
        used = D.used_sectors(d)
        with D.open_disc(paths[0]) as w:
            assert w.format == "WBFS"
            for s, u in enumerate(used):
                if u:
                    assert w.read(s * D.WII_SECTOR, D.WII_SECTOR) == d.read(s * D.WII_SECTOR, D.WII_SECTOR)
            assert D.read_wii_file(w, "data.bin") == b"\x5a" * 70000


def test_wbfs_split(wii, tmp_path):
    with D.open_disc(wii) as d:
        paths = write_wbfs(d, tmp_path / "RTST01.wbfs", split=3 * 1024 * 1024)
    assert len(paths) >= 2 and paths[1].suffix == ".wbf1"
    assert all(p.stat().st_size <= 3 * 1024 * 1024 for p in paths)
    with D.open_disc(paths[0]) as w:
        assert D.read_wii_file(w, "data.bin") == b"\x5a" * 70000


def test_ciso_reader(wii, tmp_path):
    c = make_ciso(wii, tmp_path / "g.ciso")
    with D.open_disc(c) as r:
        assert r.format == "CISO"
        assert D.read_wii_file(r, "data.bin") == b"\x5a" * 70000


def test_verify(wii, tmp_path):
    assert G.verify_game(wii).ok
    # corrupt one byte of encrypted data in the first cluster
    with open(wii, "r+b") as f:
        f.seek(0x50000 + 0x20000 + 0x1000)
        b = f.read(1)
        f.seek(-1, 1)
        f.write(bytes([b[0] ^ 0xFF]))
    r = G.verify_game(wii)
    assert not r.ok and r.bad_clusters == 1


def test_install_scan_remove(wii, lay, tmp_path):
    g = G.install_game(lay, wii, title="Test: Game?")
    assert g.path == lay.wbfs / "Test Game [RTST01]" / "RTST01.wbfs"
    gc = G.install_game(lay, make_gc_iso(tmp_path / "gc.iso"))  # shrunk: stored as CISO
    assert gc.path == lay.gc_games / "GC TEST [GTST01]" / "game.ciso" and gc.fmt == "CISO"
    d2 = G.install_game(lay, make_gc_iso(tmp_path / "gc2.iso", title="Other", disc=1), scrub=False)
    assert d2.path == lay.gc_games / "GC TEST [GTST01]" / "disc2.iso"
    games = G.scan_drive(lay)
    assert {x.key for x in games} == {"RTST01:0", "GTST01:0", "GTST01:1"}
    assert all(not x.problem for x in games)
    assert games[0].title == "Test Game"  # folder title preferred over disc title
    with pytest.raises(G.GameError):
        G.install_game(lay, wii)
    G.remove_game(lay, g)
    assert not (lay.wbfs / "Test Game [RTST01]").exists()


def test_normalize(wii, lay):
    shutil.copy(wii, lay.wbfs / "random name.iso")
    assert G.scan_drive(lay)[0].problem == "misplaced"
    msgs = G.normalize_drive(lay)
    assert len(msgs) == 1
    assert (lay.wbfs / "TEST GAME [RTST01]" / "RTST01.iso").exists()
    assert not G.scan_drive(lay)[0].problem


def test_wbfs_partition_migration(wii, lay, settings, tmp_path):
    # build a tiny raw WBFS partition with one disc in slot 0
    with D.open_disc(wii) as d:
        wf = write_wbfs(d, tmp_path / "one.wbfs")[0]
    img = tmp_path / "part.img"
    data = bytearray(wf.read_bytes())
    data[12] = 1
    img.write_bytes(data)
    p = WbfsPartition(img)
    assert [g.game_id for g in p.games()] == ["RTST01"]
    p.close()
    out = tmp_path / "out"
    out.mkdir()
    msgs = G.migrate_wbfs_partition(img, lay, out)
    assert len(msgs) == 2
    assert G.scan_drive(lay)[0].game_id == "RTST01"
    assert [p.name for p in out.iterdir()] == ["TEST GAME [RTST01].wbfs"]


def test_layout_names():
    assert safe_name('A/B:C*?"<>|') == "ABC"
    assert game_folder_name("Mario Kart Wii", "RMCE01") == "Mario Kart Wii [RMCE01]"


# ------------------------------------------------------------------ forwarder
@pytest.fixture
def certs(monkeypatch):
    monkeypatch.setattr("rewii.core.nus.cert_chain", lambda: CERTS)


def test_channel_styles(wii, tmp_path, certs):
    for style in F.STYLES:
        ci = F.make_channel(wii, tmp_path / style, style=style, cover_png=None, cert_chain=CERTS)
        assert F.verify_wad(ci.path) == (True, "ok")
        assert F.channel_game_id(ci.path) == "RTST01"
        assert ci.channel_id == "UTST"
        dol = F.verify_unpack(ci.path.read_bytes())["contents"][1]
        # always d2x's slot 249 (the FAT build would otherwise want Hermes' cIOS 222)
        want = ["rewii", "ios=249", "partition=FAT1"] + (["intro=0"] if style != "original" else [])
        assert F.read_argv(dol) == want
    # the WAD list asks for just the loader: one small partial read, not a second full parse
    assert F.read_wad_content(ci.path, 1) == dol and F.read_wad_content(ci.path, 9) is None
    assert F.read_wad_content(ci.path, 1, max_size=10) is None
    junk = tmp_path / "junk.wad"
    junk.write_bytes(b"not a wad at all" * 10)
    assert F.channel_game_id(junk) is None


def test_channel_refuses_brick_games(tmp_path, certs):
    p = make_wii_iso(tmp_path / "mp9.iso", game_id="SSQE01")
    with pytest.raises(F.BannerBrickRisk):
        F.make_channel(p, tmp_path, cert_chain=CERTS)


def test_channel_rejects_gamecube(tmp_path, certs):
    with pytest.raises(F.ForwarderError):
        F.make_channel(make_gc_iso(tmp_path / "gc.iso"), tmp_path, cert_chain=CERTS)


def test_splash_fits():
    from PIL import Image
    import io

    img = Image.effect_noise((300, 420), 80).convert("RGB")  # noise: as big as a cover gets
    buf = io.BytesIO()
    img.save(buf, "PNG")
    png = F.splash_png(buf.getvalue(), title="Noise", details="Nobody · 2025")
    assert len(png) <= F.SPLASH_MAX
    im = Image.open(io.BytesIO(png))
    assert im.size == (640, 480) and im.mode == "RGB"


def _spread_gc_iso(path):
    """A full-size GameCube image whose one file sits near the end of the disc (as real
    games put theirs), with junk in between that the game never reads."""
    from rewii.core.disc import GC_DISC_SIZE

    iso = make_gc_iso(path, size=GC_DISC_SIZE)
    with open(iso, "r+b") as f:
        from rewii.core.disc import parse_fst

        files, _ = parse_fst(lambda o, s: (f.seek(o), f.read(s))[1], 0)
        f.seek(files[0].offset)
        data = f.read(files[0].size)
        end = GC_DISC_SIZE - 0x100000  # move the file to the outer edge
        f.seek(end)
        f.write(data)
        f.seek(0x424)
        fst_off = int.from_bytes(f.read(4), "big")
        f.seek(fst_off + 12 + 4)  # first file entry's offset
        f.write(end.to_bytes(4, "big"))
        f.seek(0x10000000)
        f.write(b"junk" * 1000)  # unused space with something in it
    return iso


def test_a_gamecube_game_is_shrunk_to_a_ciso_that_reads_the_same(tmp_path, lay):
    from rewii.core import ciso
    from rewii.core.disc import GC_DISC_SIZE, open_disc, parse_fst

    iso = _spread_gc_iso(tmp_path / "gc.iso")
    out = tmp_path / "gc.ciso"
    with open_disc(iso) as d:
        ciso.write_ciso(d, out)
    assert out.stat().st_size < 10 * 1024 * 1024 < iso.stat().st_size
    with open_disc(iso) as a, open_disc(out) as b:
        assert b.format == "CISO" and b.size == GC_DISC_SIZE  # not mistaken for a Wii disc
        files, layout = parse_fst(a.read, 0)
        for f in files:
            assert a.read(f.offset, f.size) == b.read(f.offset, f.size)
        for off, size in layout.values():
            assert a.read(off, size) == b.read(off, size)
        assert b.read(0x10000000, 4) == bytes(4)  # the unused junk is left out
    # one already on the drive: the drive check offers it, shrinking replaces the image
    folder = lay.gc_games / "GC TEST [GTST01]"
    folder.mkdir(parents=True)
    import shutil

    shutil.copy(iso, folder / "game.iso")
    from rewii.core import health as H

    found = [f for f in H.check(lay) if f.id == "shrink_games"]
    assert found and found[0].data["paths"] == [str(folder / "game.iso")]
    g = G.scan_drive(lay)[0]
    assert G.can_shrink(g)
    G.shrink_game(lay, g)
    assert [p.name for p in folder.iterdir()] == ["game.ciso"]
    g = G.scan_drive(lay)[0]
    assert g.fmt == "CISO" and not g.problem and not G.can_shrink(g)
    assert not [f for f in H.check(lay) if f.id == "shrink_games"]
    assert G.verify_game(g.path).ok


def test_a_game_in_the_other_consoles_folder_is_misplaced(tmp_path, lay):
    import shutil

    folder = lay.wbfs / "GC TEST [GTST01]"
    folder.mkdir(parents=True)
    shutil.copy(make_gc_iso(tmp_path / "gc.iso"), folder / "GTST01.iso")  # a GameCube game in wbfs/
    (g,) = G.scan_drive(lay)
    assert g.problem == G.MISPLACED
    G.normalize_drive(lay)
    (g,) = G.scan_drive(lay)
    assert g.path.parent.parent == lay.gc_games and not g.problem  # moved where Nintendont looks
