"""One entry point for making a Wii Menu channel for any game (Wii or GameCube)."""

from __future__ import annotations

import contextlib
import hashlib
import json
import re
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Optional

from .config import Settings
from .disc import disc_info
from .fileops import write_atomic
from .forwarder import (
    BRICK_MESSAGE,
    DISC2_MESSAGE,
    GC_PREFIXES,
    WII_PREFIXES,
    BannerBrickRisk,
    ChannelInfo,
    ForwarderError,
    brick_risk,
    make_channel,
)
from .layout import DriveLayout
from .progress import ProgressFn, Reporter


def channel_problem(platform: str, disc_number: int, game_id: str, on_drive: bool) -> Optional[str]:
    """Why a channel can't be made for this game, or None.

    The banner-brick list only concerns Wii games (their channel shows the
    game's own banner; GameCube channels use ReWii's template)."""
    risk = brick_risk(game_id) if platform != "gc" else None
    if risk:
        return BRICK_MESSAGE.format(risk)
    if platform == "gc":
        if disc_number:
            return DISC2_MESSAGE
        if not on_drive:
            return "put the game on the drive first (GameCube channels point at the drive copy)"
    return None


_HASH_ALPHABET = "ABCDEFGHIJKLMNOPQRSTUVWXYZ0123456789"
REGISTRY_NAME = "channel-ids.json"
_CHANNEL_ID = re.compile(r"[A-Z0-9]{4}")


def channel_id_candidates(game_id: str, platform: str = "wii") -> list[str]:
    """Every channel ID this game may get, best first: the usual one, the same with
    another first letter, then IDs derived from a hash of the whole game ID."""
    prefixes = GC_PREFIXES if platform == "gc" else WII_PREFIXES
    out = [p + game_id[1:4].upper() for p in prefixes]  # disc IDs may have lower-case letters
    digest = hashlib.sha1(game_id.encode("ascii", "replace")).digest()
    for i in range(0, len(digest) - 2, 3):
        tail = "".join(_HASH_ALPHABET[b % len(_HASH_ALPHABET)] for b in digest[i : i + 3])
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
    folder - even ones built before the registry or by other tools - are taken into
    account too."""

    def __init__(self, path: Path) -> None:
        self.path = Path(path)
        self.ids: dict[str, str] = {}
        try:
            data = json.loads(self.path.read_text("utf-8"))
            if isinstance(data, dict):
                # only IDs a channel can really have: the file is on the drive, anyone can edit it
                self.ids = {
                    k: v
                    for k, v in data.items()
                    if isinstance(k, str) and isinstance(v, str) and _CHANNEL_ID.fullmatch(v)
                }
        except (OSError, ValueError):
            pass

    @classmethod
    def open(cls, layout: DriveLayout | None = None) -> "ChannelIdRegistry":
        """The registry for ``layout``'s drive (or the computer's, without one)."""
        from .config import config_dir

        return cls(layout.rewii / REGISTRY_NAME if layout is not None else config_dir() / REGISTRY_NAME)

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

    def assign(self, game_id: str, platform: str = "wii", other_wads: Optional[dict[str, Optional[str]]] = None) -> str:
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


def assign_channel_id(game_id: str, platform: str = "wii", layout: DriveLayout | Path | None = None) -> str:
    """The channel ID to build this game's channel with (recorded right away, so the
    next game can't take it). See :class:`ChannelIdRegistry`."""
    lay = DriveLayout.of(layout) if layout is not None else None
    if lay is not None and not lay.connected():
        lay = None
    reg = ChannelIdRegistry.open(lay)
    seen = reg.learn_from_wads(*([lay.wad] if lay is not None else []))
    cid = reg.assign(game_id, platform, seen)
    reg.save()
    return cid


def cached_channel_cover(game_id: str) -> Optional[Path]:
    """The cover art a "cover" loading screen would use, if it is already downloaded."""
    from . import covers

    for kind in ("cover", "coverfullHQ", "cover3D"):
        p = covers.cached_cover_path(game_id, kind)
        if p is not None:
            return p
    return None


def cover_for_channel(game_id: str, lang: str = "EN") -> bytes | None:
    """Front cover art for the "cover" launch style: the cache first, then GameTDB
    (network). None when there is no cover or it can't be fetched."""
    p = cached_channel_cover(game_id)
    if p is not None:
        return p.read_bytes()
    return art_for_channel(game_id, "cover", lang)


def art_for_channel(game_id: str, kind: str, lang: str = "EN") -> bytes | None:
    """GameTDB art of ``kind`` (see :data:`covers.COVER_KINDS`): the cache first, then
    GameTDB (network, and cached). None when there is none or it can't be fetched."""
    from . import covers

    p = covers.cached_cover_path(game_id, kind)
    if p is not None:
        return p.read_bytes()
    try:
        data, _region = covers.download_cover(game_id, kind, lang)
    except Exception:  # noqa: BLE001 - a channel without cover art is still a channel
        return None
    if data:
        with contextlib.suppress(OSError):
            write_atomic(covers.cache_path(game_id, kind), data)
    return data


def _details(info: Any) -> str:
    """The "publisher · year" line under the title on a loading screen."""
    return " · ".join(str(x) for x in (getattr(info, "publisher", ""), getattr(info, "year", "")) if x)


#: Why a "cover art" channel can't be made: never a loading screen without the cover
NO_COVER = (
    "there's no cover art for it (GameTDB doesn't have it, or it couldn't be downloaded). "
    "Try again when you're online, or pick another loading screen when you create the channel."
)


def loading_screen_preview(
    game_id: str, title: str, settings: Settings, info: Any = None, platform: str = "wii", style: str = "cover"
) -> bytes:
    """The loading screen a game's channel would get with ``style``, as a PNG (fetches the
    cover art the same way building the channel does). GameCube channels show theirs in
    Nintendont, so they have one for each style."""
    from .forwarder import splash_png

    cov = cover_for_channel(game_id, settings.cover_lang)
    if platform == "gc":
        from .gcforwarder import nintendont_screen

        screen = nintendont_screen(style, cov, 1 << 24, title=title, details=_details(info))
        if screen is None:
            raise ForwarderError(NO_COVER)
        return screen[0]
    if cov is None:
        raise ForwarderError(NO_COVER)
    return splash_png(cov, title=title, details=_details(info))


def fetch_cert_chain() -> bytes:
    """Nintendo's certificate chain for a new channel (cached; needs the internet once)."""
    from . import nus

    try:
        return nus.cert_chain()
    except nus.NusError as e:
        raise ForwarderError(f"ReWii needs the internet once to download the Wii certificate chain ({e})") from e


def build_channel(
    game_path: Path,
    settings: Settings,
    *,
    layout: DriveLayout | Path | None = None,
    out_dir: Path | None = None,
    title: str | None = None,
    info: Any = None,
    nintendont: bytes | None = None,
    cert_chain: bytes | None = None,
    fat: bool = True,
    progress: ProgressFn | None = None,
) -> ChannelInfo:
    """Build a channel WAD into the drive's ``wad/`` folder (where YAWMME installs it
    from), or into ``out_dir`` when given. An older WAD of the same channel there is
    replaced.

    This is where everything a channel needs from outside is fetched, as explicit
    steps (each announced through ``progress``); the builders in ``forwarder`` and
    ``gcforwarder`` only work on the bytes they are given:

    1. Nintendo's certificate chain (cached; from NUS the first time),
    2. the cover art (cache, else GameTDB): for Wii games with the "cover" style, and for
       every GameCube game (its banner, Wii Menu tile and loading screen show the box art),
    3. GameCube games: Nintendont's boot.dol (Open Shop Channel, else the drive's copy).

    Pass ``cert_chain`` / ``nintendont`` to skip a fetch (e.g. when building many).
    ``info`` is an optional GameTDB entry (publisher, year, synopsis) used for
    GameCube banners. GameCube games must already be on the drive at ``game_path``.
    ``fat=False`` makes a Wii channel for an old WBFS-formatted drive.
    """
    rep = Reporter(progress)
    if out_dir is None:
        if layout is None:
            raise ForwarderError("choose the Wii's USB drive (or a folder) to put the channel in")
        lay = DriveLayout.of(layout)
        lay.require_root()
        out_dir = lay.wad
    di = disc_info(game_path)
    if di.platform == "wii":
        risk = brick_risk(di.game_id)
        if risk:  # refuse before fetching anything
            raise BannerBrickRisk(BRICK_MESSAGE.format(risk))
    elif layout is None:
        raise ForwarderError("GameCube channels need the game on the Wii's USB drive")
    if cert_chain is None:
        rep.note("Getting the Wii certificate chain")
        cert_chain = fetch_cert_chain()
    if di.platform == "wii":
        cov = None
        if settings.forwarder_style == "cover":
            rep.note("Getting the cover art")
            cov = cover_for_channel(di.game_id, settings.cover_lang)
            if cov is None:
                raise ForwarderError(NO_COVER)
        rep.note("Building the channel")
        cid = assign_channel_id(di.game_id, "wii", layout)
        details = _details(info)
        return _replace_older(
            make_channel(
                game_path,
                out_dir,
                style=settings.forwarder_style,
                cover_png=cov,
                title=title,
                details=details,
                fat=fat,
                cert_chain=cert_chain,
                channel_id=cid,
            )
        )
    assert layout is not None
    from .gcforwarder import get_nintendont_dol, make_gc_channel

    if nintendont is None:
        rep.note("Getting Nintendont")
        nintendont = get_nintendont_dol(layout)
    rep.note("Getting the cover art")
    cov = cover_for_channel(di.game_id, settings.cover_lang)  # without it, the disc's own picture
    if cov is None and settings.forwarder_style == "cover":
        raise ForwarderError(NO_COVER)
    full = disc = None
    if cov is not None:  # the Wii Menu tile's case and disc
        full = art_for_channel(di.game_id, "coverfullHQ", settings.cover_lang)
        disc = art_for_channel(di.game_id, "disc", settings.cover_lang)
    publisher = getattr(info, "publisher", "") or ""
    year = str(getattr(info, "year", "") or "")
    synopsis = getattr(info, "synopsis", "") or ""
    rep.note("Building the channel")
    cid = assign_channel_id(di.game_id, "gc", layout)
    return _replace_older(
        make_gc_channel(
            game_path,
            layout,
            out_dir,
            title=title,
            publisher=publisher,
            year=year,
            synopsis=synopsis,
            nintendont=nintendont,
            cert_chain=cert_chain,
            channel_id=cid,
            style=settings.forwarder_style,
            cover_png=cov,
            full_png=full,
            disc_png=disc,
        )
    )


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

    wads: list[Path]  # the channel's WAD files in the drive's wad/
    game_id: str
    game: Optional[Any] = None  # where the game is now (games.Game), or None if it's gone

    @property
    def can_rebuild(self) -> bool:
        return self.game is not None


def find_moved_gamecube_channels(layout: DriveLayout | Path, games: Optional[list[Any]] = None) -> list[MovedChannel]:
    """GameCube channels in the drive's ``wad/`` whose game isn't at the path the channel
    was built with. ``games`` = the drive's games, if already scanned."""
    from .forwarder import gamecube_channel_path
    from . import games as G

    lay = DriveLayout.of(layout)
    if not lay.connected():
        return []
    found: dict[str, MovedChannel] = {}
    try:
        wads = sorted(p for p in lay.wad.iterdir() if p.is_file() and p.suffix.lower() == ".wad")
    except OSError:
        wads = []
    for w in wads:
        target = gamecube_channel_path(w)
        if target is None:
            continue
        gid, rel = target
        if not (lay.root / rel.lstrip("/")).is_file():
            found.setdefault(gid, MovedChannel([], gid)).wads.append(w)
    if not found:
        return []
    drive_games = games if games is not None else G.scan_drive(lay)
    for gid, mc in found.items():
        mc.game = next(
            (g for g in drive_games if g.game_id == gid and g.disc_number == 0 and not g.is_wii and not g.problem), None
        )
    return sorted(found.values(), key=lambda m: m.game_id)


def rebuild_moved_channels(
    settings: Settings,
    layout: DriveLayout | Path,
    moved: list[MovedChannel],
    info: Any = None,
    progress: ProgressFn | None = None,
    cancel: Any = None,
) -> tuple[list[ChannelInfo], list[str]]:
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
    problems = [
        f"{m.game_id}: the game isn't on the drive any more, so its channel can't be fixed "
        "(put the game back on the drive, or uninstall the channel)"
        for m in moved
        if not m.can_rebuild
    ]
    for m in todo:
        game = m.game
        assert game is not None
        rep.note(f"Rebuilding the channel for {game.title}")
        try:
            ci = build_channel(
                game.path, settings, layout=lay, title=game.title, info=info(m.game_id) if info else None
            )
            with contextlib.suppress(OSError):
                W.unstage(lay, [old for old in m.wads if old.resolve() != ci.path.resolve()])
            built.append(ci)
        except Cancelled:
            raise
        except Exception as e:  # noqa: BLE001 - reported per game
            problems.append(f"{game.title}: {e}")
        rep.advance(1)
    return built, problems
