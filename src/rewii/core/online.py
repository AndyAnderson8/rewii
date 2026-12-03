"""Online play settings: USB Loader GX's private-server patch and GXGlobal.cfg editing.

USB Loader GX (github.com/wiidev/usbloadergx) keeps its global settings in
``apps/usbloader_gx/GXGlobal.cfg``: ``# USB Loader GX R<rev> ...`` header,
then ``name = value`` lines (source/settings/CSettings.cpp, ``Save()`` and
``ParseLine()``). Important details from that source:

* the whole file is ignored unless a line contains ``USB Loader GX R<rev>``
  with ``rev >= 1031`` (``ValidVersion``), so a file ReWii creates must have it;
* lines starting with ``#`` are comments; name and value are trimmed;
* unknown keys are ignored, missing keys keep their defaults, and the loader
  rewrites the full file the next time it saves its settings.

``PrivateServer`` values (SettingsEnums.h): 0 OFF, 1 NoSSL only, 2 Wiimmfi,
3 AltWFC (patches to zwei.moe), 4 Custom (uses ``CustomAddress``).
wii.hacks.guide (docs/nintendowfc.md) tells users to set it to Wiimmfi.
WiiLink WFC is *not* offered by the loader; the guide uses the separate
"WiiLink WFC Patcher" homebrew app for it.
"""

from __future__ import annotations

from typing import Union
from collections.abc import Mapping

from .errors import ReWiiError
from .fileops import write_atomic
from .layout import DriveLayout

#: Header written when ReWii creates GXGlobal.cfg (rev must be >= 1031; current release is 1283).
GX_HEADER = "# USB Loader GX R1283 - Main settings file"
GX_MIN_REV = 1031

#: Settings.online_server -> USB Loader GX's "PrivateServer" value
PRIVATE_SERVERS: dict[str, int] = {"off": 0, "wiimmfi": 2, "altwfc": 3}


class OnlineError(ReWiiError, ValueError):
    """A USB Loader GX setting or online server that can't be written."""


Value = Union[str, int, None]


def _parse(text: str) -> tuple[list[str], dict[str, str]]:
    lines = text.splitlines()
    values: dict[str, str] = {}
    for line in lines:
        if line.startswith("#") or "=" not in line:
            continue
        name, value = line.split("=", 1)
        values[name.strip(" ")] = value.strip(" \r\n")
    return lines, values


def read_gx_config(layout: DriveLayout) -> dict[str, str]:
    """All ``name = value`` pairs in GXGlobal.cfg (empty if the file doesn't exist)."""
    try:
        text = layout.gx_config.read_text("utf-8", errors="replace")
    except FileNotFoundError:
        return {}
    return _parse(text)[1]


def _has_valid_header(lines: list[str]) -> bool:
    for line in lines:
        low = line.lower()
        i = low.find("usb loader gx r")
        if i >= 0:
            digits = ""
            for c in line[i + len("usb loader gx r") :]:
                if not c.isdigit():
                    break
                digits += c
            return bool(digits) and int(digits) >= GX_MIN_REV
    return False


def write_gx_config(layout: DriveLayout, updates: Mapping[str, Value]) -> dict[str, str]:
    """Set (or with ``None``, remove) keys in GXGlobal.cfg, preserving every other line.

    Existing keys are changed in place; new keys are appended. A valid header
    is added if missing so the loader doesn't ignore the file. Returns the new
    key/value mapping. Values must not contain line breaks.
    """
    layout.require_root()
    path = layout.gx_config
    # surrogateescape keeps bytes that aren't UTF-8 (in lines ReWii doesn't touch)
    # exactly as they were when the file is written back
    try:
        text = path.read_bytes().decode("utf-8", errors="surrogateescape")
    except FileNotFoundError:
        text = ""
    lines, _ = _parse(text)
    pending = {}
    for k, v in updates.items():
        if "=" in k or "\n" in k or "\r" in k or k.startswith("#") or not k.strip():
            raise OnlineError(f"Invalid setting name {k!r}")
        if v is not None and ("\n" in str(v) or "\r" in str(v)):
            raise OnlineError(f"Invalid value for {k}")
        pending[k] = None if v is None else str(v)
    out: list[str] = []
    done: set[str] = set()
    for line in lines:
        if not line.startswith("#") and "=" in line:
            name = line.split("=", 1)[0].strip(" ")
            if name in pending:
                if name in done or pending[name] is None:
                    continue  # drop duplicates / removed keys
                out.append(f"{name} = {pending[name]}")
                done.add(name)
                continue
        out.append(line)
    for k, v in pending.items():
        if k not in done and v is not None:
            out.append(f"{k} = {v}")
    if not _has_valid_header(out):
        out.insert(0, GX_HEADER)
    write_atomic(path, ("\n".join(out) + "\n").encode("utf-8", errors="surrogateescape"))
    return read_gx_config(layout)


def _server_value(server: str) -> int:
    """USB Loader GX's "Private Server" number for ``server`` ("off", "wiimmfi" or
    "altwfc"; "" means off)."""
    s = (server or "off").strip().lower()
    if s not in PRIVATE_SERVERS:
        raise OnlineError(f"Unknown server {server!r}")
    return PRIVATE_SERVERS[s]


def set_loader_private_server(layout: DriveLayout, server: str) -> int:
    """Set USB Loader GX's global "Private Server" option; returns the stored value."""
    value = _server_value(server)
    write_gx_config(layout, {"PrivateServer": value})
    return value


#: USB Loader GX settings ReWii's drive layout needs: GameCube games through Nintendont,
#: from the drive's games/ folder.
#: USB Loader GX's "gameDisplay" for its Channel grid layout (list 0, grid 1, carousel 2)
CHANNEL_GRID = "3"

LOADER_DEFAULTS: dict[str, Value] = {
    "GameCubeMode": "2",
    "NINLoaderPath": "usb1:/apps/nintendont/",
    "GameCubePath": "usb1:/games/",
}


def apply_loader_defaults(layout: DriveLayout, server: str = "wiimmfi") -> None:
    """Point USB Loader GX at ReWii's layout (GameCube games in games/, through Nintendont)
    and set its online-play server, keeping every other setting as it was. A drive whose
    USB Loader GX has no layout chosen yet gets its "Channel grid": games shown as channels,
    with their banner animations, like the Wii Menu."""
    first = {} if "gameDisplay" in read_gx_config(layout) else {"gameDisplay": CHANNEL_GRID}
    write_gx_config(layout, {**LOADER_DEFAULTS, **first, "PrivateServer": _server_value(server)})
