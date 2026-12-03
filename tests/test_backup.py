"""Tests for rewii.core.backup."""

from __future__ import annotations

import os
from datetime import datetime
from pathlib import Path

import pytest

from rewii.core import backup as B
from rewii.core.progress import CancelToken, Cancelled


def make_drive(root: Path) -> Path:
    files = {
        "apps/usbloader_gx/boot.dol": b"dol" * 100,
        "apps/usbloader_gx/meta.xml": b"<app/>",
        "wbfs/Game [RMCE01]/RMCE01.wbfs": b"W" * 5000,
        "games/Melee [GALE01]/game.iso": b"G" * 3000,
        "saves/GALE.raw": b"S" * 200,
        "System Volume Information/junk": b"x",
    }
    for rel, data in files.items():
        p = root / rel
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_bytes(data)
    return root


def test_scan_tree_excludes(tmp_path: Path) -> None:
    make_drive(tmp_path)
    all_ = [e.path for e in B.scan_tree(tmp_path)]
    assert "wbfs/Game [RMCE01]/RMCE01.wbfs" in all_
    assert not any(p.startswith("System Volume") for p in all_)
    no_games = [e.path for e in B.scan_tree(tmp_path, include_games=False)]
    assert no_games == ["apps/usbloader_gx/boot.dol", "apps/usbloader_gx/meta.xml", "saves/GALE.raw"]


def test_backup_again_hardlinks_unchanged_files(tmp_path: Path) -> None:
    drive, into = make_drive(tmp_path / "drive"), tmp_path / "backups"
    s1 = B.create_snapshot(drive, into, "My USB", include_games=False, now=datetime(2026, 1, 1))
    assert s1.dir == into / "ReWii backup My USB 2026-01-01 00.00.00" and len(s1.files) == 3
    assert s1.when == "2026-01-01 00:00"
    assert (s1.files_dir / "saves" / "GALE.raw").read_bytes() == b"S" * 200
    (drive / "saves" / "GALE.raw").write_bytes(b"T" * 300)
    s2 = B.create_snapshot(drive, into, "My USB", include_games=False, now=datetime(2026, 1, 2))
    dol1 = s1.files_dir / "apps/usbloader_gx/boot.dol"
    dol2 = s2.files_dir / "apps/usbloader_gx/boot.dol"
    assert os.path.samefile(dol1, dol2)  # unchanged -> hard link
    assert not os.path.samefile(s1.files_dir / "saves/GALE.raw", s2.files_dir / "saves/GALE.raw")
    # every file has its hash, copied or linked
    assert all(len(e.sha1) == 40 for e in s1.files) and all(len(e.sha1) == 40 for e in s2.files)
    assert [b.dir for b in B.find_backups(into)] == [s2.dir, s1.dir]  # newest first
    assert B.find_backups(s1.dir) == [s1]


def test_restore_copies_back_and_never_deletes(tmp_path: Path) -> None:
    drive = make_drive(tmp_path / "drive")
    snap = B.create_snapshot(drive, tmp_path / "backups", "usb")
    (drive / "saves" / "GALE.raw").write_bytes(b"changed!")
    (drive / "apps" / "usbloader_gx" / "meta.xml").unlink()
    (drive / "new.txt").write_text("new")
    rep = B.restore_snapshot(snap, drive)
    assert rep.copied == ["apps/usbloader_gx/meta.xml", "saves/GALE.raw"] and not rep.failed_verify
    assert len(rep.skipped) == 3 and rep.bytes_copied == 206
    assert (drive / "saves" / "GALE.raw").read_bytes() == b"S" * 200
    assert (drive / "new.txt").exists()  # never deleted
    assert B.restore_snapshot(snap, drive).copied == []


def test_restore_reports_files_that_did_not_land_intact(tmp_path: Path, monkeypatch) -> None:
    """What was written is read back: a drive that returns other bytes is reported."""
    drive = make_drive(tmp_path / "drive")
    snap = B.create_snapshot(drive, tmp_path / "backups", "usb", include_games=False)
    target = tmp_path / "new"
    target.mkdir()
    real = B.copy_atomic

    def flaky(src, dst, *a, **kw):
        digest = real(src, dst, *a, **kw)
        if dst.name == "GALE.raw":
            dst.write_bytes(b"X" * 200)  # the drive corrupts this one
        return digest

    monkeypatch.setattr(B, "copy_atomic", flaky)
    rep = B.restore_snapshot(snap, target)
    assert rep.failed_verify == ["saves/GALE.raw"] and len(rep.copied) == 3
    # a backup made before hashes were stored is still checked against what was read
    for e in snap.files:
        e.sha1 = ""
    (target / "saves" / "GALE.raw").unlink()
    assert B.restore_snapshot(snap, target).failed_verify == ["saves/GALE.raw"]


def test_space_is_checked_before_copying(tmp_path: Path, monkeypatch) -> None:
    drive = make_drive(tmp_path / "drive")
    snap = B.create_snapshot(drive, tmp_path / "backups", "usb")
    monkeypatch.setattr(B, "free_space", lambda p: 10)
    (tmp_path / "empty").mkdir()
    with pytest.raises(B.InsufficientSpace):
        B.restore_snapshot(snap, tmp_path / "empty")
    assert not any((tmp_path / "empty").iterdir())
    with pytest.raises(B.InsufficientSpace):  # backing up, too
        B.create_snapshot(drive, tmp_path / "small", "usb")
    assert not any((tmp_path / "small").iterdir())


def test_cancelled_backup_leaves_nothing(tmp_path: Path) -> None:
    src = make_drive(tmp_path / "a")
    tok = CancelToken()
    tok.cancel()
    with pytest.raises(Cancelled):
        B.create_snapshot(src, tmp_path / "backups", "c", cancel=tok)
    assert B.find_backups(tmp_path / "backups") == []
    assert not (tmp_path / "backups").exists() or not any((tmp_path / "backups").iterdir())


def test_backup_folder_on_the_drive_itself_is_refused(tmp_path: Path) -> None:
    src = make_drive(tmp_path / "a")
    with pytest.raises(B.BackupError, match="isn't on the drive"):
        B.create_snapshot(src, src / "backups", "c")


def test_a_manifest_with_wrong_types_is_not_a_backup(tmp_path: Path) -> None:
    """The manifest is a file anyone can edit: odd values must not crash the app later."""
    import json

    snap = B.create_snapshot(make_drive(tmp_path / "drive"), tmp_path / "backups", "usb")
    good = json.loads((snap.dir / B.MANIFEST).read_text())
    for key, bad in (
        ("created", 20260101),
        ("label", None),
        ("files", {"a": 1}),
        ("files", [{"path": 5, "size": 1, "mtime": 1}]),
        ("files", [{"path": "a", "size": "big", "mtime": 1}]),
        ("files", [{"path": "a", "size": -1, "mtime": 1}]),
        ("files", [{"path": "a", "size": 1, "mtime": 1, "extra": 1, "sha1": 7}]),
        ("files", ["x"]),
    ):
        (snap.dir / B.MANIFEST).write_text(json.dumps({**good, key: bad}))
        assert B.find_backups(snap.dir) == [], (key, bad)
    (snap.dir / B.MANIFEST).write_text(json.dumps(good))
    assert len(B.find_backups(snap.dir)) == 1


def test_safe_join_rejects_windows_escapes(tmp_path):
    from rewii.core.fileops import UnsafePath, safe_join

    for bad in ("../x", "a/../../x", "/abs", "C:/Windows/x", "..\\..\\x", "a\\b", ""):
        with pytest.raises(UnsafePath):
            safe_join(tmp_path, bad)
    assert safe_join(tmp_path, "apps/x/boot.dol") == tmp_path / "apps" / "x" / "boot.dol"


def test_backups_say_when_what_and_how_many_games(tmp_path):
    drive = tmp_path / "drive"
    for rel in (
        "wbfs/Mario Kart [RMCE01]/RMCE01.wbfs",
        "wbfs/Mario Kart [RMCE01]/RMCE01.wbf1",
        "games/Melee [GALE01]/game.iso",
        "apps/usbloader_gx/boot.dol",
    ):
        (drive / rel).parent.mkdir(parents=True, exist_ok=True)
        (drive / rel).write_bytes(b"x")
    into = tmp_path / "backups"
    a = B.create_snapshot(drive, into, "WIIUSB", now=datetime(2026, 12, 2, 15, 30, 5))
    b = B.create_snapshot(drive, into, "WIIUSB", now=datetime(2026, 12, 2, 15, 30, 40))
    assert a.dir.name != b.dir.name and "2026-12-02 15.30.05" in a.dir.name  # its own folder each
    assert a.game_count == 2 and a.summary().startswith("2 games, 4 files")
    assert (a.when, a.when_exact) == ("2026-12-02 15:30", "2026-12-02 15:30:05")
    c = B.create_snapshot(drive, into, "WIIUSB", include_games=False, now=datetime(2026, 12, 2, 16, 0))
    assert c.summary().startswith("1 file, ")  # without games: no game count
