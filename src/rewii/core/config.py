"""User settings, persisted as JSON in the per-OS config directory."""

from __future__ import annotations

import json
import os
from dataclasses import asdict, dataclass, field, fields
from pathlib import Path
from typing import Any

from platformdirs import user_cache_dir, user_config_dir

from .console import CONSOLE_TYPES, REGIONS, ConsoleProfile
from .fileops import user_path, write_atomic

APP = "ReWii"

#: The loading screens offered. "cover" is left out until it works on a real Wii: the loader
#: only reads full-colour PNGs, and a full-colour cover screen doesn't fit its 32 KB slot.
FORWARDER_STYLES = ("original", "black")
#: How each loading screen style is named in the app
FORWARDER_STYLE_LABELS = {"cover": "Cover art and title", "black": "Black", "original": "Configurable USB Loader"}
ONLINE_SERVERS = ("wiimmfi", "altwfc", "off")
COVER_LANGS = ("EN", "US", "FR", "DE", "ES", "IT", "NL", "JA", "KO", "ZH")

# fields whose value must be one of a fixed set ("" allowed where the tuple contains it)
_CHOICES: dict[str, tuple[str, ...]] = {
    "console_type": ("", *CONSOLE_TYPES),
    "console_region": ("", *REGIONS),
    "forwarder_style": FORWARDER_STYLES,
    "online_server": ONLINE_SERVERS,
    "cover_lang": COVER_LANGS,
}


#: Environment variables that move ReWii's settings / cache folder (portable installs, tests).
ENV_CONFIG_DIR = "REWII_CONFIG_DIR"
ENV_CACHE_DIR = "REWII_CACHE_DIR"


def config_dir() -> Path:
    """Where settings and the log live: ``$REWII_CONFIG_DIR`` if set, else the per-OS folder.

    Always call this as ``config.config_dir()`` (not imported by name), so there is one
    place to redirect it."""
    override = os.environ.get(ENV_CONFIG_DIR, "").strip()
    p = user_path(override) if override else Path(user_config_dir(APP, appauthor=False))
    p.mkdir(parents=True, exist_ok=True)
    return p


def cache_dir() -> Path:
    """Where downloads are cached: ``$REWII_CACHE_DIR`` if set, else the per-OS folder.
    Call it as ``config.cache_dir()`` (see :func:`config_dir`)."""
    override = os.environ.get(ENV_CACHE_DIR, "").strip()
    p = user_path(override) if override else Path(user_cache_dir(APP, appauthor=False))
    p.mkdir(parents=True, exist_ok=True)
    return p


@dataclass
class Settings:
    # the console: picks the apps that run on it and guards WADs; the region only warns about WADs
    console_type: str = ""  # "" = not set yet; see CONSOLE_TYPES
    console_region: str = ""  # "" = not set; see REGIONS
    # games
    scrub_games: bool = True  # "Shrink games": Wii scrubbed WBFS, GameCube CISO
    # channels (forwarders): "cover" shows the cover art while loading, "black" is a blank screen
    forwarder_style: str = "original"
    # covers: fetched by themselves for games on the drive that have none (when on)
    auto_covers: bool = True
    cover_lang: str = "EN"
    cover_types: list[str] = field(default_factory=lambda: ["cover3D", "cover", "disc", "coverfullHQ"])
    # online play server written to USB Loader GX: "off" | "wiimmfi" | "altwfc"
    # (WiiLink WFC isn't a loader option - it uses the WiiLink WFC Patcher app)
    online_server: str = "wiimmfi"
    last_drive: str = ""
    last_backup_folder: str = ""  # where the last drive backup went (the next one starts there)
    last_pick_dir: str = ""  # the folder the file picker last chose from (it starts there)
    first_run_done: bool = False

    @property
    def profile(self) -> ConsoleProfile:
        """The console these settings describe (type and region)."""
        return ConsoleProfile(self.console_type, self.console_region)

    # persistence
    @classmethod
    def path(cls) -> Path:
        return config_dir() / "settings.json"

    @classmethod
    def load(cls, path: Path | None = None) -> Settings:
        """Read the settings file. Never raises: a missing, unreadable or damaged
        file gives the defaults, any single bad value falls back to its default, and
        settings an older ReWii wrote that no longer exist are ignored."""
        s = cls()
        try:
            path = path or cls.path()
            if not path.exists():
                return s
            data = json.loads(path.read_text("utf-8"))
        except Exception:  # noqa: BLE001 - a broken settings file must not stop the app
            return s
        if not isinstance(data, dict):
            return s
        for f in fields(cls):
            if f.name in data:
                v = _coerce(f.name, getattr(s, f.name), data[f.name])
                if v is not None:
                    setattr(s, f.name, v)
        return s

    def save(self, path: Path | None = None) -> None:
        """Write the settings file (raises OSError if the config folder isn't writable)."""
        path = path or self.path()
        write_atomic(path, json.dumps(asdict(self), indent=2))


def _coerce(name: str, default: Any, value: Any) -> Any:
    """``value`` if it is usable for field ``name``, else None (keep the default)."""
    if isinstance(default, bool):
        return value if isinstance(value, bool) else None
    if isinstance(default, list):
        if not isinstance(value, list):
            return None
        return [x for x in value if isinstance(x, str)]
    if not isinstance(value, str):
        return None
    if name in _CHOICES:
        return value if value in _CHOICES[name] else None
    return value
