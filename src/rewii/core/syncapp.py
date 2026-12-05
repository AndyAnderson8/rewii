"""ReWii Sync on the drive: the Wii app (``sync/`` in the repo) and its channel.

ReWii ships Sync's built files in ``rewii/assets/sync/`` (CI builds them). Setting a
drive up copies them to ``apps/ReWiiSync/`` so the Homebrew Channel lists Sync, and
builds Sync's own channel next to them as ``apps/ReWiiSync/channel.wad``. Opened from
the Homebrew Channel, Sync offers to install that channel (and to update it when the
drive's copy is newer). A newer Sync already on the drive (put there by a newer ReWii) is
never replaced by an older one.

The channel WAD is kept out of ``wad/`` on purpose: Sync installs everything in
``wad/``, which would add the channel without asking.
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from importlib import resources
from importlib.resources.abc import Traversable
from pathlib import Path
from typing import Optional

from .errors import ReWiiError
from .fileops import explain_os_error, write_atomic
from .layout import DriveLayout

SYNC_CHANNEL_ID = "RWSY"
APP_FOLDER = "ReWiiSync"
CHANNEL_WAD = "channel.wad"
APP_FILES = ("boot.dol", "meta.xml", "icon.png")
BANNER = "banner.bnr"  # committed; sync/tools/mkbanner.py makes it
_VERSION = re.compile(r"<version>\s*(\d+)\.(\d+)\s*</version>")


class SyncAppError(ReWiiError):
    pass


@dataclass(frozen=True)
class SyncApp:
    files: dict[str, bytes]  # APP_FILES name -> contents

    @property
    def version(self) -> str:
        """'0.1' from meta.xml."""
        m = _VERSION.search(self.files["meta.xml"].decode("utf-8", "replace"))
        return f"{m.group(1)}.{m.group(2)}" if m else ""

    @property
    def title_version(self) -> int:
        """The channel's version number: 0.1 is 1, 1.2 is 258."""
        return channel_version(self.version)


def channel_version(version: str) -> int:
    m = re.fullmatch(r"(\d+)\.(\d+)", version)
    if not m or int(m.group(1)) > 255 or int(m.group(2)) > 255:
        raise SyncAppError(f"ReWii Sync has an unexpected version {version!r}")
    return int(m.group(1)) * 256 + int(m.group(2))


def bundled() -> Optional[SyncApp]:
    """Sync as built into this copy of ReWii, or None (a source checkout that hasn't
    built ``sync/``)."""
    return read_app(resources.files("rewii.assets.sync"))


def read_app(folder: Traversable) -> Optional[SyncApp]:
    """Sync's files from ``folder``, or None if any is missing or its version can't be
    read (a channel can't be made without one)."""
    try:
        app = SyncApp({name: folder.joinpath(name).read_bytes() for name in APP_FILES})
    except OSError:
        return None
    try:
        channel_version(app.version)
    except SyncAppError:
        return None
    return app


def build_banner() -> bytes:
    """The channel's banner: its Wii Menu tile, banner and music, made by
    ``sync/tools/mkbanner.py`` (the same for every version)."""
    try:
        return resources.files("rewii.assets.sync").joinpath(BANNER).read_bytes()
    except OSError as e:
        raise SyncAppError(f"ReWii Sync's banner is missing from this copy of ReWii ({e})") from e


def build_channel(app: SyncApp, cert_chain: bytes) -> bytes:
    """Sync's channel WAD (title RWSY), fakesigned like ReWii's game channels."""
    from .forwarder import build_wad
    from .gcforwarder import IOS58, TMD_ACCESS_AHB_DVD

    return build_wad(
        build_banner(),
        app.files["boot.dol"],
        SYNC_CHANNEL_ID,
        cert_chain=cert_chain,
        channel_id=SYNC_CHANNEL_ID,
        ios=IOS58,
        access_rights=TMD_ACCESS_AHB_DVD,
        title_version=app.title_version,
    )


def app_dir(layout: DriveLayout) -> Path:
    return layout.app_dir(APP_FOLDER)


def drive_version(layout: DriveLayout) -> Optional[str]:
    """The version of Sync on the drive ("" if its meta.xml has none), or None if it
    isn't there."""
    folder = app_dir(layout)
    try:
        if not (folder / "boot.dol").is_file():
            return None
        meta = (folder / "meta.xml").read_text("utf-8", "replace")
    except OSError:
        return "" if folder.is_dir() else None
    m = _VERSION.search(meta)
    return f"{m.group(1)}.{m.group(2)}" if m else ""


def older(version: str, than: str) -> bool:
    """``version`` is older than ``than`` (an unreadable version counts as older)."""
    try:
        return channel_version(version) < channel_version(than)
    except SyncAppError:
        return True


def channel_current(layout: DriveLayout, app: SyncApp) -> bool:
    """The drive's ``channel.wad`` is ``app``'s channel: its version, its program and the
    banner this ReWii carries. Read from the WAD's TMD, without decrypting anything."""
    import hashlib
    import struct

    from .forwarder import _read_prelude

    try:
        with open(app_dir(layout) / CHANNEL_WAD, "rb") as f:
            prelude = _read_prelude(f)
        banner = build_banner()
    except (OSError, SyncAppError):
        return False
    if prelude is None:
        return False
    tmd = prelude[1]
    n = struct.unpack(">H", tmd[0x1DE:0x1E0])[0]
    if len(tmd) < 0x1E4 + 36 * n or struct.unpack(">H", tmd[0x1DC:0x1DE])[0] != app.title_version:
        return False
    hashes = {
        struct.unpack(">H", tmd[r + 4 : r + 6])[0]: tmd[r + 16 : r + 36] for r in range(0x1E4, 0x1E4 + 36 * n, 36)
    }
    return (
        hashes.get(0) == hashlib.sha1(banner).digest() and hashes.get(1) == hashlib.sha1(app.files["boot.dol"]).digest()
    )


@dataclass(frozen=True)
class DriveState:
    """This ReWii's Sync and the one on a drive."""

    app: SyncApp  # this ReWii's
    on_drive: Optional[str]  # the drive's version, "" if it has none, None if Sync isn't there
    channel_ok: bool  # the drive's channel.wad is the one for the drive's Sync

    @property
    def needs_update(self) -> bool:
        """Sync is on the drive, but older than this ReWii's, or without its channel.
        (A newer Sync from a newer ReWii stays as it is.)"""
        if self.on_drive is None:
            return False
        return not self.on_drive or older(self.on_drive, self.app.version) or not self.channel_ok

    @property
    def size(self) -> int:
        return sum(len(b) for b in self.app.files.values())


def drive_state(layout: Optional[DriveLayout]) -> Optional[DriveState]:
    """How Sync on ``layout`` compares with this ReWii's (no drive: as if not on it), or
    None if this copy of ReWii has no Sync."""
    app = bundled()
    if app is None:
        return None
    if layout is None:
        return DriveState(app, None, False)
    on_drive = drive_version(layout)
    return DriveState(app, on_drive, bool(on_drive) and channel_current(layout, read_app(app_dir(layout)) or app))


def put_on_drive(
    layout: DriveLayout, app: Optional[SyncApp] = None, cert_chain: Optional[bytes] = None
) -> tuple[bool, str]:
    """Copy Sync to the drive and build its channel there. Returns whether that worked
    and a line for the user ("" when there was nothing to do). Never raises for a
    failure; it is reported.

    A newer Sync on the drive stays, and its channel is made from its own files. The
    channel is only built (which needs the certificate chain, from the internet the first
    time) when the drive's isn't already the right one."""
    app = app or bundled()
    if app is None:
        return False, "ReWii Sync isn't part of this copy of ReWii, so it wasn't put on the drive."
    folder = app_dir(layout)
    on_drive = drive_version(layout)
    newer = None
    if on_drive and older(app.version, on_drive):
        newer = read_app(folder)
        if newer is None:
            return False, (
                f"The drive has a newer ReWii Sync ({on_drive}) with files missing. Update ReWii, then set the drive "
                "up again."
            )
    changed = False
    if newer is None:
        try:
            for name, data in app.files.items():
                p = folder / name
                if not (p.is_file() and p.read_bytes() == data):
                    write_atomic(p, data, fsync=True)
                    changed = True
        except OSError as e:
            return False, f"ReWii Sync wasn't put on the drive: {explain_os_error(e, layout.root)}"
    source = newer or app
    if not channel_current(layout, source):
        try:
            if cert_chain is None:
                from .nus import cert_chain as get_chain

                cert_chain = get_chain()
            write_atomic(folder / CHANNEL_WAD, build_channel(source, cert_chain), fsync=True)
            changed = True
        except ReWiiError as e:
            return False, f"ReWii Sync is on the drive, but its channel couldn't be made: {e}"
        except OSError as e:
            return False, (
                f"ReWii Sync is on the drive, but its channel couldn't be saved: {explain_os_error(e, layout.root)}"
            )
    if not changed:
        return True, ""
    return True, f"ReWii Sync {source.version} is on the drive."
