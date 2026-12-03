"""Drive: choose the Wii's USB drive, check it, format it, set it up."""

from __future__ import annotations

import asyncio
from pathlib import Path
from typing import Any, Optional
from collections.abc import Callable

from textual import on, work
from textual.app import ComposeResult
from textual.containers import Horizontal
from rich.text import Text
from textual.widgets import Button, Label, ListItem, ListView, Static

from ...core import drives as DR
from ...core import formatting as FM
from ...core import health as H
from ...core import wiirecord as WR
from ...core.findings import Fix, Severity
from ...core.layout import DriveLayout
from ..base import FAILED, SEVERITY_STYLE, SEVERITY_WORD, Pane, action, severity_icon
from ..widgets import MarkTable, human_size
from .. import glyphs

#: Fixes that need more than one click (a question, a download, formatting) - see ``action_fix``.
ELSEWHERE_FIXES = {
    Fix.FORMAT_DRIVE,
    Fix.INSTALL_STARTER_APPS,
    Fix.CONVERT_GAME,
    Fix.REBUILD_GC_CHANNELS,
    Fix.DOWNLOAD_COVERS,
    Fix.SHRINK_GAMES,
    Fix.PUT_SYNC_ON_DRIVE,
}


def looks_like_wii_drive(d: DR.Drive) -> bool:
    """Has the folders a Wii drive has (games, apps, channels to install)."""
    if not d.mount_point:
        return False
    try:
        root = Path(d.mount_point)
        return any((root / f).is_dir() for f in ("wbfs", "games", "apps", "wad"))
    except OSError:
        return False


def needs_format(d: DR.Drive) -> bool:
    """The Wii can't use this drive as it is: not FAT32, or GPT."""
    return d.filesystem != DR.FAT32 or d.partition_style == "GPT"


#: What each problem's button says: the fix, in a word or two.
FIX_BUTTON: dict[str, str] = {
    Fix.FLATTEN_NESTED_APPS: "Move the apps",
    Fix.FLATTEN_APP_FOLDER: "Move the files",
    Fix.MOVE_WII_GAME: "Move the game",
    Fix.MOVE_GC_GAME: "Move the game",
    Fix.SPLIT_FILE: "Split the file",
    Fix.DELETE_MAC_JUNK: "Delete them",
    Fix.DELETE_TEMP_FILES: "Clean up",
    Fix.FORMAT_DRIVE: "Format…",
    Fix.INSTALL_STARTER_APPS: "Install apps…",
    Fix.CONVERT_GAME: "Go to Games",
    Fix.REBUILD_GC_CHANNELS: "Rebuild…",
    Fix.DOWNLOAD_COVERS: "Download",
    Fix.SHRINK_GAMES: "Shrink",
    Fix.PUT_SYNC_ON_DRIVE: "Put Sync on the drive",
}


def finding_text(f: H.Finding) -> Text:
    """A finding as wrapped text: severity and message, then what the fix does."""
    sev = Severity(f.severity)
    t = Text()
    t.append(f"{SEVERITY_WORD[sev]}: ", style=SEVERITY_STYLE[sev])
    t.append(f.message)
    return t


def finding_item(f: H.Finding, i: int) -> ListItem:
    """One problem: what's wrong, what the fix does, and a button that does it."""
    sev = Severity(f.severity)
    parts: list[Any] = [
        Static(Text(severity_icon(sev), style=SEVERITY_STYLE[sev]), classes="icon"),
        Static(finding_text(f), classes="text"),
    ]
    label = FIX_BUTTON.get(f.fix)
    if label and (f.auto_fixable or f.fix_id in ELSEWHERE_FIXES):
        parts.append(Button(label, id=f"fix-{i}", classes="fixbtn", tooltip=f.fix_summary or None))
    return ListItem(Horizontal(*parts))


class DrivePane(Pane):
    DEFAULT_CSS = """
    DrivePane #drives { height: 1fr; min-height: 6; }
    DrivePane #findings { height: 1fr; border: round $primary-darken-2; }
    DrivePane #findings > ListItem { padding: 0 1; margin-bottom: 1; height: auto; }
    DrivePane #findings Horizontal { height: auto; }
    DrivePane #findings .icon { width: 2; }
    DrivePane #findings .text { width: 1fr; height: auto; }
    DrivePane #findings .fixbtn { min-width: 16; margin-left: 2; }
    DrivePane #checked { width: 1fr; height: auto; margin-top: 1; }
    """

    def __init__(self, **kw: Any) -> None:
        super().__init__(**kw)
        self.drives: list[DR.Drive] = []
        self.findings: list[H.Finding] = []
        self.checked: DR.Drive | None = None  # the drive the findings below are about
        self._checked_key: tuple[Any, ...] | None = None

    def compose(self) -> ComposeResult:
        yield Label("Drive", classes="title")
        yield Static(
            "Pick the Wii's USB drive and press Use drive. Highlight any drive to see what's on it and "
            "what would need fixing.",
            classes="hint",
        )
        with Horizontal(classes="toolbar"):
            yield Button("Use drive", id="use", variant="primary")
            yield Button("Rescan", id="rescan")
        yield MarkTable(id="drives")
        yield Label("", id="current")
        yield Label("", id="checked")
        yield ListView(id="findings")

    def on_mount(self) -> None:
        self.query_one("#drives", MarkTable).set_columns("Drive", "Name", "Format", "Free / Size", checkboxes=False)
        self.set_interval(4, self._watch)  # notice drives being plugged in or out

    def _watch(self) -> None:
        # not while a scan is still going (a slow one would be thrown away and started again
        # every time), and not behind a dialog
        if self.display and self.is_on_screen and not self.app.screen.is_modal and not self.working("drv-scan"):
            self._scan()

    def reload(self) -> None:
        self._scan()
        self._check()

    # ------------------------------------------------------------------ drive list
    @work(thread=True, exclusive=True, group="drv-scan")
    def _scan(self) -> None:
        try:
            ds = DR.list_drives()
        except Exception:
            ds = []
        # read here, not on the UI thread: the drive may be slow or asleep
        lay = self.layout_
        record = (lay.root, WR.read(lay)) if lay else None
        self.from_thread(self._fill_drives, ds, {d.id for d in ds if looks_like_wii_drive(d)}, record)

    def _fill_drives(
        self,
        ds: list[DR.Drive],
        wii: frozenset[str] | set[str] = frozenset(),
        seen_record: Optional[tuple[Path, Optional[WR.WiiRecord]]] = None,
    ) -> None:
        t = self.query_one("#drives", MarkTable)
        before = self._cur_drive()
        self.drives = ds
        seen: set[str] = set()
        rows = []
        cur = self._current_listed_in(ds)
        # the drive in use first, then drives that already have Wii folders, then the rest
        ds = sorted(ds, key=lambda d: (d is not cur, d.id not in wii, (d.mount_point or "~").casefold()))
        for d in ds:
            if d.id in seen:  # two listings of one device must not crash the table
                continue
            seen.add(d.id)
            space = (
                f"{human_size(d.free)} / {human_size(d.size)} ({round(100 * d.free / d.size)}% free)"
                if d.free is not None and d.size
                else human_size(d.size)
            )
            name = d.model or d.label or d.device
            rows.append(
                (
                    d.id,
                    [
                        d.mount_point or "-",
                        Text.assemble(name, ("  in use", "bold green")) if d is cur else name,
                        d.filesystem or "?",
                        space,
                    ],
                )
            )
        t.fill(rows)
        # keep the highlight on the same physical drive across rescans (never silently jump to row 0)
        keep = before or self._current_listed()
        want = keep.id if keep else None
        ids = [r.key.value for r in t.ordered_rows]
        if want in ids:
            t.move_cursor(row=ids.index(want))
        lay = self.layout_
        # a Text, not markup: a Windows root ("E:\\") would escape a closing tag
        # (the record read for another drive, if the drive in use changed since, isn't shown)
        record = seen_record[1] if lay and seen_record and seen_record[0] == lay.root else None
        when = f" ({record.written})" if record and record.written else ""
        wii_line = f"\nThe Wii, as ReWii Sync last saw it{when}: {record.summary()}" if record else ""
        self.query_one("#current", Label).update(
            Text.assemble("Drive in use: ", (str(lay.root), "bold"), wii_line)
            if lay
            else "No drive in use yet. Highlight the Wii's USB drive above and press Use drive."
            if rows
            else "No drive in use yet. Plug in the Wii's USB drive; it shows up here by itself."
        )
        self._check_if_changed()

    @on(MarkTable.RowHighlighted, "#drives")
    def _highlighted(self) -> None:
        self._check_if_changed()

    def _target(self) -> DR.Drive | None:
        """The drive the check is about: the highlighted one, else the drive in use."""
        return self._cur_drive() or self._current_listed()

    def _check_if_changed(self) -> None:
        """Check again when another drive is highlighted, or the highlighted one changed
        (plugged out, mounted, reformatted) - not on every 4-second rescan."""
        d = self._target()
        key = (d.id, d.mount_point, d.filesystem, d.partition_style) if d else None
        if key != self._checked_key:
            self._checked_key = key
            self._check()

    def _cur_drive(self) -> DR.Drive | None:
        """The drive highlighted in the list."""
        key = self.query_one("#drives", MarkTable).current_key()
        return next((d for d in self.drives if d.id == key), None)

    def _current_listed(self) -> DR.Drive | None:
        """The listed drive that holds the folder ReWii is currently using, if any."""
        return self._current_listed_in(self.drives)

    def _current_listed_in(self, drives: list[DR.Drive]) -> DR.Drive | None:
        lay = self.layout_
        if lay is None:
            return None
        try:
            root = lay.root.resolve()
        except OSError:
            return None
        for d in drives:
            for mp in d.mount_points:
                try:
                    if Path(mp).resolve() == root:
                        return d
                except OSError:
                    continue
        return None

    def button_actions(self) -> dict[str, Callable[[], Any]]:
        return {"use": self.action_use, "rescan": self.reload}

    @action("drv")
    async def action_use(self) -> None:
        d = self._cur_drive()
        if not d:
            self.app.notify("Plug in the Wii's USB drive and highlight it in the list", severity="warning")
            return
        await self._use(d)

    @action("drv")
    async def first_run(self) -> None:
        """The first start: the console, its region and its drive (then on as if Use drive was pressed)."""
        from ._welcome import Welcome

        s = self.settings
        got = await self.app.push_screen_wait(Welcome(s.console_type, s.console_region))
        s.first_run_done = True  # Skip too: everything it asks is also asked later
        if got is not None:
            s.console_type, s.console_region = got[0], got[1]
        self.rapp.save_settings()
        if got is not None and got[2] is not None:
            await self._use(got[2])

    async def _use(self, d: DR.Drive) -> None:
        """Start using drive ``d``: offer to format it if the Wii can't use it, open it if
        the computer hasn't, then offer to set it up."""
        if needs_format(d):
            what = (
                "The computer can't read this drive"
                if d.filesystem in ("", DR.UNKNOWN)
                else f"This drive uses {d.filesystem}" + (" with GPT partitions" if d.partition_style == "GPT" else "")
            )
            body = (
                f"{what}, which the Wii can't use well. Formatting it as FAT32 fixes that, but erases everything on it."
            )
            if not d.mount_point:
                if await self.confirm("Format the drive?", body, yes="Format…", no="Cancel"):
                    await self._format(d)
                return
            ch = await self.choose(
                "Format the drive?",
                body + "\n\nOr use it as it is for now (the drive check lists what won't work).",
                a="Format…",
                b="Use it as it is",
            )
            if ch is None:
                return
            if ch == "a":
                await self._format(d)
                return
        if not d.mount_point:
            # a good FAT32 drive the computer just hasn't opened: open it, don't offer to erase it
            await asyncio.to_thread(FM.mount_volume, d)
            opened = await self._find_mounted(d, tries=4)
            if opened is None:
                await self.message(
                    "The drive isn't open yet",
                    "This drive is fine for the Wii, but the computer "
                    "hasn't opened (mounted) it. Open it in your file manager, or unplug it and "
                    "plug it back in, then press Rescan.",
                )
                return
            d = opened
        assert d.mount_point
        self.rapp.set_drive(Path(d.mount_point))
        self.reload()
        await self._offer_setup()

    async def _shrink(self, paths: list[str]) -> None:
        """Store these GameCube games as CISO; then offer to rebuild channels that pointed
        at the old files."""
        lay = self.need_drive()
        if lay is None:
            return
        from ...core import games as G
        from ...core.progress import ProgressEvent
        from ._channels import offer_moved_channel_rebuild

        def run(progress: Any, cancel: Any) -> list[str]:
            wanted = {Path(p) for p in paths}
            games = [g for g in G.scan_drive(lay) if g.path in wanted and G.can_shrink(g)]
            errs = []
            for i, g in enumerate(games, 1):

                def step(ev: ProgressEvent, i: int = i) -> None:  # "2 of 5 · Writing …"
                    if progress is not None:
                        progress(ProgressEvent(ev.done, ev.total, f"{i} of {len(games)} · {ev.message}", ev.unit))

                try:
                    G.shrink_game(lay, g, step, cancel)
                except G.GameError as e:
                    errs.append(str(e))
            return errs

        errs = await self.job(f"Shrinking {len(paths)} GameCube game(s)", run)
        self.reload()
        if errs is FAILED:
            return
        if errs:
            await self.message("Some games weren't shrunk", "\n".join(errs), error=True)
        await offer_moved_channel_rebuild(self)

    async def _find_mounted(self, d: DR.Drive, tries: int = 10) -> DR.Drive | None:
        """The drive at ``d``'s device once the computer has mounted it (None if it doesn't)."""
        for _ in range(tries):
            for x in await asyncio.to_thread(DR.list_drives):
                if x.device == d.device and x.mount_point:
                    return x
            await asyncio.sleep(0.5)
        return None

    async def _offer_setup(self) -> None:
        """A drive without the Wii's essential apps: offer to install them."""
        lay = self.live_layout
        if lay is None:
            return
        missing = await self.bg(
            "Looking at the drive", lambda: [f for f in H.check_apps(lay) if f.fix_id == Fix.INSTALL_STARTER_APPS]
        )
        if (
            missing is not FAILED
            and missing
            and await self.confirm(
                "Set up the drive?",
                "This drive doesn't have the apps the Wii needs yet (USB Loader GX, "
                "Nintendont). Pick and install them now?",
                yes="Choose apps…",
                no="Later",
            )
        ):
            await self._setup()

    # ------------------------------------------------------------------ health
    def _check(self) -> None:
        self.checked = target = self._target()
        self._run_check(target)

    @work(thread=True, exclusive=True, group="drv-check")
    def _run_check(self, target: DR.Drive | None) -> None:
        self.scan("Checking the drive", lambda _lay: self._read_findings(target), self._fill_findings)

    def _read_findings(self, d: DR.Drive | None) -> list[H.Finding]:
        """What's wrong with drive ``d`` (the highlighted one), less what Settings turned
        off. Runs in the scan thread."""
        fs = self._check_drive(d)
        if not self.settings.scrub_games:  # "Shrink games" is off: don't offer it
            fs = [f for f in fs if f.fix_id != Fix.SHRINK_GAMES]
        return fs

    def _check_drive(self, d: DR.Drive | None) -> list[H.Finding]:
        if d is None:
            lay = self.layout_  # a drive in use that isn't in the list (a folder)
            if lay is None:
                return []
            if not lay.connected():
                return [H.Finding("gone", H.ERROR, "The drive in use isn't connected.", None)]
            return H.check(lay, DR.drive_for_path(lay.root))
        if not d.mount_point:
            # nothing on it can be looked at: only what the drive itself says
            return H.check_drive(d) + [
                H.Finding(
                    "not_open",
                    H.INFO,
                    "The computer hasn't opened this drive, so only its format was checked. "
                    "Use drive opens it (or offers to format it if the Wii can't use it).",
                    None,
                )
            ]
        return H.check(DriveLayout(Path(d.mount_point)), d)

    def _in_use(self, d: DR.Drive | None) -> bool:
        """Is ``d`` the drive in use? (The same test the list's "in use" mark uses.)"""
        cur = self._current_listed()
        return d is not None and cur is not None and cur.id == d.id

    def _fill_findings(self, fs: list[H.Finding]) -> None:
        self.findings = fs = sorted(fs, key=lambda f: Severity(f.severity).rank)
        lv = self.query_one("#findings", ListView)
        lv.clear()
        lv.extend(finding_item(f, i) for i, f in enumerate(fs))
        if fs:
            lv.index = 0
        n = {s: sum(Severity(f.severity) == s for f in fs) for s in Severity}
        words = {Severity.ERROR: "error", Severity.WARNING: "warning", Severity.INFO: "info"}
        parts = [
            f"{n[sev]} {words[sev]}" + ("s" if n[sev] != 1 and sev is not Severity.INFO else "")
            for sev in (Severity.ERROR, Severity.WARNING, Severity.INFO)
            if n[sev]
        ]
        d = self.checked
        if d is None and not self.layout_:
            self.query_one("#checked", Label).update("")
            return
        which = d.display_name if d is not None else str(self.layout_.root if self.layout_ else "")
        which += ", the drive in use" if (d is None or self._in_use(d)) else ", not in use"
        head = Text.assemble(("Drive check for ", "bold"), (which, "bold"))
        self.query_one("#checked", Label).update(head + Text(": " + ", ".join(parts)) if parts else head)
        if not fs:  # said in the box where problems would be, not on its own above it
            lv.append(
                ListItem(
                    Horizontal(
                        Static(Text(glyphs.OK, style="green"), classes="icon"),
                        Static("Everything looks good.", classes="text"),
                    ),
                    id="all-ok",
                )
            )

    @on(Button.Pressed, ".fixbtn")
    def _fix_pressed(self, ev: Button.Pressed) -> None:
        ev.stop()
        i = int((ev.button.id or "fix-0")[4:])
        if i < len(self.findings):
            self.action_fix(self.findings[i])

    @action("drv")
    async def action_fix(self, f: H.Finding) -> None:
        # the findings are about the drive they were checked on (named above them) - never
        # whatever happens to be highlighted now, nor the drive in use
        d = self.checked
        if f.fix_id == Fix.FORMAT_DRIVE:
            if d is None:
                await self.message(
                    "Can't tell which drive this is",
                    "ReWii can't match the folder in use to a drive in the list. Highlight the "
                    "drive in the list above and press Use drive.",
                )
                return
            await self._format(d)
            return
        if d is not None and not self._in_use(d):
            # every other fix works on the drive in use: offer to make this one it first
            if not d.mount_point or not await self.confirm(
                "Use this drive?",
                f"{d.display_name} isn't the drive in use. Use it for the Wii, then fix this?",
                yes="Use it and fix",
                no="Cancel",
            ):
                if not d.mount_point:
                    self.app.notify("Press Use drive first", severity="warning")
                return
            self.rapp.set_drive(Path(d.mount_point))
            self.reload()
        if f.fix_id == Fix.INSTALL_STARTER_APPS:
            await self._setup()
            return
        if f.fix_id == Fix.DOWNLOAD_COVERS:
            lay = self.need_drive()
            if lay is None:
                return
            from ...core import covers

            s, ids = self.settings, list(f.data.get("game_ids", []))
            res = await self.job(
                f"Downloading cover art for {len(ids)} game(s)",
                lambda p, c: covers.fetch_covers(lay, ids, s.cover_types, s, p, c),
            )
            if res is not FAILED:
                self.app.notify(
                    f"Cover art: {res.ok} downloaded" + (f", {res.missing} not available" if res.missing else "")
                )
                if res.errors:
                    self.app.notify(covers.error_note(res), severity="warning", timeout=10)
            self.reload()
            return
        if f.fix_id == Fix.SHRINK_GAMES:
            await self._shrink(list(f.data.get("paths", [])))
            return
        if f.fix_id == Fix.PUT_SYNC_ON_DRIVE:
            drive = self.need_drive()
            if drive is None:
                return
            from ...core import syncapp

            res = await self.job(
                "Putting ReWii Sync on the drive", lambda p, c: syncapp.put_on_drive(drive), cancellable=False
            )
            if res is not FAILED and res[1]:
                self.app.notify(res[1], severity="information" if res[0] else "warning")
            self.reload()
            return
        if f.fix_id == Fix.REBUILD_GC_CHANNELS:
            from ._channels import offer_moved_channel_rebuild

            await offer_moved_channel_rebuild(self)
            self.reload()
            return
        if f.fix_id == Fix.CONVERT_GAME:
            self.rapp.action_section("games")
            return
        if not f.auto_fixable:
            return
        await self._apply([f])

    async def _apply(self, fs: list[H.Finding]) -> None:
        lay = self.need_drive()
        if lay is None:
            return

        look = self.rapp.title_lookup

        def run(progress: Any, cancel: Any) -> list[str]:
            log: list[str] = []
            for f in fs:
                try:
                    log += H.fix(lay, f, progress, cancel, lookup=look)
                except (H.FixError, OSError) as e:
                    log.append(f"{H.NOT_FIXED} {self.explain(e)}")
            return log

        log = await self.job("Fixing", run)
        if log is not FAILED and log:
            await self.message("Done", "\n".join(log))
        self._check()
        if any(f.fix_id == H.Fix.MOVE_GC_GAME for f in fs):
            from ._channels import offer_moved_channel_rebuild

            await offer_moved_channel_rebuild(self)  # moved games' channels look in the old place

    # ------------------------------------------------------------------ format
    async def _format_in_terminal(self, d: DR.Drive) -> Any:
        """Run the elevated formatter with the terminal handed to ``sudo`` (the app is
        suspended meanwhile). Returns True, or FAILED after telling the user."""
        try:
            with self.app.suspend():
                print("\nReWii needs administrator rights to format the drive.")
                print("Type your password for sudo below (nothing appears while you type).\n")
                rc, why = FM.run_format_helper(d.id, in_terminal=True)
                if rc != 0:
                    input("\nFormatting didn't finish. Press Enter to go back to ReWii.")
        except Exception as e:  # noqa: BLE001 - e.g. a terminal that can't be suspended
            await self.message("Formatting failed", self.explain(e), error=True)
            return FAILED
        if rc != 0:
            await self.message("Formatting failed", why, error=True)
            return FAILED
        return True

    async def _format(self, d: DR.Drive) -> None:
        try:
            plan = FM.plan_format(d)
        except FM.FormatRefused as e:
            await self.message("Can't format this drive", str(e), error=True)
            return
        body = plan.summary + "\n\n"
        if plan.warnings:
            body += "\n".join("• " + w for w in plan.warnings) + "\n\n"
        body += (
            "EVERYTHING ON THIS DRIVE WILL BE ERASED. Copy anything you want to keep first "
            "(Backup/Restore → Back up drive…)."
        )
        if plan.requires_admin and not FM.is_admin():
            body += "\n\nYour computer will ask for an administrator password."
        word = (d.label or human_size(d.size)).strip()
        if not await self.confirm("Erase and format", body, yes="Erase drive", danger=True, type_to_confirm=word):
            return

        direct = plan.is_image or not plan.requires_admin or FM.is_admin()  # no helper needed

        def run(progress: Any, cancel: Any) -> Any:
            if direct:
                if plan.is_image:
                    return FM.execute_plan(plan, d.id, progress, cancel)
                # plan again from a fresh look at the drive (mounts may have changed since the scan)
                fresh = next((x for x in DR.list_drives() if x.id == d.id), None)
                if fresh is None:
                    raise FM.FormatRefused("The drive is no longer connected. Nothing was changed.")
                return FM.execute_plan(FM.plan_format(fresh), d.id, progress, cancel)
            from ...core.progress import Reporter

            Reporter(progress, cancel).note("Formatting (approve the administrator prompt)…")
            rc, why = FM.run_format_helper(d.id)
            if rc != 0:
                raise FM.FormatFailed(why)
            return True

        if not direct and FM.helper_needs_terminal():
            # no graphical password prompt (pkexec) on this system: sudo asks in the terminal,
            # so hand the terminal over to it instead of drawing the app on top of the prompt
            res = await self._format_in_terminal(d)
        else:
            res = await self.job("Formatting", run, cancellable=direct, history=False)  # maybe another drive
        if res is FAILED:
            return
        if not plan.is_image:
            await asyncio.sleep(1)  # let the computer notice the new volume
            await asyncio.to_thread(FM.mount_volume, d, fresh=True)
        new = await self._find_mounted(d)
        if new and new.mount_point:
            self.rapp.set_drive(Path(new.mount_point))
            self.reload()
            await self._offer_setup()
            return
        await self.message(
            "Formatted",
            "Done. If the drive doesn't show up, unplug it and plug it back in, then press Rescan and Use drive.",
        )
        self.reload()

    # ------------------------------------------------------------------ set up
    async def _setup(self) -> None:
        lay = self.need_drive()
        if lay is None:
            return
        from ...core import setup
        from ._kit import choose_apps

        s = self.settings
        picked = await choose_apps(
            self,
            lay,
            "Set up the drive",
            f"Creates the ReWii folders on {lay.root}, sets up USB Loader GX for them "
            "and installs (or updates) the apps you check.",
            yes="Set up",
        )
        if picked is None:
            return
        res = await self.job(
            "Setting up the drive", lambda p, c: setup.setup_drive(lay, s, p, c, which=picked), quiet=True
        )
        if res is not FAILED:
            lines, bad = res.lines()
            await self.message(
                "Drive set up" if not bad else "Drive set up, with problems", "\n\n".join(lines), error=bad
            )
        self.reload()
