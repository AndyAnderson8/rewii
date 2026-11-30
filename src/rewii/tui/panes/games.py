"""Games: the Wii and GameCube games on the drive, their Wii Menu channels, and other
channel files (WADs) waiting in the drive's wad/ folder for YAWMME."""
from __future__ import annotations

from pathlib import Path
from typing import Any, Optional
from collections.abc import Callable

from textual import on, work
from textual.app import ComposeResult
from textual.containers import Horizontal
from textual.widgets import Button, DataTable, Input, Label, Static

from ...core import channels as CH
from ...core import games as G
from ...core import wad as W
from ...core.disc import PICKABLE_EXTS, cleanrip_part
from ...core.forwarder import brick_risk
from ...core.layout import DriveLayout
from ...core.progress import UNIT_STEPS, Cancelled, Reporter
from ..base import FAILED, Pane, titles
from ..widgets import MarkTable, human_size
from ._channels import build_channels, offer_moved_channel_rebuild

GAME_EXTS = set(PICKABLE_EXTS)

#: what the Channel column says
CH_READY = "ready to install"      # its WAD is in wad/, waiting for YAWMME
CH_MADE = "made before"            # ReWii made one (probably installed on the Wii); no WAD in wad/
CH_MOVED = "needs rebuild"         # GameCube channel whose game was renamed or moved
CH_NONE = "none"
CH_NOT_POSSIBLE = "not possible"
INSTALL_HINT = ("On the Wii: open YAWMME from the Homebrew Channel, pick the WAD(s) and choose "
                "Install. See Guides → Install channels and WADs.")


class Row:
    """One line of the table: a game on the drive, or a WAD in the drive's wad/ folder
    that isn't the channel of a game on the drive (Virtual Console, WiiWare, ...)."""

    def __init__(self, key: str, game: Optional[G.Game] = None, wad: Optional[W.WadInfo] = None,
                 duplicate: bool = False) -> None:
        self.key = key
        self.game = game
        self.wad = wad
        self.duplicate = duplicate
        self.cover = ""
        self.channel = CH_NONE
        self.channel_wads: list[Path] = []      # this game's channel WAD(s) in wad/
        self.wad_game_id: Optional[str] = None  # the game a WAD row's channel boots, if any

    @property
    def any(self) -> G.Game:
        """The game (game rows only)."""
        assert self.game is not None
        return self.game

    @property
    def title(self) -> str:
        if self.game is not None:
            return self.game.title + (f" (disc {self.game.disc_number + 1})" if self.game.disc_number else "")
        assert self.wad is not None
        return self.wad.name or (self.wad.path.name if self.wad.path else "?")


def build_rows(games: list[G.Game], wads: list[W.WadInfo] | None = None,
               known: dict[str, str] | None = None, moved: set[str] | None = None) -> list[Row]:
    """Game rows (extra copies of one game get rows of their own, flagged ``duplicate``,
    so every action hits exactly the file shown; files whose ID couldn't be read are never
    merged), then a row per WAD that isn't a channel of a game on the drive.

    ``known``: game ID -> channel ID of channels ReWii made; ``moved``: game IDs whose
    GameCube channel looks for the game in its old place."""
    known, moved = known or {}, moved or set()
    groups: dict[str, list[G.Game]] = {}
    for g in games:
        groups.setdefault(g.key, []).append(g)
    rows: list[Row] = []
    for key, gs in groups.items():
        if "?" in key:
            rows += [Row(f"{key}|{g.path}", game=g) for g in gs]
            continue
        rows += [Row(key if i == 0 else f"{key}#{i}", game=g, duplicate=len(gs) > 1) for i, g in enumerate(gs)]
    rows.sort(key=lambda r: (not r.any.is_wii, r.any.title.lower(), r.any.disc_number, r.key))
    by_id: dict[str, list[Row]] = {}
    for r in rows:
        if r.any.disc_number == 0:
            by_id.setdefault(r.any.game_id, []).append(r)
    extra: list[Row] = []
    for w in wads or []:
        if w.path is None:
            continue
        gid = w.forwarder_game_id
        if gid and gid in by_id:
            for r in by_id[gid]:
                r.channel_wads.append(w.path)
            continue
        row = Row(f"wad:{w.path}", wad=w)
        row.wad_game_id = gid
        row.channel = CH_READY
        extra.append(row)
    for r in rows:
        g = r.any
        if g.game_id in moved and not g.is_wii:
            r.channel = CH_MOVED
        elif r.channel_wads:
            r.channel = CH_READY
        elif g.game_id in known:
            r.channel = CH_MADE
        elif CH.channel_problem(g.platform, g.disc_number, g.game_id, True):
            r.channel = CH_NOT_POSSIBLE
    extra.sort(key=lambda r: r.title.lower())
    return rows + extra


class GamesPane(Pane):
    BINDINGS = [
        ("a", "add", "Add games"),
        ("delete", "remove", "Remove"),
        ("w", "channel", "Make channel"),
        ("v", "verify", "Verify"),
        ("c", "covers", "Covers"),
        ("h", "cheats", "Cheats"),
    ]

    def __init__(self, **kw: Any) -> None:
        super().__init__(**kw)
        self.rows: dict[str, Row] = {}
        self.filter = ""
        self._free = ""
        self._scanned = False

    @property
    def table(self) -> MarkTable:
        return self.query_one("#table", MarkTable)

    def compose(self) -> ComposeResult:
        yield Label("Games", classes="title")
        yield Static("The games on the Wii's drive, and their channels for the Wii Menu. Space ticks "
                     "several; the buttons act on the ticked rows (or the highlighted one). Enter shows "
                     "details. Covers use every game when nothing is ticked.", classes="hint")
        with Horizontal(classes="toolbar"):
            yield Button("Add games…", id="add", variant="primary")
            yield Button("Add WADs…", id="addwads")
            yield Button("Make channel…", id="channel")
            yield Button("Remove…", id="remove")
            yield Button("Rename…", id="rename")
        with Horizontal(classes="toolbar"):
            yield Button("Covers", id="covers")
            yield Button("Cheats…", id="cheats")
            yield Button("Verify", id="verify")
            yield Button("Details", id="details")
            yield Input(placeholder="Filter…", id="filter")
        yield MarkTable(id="table")
        yield Static("", id="summary", markup=False)

    def on_mount(self) -> None:
        self.table.set_columns("Title", "ID", "Type", "Region", "Size", "Cover", "Channel", "Status")

    def button_actions(self) -> dict[str, Callable[[], Any]]:
        return {"add": self.action_add, "addwads": self.action_addwads, "remove": self.action_remove,
                "channel": self.action_channel, "covers": self.action_covers, "cheats": self.action_cheats,
                "verify": self.action_verify, "details": self.action_details, "rename": self.action_rename}

    def reload(self) -> None:
        self._scan()

    def titles_ready(self) -> None:
        """The title database finished loading: lists read before that show raw disc titles."""
        if self._scanned:
            self._scan()

    @work(thread=True, exclusive=True, group="games-scan")
    def _scan(self) -> None:
        rows: list[Row] = []
        free = ""
        try:
            lay = self.layout_
            if lay is not None and lay.connected():
                look = self.rapp.title_lookup
                games = G.scan_drive(lay, look)
                wads = W.list_staged(lay).wads
                known = CH.ChannelIdRegistry.open(self.settings, lay).ids
                moved = {m.game_id for m in CH.find_moved_gamecube_channels(None, lay, games)}
                rows = build_rows(games, wads, known, moved)
                from ...core import covers
                for r in rows:
                    if r.game is None:
                        continue
                    try:
                        st = covers.cover_status(lay, r.game.game_id)
                        r.cover = "yes" if any(v for k, v in st.items() if k != "cached") else "-"
                    except Exception:  # noqa: BLE001 - cosmetic
                        r.cover = "?"
                try:
                    free = f" · {human_size(G.free_space(lay.root))} free on the drive"
                except OSError:
                    free = ""
        except Exception as e:  # noqa: BLE001 - an unreadable drive must not close the app
            self.scan_failed("Reading the game list", e)
            return
        self.from_thread(self._fill, rows, free)

    def _fill(self, rows: list[Row], free: str = "") -> None:
        self.rows = {r.key: r for r in rows}
        self._free = free
        self._scanned = True
        self._render_rows()

    def _status(self, r: Row) -> str:
        if r.wad is not None:
            risks = W.classify_risk(r.wad, self.settings)
            if W.is_blocked(risks):
                return "BLOCKED"
            if r.wad_game_id:
                return "its game isn't on the drive"
            return "check details" if any(x.level == "warning" for x in risks) else ""
        g = r.any
        parts = [g.problem] if g.problem else []
        if r.duplicate:
            parts.append("duplicate")
        return " ".join(parts)

    def _render_rows(self) -> None:
        out = []
        for r in self.rows.values():
            if r.game is not None:
                g = r.game
                cells = [r.title, g.game_id, "Wii" if g.is_wii else "GameCube", g.region,
                         human_size(g.size), r.cover, r.channel, self._status(r)]
                ident = g.game_id
            else:
                w = r.wad
                assert w is not None
                kind = "Game channel" if r.wad_game_id else (w.title_type or "Channel")
                cells = [r.title, w.title_ascii, kind, w.region, human_size(w.file_size), "",
                         r.channel, self._status(r)]
                ident = w.title_ascii
            if self.filter and self.filter not in f"{r.title} {ident}".lower():
                continue
            out.append((r.key, cells))
        self.table.fill(out)
        rows = list(self.rows.values())
        n_games = sum(1 for r in rows if r.game is not None)
        ready = sum(1 for r in rows if r.channel == CH_READY)
        dups = sum(1 for r in rows if r.duplicate)
        self.query_one("#summary", Static).update(
            "No drive selected - choose one in the Drive section." if not self.layout_ else
            f"{n_games} games on the drive{self._free}"
            + (f" · {ready} channel(s) ready to install with YAWMME" if ready else "")
            + (f" · {dups} rows are extra copies of the same game" if dups else ""))

    @on(Input.Changed, "#filter")
    def _filter(self, ev: Input.Changed) -> None:
        new = ev.value.lower().strip()
        if new == self.filter:
            return
        self.filter = new
        self.table.clear_marks()      # ticks never apply to rows you can no longer see
        self._render_rows()

    def _selected(self) -> list[Row]:
        return [self.rows[k] for k in self.table.selected_keys() if k in self.rows]

    def _selected_games(self) -> list[Row]:
        return [r for r in self._selected() if r.game is not None]

    def _done(self) -> None:
        """After a successful action: drop the ticks and re-read."""
        self.table.clear_marks()
        self.reload()

    @on(DataTable.RowSelected)
    def _row(self) -> None:
        self.action_details()

    # ------------------------------------------------------------------ add
    @work(exclusive=True, group="games-act")
    async def action_add(self) -> None:
        layout = self.need_drive()
        if layout is None:
            return
        paths = await self.pick("Add games to the drive", exts=GAME_EXTS, multiple=True)
        if not paths:
            return
        # CleanRip dumps: picking .part0.iso is enough, the other parts are joined automatically
        paths = [p for p in paths if not (cleanrip_part(p.name) or 0) >= 1]    # only the first part
        if not paths:
            self.app.notify("Pick the .part0.iso of a CleanRip dump - the other parts are joined automatically",
                            severity="warning")
            return
        s, look = self.settings, self.rapp.title_lookup

        def run(progress: Any, cancel: Any) -> tuple[list[str], list[str]]:
            ok, errs = [], []
            for p in paths:
                try:
                    g = G.install_game(layout, p, scrub=s.scrub_games, lookup=look,
                                       progress=progress, cancel=cancel)
                    ok.append(g.game_id)
                except Cancelled:
                    raise
                except Exception as e:  # noqa: BLE001 - one bad file doesn't stop the rest
                    errs.append(f"{p.name}: {self.explain(e)}")
            return ok, errs

        res = await self.job(f"Adding {len(paths)} game(s) to the drive", run)
        if res is FAILED:
            self.reload()        # some may have been copied before it stopped
            return
        ok, errs = res
        self._done()
        if errs:
            await self.message("Some games were skipped", "\n".join(errs))
        if ok and await self.confirm("Covers", f"Download cover art for the {len(ok)} new game(s) now?",
                                     yes="Download", no="Later"):
            await self._fetch_covers(layout, sorted(set(ok)))

    @work(exclusive=True, group="games-act")
    async def action_addwads(self) -> None:
        layout = self.need_drive()
        if layout is None:
            return
        paths = await self.pick("Add WAD files (channels) to the drive", exts={".wad"}, multiple=True)
        if not paths:
            return
        s = self.settings
        infos = await self.bg("Checking the WADs", lambda: [(p, W.inspect_wad(p)) for p in paths])
        if infos is FAILED:
            return
        risk = {p: W.classify_risk(i, s) for p, i in infos}
        blocked = [p for p in paths if W.is_blocked(risk[p])]
        if blocked:
            await self.message("Not added", "These WADs could brick your Wii, so ReWii won't put them on "
                               "the drive:\n  " + "\n  ".join(f"{p.name}: " + "; ".join(
                                   r.message for r in risk[p] if r.blocks) for p in blocked), error=True)
        todo = [p for p in paths if p not in blocked]
        warn = [p for p in todo if any(r.level == "warning" for r in risk[p])]
        if warn:
            ch = await self.choose(
                "Warnings", "\n".join(f"{p.name}: " + "; ".join(r.message for r in risk[p]
                                                                if r.level == "warning") for p in warn)
                + "\n\nAdd these too?", a="Add them too", b="Skip these")
            if ch is None:
                return
            if ch == "b":
                todo = [p for p in todo if p not in warn]
        if not todo:
            return
        res = await self.job("Copying WADs to the drive", lambda p, c: W.stage_wads(layout, todo, p, c, settings=s))
        self._done()
        if res is not FAILED:
            await self.message("WADs added", f"{len(res)} WAD(s) are in the drive's wad/ folder.\n\n"
                               + INSTALL_HINT)

    async def _fetch_covers(self, layout: DriveLayout, ids: list[str]) -> None:
        from ...core import covers
        s = self.settings
        res = await self.job(f"Downloading covers for {len(ids)} game(s)",
                             lambda p, c: covers.fetch_covers(layout, ids, s.cover_types, s, p, c))
        if res is not FAILED:
            self.reload()

    # ------------------------------------------------------------------ remove
    @work(exclusive=True, group="games-act")
    async def action_remove(self) -> None:
        layout = self.need_drive()
        if layout is None:
            return
        rows = self._selected()
        games = [r for r in rows if r.game is not None]
        wads = [r for r in rows if r.wad is not None and r.wad.path is not None]
        if not rows:
            self.app.notify("Highlight or tick what to remove", severity="warning")
            return
        their_wads = [p for r in games for p in r.channel_wads]
        lines = [r.title for r in games] + [f"{r.title} (WAD in wad/)" for r in wads]
        what = " and ".join(x for x in (f"{len(games)} game(s)" if games else "",
                                         f"{len(wads)} WAD(s)" if wads else "") if x)
        body = f"Delete {what} from the Wii's drive?\n\n" + titles(lines)
        if games:
            body += ("\n\nKeep your own copy of the game files if you want to add them again later."
                     + (f"\nTheir channel WADs waiting in wad/ ({len(their_wads)}) are removed too."
                        if their_wads else ""))
        if wads or their_wads:
            body += "\n\nChannels already installed on the Wii are not affected."
        if not await self.confirm("Remove from the drive", body, yes="Delete", danger=True):
            return

        def run(progress: Any, cancel: Any) -> list[str]:
            rep = Reporter(progress, cancel, total=len(games) + len(wads), unit=UNIT_STEPS)
            errs = []
            for r in games:
                rep.note(f"Removing {r.title}")
                try:
                    G.remove_game(layout, r.any)
                    if r.channel_wads:
                        W.unstage(layout, r.channel_wads)
                except Exception as e:  # noqa: BLE001 - reported per game
                    errs.append(f"{r.title}: {self.explain(e)}")
                rep.advance(1)
            paths = [r.wad.path for r in wads if r.wad is not None and r.wad.path is not None]
            if paths:
                try:
                    W.unstage(layout, paths)
                except Exception as e:  # noqa: BLE001 - reported
                    errs.append(f"WADs: {self.explain(e)}")
                rep.advance(len(paths))
            return errs

        errs = await self.job("Removing from the drive", run, cancellable=False)
        if errs is FAILED:
            self.reload()
            return
        self._done()
        if errs:
            await self.message("Some things couldn't be removed", "\n".join(errs), error=True)

    # ------------------------------------------------------------------ channels
    @work(exclusive=True, group="games-act")
    async def action_channel(self) -> None:
        layout = self.need_drive()
        if layout is None:
            return
        if self.table.marked:
            rows = self._selected_games()
        else:
            cur = self.rows.get(self.table.current_key() or "")
            without = [r for r in self.rows.values() if r.game is not None
                       and r.channel in (CH_NONE, CH_MOVED) and not r.duplicate]
            opts = []
            if cur is not None and cur.game is not None:
                opts.append(("one", f"For {cur.title}", "Make (or remake) this game's channel."))
            if without:
                opts.append(("all", f"For every game without one ({len(without)})",
                             "Games that don't have a channel yet."))
            if not opts:
                self.app.notify("Every game on the drive that can have a channel already has one"
                                if any(r.game for r in self.rows.values()) else "There are no games on the drive yet")
                return
            pick = await self.options("Make channels", "Channels put games on the Wii Menu.", opts)
            if pick is None:
                return
            rows = [cur] if pick == "one" and cur is not None else without
        skipped, games = [], []
        for r in rows:
            g = r.any
            why = CH.channel_problem(g.platform, g.disc_number, g.game_id, True)
            if why:
                skipped.append(f"{g.title}: {why}")
            else:
                games.append(g)
        if skipped:
            await self.message("Skipped", "No channel for:\n  " + "\n  ".join(skipped), error=not games)
        if not games:
            return
        s, rapp = self.settings, self.rapp
        n_gc = sum(1 for g in games if not g.is_wii)
        body = (f"Make {len(games)} channel(s) and put them in the drive's wad/ folder:\n"
                + titles([g.title for g in games])
                + (f"\n\nWii games: {'cover art' if s.forwarder_style == 'cover' else 'a black screen'} "
                   "while the game starts (change it in Settings)." if n_gc < len(games) else "")
                + ("\nGameCube games start straight in Nintendont." if n_gc else "")
                + ("\n\nThe Wii Menu holds about 48 channels." if len(games) > 20 else ""))
        if not await self.confirm("Make channels", body, yes="Make"):
            return
        res = await self.job("Making channels", lambda p, c: build_channels(
            games, s, layout, rapp.game_info, p, c))
        self.reload()
        if res is FAILED:
            return
        built, errs = res
        if errs:
            await self.message("Some channels weren't made", "\n".join(errs), error=True)
        if built:
            await self.message("Channels ready", "\n".join(c.path.name for c in built) + "\n\n" + INSTALL_HINT
                               + ("\n\nGameCube channels open the game from where it is on the drive now. "
                                  "If you rename it, ReWii offers to rebuild the channel." if n_gc else ""))

    # ------------------------------------------------------------------ details
    @work(exclusive=True, group="games-act")
    async def action_details(self) -> None:
        r = self.rows.get(self.table.current_key() or "")    # Details is about the highlighted row
        if r is None:
            return
        if r.wad is not None:
            await self._wad_details(r)
            return
        g = r.any
        lay = self.layout_
        rel = g.path.relative_to(lay.root) if lay is not None and g.path.is_relative_to(lay.root) else g.path
        lines = [f"Game ID:   {g.game_id}",
                 f"Console:   {'Wii' if g.is_wii else 'GameCube'}" + (f", disc {g.disc_number + 1}" if g.disc_number else ""),
                 f"Region:    {g.region}",
                 f"Size:      {human_size(g.size)} ({g.fmt}" + (f", {len(g.files)} parts" if len(g.files) > 1 else "") + ")",
                 f"On drive:  {rel}",
                 f"Channel:   {r.channel}" + (f" ({', '.join(p.name for p in r.channel_wads)})" if r.channel_wads else "")]
        if g.problem:
            lines.append(f"Problem:   {g.problem}")
        if brick_risk(g.game_id):
            lines.append("\nThis game can't have a channel: its banner is known to crash the Wii Menu.")
        await self.message(g.title, "\n".join(lines))

    async def _wad_details(self, r: Row) -> None:
        w = r.wad
        assert w is not None and w.path is not None
        path = w.path
        full = await self.job(f"Checking {r.title}", lambda p, c: W.inspect_wad(path, verify_hashes=True),
                              cancellable=False, quiet=True)
        if full is FAILED:
            return
        risks = W.classify_risk(w, self.settings)
        lines = [
            f"Name:          {w.name}",
            f"Title ID:      {w.pretty_id}  ({w.title_ascii})",
            f"Type:          {w.title_type}",
            f"Region:        {w.region}",
            f"Version:       {w.version}",
            f"Runs on IOS:   {w.required_ios or '-'}",
            f"Platform:      {'Wii U (vWii)' if w.platform == 'vwii' else 'Wii'}",
            f"Signature:     {w.signature_status}",
            f"Size:          {human_size(w.file_size)} (uses {human_size(w.installed_size)} of Wii memory)",
            f"File:          wad/{path.name}",
        ]
        if r.wad_game_id:
            lines.append(f"Game channel:  boots game {r.wad_game_id} from USB (that game isn't on the drive)")
        lines.append(f"Contents:      {'all OK' if full.hashes_ok else 'DAMAGED ' + str(full.bad_contents)}")
        if risks:
            lines.append("")
            lines += [f"{x.level.upper()}: {x.message}" for x in risks]
        lines += ["", INSTALL_HINT]
        await self.message(w.name or "WAD", "\n".join(lines), error=W.is_blocked(risks))

    # ------------------------------------------------------------------ verify / covers / cheats
    @work(exclusive=True, group="games-act")
    async def action_verify(self) -> None:
        rows = self._selected_games()
        if not rows:
            self.app.notify("Highlight or tick games to verify", severity="warning")
            return
        targets = [(r.title, r.any.path) for r in rows]

        def run(progress: Any, cancel: Any) -> list[tuple[str, G.VerifyResult]]:
            return [(t, G.verify_game(p, progress, cancel)) for t, p in targets]

        res = await self.job("Verifying", run)
        if res is not FAILED and res:
            await self.message("Verify results", "\n".join(
                f"{'OK ' if v.ok else 'BAD'}  {t}: {v.message}" for t, v in res), error=not all(v.ok for _, v in res))

    def _drive_ids(self) -> list[str]:
        """IDs of the ticked games, or of every game on the drive when nothing is ticked."""
        rows = self._selected() if self.table.marked else list(self.rows.values())
        return sorted({r.game.game_id for r in rows if r.game is not None})

    @work(exclusive=True, group="games-act")
    async def action_covers(self) -> None:
        layout = self.need_drive()
        if layout is None:
            return
        ids = self._drive_ids()
        if not ids:
            self.app.notify("No games on the drive to get covers for", severity="warning")
            return
        await self._fetch_covers(layout, ids)

    @work(exclusive=True, group="games-act")
    async def action_cheats(self) -> None:
        """One game: pick its cheats. Several ticked: download their cheat lists so you can
        pick on the Wii in USB Loader GX."""
        layout = self.need_drive()
        if layout is None:
            return
        rows = self._selected_games()
        if not rows:
            self.app.notify("Highlight a game", severity="warning")
            return
        if len(rows) == 1:
            await self._pick_cheats(layout, rows[0].any)
            return
        ids = sorted({r.any.game_id for r in rows})
        from ...core import cheats

        def run(progress: Any, cancel: Any) -> tuple[int, list[str], list[str]]:
            rep = Reporter(progress, cancel, total=len(ids), unit=UNIT_STEPS)
            found, none, failed = 0, [], []
            for gid in ids:
                rep.note(f"Cheats for {gid}")
                try:
                    if cheats.fetch_cheats(layout, gid):
                        found += 1
                    else:
                        none.append(gid)
                except Exception as e:  # noqa: BLE001 - offline etc.; reported below
                    failed.append(f"{gid}: {self.explain(e)}")
                rep.advance(1)
            return found, none, failed

        res = await self.job(f"Downloading cheat codes for {len(ids)} game(s)", run, quiet=True)
        if res is FAILED:
            return
        found, none, failed = res
        if failed:
            await self.message("Some cheats couldn't be downloaded", "\n".join(failed[:30]), error=True)
        self.app.notify(f"Cheat lists saved for {found} game(s)" +
                        (f"; none exist for {len(none)}" if none else "") +
                        ". Turn cheats on per game in USB Loader GX, or highlight one game here to pick them.")

    async def _pick_cheats(self, layout: DriveLayout, g: G.Game) -> None:
        from ...core import cheats
        from ..widgets import CheatPicker
        cf = await self.job(f"Getting cheats for {g.title}", lambda p, c: cheats.fetch_cheats(layout, g.game_id),
                            cancellable=False, quiet=True)
        if cf is FAILED:
            return              # the error was shown; don't claim there are no cheats
        if cf is None:
            await self.message("No cheats", f"No cheat codes are available for {g.title} [{g.game_id}].")
            return

        def current() -> list[int]:
            gct = cheats.gct_path(layout, g.game_id)
            return cheats.selected_in_gct(cf, gct.read_bytes()) if gct.is_file() else []

        pre = await self.bg("Reading the saved cheats", current)
        if pre is FAILED:
            pre = []
        res = await self.app.push_screen_wait(CheatPicker(g.title, cf.cheats, pre))
        if res is None:
            return
        sel, values = res
        saved = await self.bg("Saving cheats", lambda: cheats.build_gct(
            layout, g.game_id, [cf.cheats[i] for i in sel], values))
        if saved is FAILED:
            return
        if not sel:
            self.app.notify(f"Cheats turned off for {g.title}")
        elif g.is_wii:
            await self.message("Cheats saved", f"{len(sel)} cheat(s) saved to codes/{g.game_id}.gct.\n\n"
                               "In USB Loader GX, open the game's settings and set Ocarina to On.")
        else:
            await self.message("Cheats saved", f"{len(sel)} cheat(s) saved to codes/{g.game_id}.gct.\n\n"
                               "USB Loader GX: turn on Cheats in the game's Nintendont settings. "
                               "A GameCube channel picks them up if you make (or remake) it now.")

    # ------------------------------------------------------------------ rename
    @work(exclusive=True, group="games-act")
    async def action_rename(self) -> None:
        rows = self._selected_games()
        if len(rows) != 1:
            self.app.notify("Highlight one game", severity="warning")
            return
        r = rows[0]
        new = await self.prompt("Rename game", "New name (the [ID] is kept automatically):", r.any.title)
        if not new or not new.strip() or new.strip() == r.any.title:
            return
        name = new.strip()
        layout = self.need_drive()
        if layout is None:
            return
        res = await self.bg("Renaming", lambda: G.rename_game(layout, r.any, name))
        self.reload()
        if res is FAILED:
            return
        note = "The folder was renamed."
        if self.rapp.title_lookup(r.any.game_id):
            note += (" The list (and USB Loader GX) keep showing the official title for this game ID; "
                     "the new name is used for the folder on the drive.")
        await self.message("Renamed", note)
        if not r.any.is_wii:
            await offer_moved_channel_rebuild(self)      # its channel opens the game by folder name
