"""Regression tests for the December 2026 code review (drives, formatting, drive check, games)."""

from __future__ import annotations

import plistlib
import re
import struct
from pathlib import Path

import pytest

from rewii import cli
from rewii.core import disc as D
from rewii.core import drives as DR
from rewii.core import fat32
from rewii.core import fileops as FO
from rewii.core import formatting as FM
from rewii.core import games as G
from rewii.core import health as H
from rewii.core.layout import DriveLayout
from fakedisc import PART_OFF, make_wii_iso


# ------------------------------------------------------------------ drive detection
def _lsblk(name: str, **kw) -> dict:
    node = {
        "name": name,
        "path": f"/dev/{name}",
        "type": "disk",
        "size": 32_000_000_000,
        "rm": False,
        "hotplug": True,
        "tran": "mmc",
        "children": [],
    }
    node.update(kw)
    return node


def test_internal_emmc_is_not_a_removable_drive():
    """A laptop's soldered-in eMMC is "hot-pluggable" to the kernel; an SD card in a slot really is."""
    doc = {
        "blockdevices": [
            _lsblk("mmcblk0"),
            _lsblk("mmcblk0boot0", size=4 << 20),
            _lsblk("mmcblk0boot1", size=4 << 20),
            _lsblk("mmcblk0rpmb", size=4 << 20),
            _lsblk("mmcblk1"),
        ]
    }
    kinds = {"mmcblk0": "MMC", "mmcblk1": "SD"}
    ds = {d.device: d for d in DR.parse_lsblk(doc, mmc_kind=lambda n: kinds.get(n, ""))}
    assert set(ds) == {"/dev/mmcblk0", "/dev/mmcblk1"}  # no boot/RPMB areas
    assert not ds["/dev/mmcblk0"].removable and ds["/dev/mmcblk1"].removable
    with pytest.raises(FM.FormatRefused, match="internal"):
        FM.plan_format(ds["/dev/mmcblk0"], platform="linux")


def test_mac_card_in_the_builtin_slot_is_listed_but_internal_disks_never_are():
    card = {
        "Content": "FDisk_partition_scheme",
        "DeviceIdentifier": "disk2",
        "Size": 32_000_000_000,
        "Partitions": [
            {
                "Content": "Windows_FAT_32",
                "DeviceIdentifier": "disk2s1",
                "Size": 31_000_000_000,
                "MountPoint": "/Volumes/WII",
            }
        ],
    }
    ssd = {"Content": "GUID_partition_scheme", "DeviceIdentifier": "disk0", "Size": 500_000_000_000, "Partitions": []}
    second = {
        "Content": "GUID_partition_scheme",
        "DeviceIdentifier": "disk1",
        "Size": 500_000_000_000,
        "Partitions": [],
    }
    infos = {
        "disk2": {"BusProtocol": "Secure Digital", "Internal": True, "RemovableMedia": True},
        "disk0": {"BusProtocol": "Apple Fabric", "Internal": True, "RemovableMedia": False},
        "disk1": {"BusProtocol": "SATA", "Internal": True, "RemovableMedia": False},
        "disk2s1": {"FilesystemType": "msdos", "MountPoint": "/Volumes/WII"},
        "/": {"ParentWholeDisk": "disk0"},
    }

    def run_bytes(args):
        if args[:3] == ["diskutil", "list", "-plist"]:
            found = [] if args[3:] == ["external"] else [ssd, second, card]
            return plistlib.dumps({"AllDisksAndPartitions": found})
        return plistlib.dumps(infos[args[-1]])

    ds = DR.list_drives(platform="darwin", bytes_runner=run_bytes, do_enrich=False)
    assert [d.device for d in ds] == ["/dev/disk2"] and ds[0].removable and not ds[0].is_system
    every = {d.device: d for d in DR.parse_diskutil({"AllDisksAndPartitions": [ssd, second, card]}, infos, ["disk0"])}
    assert every["/dev/disk0"].is_system and every["/dev/disk1"].is_system  # internal, not a card


def test_a_path_on_no_listed_drive_is_still_described(tmp_path):
    d = DR.drive_for_path(tmp_path, drives=[])
    assert d is not None and d.mount_point  # the temp folder's own volume, whatever it is


# ------------------------------------------------------------------ formatting
def test_format_helper_reports_why_it_failed(tmp_path, monkeypatch, capsys):
    """The elevated helper's reason reaches the app (it used to be "code 1" only)."""
    result = tmp_path / "result.txt"
    result.write_text("")
    monkeypatch.setattr(DR, "list_drives", lambda **kw: [])
    code = cli.main(["format-drive", "--drive-id", "sdb:X:1", "--confirm", "sdb:X:1", "--result-file", str(result)])
    assert code == 2 and "no longer connected" in result.read_text()
    # the helper only ever writes into the file the app made for it - it never creates one
    FM.write_result(str(tmp_path / "new.txt"), "x")
    assert not (tmp_path / "new.txt").exists()
    if hasattr(tmp_path, "symlink_to"):
        target = tmp_path / "target.txt"
        target.write_text("keep")
        (tmp_path / "link.txt").symlink_to(target)
        FM.write_result(str(tmp_path / "link.txt"), "x")
        assert target.read_text() == "keep"
    assert "--result-file" in FM.helper_args("d", result_file="r") and "--result-file" not in FM.helper_args("d")


def test_run_format_helper_keeps_the_helper_off_the_terminal(monkeypatch):
    seen = {}

    class Proc:
        def __init__(self, argv, **kw):
            seen.update(kw, argv=argv)
            Path(argv[argv.index("--result-file") + 1]).write_text("format failed: the drive is in use")

        def wait(self):
            return 1

    real_init = Proc.__init__
    monkeypatch.setattr(FM, "relaunch_elevated_command", lambda args=(), platform=None: ("pkexec", ["pkexec", *args]))
    monkeypatch.setattr(FM.subprocess, "Popen", Proc)
    assert FM.run_format_helper("sdb:X:1") == (1, "format failed: the drive is in use")
    # stopped part-way (its window closed, the process killed): never "nothing was changed"
    monkeypatch.setattr(
        Proc,
        "__init__",
        lambda self, argv, **kw: Path(argv[argv.index("--result-file") + 1]).write_text(FM.HELPER_STARTED) and None,
    )
    code, why = FM.run_format_helper("sdb:X:1")
    assert code == 1 and "interrupted" in why and "formatted again" in why
    # the password prompt was closed: the helper never ran, so nothing was written
    monkeypatch.setattr(Proc, "__init__", lambda self, argv, **kw: None)
    assert "nothing was changed" in FM.run_format_helper("sdb:X:1")[1]
    monkeypatch.setattr(Proc, "__init__", real_init)
    assert seen["stdout"] == seen["stderr"] == seen["stdin"] == FM.subprocess.DEVNULL
    assert not Path(seen["argv"][seen["argv"].index("--result-file") + 1]).exists()  # cleaned up
    FM.run_format_helper("sdb:X:1", in_terminal=True)
    assert seen["stdout"] is None and seen["stdin"] is None  # sudo may ask there


def test_old_partition_data_at_the_real_end_of_a_big_drive_is_wiped(tmp_path, monkeypatch):
    """A drive larger than the volume (over 2 TiB in real life): its last megabyte holds an
    old GPT's backup header, which lies beyond the end of the FAT32 volume."""
    img = tmp_path / "big.img"
    volume, device = 64 << 20, 96 << 20
    with open(img, "wb") as f:
        f.truncate(device)
        f.seek(device - 512)
        f.write(b"EFI PART" + b"\xaa" * 504)
        f.seek(volume + 4096)
        f.write(b"user data between")  # not at the end: left alone
    with open(img, "r+b") as f:
        fat32.format_fat32(f, volume, device_size=device)
    data = img.read_bytes()
    assert data[device - 512 :] == bytes(512) and data[volume + 4096 : volume + 4113] == b"user data between"
    assert len(data) == device


# ------------------------------------------------------------------ drive check
@pytest.fixture
def lay(tmp_path) -> DriveLayout:
    lay = DriveLayout(tmp_path / "drive")
    lay.root.mkdir()
    lay.ensure_dirs()
    return lay


def test_cleanup_leaves_the_users_own_partial_folders_alone(lay):
    import os
    import time

    own = lay.root / "Photos" / "Holiday.partial"
    ours = lay.root / "saves" / "x.rewii-old"
    for d in (own, ours):
        d.mkdir(parents=True)
        (d / "f").write_bytes(b"x")
    old = time.time() - 3 * 86400
    for p in (own / "f", own, ours / "f", ours):
        os.utime(p, (old, old))
    found = set(H._walk_temp(lay.root))
    assert ours in found and own not in found


def test_split_rollback_does_not_double_the_file_when_truncate_fails(tmp_path, monkeypatch):
    f = tmp_path / "GAME01.wbfs"
    data = bytes(range(256)) * 4096  # 1 MiB
    f.write_bytes(data)
    calls = []

    class Flaky:
        """The game file, whose first truncate (the cut after the first part) fails."""

        def __init__(self, fh):
            self.fh = fh

        def __getattr__(self, name):
            return getattr(self.fh, name)

        def __enter__(self):
            return self

        def __exit__(self, *exc):
            self.fh.close()

        def truncate(self, size=None):
            calls.append(size)
            if len(calls) == 1:
                raise OSError(5, "Input/output error")
            return self.fh.truncate(size)

    def opener(path, mode="r", *a, **kw):
        fh = open(path, mode, *a, **kw)
        return Flaky(fh) if Path(path) == f and mode == "r+b" else fh

    monkeypatch.setattr(H, "open", opener, raising=False)
    with pytest.raises(OSError):
        H.split_file(f, 256 * 1024)
    assert f.read_bytes() == data  # whole again - not longer
    assert [p.name for p in tmp_path.iterdir()] == ["GAME01.wbfs"]


def test_moving_a_split_game_is_all_or_nothing(lay, tmp_path, monkeypatch):
    """The drive check and `games fix-layout` share one mover; a failed second part is undone."""
    from rewii.core import wbfs as W

    with D.open_disc(make_wii_iso(tmp_path / "g.iso", "RSPE01", "Sports")) as d:
        parts = W.write_wbfs(d, lay.wbfs / "loose.wbfs", split=3 << 20)
    assert len(parts) > 1
    real, n = FO.rename_path, []

    def flaky(src, dst):
        n.append(dst)
        if len(n) == 2:
            raise OSError(5, "Input/output error")
        real(src, dst)

    monkeypatch.setattr(G, "rename_path", flaky)
    finding = next(x for x in H.check(lay) if x.fix_id == H.Fix.MOVE_WII_GAME)
    with pytest.raises(OSError):
        H.fix(lay, finding)
    assert sorted(p.name for p in lay.wbfs.iterdir()) == sorted(p.name for p in parts)  # back where it was
    monkeypatch.setattr(G, "rename_path", real)
    assert H.fix(lay, finding)
    assert (lay.wbfs / "Sports [RSPE01]" / "RSPE01.wbfs").is_file() and (
        lay.wbfs / "Sports [RSPE01]" / "RSPE01.wbf1"
    ).is_file()


# ------------------------------------------------------------------ games
def test_a_partition_listed_many_times_is_checked_once(tmp_path):
    iso = make_wii_iso(tmp_path / "g.iso", "RSPE01", "Sports")
    with D.open_disc(iso) as d:
        once = len(D.wii_partitions(d))
    with open(iso, "r+b") as f:  # the same partition, 60 times over
        f.seek(0x40000)
        f.write(struct.pack(">II", 60, 0x40020 >> 2))
        f.seek(0x40020)
        f.write(struct.pack(">II", PART_OFF >> 2, 0) * 60)
    with D.open_disc(iso) as d:
        assert len(D.wii_partitions(d)) == once
    assert G.verify_game(iso).ok


def test_unknown_home_folder_in_a_path_is_just_a_missing_path(tmp_path, monkeypatch, capsys):
    assert FO.user_path("~no-such-user-xyz/x") == Path("~no-such-user-xyz/x")
    from rewii import __main__ as entry

    assert entry.main(["--drive", "~no-such-user-xyz/x"]) == 2
    assert "isn't there" in capsys.readouterr().err
    monkeypatch.setenv("REWII_CONFIG_DIR", str(tmp_path / "cfg"))
    from rewii.core.config import config_dir

    assert config_dir() == tmp_path / "cfg"


def test_the_windows_drive_query_asks_for_every_field_the_parser_reads():
    """A field dropped from the PowerShell query silently becomes None in the parser
    (PartitionNumber went missing once: every letterless partition became "Partition0")."""
    import inspect

    read = set(re.findall(r'\.get\("([A-Za-z]+)"\)', inspect.getsource(DR.parse_windows)))
    read -= {"disks", "partitions", "volumes", "systemdrive"}
    missing = sorted(k for k in read if not re.search(rf"\b{k}\b", DR.WINDOWS_PS))
    assert read and not missing, missing
    doc = {
        "disks": [{"Number": 3, "Size": 10**10, "BusType": "USB", "PartitionStyle": "MBR"}],
        "partitions": [{"DiskNumber": 3, "PartitionNumber": 2, "Size": 10**9, "Type": "Unknown"}],
        "volumes": [],
        "systemdrive": "C:",
    }
    (d,) = DR.parse_windows(doc)
    assert [v.device for v in d.volumes] == ["\\\\.\\Harddisk3Partition2"]


def test_one_timeout_is_not_being_offline(tmp_path, monkeypatch):
    """Only a failure to connect at all stops a cover run; a single timed-out request doesn't."""
    import httpx
    from rewii.core import config, covers, net
    from rewii.core.config import Settings

    monkeypatch.setattr(config, "cache_dir", lambda: tmp_path / "cache")
    png = b"\x89PNG\r\n\x1a\n" + b"\0" * 5000
    n = []

    def handler(req):
        n.append(1)
        if len(n) == 1:
            raise httpx.ReadTimeout("timed out")
        return httpx.Response(200, content=png)

    net.set_client(httpx.Client(transport=httpx.MockTransport(handler)))
    try:
        lay = DriveLayout(tmp_path / "usb")
        lay.root.mkdir()
        rep = covers.fetch_covers(
            lay, [f"R{i:02d}E01" for i in range(6)], ["cover"], Settings(), wiiflow=False, workers=1
        )
        assert rep.count("ok") == 6 and not rep.errors  # the timed-out one got its next region
    finally:
        net.set_client(None)


def test_bracketed_words_next_to_the_id():
    from rewii.core import ids

    assert ids.id_in_brackets("Mario Kart [RMCP01] [Europe]") == "RMCP01"
    assert ids.id_in_brackets("Mario Kart [Europe] [RMCP01]") == "RMCP01"
    assert ids.id_in_brackets("Homebrew [Rabc01]") == "Rabc01" and ids.id_in_brackets("x [RMCP01] [RMCE01]") == "RMCE01"


def test_a_path_under_an_automount_is_described_by_the_real_filesystem(monkeypatch, tmp_path):
    from collections import namedtuple

    Part = namedtuple("Part", "device mountpoint fstype opts")
    here = str(tmp_path)
    monkeypatch.setattr(
        DR.psutil,
        "disk_partitions",
        lambda all=False: [
            Part("/dev/root", "/", "ext4", ""),
            Part("systemd-1", here, "autofs", ""),
            Part("//nas/share", here, "cifs", ""),
        ],
    )
    d = DR.drive_for_path(tmp_path, drives=[])
    assert d is not None and d.device == "//nas/share"


def test_drive_history_is_plain_text_kept_small_and_never_fails(tmp_path, monkeypatch):
    from rewii.core import layout as L

    lay = DriveLayout(tmp_path / "usb")
    lay.note_history("nothing: the drive isn't there")  # no error, and nothing created
    assert not (tmp_path / "usb").exists()
    lay.root.mkdir()
    monkeypatch.setattr(L, "HISTORY_MAX_BYTES", 2000)
    for i in range(100):
        lay.note_history(f"Adding game {i}\n(two lines)")
    lines = lay.history.read_text().splitlines()
    assert len(lay.history.read_bytes()) <= 2000 and lines[-1].endswith("Adding game 99 (two lines)")
    assert all("  ReWii " in x for x in lines)  # whole lines only, after trimming


def test_the_cover_launch_screen_is_a_full_colour_loading_screen():
    import io
    import random
    from PIL import Image
    from rewii.core import forwarder as F

    rnd = random.Random(1)
    cover = Image.new("RGB", (300, 420))
    for _ in range(4000):  # a busy cover, many colours
        x, y = rnd.randrange(300), rnd.randrange(420)
        cover.paste(tuple(rnd.randrange(256) for _ in range(3)), (x, y, x + 9, y + 9))
    buf = io.BytesIO()
    cover.save(buf, "PNG")
    for title in ("Mario Kart Wii", "The Legend of Zelda: Twilight Princess " * 4, ""):
        png = F.splash_png(buf.getvalue(), title=title, details="Nintendo · 2008")
        im = Image.open(io.BytesIO(png))
        assert im.mode == "RGB" and im.size == (640, 480)  # the loader refuses palette PNGs
        assert im.getpixel((2, 2)) == (F.SPLASH_BG if title else (0, 0, 0))  # never a tinted background
        if title:
            assert im.getpixel((620, 240)) == F.SPLASH_BG and im.getpixel((30, 240)) == F.SPLASH_BG
        # in the middle of the screen: as much room above as below
        rows = [y for y in range(480) if any(im.getpixel((x, y)) != im.getpixel((2, 2)) for x in range(0, 640, 3))]
        assert abs(rows[0] - (479 - rows[-1])) <= 6, (rows[0], rows[-1])
    assert Image.open(io.BytesIO(F.splash_png(None, title="Mario Kart Wii"))).mode == "RGB"  # no cover: text only


def test_the_classic_windows_console_gets_only_characters_its_font_has(monkeypatch):
    from textual import _border
    from textual.scrollbar import ScrollBarRender
    from rewii.tui import glyphs

    monkeypatch.setattr(_border, "BORDER_CHARS", dict(_border.BORDER_CHARS))
    monkeypatch.setattr(_border, "BORDER_LOCATIONS", dict(_border.BORDER_LOCATIONS))
    monkeypatch.setattr(ScrollBarRender, "VERTICAL_BARS", list(ScrollBarRender.VERTICAL_BARS))
    monkeypatch.setattr(ScrollBarRender, "HORIZONTAL_BARS", list(ScrollBarRender.HORIZONTAL_BARS))
    glyphs.adapt_textual()  # not Windows: nothing changes
    assert "▊" in str(_border.BORDER_CHARS["tall"])
    monkeypatch.setattr(glyphs, "limited_font", lambda: True)
    glyphs.adapt_textual()
    # Consolas: box drawing, full and half blocks, a few shades - no partial blocks
    consolas = set(" █▀▄▌▐░▒▓+-|") | {chr(c) for c in range(0x2500, 0x2580)}
    for name, rows in _border.BORDER_CHARS.items():
        assert set("".join("".join(r) for r in rows)) <= consolas, name
    assert set(ScrollBarRender.VERTICAL_BARS + ScrollBarRender.HORIZONTAL_BARS) == {" "}
    assert glyphs.pick("★", "*") == "*"


def test_the_original_loading_screen_leaves_the_loader_as_it_is():
    from rewii.core import forwarder as F

    stock = F.asset("ConfUsbLoaderFat.dol")
    dol = F.build_loader_dol("RSPE01", style="original")
    o = F._find_splash(stock)
    assert dol[o : o + F._SPLASH_LEN] == stock[o : o + F._SPLASH_LEN]  # its own start-up picture
    assert "intro=0" not in F.read_argv(dol)  # and its own intro
    assert F.read_argv(dol)[1:] == ["ios=249", "partition=FAT1"]
    assert dol != F.build_loader_dol("RSPE01", style="black")


def test_audit_regressions(tmp_path, monkeypatch):
    from pathlib import PureWindowsPath
    from rewii.core import fileops
    from rewii.core.osc import _same_version

    # a version contained in another only counts as a whole word
    assert not _same_version("1.2", "1.21") and not _same_version("1.0", "1.0.1")
    assert _same_version("r1283", "4.0 r1283") and _same_version("v2.3", "2.3")
    # free space of a vanished drive: an error, not an endless loop (a root's parent is itself)
    gone = tmp_path / "unplugged"
    monkeypatch.setattr(fileops, "Path", lambda p: PureWindowsPath("E:/") if str(p) == str(gone) else Path(p))
    monkeypatch.setattr(PureWindowsPath, "exists", lambda self: False, raising=False)
    with pytest.raises(FileNotFoundError):
        fileops.free_space(gone)


def test_a_gamecube_channel_names_its_game_by_the_id_not_a_bracketed_region(monkeypatch):
    from rewii.core import forwarder as F, gcforwarder as GCF

    cfg = GCF.build_nin_cfg("/games/Kirby [Europe] [GKYE01]/game.iso", "GKYE01")
    monkeypatch.setattr(F, "read_argv_raw", lambda dol: b"usb:/apps/Nintendont/boot.dol\0" + cfg)
    assert F._game_id_from_loader(b"") == "GKYE01"


def test_drive_and_file_audit_regressions(tmp_path, monkeypatch):
    from rewii.core import backup as B, drives as DR
    from rewii.core.layout import DriveLayout

    # Windows calls FAT12/FAT16 volumes plain "FAT"
    assert DR.normalize_fs("FAT") == DR.FAT16 and DR.normalize_fs("FAT32") == DR.FAT32
    assert DR.normalize_fs("vfat") == DR.FAT32 and DR.normalize_fs("vfat", "FAT16") == DR.FAT16
    # a drive.json that isn't an object never breaks the history log
    lay = DriveLayout(tmp_path / "d")
    lay.manifest.parent.mkdir(parents=True)
    lay.manifest.write_text("[]")
    assert lay.read_manifest() == {}
    lay.note_history("Adding 1 game(s): done")
    # a backup is named after the volume, not "drive" (a drive letter's root has no name)
    vol = DR.Drive("d1", "/dev/sdz", 10**9, volumes=[DR.Volume("/dev/sdz1", 10**9, label="WIIUSB")])
    monkeypatch.setattr(DR, "drive_for_path", lambda p, drives=None: vol)
    assert B.suggest_label(tmp_path / "d") == "WIIUSB"


def test_moving_an_app_up_keeps_clashing_files_visible(tmp_path):
    from rewii.core import health as H
    from rewii.core.layout import DriveLayout

    lay = DriveLayout(tmp_path / "d")
    inner = lay.apps / "wiixplorer" / "wiixplorer"
    inner.mkdir(parents=True)
    (inner / "boot.dol").write_bytes(b"new")
    (inner / "meta.xml").write_text("inner")
    (inner.parent / "meta.xml").write_text("outer")  # the outer folder has one too
    f = next(f for f in H.check(lay) if f.path == inner)
    H.fix(lay, f)
    assert (lay.apps / "wiixplorer" / "boot.dol").read_bytes() == b"new"
    assert (inner / "meta.xml").read_text() == "inner"  # still there, where it can be seen
    assert not any(p.name.endswith(".rewii-tmp") for p in lay.apps.iterdir())
