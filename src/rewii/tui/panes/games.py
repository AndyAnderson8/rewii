"""Games: the Wii and GameCube games on the drive, their Wii Menu channels, and other
channel files (WADs) waiting in the drive's wad/ folder for YAWMME."""

from __future__ import annotations

from pathlib import Path
from typing import Any, Optional
from collections.abc import Callable, Sequence

from rich.text import Text
from textual import on, work
from textual.app import ComposeResult
from textual.containers import Horizontal
from textual.widgets import Button, DataTable, Input, Label, Static

from ...core import channels as CH
from ...core import games as G
from ...core import wad as W
from ...core import wiirecord as WR
from ...core.config import FORWARDER_STYLE_LABELS, FORWARDER_STYLES
from ...core.disc import PICKABLE_EXTS, cleanrip_part
from ...core.forwarder import brick_risk
from ...core.layout import DriveLayout
from ...core.wiirecord import WiiRecord
from ...core.progress import UNIT_STEPS, Cancelled, ProgressEvent, Reporter
from ..base import FAILED, Pane, action, titles
from .. import widgets as Wd
from ..widgets import MarkTable, human_size
from ._channels import build_channels
from .. import glyphs

GAME_EXTS = set(PICKABLE_EXTS)

#: what the Channel column says
CH_READY = "ready"  # its WAD is in wad/, waiting to be installed with YAWMME
CH_MADE = "made earlier"  # ReWii made one (probably installed on the Wii); no WAD in wad/
CH_ON_WII = "on the Wii"  # ReWii Sync last saw it installed (its WAD, if any, can be deleted)
CH_MOVED = "needs rebuild"  # GameCube channel whose game was renamed or moved
CH_NONE = "none"
CH_NOT_POSSIBLE = "not possible"
#: The headings the list is grouped under, in this order. The last four are channel WADs
#: waiting in the drive's wad/ folder for YAWMME.
GROUPS = (
    "Wii games",
    "GameCube games",
    "WiiWare",
    "Virtual Console",
    "Channels for games not on the drive",
    "Other channels",
)
INSTALL_HINT = (
    "On the Wii, open YAWMME from the Homebrew Channel, pick the WADs and choose "
    "Install. See Guides → Install channels and WADs."
)


class Row:
    """One line of the table: a game on the drive, or a WAD in the drive's wad/ folder
    that isn't the channel of a game on the drive (Virtual Console, WiiWare, ...)."""

    def __init__(
        self, key: str, game: Optional[G.Game] = None, wad: Optional[W.WadInfo] = None, duplicate: bool = False
    ) -> None:
        self.key = key
        self.game = game
        self.wad = wad
        self.duplicate = duplicate
        self.channel = CH_NONE
        self.channel_wads: list[Path] = []  # this game's channel WAD(s) in wad/
        self.damaged = ""  # what the last damage check found ("" = fine/unchecked)
        self.wad_game_id: Optional[str] = None  # the game a WAD row's channel boots, if any
        self.wads_on_wii: list[Path] = []  # this row's WADs ReWii Sync saw installed, exactly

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


def build_rows(
    games: list[G.Game],
    wads: list[W.WadInfo] | None = None,
    known: dict[str, str] | None = None,
    moved: set[str] | None = None,
    wii: Optional[WiiRecord] = None,
) -> list[Row]:
    """Game rows (extra copies of one game get rows of their own, flagged ``duplicate``,
    so every action hits exactly the file shown; files whose ID couldn't be read are never
    merged), then a row per WAD that isn't a channel of a game on the drive.

    ``known``: game ID -> channel ID of channels ReWii made; ``moved``: game IDs whose
    GameCube channel looks for the game in its old place; ``wii``: what ReWii Sync last
    saw on the Wii (channels it saw installed read "on the Wii")."""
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
        installed = wii is not None and wii.has_wad(w.title_id, w.version, w.content_hashes)
        if gid and gid in by_id:
            for r in by_id[gid]:
                r.channel_wads.append(w.path)
                if installed:
                    r.wads_on_wii.append(w.path)
            continue
        row = Row(f"wad:{w.path}", wad=w)
        row.wad_game_id = gid
        row.channel = CH_ON_WII if installed else CH_READY
        row.wads_on_wii = [w.path] if installed else []
        extra.append(row)
    for r in rows:
        g = r.any
        if g.game_id in moved and not g.is_wii:
            r.channel = CH_MOVED
        elif r.channel_wads:
            r.channel = CH_ON_WII if len(r.wads_on_wii) == len(r.channel_wads) else CH_READY
        elif g.game_id in known:
            r.channel = CH_ON_WII if wii is not None and wii.has_channel(known[g.game_id]) else CH_MADE
        elif CH.channel_problem(g.platform, g.disc_number, g.game_id, True):
            r.channel = CH_NOT_POSSIBLE
    extra.sort(key=lambda r: r.title.lower())
    return rows + extra


def _related(layout: DriveLayout, g: G.Game) -> tuple[list[Any], list[str]]:
    """This game's saves on the drive (Wii: by its 4-letter ID) and the names of the
    Riivolution mods made for it."""
    from ...core import riivolution as RV
    from ...core import saves as SV

    ids = {g.game_id, g.game_id[:4]}
    saves = [s for s in SV.discover_saves(layout) if s.game_id in ids or any(x.game_id in ids for x in s.games)]
    mods = [
        m.name for m in RV.list_installed_mods(layout) if any(t != "*" and g.game_id.startswith(t) for t in m.games)
    ]
    return saves, mods


class GamesPane(Pane):
    NEEDS_DRIVE = "Games and channels live on the drive."
    BINDINGS = [
        ("a", "add", "Add games"),
        ("delete", "remove", "Delete"),
        ("w", "channel", "Create channels"),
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
        yield Static(
            "Games on the USB drive. Check games to delete them or create channels; double-click one for details.",
            classes="hint",
        )
        with Horizontal(classes="toolbar"):
            yield Button("Add games…", id="add", variant="primary")
            yield Button("Create channels", id="channel", disabled=True)
            yield Button("Delete", id="remove", disabled=True)
            yield Input(placeholder="Filter…", id="filter")
            yield Static("", id="table-count", classes="selcount")
        yield MarkTable(id="table")
        yield Static("", id="summary", markup=False)

    def on_mount(self) -> None:
        self.table.set_columns("Title", "ID", "Region", "Size", "Channel", "Status", sort=0)

    def button_actions(self) -> dict[str, Callable[[], Any]]:
        return {"add": self.action_add, "remove": self.action_remove, "channel": self.action_channel}

    @on(DataTable.RowSelected, "#table")
    def _open(self, ev: DataTable.RowSelected) -> None:
        self.action_details(str(ev.row_key.value))

    @on(MarkTable.MarksChanged)
    def _marks(self) -> None:
        rows = self._selected()
        games = [r for r in rows if r.game is not None]
        self.query_one("#channel", Button).disabled = not any(r.channel != CH_NOT_POSSIBLE for r in games)
        self.query_one("#remove", Button).disabled = not rows

    def reload(self) -> None:
        self._scan()

    def titles_ready(self) -> None:
        """The title database finished loading: lists read before that show raw disc titles."""
        if self._scanned:
            self._scan()

    @work(thread=True, exclusive=True, group="games-scan")
    def _scan(self) -> None:
        self.scan("Reading the game list", self._read, lambda found: self._fill(*found))

    def _read(self, lay: Optional[DriveLayout]) -> tuple[list[Row], str, list[str]]:
        """The rows to show, the free-space note and the games without cover art (runs in
        the scan thread)."""
        if lay is None:
            return [], "", []
        games = G.scan_drive(lay, self.rapp.title_lookup)
        known = CH.ChannelIdRegistry.open(lay).ids
        moved = {m.game_id for m in CH.find_moved_gamecube_channels(lay, games)}
        rows = build_rows(games, W.list_staged(lay).wads, known, moved, WR.read(lay))
        bad = G.damaged_games(lay, games)
        for r in rows:
            if r.game is None:
                continue
            r.damaged = bad.get(str(r.game.path), "")
        try:
            free = f" · {human_size(G.free_space(lay.root))} free on the drive"
        except OSError:
            free = ""
        from ...core.health import check_covers

        no_cover = [g for f in check_covers(lay) for g in f.data.get("game_ids", [])]
        return rows, free, no_cover

    def _fill(self, rows: list[Row], free: str = "", no_cover: Sequence[str] = ()) -> None:
        self.rows = {r.key: r for r in rows}
        self._free = free
        self._scanned = True
        self._render_rows()
        self._auto_covers(list(no_cover))

    #: games whose cover art was already tried this session (offline, or a download failed):
    #: not tried again on every re-read of the list. F5 tries them again.
    _covers_tried: set[str] = set()

    def _auto_covers(self, ids: list[str]) -> None:
        """Settings → Download cover art: get the cover art games on the drive don't have yet,
        in the background, as soon as they're seen (added in ReWii or copied on elsewhere)."""
        lay = self.layout_
        todo = [g for g in ids if g not in self._covers_tried]
        if not todo or lay is None or not self.settings.auto_covers or self.rapp.job_bar.busy:
            return
        self._covers_tried = self._covers_tried | set(todo)
        self.run_worker(self._fetch_covers(lay, todo), group="games-covers")

    def refresh_data(self) -> None:
        self._covers_tried = set()
        super().refresh_data()

    def _status(self, r: Row) -> str:
        if r.wad is not None:
            risks = W.classify_risk(r.wad, self.settings)
            if W.is_blocked(risks):
                return "BLOCKED"
            if r.wad_game_id:
                return "game missing"
            return "check details" if any(x.level == "warning" for x in risks) else ""
        g = r.any
        parts = [f"{glyphs.WARN}damaged"] if r.damaged else []
        parts += [g.problem] if g.problem else []
        if r.duplicate:
            parts.append("duplicate")
        return " ".join(parts)

    @staticmethod
    def _group(r: Row) -> str:
        """The heading a row is listed under (see GROUPS)."""
        if r.game is not None:
            return GROUPS[0] if r.game.is_wii else GROUPS[1]
        assert r.wad is not None
        if r.wad_game_id:
            return GROUPS[4]
        return {W.T_WIIWARE: GROUPS[2], W.T_VC: GROUPS[3]}.get(r.wad.title_type, GROUPS[5])

    def _render_rows(self) -> None:
        out = []
        rows = sorted(self.rows.values(), key=lambda r: GROUPS.index(self._group(r)))  # headings in this order
        for r in rows:
            if r.game is not None:
                g = r.game
                cells: list[Any] = [r.title, g.game_id, g.region, human_size(g.size), r.channel, self._status(r)]
                if r.damaged:
                    cells = [Text(str(c), style="bold yellow") for c in cells]
                ident = g.game_id
            else:
                w = r.wad
                assert w is not None
                cells = [r.title, w.title_ascii, w.region, human_size(w.file_size), r.channel, self._status(r)]
                ident = w.title_ascii
            if self.filter and self.filter not in f"{r.title} {ident}".lower():
                continue
            out.append((r.key, cells))
        self.table.fill(out, groups={r.key: self._group(r) for r in rows})
        rows = list(self.rows.values())
        n_games = sum(1 for r in rows if r.game is not None)
        ready = sum(1 for r in rows if r.channel == CH_READY)
        dups = sum(1 for r in rows if r.duplicate)
        installed = len({p for r in rows for p in r.wads_on_wii})  # a game on the drive twice shares its WAD
        self.query_one("#summary", Static).update(
            f"{n_games} games on the drive{self._free}"
            + (f" · {ready} channel(s) ready to install with YAWMME" if ready else "")
            + (f" · {installed} WAD(s) already on the Wii (safe to delete)" if installed else "")
            + (f" · {dups} copies of games that are on the drive more than once" if dups else "")
        )

    @on(Input.Changed, "#filter")
    def _filter(self, ev: Input.Changed) -> None:
        new = ev.value.lower().strip()
        if new == self.filter:
            return
        self.filter = new
        self._render_rows()  # filling drops the ticks of rows that are no longer shown

    def _selected(self) -> list[Row]:
        return [self.rows[k] for k in self.table.selected_keys() if k in self.rows]

    def _selected_games(self) -> list[Row]:
        return [r for r in self._selected() if r.game is not None]

    def _done(self) -> None:
        """After a successful action: drop the ticks and re-read."""
        self.table.clear_marks()
        self.reload()

    # ------------------------------------------------------------------ add
    @action("games-act")
    async def action_add(self) -> None:
        layout = self.need_drive()
        if layout is None:
            return
        picked = await self.pick(
            "Add games to the drive (Wii and GameCube games, or Virtual Console and WiiWare WADs)",
            exts=GAME_EXTS | {".wad"},
            multiple=True,
        )
        if not picked:
            return
        wads = [p for p in picked if p.suffix.lower() == ".wad"]
        paths = [p for p in picked if p.suffix.lower() != ".wad"]
        if wads:
            await self._add_wads(layout, wads)
        if not paths:
            return
        # CleanRip dumps: picking .part0.iso is enough, the other parts are joined automatically
        paths = [p for p in paths if not (cleanrip_part(p.name) or 0) >= 1]  # only the first part
        if not paths:
            self.app.notify(
                "Pick the .part0.iso of a CleanRip dump. The other parts are joined automatically", severity="warning"
            )
            return
        s, look = self.settings, self.rapp.title_lookup

        def run(progress: Any, cancel: Any) -> dict[str, Any]:
            done: dict[str, Any] = {"ok": [], "titles": [], "errs": [], "dups": [], "stopped": "", "left": 0}
            n = len(paths)
            for i, p in enumerate(paths, 1):

                def step(ev: ProgressEvent, i: int = i) -> None:  # "2 of 5 · Copying …"
                    if progress is not None:
                        progress(ProgressEvent(ev.done, ev.total, f"{i} of {n} · {ev.message}", ev.unit))

                try:
                    g = G.install_game(layout, p, scrub=s.scrub_games, lookup=look, progress=step, cancel=cancel)
                except Cancelled:
                    done["stopped"], done["left"] = p.name, n - i
                    return done
                except G.AlreadyOnDrive as e:
                    done["dups"].append(str(e).replace(" is already on the drive", ""))
                    continue
                except Exception as e:  # noqa: BLE001 - one bad file doesn't stop the rest
                    done["errs"].append(f"{p.name}: {self.explain(e)}")
                    continue
                done["ok"].append(g.game_id)
                done["titles"].append(g.title)
                try:
                    # a bad copy, a damaged download or a failing drive shows now, not at the Wii
                    step(ProgressEvent(0, 0, f"Checking {g.title} for damage"))
                    verdict = G.verify_game(g.path, step, cancel)
                except Cancelled:
                    done["left"] = n - i
                    done["stopped"] = "-"  # stopped while checking: the game itself is in place
                    return done
                G.record_check(layout, g, verdict)
                if not verdict.ok:
                    done["errs"].append(
                        f"{g.title} was added, but it looks damaged ({verdict.message}). "
                        "Get a fresh copy of the game if it doesn't work."
                    )
            return done

        res = await self.job(f"Adding {len(paths)} game(s) to the drive", run, quiet=True)
        if res is FAILED:
            self.reload()
            return
        ok, errs = res["ok"], list(res["errs"])
        self._done()
        if res["stopped"]:
            lines = [f"Added {len(ok)} of {len(paths)}" + (": " + ", ".join(res["titles"]) if ok else "") + "."]
            if res["stopped"] != "-":
                lines.append(f"Stopped while copying {res['stopped']}. Nothing of it was left on the drive.")
            if res["left"]:
                lines.append(f"{res['left']} more weren't started.")
            await self.message("Cancelled", "\n".join(lines))
        else:
            self.app.notify(
                f"Added {len(ok)} game(s)" + (f"; {len(res['dups'])} already on the drive" if res["dups"] else "")
            )
        if res["dups"]:
            errs.append("Already on the drive, so skipped (nothing was copied): " + ", ".join(res["dups"]))
        if errs:
            only_dups = len(errs) == 1 and res["dups"]
            await self.message(
                "Already on the drive" if only_dups else "Some games need a look",
                "\n\n".join(errs),
                error=not only_dups,
            )
        if ok:
            self._auto_covers(sorted(set(ok)))  # in the background, if Settings says so

    async def _add_wads(self, layout: DriveLayout, paths: list[Path]) -> None:
        """Check channel WADs (Virtual Console, WiiWare…) and copy them to the drive's wad/."""
        s = self.settings
        infos = await self.bg("Checking the WADs", lambda: [(p, W.inspect_wad(p)) for p in paths])
        if infos is FAILED:
            return
        risk = {p: W.classify_risk(i, s) for p, i in infos}
        blocked = [p for p in paths if W.is_blocked(risk[p])]
        if blocked:
            await self.message(
                "Not added",
                "These WADs could brick your Wii, so ReWii won't put them on "
                "the drive:\n  "
                + "\n  ".join(f"{p.name}: " + "; ".join(r.message for r in risk[p] if r.blocks) for p in blocked),
                error=True,
            )
        todo = [p for p in paths if p not in blocked]
        warn = [p for p in todo if any(r.level == "warning" for r in risk[p])]
        if warn:
            one = len(warn) == 1
            go = await self.confirm(
                "Check this WAD" if one else "Check these WADs",
                "\n".join(f"{p.name}: " + "; ".join(r.message for r in risk[p] if r.level == "warning") for p in warn)
                + f"\n\nAdd {'it' if one else 'them'} anyway?",
                yes="Continue",
                no="Skip",
            )
            if not go:
                todo = [p for p in todo if p not in warn]
        if not todo:
            return
        res = await self.job("Copying WADs to the drive", lambda p, c: W.stage_wads(layout, todo, p, c, settings=s))
        self._done()
        if res is not FAILED:
            await self.message("WADs added", f"{len(res)} WAD(s) are in the drive's wad/ folder.\n\n" + INSTALL_HINT)

    async def _fetch_covers(self, layout: DriveLayout, ids: list[str]) -> None:
        """Get the cover art USB Loader GX shows, without asking. Offline is fine: the drive
        check lists the games still without it."""
        from ...core import covers

        s = self.settings
        res = await self.job(
            f"Getting cover art for {len(ids)} game(s)",
            lambda p, c: covers.fetch_covers(layout, ids, s.cover_types, s, p, c),
            quiet=True,
        )
        if res is FAILED:
            return
        self.reload()
        if res.errors:
            self.app.notify(covers.error_note(res), severity="warning", timeout=10)

    # ------------------------------------------------------------------ remove
    @action("games-act")
    async def action_remove(self) -> None:
        layout = self.need_drive()
        if layout is None:
            return
        rows = self._selected()
        games = [r for r in rows if r.game is not None]
        wads = [r for r in rows if r.wad is not None and r.wad.path is not None]
        if not rows:
            self.app.notify("Select what to delete", severity="warning")
            return
        their_wads = [p for r in games for p in r.channel_wads]
        lines = [r.title for r in games] + [f"{r.title} (WAD in wad/)" for r in wads]
        what = " and ".join(
            x for x in (f"{len(games)} game(s)" if games else "", f"{len(wads)} WAD(s)" if wads else "") if x
        )
        body = f"Delete {what} from the Wii's drive?\n\n" + titles(lines)
        if games:
            body += "\n\nKeep your own copy of the game files if you want to add them again later." + (
                f"\nTheir channel WADs waiting in wad/ ({len(their_wads)}) are removed too." if their_wads else ""
            )
        if wads or their_wads:
            body += "\n\nChannels already installed on the Wii are not affected."
        if not await self.confirm("Delete from the drive", body, yes="Delete", danger=True):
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

        errs = await self.job("Deleting from the drive", run, cancellable=False)
        if errs is FAILED:
            self.reload()
            return
        self._done()
        if errs:
            await self.message("Some things couldn't be removed", "\n".join(errs), error=True)

    # ------------------------------------------------------------------ channels
    @action("games-act")
    async def action_channel(self) -> None:
        layout = self.need_drive()
        if layout is None:
            return
        rows = [r for r in self._selected_games() if r.channel != CH_NOT_POSSIBLE]
        if not rows:
            self.app.notify("Select the games to create channels for", severity="warning")
            return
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
        wii = [g for g in games if g.is_wii]
        n_gc = len(games) - len(wii)
        replacing = sum(1 for r in rows if r.channel_wads and r.any in games)
        need_art = [g for g in games if CH.cached_channel_cover(g.game_id) is None]
        body = (
            f"Create {len(games)} channel(s) in the drive's wad/ folder:\n"
            + titles([g.title for g in games])
            + (
                "\n\nGameCube channels show the loading screen in Nintendont, and their box art on the Wii Menu."
                if n_gc
                else ""
            )
            + (
                f"\n\n{replacing} of them already have a channel. It's replaced by the new one, "
                "and installing it on the Wii replaces the one there."
                if replacing
                else ""
            )
            + ("\n\nThe Wii Menu holds about 48 channels." if len(games) > 20 else "")
        )
        notes = (
            {
                "cover": f"Cover art for {len(need_art)} game(s) will be downloaded from GameTDB. A game "
                "without any gets no channel, and you'll be told which."
            }
            if need_art
            else {}
        )
        if n_gc:
            notes.setdefault(
                "original", "GameCube channels show Nintendont's own screen with the box art and the title."
            )
        styles = [(FORWARDER_STYLE_LABELS[x], x) for x in FORWARDER_STYLES]
        while True:
            ans = await self.app.push_screen_wait(
                Wd.ChannelSetup(
                    body,
                    styles,
                    s.forwarder_style,
                    notes,
                    previewable=("cover", "original") if not wii else ("cover",),
                )
            )
            if ans is None:
                return
            what, style = ans
            if style != s.forwarder_style:
                s.forwarder_style = style  # remembered for next time
                rapp.save_settings()
            if what == "create":
                break
            await self._preview_loading_screen((wii or games)[0], style)
        res = await self.job("Making channels", lambda p, c: build_channels(games, s, layout, rapp.game_info, p, c))
        self.reload()
        if res is FAILED:
            return
        built, errs = res
        if errs:
            await self.message("Some channels weren't made", "\n".join(errs), error=True)
        if built:
            await self.message(
                "Channels ready",
                "\n".join(c.path.name for c in built)
                + "\n\n"
                + INSTALL_HINT
                + (
                    "\n\nGameCube channels open the game from where it is on the drive now. "
                    "If it is moved, the drive check offers to rebuild its channel."
                    if n_gc
                    else ""
                ),
            )

    async def _preview_loading_screen(self, g: G.Game, style: str = "cover") -> None:
        """Show the loading screen a game's channel would get, in the computer's image viewer."""
        from ...core import config
        from ...core.fileops import open_with_default_app, write_atomic

        def make() -> Path:
            png = CH.loading_screen_preview(
                g.game_id, g.title, self.settings, self.rapp.game_info(g.game_id), "wii" if g.is_wii else "gc", style
            )
            out = config.cache_dir() / "preview" / "loading-screen.png"
            write_atomic(out, png)
            open_with_default_app(out)
            return out

        await self.bg("Drawing the loading screen", make)

    # ------------------------------------------------------------------ details
    @action("games-view")  # alongside a running copy: looking never waits
    async def action_details(self, key: str) -> None:
        r = self.rows.get(key)
        if r is None:
            return
        if r.wad is not None:
            await self._wad_details(r)
            return
        g = r.any
        lay = self.layout_
        rel = g.path.relative_to(lay.root) if lay is not None and g.path.is_relative_to(lay.root) else g.path
        lines = [
            f"Game ID:   {g.game_id}",
            f"Console:   {'Wii' if g.is_wii else 'GameCube'}"
            + (f", disc {g.disc_number + 1}" if g.disc_number else ""),
            f"Region:    {g.region}",
            f"Size:      {human_size(g.size)} ({g.fmt}" + (f", {len(g.files)} parts" if len(g.files) > 1 else "") + ")",
            f"On drive:  {rel}",
            f"Channel:   {r.channel}" + (f" ({', '.join(p.name for p in r.channel_wads)})" if r.channel_wads else ""),
        ]
        if r.damaged:
            lines.append(f"Damaged:   {r.damaged}. Get a fresh copy if the game doesn't work.")
        if g.problem:
            lines.append(f"Problem:   {g.problem}")
        if brick_risk(g.game_id):
            lines.append("\nThis game can't have a channel, because its banner is known to crash the Wii Menu.")
        found = await self.bg("Looking at the drive", lambda: _related(lay, g)) if lay is not None else ([], [])
        saves, mods = found if found is not FAILED else ([], [])
        if mods:
            lines.append(f"Mods:      {', '.join(mods)} (Riivolution, see Mods)")
        actions = [("cheats", "Cheats…", "Choose this game's cheat codes (Ocarina / Gecko)")]
        if saves:
            actions.append(("saves", f"Saves ({len(saves)})", "Show this game's saves in the Saves section"))
        pick = await self.details(r.title, "\n".join(lines), actions)
        if pick == "cheats":
            from .mods import choose_cheats

            await choose_cheats(self, g)
        elif pick == "saves":
            self.rapp.action_section("saves")
            self.rapp.pane("saves").show_game(g.game_id)  # type: ignore[attr-defined]

    async def _wad_details(self, r: Row) -> None:
        w = r.wad
        assert w is not None and w.path is not None
        path = w.path
        full = await self.bg(f"Checking {r.title}", lambda: W.inspect_wad(path, verify_hashes=True))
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
            f"Signature:     {W.signature_words(w)}",
            f"Size:          {human_size(w.file_size)} (uses {human_size(w.installed_size)} of Wii memory)",
            f"File:          wad/{path.name}",
        ]
        if r.wad_game_id:
            lines.append(f"Game channel:  boots game {r.wad_game_id} from USB (that game isn't on the drive)")
        lines.append(
            f"Contents:      {'all OK' if full.hashes_ok else 'damaged (contents ' + ', '.join(map(str, full.bad_contents)) + ')'}"
        )
        if risks:
            lines.append("")
            lines += [f"{x.level.upper()}: {x.message}" for x in risks]
        lines += ["", INSTALL_HINT]
        await self.details(w.name or "WAD", "\n".join(lines), error=W.is_blocked(risks))
