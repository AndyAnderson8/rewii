"""What ReWii Sync found on the Wii the last time it ran.

Sync (the Wii app in ``sync/``) writes ``rewii/wii.json`` on the drive whenever it starts
or changes something: the Wii's region, Wii Menu version, whether d2x cIOS works, its
free space, and every channel installed. ReWii reads it to show what's on the Wii, and
which channel WADs on the drive are already installed (so they're safe to delete).

The file is on the drive and anyone can edit it, so everything is checked and a damaged
file reads as no record at all.
"""

from __future__ import annotations

import json
import re
from dataclasses import dataclass, field
from typing import Optional

from .layout import DriveLayout

RECORD_NAME = "wii.json"
_CHANNEL_ID = re.compile(r"[A-Za-z0-9]{4}")


@dataclass(frozen=True)
class WiiRecord:
    written: str  # "2026-12-03 02:30", the Wii's own clock
    region: str  # "USA", "Europe", "Japan", "Korea", ...
    menu: str  # "4.3U"
    cios: bool  # d2x cIOS is in slot 249
    free_blocks: Optional[int]  # free space in Wii Menu blocks (128 KB)
    channels: dict[str, int] = field(default_factory=dict)  # channel ID ("UMCE") -> version

    def has(self, channel_id: str, version: Optional[int] = None) -> bool:
        """The channel is on the Wii (at ``version`` or newer, if given)."""
        v = self.channels.get(channel_id)
        return v is not None and (version is None or v >= version)

    def summary(self) -> str:
        """'Wii Menu 4.3U (USA) · d2x cIOS · 2,808 blocks free · 3 channels'"""
        parts = [f"Wii Menu {self.menu}" + (f" ({self.region})" if self.region else "")]
        parts.append("d2x cIOS" if self.cios else "no d2x cIOS")
        if self.free_blocks is not None:
            parts.append(f"{self.free_blocks:,} blocks free")
        n = len(self.channels)
        parts.append(f"{n} channel{'' if n == 1 else 's'}")
        return " · ".join(parts)


def _text(v: object, limit: int = 40) -> str:
    return v[:limit] if isinstance(v, str) else ""


def parse(data: object) -> Optional[WiiRecord]:
    if not isinstance(data, dict):
        return None
    channels: dict[str, int] = {}
    for c in data.get("channels") or []:
        if not isinstance(c, dict):
            continue
        cid, ver = c.get("id"), c.get("version")
        if isinstance(cid, str) and _CHANNEL_ID.fullmatch(cid) and isinstance(ver, int) and not isinstance(ver, bool):
            channels[cid] = ver
    free = data.get("free_blocks")
    return WiiRecord(
        written=_text(data.get("written")),
        region=_text(data.get("region")),
        menu=_text(data.get("menu")) or "unknown",
        cios=data.get("cios_249") is True,
        free_blocks=free if isinstance(free, int) and not isinstance(free, bool) and free >= 0 else None,
        channels=channels,
    )


def read(layout: DriveLayout) -> Optional[WiiRecord]:
    """The drive's record of the Wii, or None if Sync hasn't run (or the file is damaged)."""
    try:
        return parse(json.loads((layout.rewii / RECORD_NAME).read_text("utf-8")))
    except (OSError, ValueError):
        return None
