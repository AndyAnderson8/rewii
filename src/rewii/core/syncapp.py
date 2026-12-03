"""ReWii Sync on the drive: the Wii app (``sync/`` in the repo) and its channel.

ReWii ships Sync's built files in ``rewii/assets/sync/`` (CI builds them). Setting a
drive up copies them to ``apps/ReWiiSync/`` so the Homebrew Channel lists Sync, and
builds Sync's own channel next to them as ``apps/ReWiiSync/channel.wad``. Opened from
the Homebrew Channel, Sync offers to install that channel (and to update it when the
drive's copy is newer).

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
    """Sync's files from ``folder``, or None if any is missing."""
    try:
        return SyncApp({name: folder.joinpath(name).read_bytes() for name in APP_FILES})
    except OSError:
        return None


def build_banner(app: SyncApp) -> bytes:
    """The channel's banner: its Wii Menu tile, banner and sound."""
    from PIL import Image
    import io

    from .gcforwarder import build_channel_banner

    icon = Image.open(io.BytesIO(app.files["icon.png"])).convert("RGBA")
    return build_channel_banner(
        "ReWii Sync",
        icon,
        subtitle="Keeps this Wii in step with ReWii",
        platform="Homebrew",
        made_by_label="Made by",
        made_by="ReWii",
        version_label="Version:",
        version=app.version,
        description="Installs the channels ReWii made for your games, removes the ones you took off "
        "the drive, and backs up your saves.",
    )


def build_channel(app: SyncApp, cert_chain: bytes) -> bytes:
    """Sync's channel WAD (title RWSY), fakesigned like ReWii's game channels."""
    from .forwarder import build_wad
    from .gcforwarder import IOS58, TMD_ACCESS_AHB_DVD

    return build_wad(
        build_banner(app),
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


def put_on_drive(
    layout: DriveLayout, app: Optional[SyncApp] = None, cert_chain: Optional[bytes] = None
) -> tuple[bool, str]:
    """Copy Sync to the drive and build its channel there. Returns whether that worked
    and a line for the user ("" when there was nothing to do). Never raises for a
    failure; it is reported."""
    app = app or bundled()
    if app is None:
        return False, "ReWii Sync isn't part of this copy of ReWii, so it wasn't put on the drive."
    folder = app_dir(layout)
    changed = False
    try:
        for name, data in app.files.items():
            p = folder / name
            if not (p.is_file() and p.read_bytes() == data):
                write_atomic(p, data, fsync=True)
                changed = True
    except OSError as e:
        return False, f"ReWii Sync wasn't put on the drive: {explain_os_error(e, layout.root)}"
    try:
        if cert_chain is None:
            from .nus import cert_chain as get_chain

            cert_chain = get_chain()
        wad = build_channel(app, cert_chain)
        p = folder / CHANNEL_WAD
        if not (p.is_file() and _same_channel(p.read_bytes(), wad)):
            write_atomic(p, wad, fsync=True)
            changed = True
    except ReWiiError as e:
        return False, f"ReWii Sync is on the drive, but its channel couldn't be made: {e}"
    except OSError as e:
        return False, (
            f"ReWii Sync is on the drive, but its channel couldn't be saved: {explain_os_error(e, layout.root)}"
        )
    return True, f"ReWii Sync {app.version} is on the drive." if changed else ""


def _same_channel(a: bytes, b: bytes) -> bool:
    """Two Sync WADs hold the same channel (they differ only in the build time stamp
    in the footer, and in the encrypted contents' padding, which is identical)."""
    import struct

    def body(w: bytes) -> bytes:
        if len(w) < 0x20:
            return w
        hdr = struct.unpack(">I2sHIIIIII", w[:0x20])
        footer = hdr[8]
        return w[: len(w) - footer] if footer and footer < len(w) else w

    return body(a) == body(b)
