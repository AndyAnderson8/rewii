"""Noticing changes made to the drive outside ReWii (a file copied on in Explorer or
Finder, a game renamed, a folder deleted), so the section on screen can update itself.

It is a fingerprint, polled: the names, sizes and change times of the files in the
folders ReWii shows. Not a file-system watcher, on purpose:

* On Windows a watcher keeps the folder open the whole time, and Windows then refuses to
  safely eject the drive ("this device is currently in use") - and the drive is meant to
  be unplugged and taken to the Wii.
* On FAT32 a folder's change time doesn't change when the files in it do, so watching
  folder times alone would miss most changes. File times and sizes do change.

A few hundred entries are read, which takes milliseconds, and nothing stays open between
two looks.
"""

from __future__ import annotations

import hashlib
import os
from pathlib import Path
from typing import Optional

from .fileops import TEMP_PREFIX
from .layout import APPS_DIR, GC_GAMES_DIR, REWII_DIR, RIIVOLUTION_DIR, WAD_DIR, WBFS_DIR

#: The folders looked into, and how deep: only as deep as what the sections show (a game's
#: file in its folder, an app's folder, a save's data.bin). Cover art, WiiFlow's caches and
#: other folders are left out - thousands of files that no list shows.
WATCHED: dict[str, int] = {
    WBFS_DIR: 2,  # wbfs/<Title [ID]>/<ID>.wbfs (+ .wbf1)
    GC_GAMES_DIR: 2,  # games/<Title [ID]>/game.iso
    WAD_DIR: 1,
    APPS_DIR: 2,  # apps/<app>/boot.dol, meta.xml (an app added, removed or updated)
    "saves": 1,  # Nintendont memory cards
    "savegames": 2,  # SaveGame Manager GX
    "private": 5,  # private/wii/title/<id>/data.bin
    "txtcodes": 1,
    "codes": 1,
    RIIVOLUTION_DIR: 1,
}
#: Stop counting after this many entries (a drive used for other things too)
MAX_ENTRIES = 20_000


def drive_state(root: Path) -> Optional[str]:
    """A fingerprint of what ReWii shows from the drive at ``root``: it changes when a file
    in one of its folders is added, removed, renamed, resized or rewritten. None when the
    drive can't be read (unplugged).

    The drive's top folder itself is listed (a game copied loose onto the drive, a mod's
    folder), then each folder in :data:`WATCHED`. ReWii's own records (``rewii/``) and its
    unfinished copies are left out, so its own bookkeeping never looks like a change."""
    h = hashlib.blake2b(digest_size=16)
    count = 0

    def walk(folder: str, rel: str, depth: int, max_depth: int) -> None:
        nonlocal count
        try:
            with os.scandir(folder) as it:
                entries = sorted(it, key=lambda e: e.name)
        except OSError:
            return
        for e in entries:
            if count >= MAX_ENTRIES or e.name.startswith(TEMP_PREFIX):
                continue
            name = f"{rel}/{e.name}" if rel else e.name
            if not rel and e.name.lower() == REWII_DIR:
                continue
            count += 1
            try:
                if e.is_dir(follow_symlinks=False):
                    h.update(f"{name}/\0".encode("utf-8", "surrogateescape"))
                    deeper = WATCHED.get(e.name.lower(), 0) if not rel else max_depth
                    if depth < deeper:
                        walk(e.path, name, depth + 1, deeper)
                else:
                    st = e.stat(follow_symlinks=False)
                    h.update(f"{name}\0{st.st_size}\0{st.st_mtime_ns}\0".encode("utf-8", "surrogateescape"))
            except OSError:
                continue

    try:
        if not root.is_dir():
            return None
    except OSError:
        return None
    walk(str(root), "", 0, 1)
    return h.hexdigest()
