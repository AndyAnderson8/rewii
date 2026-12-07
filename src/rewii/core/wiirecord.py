"""What ReWii Sync found on the Wii the last time it ran.

Sync (the Wii app in ``sync/``) writes ``rewii/wii.json`` on the drive whenever it starts
or changes something: the Wii's region, Wii Menu version, whether d2x cIOS works, its
free space, and every channel installed with its contents' SHA-1s. ReWii reads it to show
what's on the Wii, and which channel WADs on the drive are already installed exactly as
they are (so they're safe to delete).

The file is on the drive and anyone can edit it, so everything is checked, and a damaged
or foreign file reads as no record at all.
"""

from __future__ import annotations

import json
import re
from dataclasses import dataclass, field
from typing import Optional, Sequence

from .layout import DriveLayout

RECORD_NAME = "wii.json"
MAX_RECORD_BYTES = 4 * 1024 * 1024  # a Wii full of channels writes well under 1 MB
MAX_CHANNELS = 5000
MAX_BLOCKS = 1 << 20  # the Wii has about 4,000 blocks
_TITLE_ID = re.compile(r"00010001[0-9a-f]{8}")
_SHA1 = re.compile(r"[0-9a-f]{40}")
CHANNEL_TYPE = "00010001"


@dataclass(frozen=True)
class Installed:
    """A channel on the Wii."""

    version: int
    contents: tuple[str, ...] = ()  # its contents' SHA-1s, or () if Sync didn't record them


@dataclass(frozen=True)
class WiiRecord:
    written: str  # "2026-12-03 02:30", the Wii's own clock
    region: str  # "USA", "Europe", "Japan", "Korea", ...
    menu: str  # "4.3U"
    cios: bool  # d2x cIOS is in slot 249
    free_blocks: Optional[int]  # free space in Wii Menu blocks (128 KB)
    channels: dict[str, Installed] = field(default_factory=dict)  # title ID (16 hex digits) ->

    def has_channel(self, channel_id: str) -> bool:
        """A channel with this 4-character ID ("UMCE") is on the Wii."""
        return channel_title_id(channel_id) in self.channels

    def has_wad(self, title_id: str, version: int, contents: Sequence[str]) -> bool:
        """The Wii has exactly the channel in this WAD: the same contents when Sync
        recorded them (ReWii's channels keep their version when they're rebuilt), else
        this version or a newer one."""
        c = self.channels.get(title_id.lower())
        if c is None:
            return False
        if c.contents:
            return c.contents == tuple(h.lower() for h in contents)
        return c.version >= version

    def summary(self) -> str:
        """'Wii Menu 4.3U (USA) · d2x cIOS · 2,808 blocks free · 3 channels'"""
        parts = [f"Wii Menu {self.menu}" + (f" ({self.region})" if self.region else "")]
        parts.append("d2x cIOS" if self.cios else "no d2x cIOS")
        if self.free_blocks is not None:
            parts.append(f"{self.free_blocks:,} blocks free")
        n = len(self.channels)
        parts.append(f"{n} channel{'' if n == 1 else 's'}")
        return " · ".join(parts)


def channel_title_id(channel_id: str) -> str:
    """'UMCE' -> '00010001554d4345'"""
    return CHANNEL_TYPE + channel_id.encode("ascii", "replace").hex()


def _text(v: object, limit: int = 40) -> str:
    return v[:limit] if isinstance(v, str) else ""


def _int(v: object, top: int) -> Optional[int]:
    return v if isinstance(v, int) and not isinstance(v, bool) and 0 <= v <= top else None


def _channel(c: object) -> Optional[tuple[str, Installed]]:
    if not isinstance(c, dict):
        return None
    tid, version, contents = c.get("title_id"), _int(c.get("version"), 0xFFFF), c.get("contents", [])
    if not isinstance(tid, str) or not _TITLE_ID.fullmatch(tid.lower()) or version is None:
        return None
    if not isinstance(contents, list) or not all(isinstance(h, str) and _SHA1.fullmatch(h) for h in contents):
        contents = []
    return tid.lower(), Installed(version, tuple(contents))


def parse(data: object) -> Optional[WiiRecord]:
    """The record in ``data`` (parsed JSON), or None if it isn't one Sync wrote."""
    if not isinstance(data, dict) or not _text(data.get("written_by")).startswith("ReWii Sync"):
        return None
    listed = data.get("channels")
    channels = dict(c for c in map(_channel, listed[:MAX_CHANNELS] if isinstance(listed, list) else []) if c)
    return WiiRecord(
        written=_text(data.get("written")),
        region=_text(data.get("region")),
        menu=_text(data.get("menu")) or "unknown",
        cios=data.get("cios_249") is True,
        free_blocks=_int(data.get("free_blocks"), MAX_BLOCKS),
        channels=channels,
    )


def read(layout: DriveLayout) -> Optional[WiiRecord]:
    """The drive's record of the Wii, or None if Sync hasn't run (or the file is damaged)."""
    try:
        with open(layout.rewii / RECORD_NAME, "rb") as f:
            raw = f.read(MAX_RECORD_BYTES + 1)
        if len(raw) > MAX_RECORD_BYTES:
            return None
        return parse(json.loads(raw.decode("utf-8")))
    except (OSError, ValueError, RecursionError):  # RecursionError: absurdly nested JSON
        return None
