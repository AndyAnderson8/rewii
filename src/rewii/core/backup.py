"""Drive backups: copy the drive into a folder, and copy a backup back.

A backup is a folder ``ReWii backup <label> <date time>`` (inside the folder the user
picks) with a ``files/`` tree plus ``manifest.json``, which lists every file with its
size, time and SHA-1. Backing up into the same folder again hard-links the files that
are unchanged (same size and time) since the previous backup of that label, falling
back to a copy where the OS or filesystem can't hard-link.

Restoring never deletes anything on the target drive.
"""

from __future__ import annotations

import json
import os
import shutil
from dataclasses import asdict, dataclass, field
from datetime import datetime
from pathlib import Path
from typing import Optional

from .drives import human_size
from .fat32 import FAT32_MAX_FILE
from .layout import GAME_DIR_NAMES, safe_name
from .fileops import (
    PARTIAL_DIR_SUFFIX,
    UnsafePath,
    copy_atomic,
    free_space,
    is_inside,
    is_temp_name,
    require_drive,
    safe_join,
    sha1_file,
)
from .progress import CancelToken, ProgressFn, Reporter
from .errors import ReWiiError

MANIFEST = "manifest.json"
FILES = "files"
# OS clutter that is never backed up
SKIP_NAMES = {
    "system volume information",
    "$recycle.bin",
    ".spotlight-v100",
    ".trashes",
    ".fseventsd",
    ".temporaryitems",
    "thumbs.db",
    ".ds_store",
}
MTIME_SLACK = 2.0  # FAT32 stores mtimes with 2-second resolution
TZ_SHIFT_MAX_HOURS = 26  # UTC-12..UTC+14 apart, see _same()


class BackupError(ReWiiError):
    """A backup or restore can't proceed."""


class FileTooBig(BackupError):
    """Files of 4 GB or more can't be stored on a FAT32 drive."""

    def __init__(self, paths: list[str]):
        shown = "\n  ".join(paths[:20]) + (f"\n  ... and {len(paths) - 20} more" if len(paths) > 20 else "")
        super().__init__(
            f"{len(paths)} file(s) are 4 GB or larger, which a FAT32 drive can't hold. "
            f"Nothing was copied. Remove or split them first:\n  {shown}"
        )
        self.paths = paths


class InsufficientSpace(BackupError):
    """The target doesn't have enough free space."""

    def __init__(self, needed: int, free: int):
        super().__init__(
            f"Not enough free space on the target. This needs {human_size(needed)}, but only {human_size(free)} is free."
        )
        self.needed = needed
        self.free = free


# --------------------------------------------------------------------------- scanning
@dataclass
class FileEntry:
    """One file in a manifest. ``path`` is relative, POSIX-style."""

    path: str
    size: int
    mtime: float
    sha1: str = ""


def _is_game_path(rel: str) -> bool:
    first = rel.split("/", 1)[0].lower()
    return first in GAME_DIR_NAMES


def _skip(name: str) -> bool:
    # OS clutter, and ReWii's own unfinished files (never worth backing up)
    return name.lower() in SKIP_NAMES or is_temp_name(name)


def scan_tree(root: Path, *, include_games: bool = True, cancel: CancelToken | None = None) -> list[FileEntry]:
    """List regular files under ``root`` (sorted), skipping OS clutter.

    Symlinks are not followed.
    """
    root = Path(root)
    out: list[FileEntry] = []
    for dirpath, dirnames, filenames in os.walk(root, followlinks=False):
        if cancel is not None:
            cancel.check()
        rel_dir = Path(dirpath).relative_to(root).as_posix()
        rel_dir = "" if rel_dir == "." else rel_dir + "/"
        keep = []
        for d in dirnames:
            if _skip(d):
                continue
            if not include_games and _is_game_path(rel_dir + d):
                continue
            keep.append(d)
        dirnames[:] = keep
        for fn in filenames:
            if _skip(fn):
                continue
            p = Path(dirpath) / fn
            if p.is_symlink() or not p.is_file():
                continue
            st = p.stat()
            out.append(FileEntry(rel_dir + fn, st.st_size, st.st_mtime))
    out.sort(key=lambda e: e.path)
    return out


def _same(a: FileEntry, b: FileEntry) -> bool:
    """Quick "unchanged" test: same size and same modification time.

    FAT32 stores modification times as *local* time with 2-second steps and no
    time zone. After a daylight-saving change, or on a computer set to another
    time zone, every file on the drive therefore appears shifted by a whole
    number of hours. Such a shift (up to :data:`TZ_SHIFT_MAX_HOURS`, within
    :data:`MTIME_SLACK`) with an identical size is treated as "unchanged" -
    otherwise every file would be copied again. The price: an edit that keeps
    the size and lands exactly N hours after the old time is not noticed."""
    if a.size != b.size:
        return False
    d = abs(a.mtime - b.mtime)
    if d <= MTIME_SLACK:
        return True
    hours = round(d / 3600)
    return 1 <= hours <= TZ_SHIFT_MAX_HOURS and abs(d - hours * 3600) <= MTIME_SLACK


def _rel_to_path(base: Path, rel: str) -> Path:
    try:
        return safe_join(base, rel)
    except UnsafePath as e:
        raise BackupError(f"unsafe path in manifest: {rel!r}") from e


# --------------------------------------------------------------------------- snapshots
@dataclass
class Snapshot:
    """One drive backup (its folder and manifest)."""

    dir: Path
    label: str
    created: str
    include_games: bool
    files: list[FileEntry] = field(default_factory=list)

    @property
    def files_dir(self) -> Path:
        return self.dir / FILES

    @property
    def size(self) -> int:
        return sum(e.size for e in self.files)

    @property
    def when(self) -> str:
        """``created`` for showing: ``2026-12-01 14:30``."""
        return self.created[:16].replace("T", " ")

    @property
    def when_exact(self) -> str:
        """``created`` with seconds: ``2026-12-01 14:30:05`` (tells apart two in one minute)."""
        return self.created[:19].replace("T", " ")

    @property
    def game_count(self) -> int:
        """How many games it holds (each game has its own folder in wbfs/ or games/)."""
        folders = set()
        for e in self.files:
            parts = e.path.split("/")
            if len(parts) > 2 and parts[0].lower() in GAME_DIR_NAMES:
                folders.add((parts[0].lower(), parts[1]))
        return len(folders)

    def summary(self) -> str:
        """What's in it, in a few words: ``14 games, 3,210 files, 48.2 GB``."""
        games = f"{self.game_count} game{'s' if self.game_count != 1 else ''}, " if self.include_games else ""
        n = len(self.files)
        return f"{games}{n:,} file{'s' if n != 1 else ''}, {human_size(self.size)}"


def _load_snapshot(d: Path) -> Optional[Snapshot]:
    """The backup in folder ``d``, or None if there is none or its manifest is not what
    ReWii writes (it sits on a disk anyone can edit, so every type is checked)."""
    try:
        m = json.loads((d / MANIFEST).read_text("utf-8"))
        label, created, raw = m["label"], m["created"], m["files"]
        if not (isinstance(label, str) and isinstance(created, str) and isinstance(raw, list)):
            return None
        files = []
        for e in raw:
            path, size, mtime, sha1 = e["path"], e["size"], e["mtime"], e.get("sha1", "")
            if not (
                isinstance(path, str)
                and type(size) is int
                and size >= 0
                and type(mtime) in (int, float)
                and isinstance(sha1, str)
            ):
                return None
            files.append(FileEntry(path, size, float(mtime), sha1))
        return Snapshot(d, label, created, bool(m.get("include_games", True)), files)
    except (OSError, ValueError, KeyError, TypeError, AttributeError):
        return None


BACKUP_PREFIX = "ReWii backup "


def find_backups(folder: Path) -> list[Snapshot]:
    """The drive backup ``folder`` is, or else the ones directly inside it; newest first."""
    folder = Path(folder)
    own = _load_snapshot(folder)
    if own is not None:
        return [own]
    try:
        subs = [d for d in folder.iterdir() if d.is_dir() and not d.name.endswith(PARTIAL_DIR_SUFFIX)]
    except OSError:
        return []
    found = [s for s in (_load_snapshot(d) for d in subs) if s is not None]
    return sorted(found, key=lambda s: (s.created, s.dir.name), reverse=True)


def _can_hard_link(folder: Path) -> bool:
    """Whether files in ``folder`` can be hard-linked (not on FAT/exFAT, some network shares)."""
    a, b = folder / ".linktest-a", folder / ".linktest-b"
    try:
        a.write_bytes(b"")
        os.link(a, b)
        return True
    except OSError:
        return False
    finally:
        for p in (a, b):
            p.unlink(missing_ok=True)


def create_snapshot(
    source: Path,
    into: Path,
    label: str,
    *,
    include_games: bool = True,
    now: datetime | None = None,
    progress: ProgressFn | None = None,
    cancel: CancelToken | None = None,
) -> Snapshot:
    """Back up ``source`` (a drive root or any folder) as a new backup folder inside ``into``.

    Files unchanged since the newest backup of ``label`` in ``into`` are hard-linked
    instead of copied when possible. Free space (and FAT32's 4 GB file limit) is checked
    before anything is copied. A cancelled or failed backup leaves nothing behind.
    """
    source, into = Path(source), Path(into)
    if not source.is_dir():
        raise BackupError(f"{source} is not a folder")
    if is_inside(into, source):
        raise BackupError("Choose a folder that isn't on the drive you're backing up.")
    rep = Reporter(progress, cancel, message="Scanning drive")
    entries = scan_tree(source, include_games=include_games, cancel=cancel)
    prev = next((b for b in find_backups(into) if b.label == label and b.dir.parent == into), None)
    prev_map = {e.path: e for e in prev.files} if prev is not None else {}
    stamp = BACKUP_PREFIX + f"{safe_name(label)} " + (now or datetime.now()).strftime("%Y-%m-%d %H.%M.%S")
    into.mkdir(parents=True, exist_ok=True)
    final = into / stamp
    i = 2
    while final.exists():
        final = into / f"{stamp}-{i}"
        i += 1
    tmp = final.with_name(final.name + PARTIAL_DIR_SUFFIX)
    shutil.rmtree(tmp, ignore_errors=True)
    (tmp / FILES).mkdir(parents=True)
    try:
        # which files can be linked to the previous backup instead of copied
        links: dict[str, Path] = {}
        if prev is not None and _can_hard_link(tmp):
            for e in entries:
                old = prev_map.get(e.path)
                if old is not None and _same(e, old):
                    prev_file = _rel_to_path(prev.files_dir, e.path)
                    if prev_file.is_file():
                        links[e.path] = prev_file
        _check_target(
            tmp,
            [
                (_rel_to_path(source, e.path), _rel_to_path(tmp / FILES, e.path), e)
                for e in entries
                if e.path not in links
            ],
        )
        rep.set_total(sum(e.size for e in entries), "Backing up drive")
        for e in entries:
            rep.check()
            dst = _rel_to_path(tmp / FILES, e.path)
            link_from = links.get(e.path)
            if link_from is not None:
                dst.parent.mkdir(parents=True, exist_ok=True)
                try:
                    os.link(link_from, dst)
                    e.sha1 = prev_map[e.path].sha1
                    rep.advance(e.size, e.path)
                    continue
                except OSError:
                    pass  # copy it instead
            rep.message = e.path
            e.sha1 = copy_atomic(_rel_to_path(source, e.path), dst, rep, want_hash=True)
        created = (now or datetime.now()).isoformat(timespec="seconds")
        manifest = {
            "label": label,
            "created": created,
            "include_games": include_games,
            "files": [asdict(e) for e in entries],
        }
        (tmp / MANIFEST).write_text(json.dumps(manifest, indent=1), "utf-8")
        os.replace(tmp, final)
    except BaseException:
        shutil.rmtree(tmp, ignore_errors=True)
        raise
    snap = _load_snapshot(final)
    assert snap is not None
    return snap


# --------------------------------------------------------------------------- restore
@dataclass
class CopyReport:
    """Result of a restore."""

    copied: list[str] = field(default_factory=list)
    skipped: list[str] = field(default_factory=list)  # already identical
    failed_verify: list[str] = field(default_factory=list)
    bytes_copied: int = 0


def _cluster_size(path: Path) -> int:
    """Allocation unit of the filesystem holding ``path`` (files take whole clusters)."""
    from .drives import cluster_size_from_os

    p = Path(path)
    while not p.exists() and p.parent != p:
        p = p.parent
    where = os.path.splitdrive(os.path.abspath(p))[0] + "\\" if os.name == "nt" else str(p)
    return cluster_size_from_os(where) or 4096


def _space_needed(todo: list[tuple[Path, Path, FileEntry]], cluster: int) -> int:
    """Most free space the copies need at any moment.

    Files take whole clusters, and a file being replaced is written next to the
    old one first (atomic copy), so for a moment both are on the drive."""

    def alloc(n: int) -> int:
        return -(-n // cluster) * cluster

    used = peak = 0
    for _, dst, e in todo:
        try:
            existing = alloc(dst.stat().st_size) if dst.is_file() else 0
        except OSError:
            existing = 0
        new = alloc(e.size)
        peak = max(peak, used + new)
        used += new - existing
    return max(peak, used, 0)


def _check_space(target: Path, todo: list[tuple[Path, Path, FileEntry]]) -> None:
    needed = _space_needed(todo, _cluster_size(target))
    free = free_space(target)
    if needed > free:
        raise InsufficientSpace(needed, free)


FAT_TYPES = frozenset({"vfat", "fat32", "fat", "msdos", "msdosfs"})


def is_fat32(path: Path) -> Optional[bool]:
    """Is ``path`` on a FAT32 volume? None when the filesystem can't be determined."""
    try:
        import psutil

        target = os.path.realpath(path)
        best = None
        for part in psutil.disk_partitions(all=True):
            mp = os.path.realpath(part.mountpoint)
            if target == mp or target.startswith(mp.rstrip(os.sep) + os.sep):
                if best is None or len(mp) > len(os.path.realpath(best.mountpoint)):
                    best = part
        if best is None or not best.fstype:
            return None
        return best.fstype.lower() in FAT_TYPES
    except Exception:  # noqa: BLE001 - only a pre-check; the copy itself still reports EFBIG
        return None


def _check_fat32_sizes(target: Path, todo: list[tuple[Path, Path, FileEntry]]) -> None:
    """Refuse up front (naming every file) when the target is FAT32 and can't hold a file."""
    big = [e for _, _, e in todo if e.size > FAT32_MAX_FILE]
    if big and is_fat32(target):
        raise FileTooBig([e.path for e in big])


def _check_target(target: Path, todo: list[tuple[Path, Path, FileEntry]]) -> None:
    _check_fat32_sizes(target, todo)
    _check_space(target, todo)


def _plan(snapshot: Snapshot, target: Path, skipped: list[str]) -> list[tuple[Path, Path, FileEntry]]:
    """``(file in the backup, file on the target, entry)`` for everything that isn't already
    the same on the target (those paths go into ``skipped``)."""
    todo = []
    for e in snapshot.files:
        dst = _rel_to_path(target, e.path)
        if dst.is_file():
            st = dst.stat()
            if _same(FileEntry(e.path, st.st_size, st.st_mtime), e):
                skipped.append(e.path)
                continue
        todo.append((_rel_to_path(snapshot.files_dir, e.path), dst, e))
    return todo


def restore_snapshot(
    snapshot: Snapshot, target: Path, *, progress: ProgressFn | None = None, cancel: CancelToken | None = None
) -> CopyReport:
    """Copy a backup onto ``target`` and check what landed there.

    Free space is checked first. Files already identical are skipped; nothing on the
    target is deleted. Every copied file is read back from the target and compared with
    the backup (the SHA-1 in its manifest, or of the bytes just copied for an old backup
    without one); mismatches are listed in :attr:`CopyReport.failed_verify`.
    """
    target = require_drive(target)  # never (re)create a drive that isn't there
    report = CopyReport()
    todo = _plan(snapshot, target, report.skipped)
    _check_target(target, todo)
    rep = Reporter(progress, cancel, total=2 * sum(e.size for _, _, e in todo), message="Restoring")
    for src, dst, e in todo:
        rep.check()
        if not src.is_file():
            raise BackupError(f"the backup is missing {e.path}")
        copied = copy_atomic(src, dst, rep, want_hash=True, message=e.path)
        if sha1_file(dst, rep) != (e.sha1 or copied):
            report.failed_verify.append(e.path)
        report.copied.append(e.path)
        report.bytes_copied += e.size
    return report


def suggest_label(drive: Path) -> str:
    """A default backup label: the drive's volume name (a drive letter's root has no folder
    name: "E:\\" would make every backup "drive"), else its folder name."""
    from .drives import drive_for_path

    try:
        d = drive_for_path(Path(drive))
    except Exception:  # noqa: BLE001 - only a name: never let it stop a backup
        d = None
    name = (d.label if d is not None else "") or Path(drive).resolve().name or "drive"
    return safe_name(str(name))
