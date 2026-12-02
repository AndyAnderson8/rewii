"""Shrinking GameCube games: CISO, the compact image Nintendont plays.

A GameCube disc image is always the full 1.36 GB, however small the game. A CISO keeps
only the blocks that hold something the game reads - the disc header, the apploader,
the main program, the file table and every file - and leaves out the rest, which
Nintendont reads as zeros. The game plays the same.

Layout (as Nintendont and USB Loader GX read it): a 0x8000-byte header - ``CISO``, the
block size (little endian), then one byte per block (1 = stored) - followed by the
stored blocks in order.
"""
from __future__ import annotations

import os
import struct
from pathlib import Path
from typing import Optional

from .disc import DiscError, DiscReader, parse_fst, parse_header
from .fileops import TEMP_PREFIX, remove_quietly
from .progress import UNIT_BYTES, CancelToken, ProgressFn, Reporter

BLOCK = 0x200000                    # 2 MiB: the block size USB Loader GX writes
HEADER = 0x8000
MAP_LEN = HEADER - 8                # one byte per block


def used_blocks(d: DiscReader, block: int = BLOCK) -> list[bool]:
    """Which blocks of a GameCube image hold data the game reads."""
    _gid, _t, platform, *_ = parse_header(d.read(0, 0x60))
    if platform != "gc":
        raise DiscError("only GameCube games are stored as CISO")
    files, layout = parse_fst(d.read, 0)
    n = (d.size + block - 1) // block
    used = [False] * n

    def mark(off: int, size: int) -> None:
        if size > 0:
            for i in range(off // block, min(n, (off + size - 1) // block + 1)):
                used[i] = True

    mark(0, 0x2440)                                     # disc header, bi2
    for off, size in layout.values():                   # apploader, main program, file table
        mark(off, size)
    for f in files:
        mark(f.offset, f.size)
    if n > MAP_LEN:
        raise DiscError("the image is too big for a CISO")
    return used


def shrunk_size(d: DiscReader, block: int = BLOCK) -> int:
    """The size of the CISO :func:`write_ciso` would write."""
    return HEADER + sum(used_blocks(d, block)) * block


def write_ciso(d: DiscReader, dest: Path, progress: Optional[ProgressFn] = None,
               cancel: Optional[CancelToken] = None, block: int = BLOCK, what: str = "") -> Path:
    """Write ``d`` (a GameCube image) as a CISO to ``dest`` through a temp file next to it.
    ``what`` names it in the progress (the file name by default)."""
    used = used_blocks(d, block)
    last = max(i for i, u in enumerate(used) if u)
    used = used[:last + 1]
    rep = Reporter(progress, cancel)
    rep.set_total(sum(used) * block, f"Writing {what or dest.name}", unit=UNIT_BYTES)
    tmp = dest.with_name(f"{TEMP_PREFIX}{dest.name}")
    try:
        with open(tmp, "wb") as f:
            f.write(b"CISO" + struct.pack("<I", block) + bytes(used) + bytes(MAP_LEN - len(used)))
            for i, u in enumerate(used):
                if not u:
                    continue
                rep.check()
                data = d.read(i * block, block)
                f.write(data)
                rep.advance(len(data))
            f.flush()
            os.fsync(f.fileno())       # removable media: on the drive before it counts
        tmp.replace(dest)
    except BaseException:
        remove_quietly([tmp])
        raise
    return dest
