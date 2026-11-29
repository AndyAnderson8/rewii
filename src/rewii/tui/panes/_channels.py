"""Channel building shared by the Games and Channels sections."""
from __future__ import annotations

from typing import Any, Optional
from collections.abc import Callable, Sequence

from ...core import channels as CH
from ...core import games as G
from ...core import wad as W
from ...core.config import Settings
from ...core.fileops import explain_os_error
from ...core.layout import DriveLayout
from ...core.progress import Cancelled, ProgressEvent, Reporter, UNIT_STEPS


def build_channels(games: Sequence[G.Game], settings: Settings, layout: Optional[DriveLayout],
                   info: Callable[[str], Any], stage: bool,
                   progress: Any, cancel: Any) -> tuple[list[Any], list[str]]:
    """Build a channel WAD per game (and copy it to the drive's wad/ folder when
    ``stage``). Returns ``(channels, errors)``; one failing game doesn't stop the rest."""
    rep = Reporter(progress, cancel, total=len(games), unit=UNIT_STEPS)
    out: list[Any] = []
    errs: list[str] = []
    def step_notes(title: str) -> Callable[[ProgressEvent], None]:
        """Show build_channel's steps ("Getting the cover art"...) under the game's name."""
        return lambda ev: rep.note(f"{title}: {ev.message}")

    for g in games:
        rep.note(f"Building channel for {g.title}")
        try:
            ci = CH.build_channel(g.path, settings, layout=layout,
                                  title=g.title, info=info(g.game_id), progress=step_notes(g.title))
            if stage and layout is not None:
                W.stage_wads(layout, [ci.path], settings=settings)
            out.append(ci)
        except Cancelled:
            raise
        except Exception as e:  # noqa: BLE001 - reported per game
            errs.append(f"{g.title}: {explain_os_error(e, layout.root if layout else None)}")
        rep.advance(1)
    return out, errs


async def offer_moved_channel_rebuild(pane: Any, *, quiet_if_none: bool = True) -> None:
    """After games were renamed or moved: if any GameCube channel now points at the old
    location, offer to rebuild it (same channel ID, so reinstalling it replaces the
    broken one). ``pane`` is the calling Pane (for its dialogs and job runner)."""
    from ..base import FAILED
    layout = pane.live_layout
    if layout is None:
        return
    s = pane.settings
    moved = await pane.bg("Checking GameCube channels", lambda: CH.find_moved_gamecube_channels(s, layout))
    if moved is FAILED or not moved:
        if not quiet_if_none and moved is not FAILED:
            pane.app.notify("Every GameCube channel still finds its game")
        return
    fixable = [m for m in moved if m.can_rebuild]
    gone = [m for m in moved if not m.can_rebuild]
    body = ""
    if fixable:
        body += ("These GameCube channels look for their game where it used to be, so they won't "
                 "start it any more:\n" + "\n".join(f"  {m.game.title} [{m.game_id}]" for m in fixable)
                 + "\n\nRebuild them for the game's new place and put them in the drive's wad/ "
                 "folder? Then install them with YAWMME - each replaces its broken channel.")
    if gone:
        body += ("\n\n" if body else "") + ("These GameCube channels' games aren't on the drive any "
                                             "more:\n" + "\n".join(f"  {m.game_id}" for m in gone)
                 + "\nPut the game back, or uninstall the channel on the Wii.")
    if not fixable:
        await pane.message("GameCube channels", body)
        return
    if not await pane.confirm("GameCube channels", body, yes="Rebuild"):
        return
    rapp = pane.rapp
    res = await pane.job("Rebuilding channels", lambda p, c: CH.rebuild_moved_channels(
        s, layout, moved, rapp.game_info, p, c))
    if res is FAILED:
        return
    built, problems = res
    lines = [f"{c.path.name} ({c.channel_id})" for c in built]
    msg = ("Rebuilt and put in wad/:\n  " + "\n  ".join(lines)
           + "\n\nOn the Wii: YAWMME → install these. They replace the broken channels.") if lines else ""
    if problems:
        msg += ("\n\n" if msg else "") + "Not rebuilt:\n  " + "\n  ".join(problems)
    await pane.message("GameCube channels", msg, error=bool(problems) and not built)
