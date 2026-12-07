"""One shape for "ReWii looked at something and found this".

The drive health check (``health``) and the WAD risk check (``wad.Risk``) both report a :class:`Severity`, a short
machine-readable code and a plain-language message; health findings
may also name a fix (:class:`Fix`). The UI has one severity -> icon mapping.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from enum import StrEnum
from pathlib import Path
from typing import Any, Optional


class Severity(StrEnum):
    """How bad a finding is - one meaning each, used the same way for every check:

    * ERROR - the Wii can't use the drive at all (wrong format, GPT, write-protected).
    * WARNING - something on it won't work until fixed: a game won't load, an app won't
      show, a core app is missing.
    * INFO - everything works; good to know or could be better (missing cover art, games
      that could take less space).
    """

    INFO = "info"
    WARNING = "warning"
    ERROR = "error"

    @property
    def short(self) -> str:
        """At most five letters, for fixed-width lists (``warn``)."""
        return "warn" if self is Severity.WARNING else self.value

    @property
    def rank(self) -> int:
        """0 for errors, then warnings, then notes (sort key: worst first)."""
        return {Severity.ERROR: 0, Severity.WARNING: 1, Severity.INFO: 2}[self]


class Fix(StrEnum):
    """Every fix a finding can name. Members equal their text (``Fix.SPLIT_FILE == "split_file"``)."""

    # drive health - repaired by health.fix() itself (see SAFE_FIXES)
    FLATTEN_NESTED_APPS = "flatten_nested_apps"
    FLATTEN_APP_FOLDER = "flatten_app_folder"
    MOVE_WII_GAME = "move_wii_game"
    MOVE_GC_GAME = "move_gc_game"
    SPLIT_FILE = "split_file"
    DELETE_MAC_JUNK = "delete_mac_junk"
    DELETE_TEMP_FILES = "delete_temp_files"
    # drive health - an action the UI offers elsewhere
    FORMAT_DRIVE = "format_drive"  # erase and format FAT32 (formatting)
    INSTALL_STARTER_APPS = "install_starter_apps"  # Drive -> Set up (osc starter kit)
    CONVERT_GAME = "convert_game"  # convert or re-add the game (games)
    REBUILD_GC_CHANNELS = "rebuild_gc_channels"  # GameCube channels whose game moved (channels)
    DOWNLOAD_COVERS = "download_covers"  # games without cover art (covers; needs internet)
    SHRINK_GAMES = "shrink_games"  # full-size GameCube images -> CISO (games)
    PUT_SYNC_ON_DRIVE = "put_sync_on_drive"  # ReWii Sync missing or older (syncapp; may need the internet)


#: Fixes ``health.fix`` applies by itself: renames/moves on the same drive, deleting
#: macOS junk and ReWii's own unfinished files, splitting oversized files.
SAFE_FIXES = frozenset(
    {
        Fix.FLATTEN_NESTED_APPS,
        Fix.FLATTEN_APP_FOLDER,
        Fix.MOVE_WII_GAME,
        Fix.MOVE_GC_GAME,
        Fix.SPLIT_FILE,
        Fix.DELETE_MAC_JUNK,
        Fix.DELETE_TEMP_FILES,
    }
)


#: What each fix does, in a few plain words (shown under the finding).
FIX_SUMMARY: dict[str, str] = {
    Fix.FLATTEN_NESTED_APPS: "Move the apps up into apps/ where the Homebrew Channel looks.",
    Fix.FLATTEN_APP_FOLDER: "Move the app's files up one folder.",
    Fix.MOVE_WII_GAME: "Move and rename the game to where USB Loader GX looks.",
    Fix.MOVE_GC_GAME: "Move and rename the game to where Nintendont looks.",
    Fix.SPLIT_FILE: "Split the file into parts under 4 GB (FAT32's limit).",
    Fix.DELETE_MAC_JUNK: "Delete the hidden files macOS left behind.",
    Fix.DELETE_TEMP_FILES: "Clean up ReWii's unfinished copies.",
    Fix.FORMAT_DRIVE: "Format the drive (erases everything on it).",
    Fix.INSTALL_STARTER_APPS: "Pick and install the missing apps.",
    Fix.CONVERT_GAME: "Add the game again from the Games section.",
    Fix.DOWNLOAD_COVERS: "Download the missing cover art (needs the internet).",
    Fix.SHRINK_GAMES: "Store them as CISO, leaving out the unused space.",
    Fix.PUT_SYNC_ON_DRIVE: "Put this ReWii's copy of Sync and its channel on the drive.",
    Fix.REBUILD_GC_CHANNELS: "Rebuild those channels so they find the game again, then install them with YAWMME.",
}


@dataclass
class Finding:
    """One problem (or note), in plain language."""

    id: str  # machine-readable kind, e.g. "nested_apps"
    severity: Severity  # compares equal to "info" / "warning" / "error"
    message: str  # plain language for the user
    fix_id: Optional[str] = None  # a Fix member (or None)
    path: Optional[Path] = None  # the file/folder concerned, if any
    data: dict[str, Any] = field(default_factory=dict)

    def __post_init__(self) -> None:
        self.severity = Severity(self.severity)

    @property
    def fix(self) -> str:
        """The fix id, ``""`` when there is none."""
        return self.fix_id or ""

    @property
    def fix_summary(self) -> str:
        """What the fix does, in plain words (``""`` when there is none)."""
        return FIX_SUMMARY.get(self.fix, "")

    @property
    def auto_fixable(self) -> bool:
        """True if ``health.fix`` can repair this finding by itself."""
        return self.fix_id in SAFE_FIXES
