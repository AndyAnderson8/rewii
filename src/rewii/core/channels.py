"""One entry point for making a Wii Menu channel for any game (Wii or GameCube)."""
from __future__ import annotations

import contextlib
import hashlib
import json
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Optional

from .config import Settings
from .disc import disc_info
from .fileops import write_atomic
from .forwarder import (BannerBrickRisk, ChannelInfo, ForwarderError, brick_risk, make_channel)
from .layout import DriveLayout
from .progress import ProgressFn, Reporter


def channel_problem(platform: str, disc_number: int, game_id: str, on_drive: bool) -> Optional[str]:
    """Why a channel can't be made for this game, or None.

    The banner-brick list only concerns Wii games (their channel shows the
    game's own banner; GameCube channels use ReWii's template)."""
    risk = brick_risk(game_id) if platform != "gc" else None
    if risk:
        return f"{risk} bricks the Wii Menu as a channel"
    if platform == "gc":
        if disc_number:
            return "make the channel for disc 1 (Nintendont switches discs itself)"
        if not on_drive:
            return "put the game on the drive first (GameCube channels point at the drive copy)"
    return None


#: First letters a game channel's title ID may start with, in order of preference.
#: The first is the usual convention ('U' + ID chars 2-4 for Wii games, as CRAP did);
#: the others are used only when that ID already belongs to another game. None of them
#: is a letter Nintendo uses for channels (H system, W WiiWare, C/E/F/J/L/M/N/P/Q/X
#: Virtual Console, R/S disc channels), and the Wii and GameCube sets don't overlap.
WII_PREFIXES = ("U", "V", "Y", "Z")
GC_PREFIXES = ("G", "K", "O", "T")
_HASH_ALPHABET = "ABCDEFGHIJKLMNOPQRSTUVWXYZ0123456789"
REGISTRY_NAME = "channel-ids.json"


def channel_id_of(game_id: str, platform: str = "wii") -> str:
    """The *preferred* channel ID for a game ('U'/'G' + ID characters 2-4). The ID a
    channel really gets comes from :func:`assign_channel_id`, which avoids clashes."""
    return (GC_PREFIXES if platform == "gc" else WII_PREFIXES)[0] + game_id[1:4]


def channel_id_candidates(game_id: str, platform: str = "wii") -> list[str]:
    """Every channel ID this game may get, best first: the usual one, the same with
    another first letter, then IDs derived from a hash of the whole game ID."""
    prefixes = GC_PREFIXES if platform == "gc" else WII_PREFIXES
    out = [p + game_id[1:4] for p in prefixes]
    digest = hashlib.sha1(game_id.encode("ascii", "replace")).digest()
    for i in range(0, len(digest) - 2, 3):
        tail = "".join(_HASH_ALPHABET[b % len(_HASH_ALPHABET)] for b in digest[i:i + 3])
        out += [p + tail for p in prefixes]
    return list(dict.fromkeys(out))


class ChannelIdRegistry:
    """Which channel ID each game's channel has, so that

    * two different games never share one (installing the second channel would
      silently replace the first on the Wii Menu - e.g. Mario Kart Wii RMCE01 and a
      mod of it, RMCEA2, would both be "UMCE"), and
    * rebuilding a game's channel always reuses its ID, so the new channel replaces
      the old one instead of appearing next to it.

    Kept on the drive, next to the channels (``rewii/channel-ids.json``: game ID ->
    channel ID), because the IDs belong to the Wii the drive is used with; without a
    drive, in ReWii's settings folder. Channels that already exist in the drive's wad/
    folder - even ones built before the registry or by other tools - and the list an
    older ReWii kept in its library folder are taken into account too."""

    def __init__(self, path: Path) -> None:
        self.path = Path(path)
        self.ids: dict[str, str] = {}
        try:
            data = json.loads(self.path.read_text("utf-8"))
            if isinstance(data, dict):
                self.ids = {str(k): str(v) for k, v in data.items()
                            if isinstance(k, str) and isinstance(v, str) and len(v) == 4}
        except (OSError, ValueError):
            pass

    @classmethod
    def open(cls, settings: Settings, layout: DriveLayout | None = None) -> "ChannelIdRegistry":
        """The registry for ``layout``'s drive (or the computer's, without one), with the
        IDs an older ReWii recorded in its library folder merged in."""
        from .config import config_dir
        reg = cls(layout.rewii / REGISTRY_NAME if layout is not None else config_dir() / REGISTRY_NAME)
        legacy = cls(settings.channels_dir / REGISTRY_NAME)
        taken = set(reg.ids.values())
        for gid, cid in legacy.ids.items():
            if gid not in reg.ids and cid not in taken:
                reg.ids[gid] = cid
                taken.add(cid)
        return reg

    def learn_from_wads(self, *folders: Path) -> dict[str, Optional[str]]:
        """Note the IDs of channel WADs that already exist. Returns channel ID -> the
        game it boots (None when that can't be told, e.g. not a game channel).

        Cheap: only each WAD's header is read; a WAD's loader is decrypted (to see which
        game it boots) only when its channel ID isn't already in the registry."""
        from .forwarder import channel_game_id, read_wad_header
        known = {cid: gid for gid, cid in self.ids.items()}
        seen: dict[str, Optional[str]] = {}
        for folder in folders:
            try:
                wads = [p for p in folder.iterdir() if p.is_file() and p.suffix.lower() == ".wad"]
            except OSError:
                continue
            for w in sorted(wads):
                hdr = read_wad_header(w)
                if hdr is None or not hdr.is_channel:
                    continue
                cid = hdr.title_ascii
                if len(cid) != 4 or cid in seen:
                    continue
                if cid in known:
                    seen[cid] = known[cid]
                    continue
                gid = channel_game_id(w) if hdr.num_contents >= 2 else None
                seen[cid] = gid
                if gid and gid not in self.ids:
                    self.ids[gid] = cid
                    known[cid] = gid
        return seen

    def assign(self, game_id: str, platform: str = "wii",
               other_wads: Optional[dict[str, Optional[str]]] = None) -> str:
        """This game's channel ID: the one it already has, else the first free candidate.
        ``other_wads`` are IDs seen in existing WADs (see :meth:`learn_from_wads`)."""
        if game_id in self.ids:
            return self.ids[game_id]
        taken = {cid for gid, cid in self.ids.items() if gid != game_id}
        taken |= {cid for cid, gid in (other_wads or {}).items() if gid != game_id}
        for cid in channel_id_candidates(game_id, platform):
            if cid not in taken:
                self.ids[game_id] = cid
                return cid
        raise ForwarderError(f"no free channel ID left for {game_id}")

    def save(self) -> None:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        write_atomic(self.path, json.dumps(dict(sorted(self.ids.items())), indent=1).encode("utf-8"))


def assign_channel_id(settings: Settings, game_id: str, platform: str = "wii",
                      layout: DriveLayout | Path | None = None) -> str:
    """The channel ID to build this game's channel with (recorded right away, so the
    next game can't take it). See :class:`ChannelIdRegistry`."""
    lay = DriveLayout.of(layout) if layout is not None else None
    if lay is not None and not lay.connected():
        lay = None
    reg = ChannelIdRegistry.open(settings, lay)
    folders = [settings.channels_dir] + ([lay.wad] if lay is not None else [])
    seen = reg.learn_from_wads(*folders)
    cid = reg.assign(game_id, platform, seen)
    reg.save()
    return cid


def cover_for_channel(game_id: str, lang: str = "EN") -> bytes | None:
    """Front cover art for the "cover" launch style: the cache first, then GameTDB
    (network). None when there is no cover or it can't be fetched."""
    from . import covers
    for kind in ("cover", "coverfullHQ", "cover3D"):
        p = covers.cached_cover_path(game_id, kind)
        if p is not None:
            return p.read_bytes()
    try:
        data, _region = covers.download_cover(game_id, "cover", lang)
    except Exception:  # noqa: BLE001 - a channel without cover art is still a channel
        return None
    if data:
        with contextlib.suppress(OSError):
            write_atomic(covers.cache_path(game_id, "cover"), data)
    return data


def fetch_cert_chain() -> bytes:
    """Nintendo's certificate chain for a new channel (cached; needs the internet once)."""
    from . import nus
    try:
        return nus.cert_chain()
    except nus.NusError as e:
        raise ForwarderError(f"Need internet once to download the Wii certificate chain ({e})") from e


def build_channel(game_path: Path, settings: Settings, *, layout: DriveLayout | Path | None = None,
                  out_dir: Path | None = None, title: str | None = None, info: Any = None,
                  nintendont: bytes | None = None, cert_chain: bytes | None = None,
                  fat: bool = True, progress: ProgressFn | None = None) -> ChannelInfo:
    """Build a channel WAD into the drive's ``wad/`` folder (where YAWMME installs it
    from), or into ``out_dir`` when given. An older WAD of the same channel there is
    replaced.

    This is where everything a channel needs from outside is fetched, as explicit
    steps (each announced through ``progress``); the builders in ``forwarder`` and
    ``gcforwarder`` only work on the bytes they are given:

    1. Nintendo's certificate chain (cached; from NUS the first time),
    2. Wii games with the "cover" style: the cover art (cache, else GameTDB),
    3. GameCube games: Nintendont's boot.dol (Open Shop Channel, else the drive's copy).

    Pass ``cert_chain`` / ``nintendont`` to skip a fetch (e.g. when building many).
    ``info`` is an optional GameTDB entry (publisher, year, synopsis) used for
    GameCube banners. GameCube games must already be on the drive at ``game_path``.
    ``fat=False`` makes a Wii channel for an old WBFS-formatted drive.
    """
    rep = Reporter(progress)
    if out_dir is None:
        if layout is None:
            raise ForwarderError("choose the Wii drive (or a folder) to put the channel in")
        lay = DriveLayout.of(layout)
        lay.require_root()
        out_dir = lay.wad
    di = disc_info(game_path)
    if di.platform == "wii":
        risk = brick_risk(di.game_id)
        if risk:                       # refuse before fetching anything
            raise BannerBrickRisk(f"{risk} is known to brick the Wii Menu as a channel - refusing")
    elif layout is None:
        raise ForwarderError("GameCube channels need the game on the Wii drive")
    if cert_chain is None:
        rep.note("Getting the Wii certificate chain")
        cert_chain = fetch_cert_chain()
    if di.platform == "wii":
        cov = None
        if settings.forwarder_style == "cover":
            rep.note("Getting the cover art")
            cov = cover_for_channel(di.game_id, settings.cover_lang)
        rep.note("Building the channel")
        cid = assign_channel_id(settings, di.game_id, "wii", layout)
        return _replace_older(make_channel(game_path, out_dir, style=settings.forwarder_style,
                                           cover_png=cov, title=title, fat=fat, cert_chain=cert_chain,
                                           channel_id=cid))
    assert layout is not None
    from .gcforwarder import get_nintendont_dol, make_gc_channel
    if nintendont is None:
        rep.note("Getting Nintendont")
        nintendont = get_nintendont_dol(layout)
    publisher = getattr(info, "publisher", "") or ""
    year = str(getattr(info, "year", "") or "")
    synopsis = getattr(info, "synopsis", "") or ""
    rep.note("Building the channel")
    cid = assign_channel_id(settings, di.game_id, "gc", layout)
    return _replace_older(make_gc_channel(game_path, layout, out_dir, title=title, publisher=publisher,
                                          year=year, synopsis=synopsis, nintendont=nintendont,
                                          cert_chain=cert_chain, channel_id=cid))


def _replace_older(ci: ChannelInfo) -> ChannelInfo:
    """Remove other WADs of the same channel next to a new one (e.g. made before the
    game was renamed), so YAWMME doesn't offer two versions of one channel."""
    suffix = f" - {ci.channel_id} - {ci.game_id}.wad".lower()
    with contextlib.suppress(OSError):
        for p in ci.path.parent.iterdir():
            if p.name.lower().endswith(suffix) and p.name != ci.path.name and p.is_file():
                with contextlib.suppress(OSError):
                    p.unlink()
    return ci


# --------------------------------------------------------------------------- moved GameCube games
@dataclass
class MovedChannel:
    """A GameCube channel whose game is no longer where the channel looks for it
    (renamed or moved after the channel was made). Such a channel shows on the Wii
    Menu but doesn't start the game."""
    wads: list[Path]                 # the channel's WAD files (library and/or drive wad/)
    game_id: str
    old_path: str                    # where the channel looks (drive-relative)
    game: Optional[Any] = None       # where the game is now (games.Game), or None if it's gone

    @property
    def can_rebuild(self) -> bool:
        return self.game is not None


def find_moved_gamecube_channels(settings: Settings | None, layout: DriveLayout | Path,
                                 games: Optional[list[Any]] = None) -> list[MovedChannel]:
    """GameCube channels in the drive's ``wad/`` (or an older ReWii's library folder)
    whose game isn't at the path the channel was built with. ``games`` = the drive's
    games, if already scanned."""
    from .forwarder import gamecube_channel_path
    from . import games as G
    lay = DriveLayout.of(layout)
    if not lay.connected():
        return []
    found: dict[str, MovedChannel] = {}
    folders = ([settings.channels_dir] if settings is not None else []) + [lay.wad]
    for folder in folders:
        try:
            wads = sorted(folder.glob("*.wad")) + sorted(folder.glob("*.WAD"))
        except OSError:
            continue
        for w in dict.fromkeys(wads):
            target = gamecube_channel_path(w)
            if target is None:
                continue
            gid, rel = target
            if (lay.root / rel.lstrip("/")).is_file():
                continue
            mc = found.setdefault(gid, MovedChannel([], gid, rel))
            mc.wads.append(w)
    if not found:
        return []
    drive_games = games if games is not None else G.scan_drive(lay)
    for gid, mc in found.items():
        mc.game = next((g for g in drive_games if g.game_id == gid and g.disc_number == 0
                        and not g.is_wii and not g.problem), None)
    return sorted(found.values(), key=lambda m: m.game_id)


def rebuild_moved_channels(settings: Settings, layout: DriveLayout | Path, moved: list[MovedChannel],
                           info: Any = None, progress: ProgressFn | None = None,
                           cancel: Any = None) -> tuple[list[ChannelInfo], list[str]]:
    """Rebuild each moved channel for the game's current location and put it in the drive's
    ``wad/``. The channel keeps its ID, so installing it with YAWMME replaces the broken
    one on the Wii Menu. The old WAD files are removed. ``info``: game ID -> GameTDB entry.

    Returns ``(rebuilt, problems)``; one failure doesn't stop the rest."""
    from . import wad as W
    from .progress import Cancelled
    lay = DriveLayout.of(layout)
    todo = [m for m in moved if m.can_rebuild]
    rep = Reporter(progress, cancel, total=len(todo), unit="steps")
    built: list[ChannelInfo] = []
    problems = [f"{m.game_id}: the game isn't on the drive any more, so its channel can't be fixed "
                "(put the game back on the drive, or uninstall the channel)" for m in moved if not m.can_rebuild]
    for m in todo:
        game = m.game
        assert game is not None
        rep.note(f"Rebuilding the channel for {game.title}")
        try:
            ci = build_channel(game.path, settings, layout=lay, title=game.title,
                               info=info(m.game_id) if info else None)
            for old in m.wads:
                if old.resolve() == ci.path.resolve():
                    continue
                with contextlib.suppress(OSError):
                    if old.parent.resolve() == lay.wad.resolve():
                        W.unstage(lay, [old])
                    elif old.parent.resolve() == settings.channels_dir.resolve():
                        old.unlink()
            built.append(ci)
        except Cancelled:
            raise
        except Exception as e:  # noqa: BLE001 - reported per game
            problems.append(f"{game.title}: {e}")
        rep.advance(1)
    return built, problems
