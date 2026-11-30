"""Drive: choose the Wii's USB drive, check it, format it, set it up."""
from __future__ import annotations

import asyncio
from pathlib import Path
from typing import Any
from collections.abc import Callable

from textual import work
from textual.app import ComposeResult
from textual.containers import Horizontal
from rich.text import Text
from textual.widgets import Button, DataTable, Label, ListItem, ListView, Static

from ...core import drives as DR
from ...core import formatting as FM
from ...core import health as H
from ...core.findings import Fix
from ...core.findings import Severity
from ..base import FAILED, Pane, severity_icon
from ..widgets import cursor_key, human_size

#: Fixes done elsewhere in the app: the "Fix this" button takes you there (see ``action_fix``).
ELSEWHERE_FIXES = {Fix.FORMAT_DRIVE, Fix.INSTALL_STARTER_APPS, Fix.CONVERT_GAME, Fix.REBUILD_GC_CHANNELS,
                   Fix.DOWNLOAD_COVERS}
SEVERITY_STYLE = {Severity.ERROR: "bold red", Severity.WARNING: "bold yellow", Severity.INFO: "bold cyan"}
SEVERITY_WORD = {Severity.ERROR: "Problem", Severity.WARNING: "Warning", Severity.INFO: "Note"}


def needs_format(d: DR.Drive) -> bool:
    """The Wii can't use this drive as it is: not FAT32 (or not readable at all), or GPT."""
    return not d.mount_point or d.filesystem != DR.FAT32 or d.partition_style == "GPT"


def finding_text(f: H.Finding) -> Text:
    """A finding as wrapped text: severity and message, then what the fix does."""
    sev = Severity(f.severity)
    t = Text()
    t.append(f"{SEVERITY_WORD[sev]}: ", style=SEVERITY_STYLE[sev])
    t.append(f.message)
    if f.fix_summary:
        t.append("\nFix: ", style="bold")
        t.append(f.fix_summary)
    return t


def finding_item(f: H.Finding) -> ListItem:
    sev = Severity(f.severity)
    return ListItem(Horizontal(Static(Text(severity_icon(sev), style=SEVERITY_STYLE[sev]), classes="icon"),
                               Static(finding_text(f), classes="text")))


class DrivePane(Pane):
    DEFAULT_CSS = """
    DrivePane #drives { height: 10; }
    DrivePane #findings { height: 1fr; border: round $primary-darken-2; }
    DrivePane #findings > ListItem { padding: 0 1; margin-bottom: 1; height: auto; }
    DrivePane #findings Horizontal { height: auto; }
    DrivePane #findings .icon { width: 2; }
    DrivePane #findings .text { width: 1fr; height: auto; }
    DrivePane #checked { width: 1fr; padding: 0 1 0 0; content-align: left middle; height: 100%; }
    """

    def __init__(self, **kw: Any) -> None:
        super().__init__(**kw)
        self.drives: list[DR.Drive] = []
        self.findings: list[H.Finding] = []

    def compose(self) -> ComposeResult:
        yield Label("Drive", classes="title")
        yield Static("Plug in the USB drive you use in the Wii, highlight it and press 'Use drive'. "
                     "ReWii offers to format it if the Wii can't read it, and to install the apps the "
                     "Wii needs. It then checks the drive for problems every time.", classes="hint")
        with Horizontal(classes="toolbar"):
            yield Button("Use drive", id="use", variant="primary")
            yield Button("Rescan", id="rescan")
        yield DataTable(id="drives", cursor_type="row")
        yield Label("", id="current")
        with Horizontal(id="checkbar", classes="toolbar"):
            yield Label("", id="checked")
            yield Button("Fix this", id="fix", disabled=True)
            yield Button("Fix all", id="fixall", disabled=True)
        yield ListView(id="findings")

    def on_mount(self) -> None:
        self.query_one("#drives", DataTable).add_columns("Drive", "Size", "Format", "Partitions", "Mounted at",
                                                         "Free", "Notes")
        self.set_interval(4, self._watch)      # notice drives being plugged in or out

    def _watch(self) -> None:
        if self.display and self.is_on_screen and not self.app.screen.is_modal:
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
        self.from_thread(self._fill_drives, ds)

    def _fill_drives(self, ds: list[DR.Drive]) -> None:
        t = self.query_one("#drives", DataTable)
        before = self._cur_drive()
        self.drives = ds
        t.clear()
        seen: set[str] = set()
        for d in ds:
            if d.id in seen:        # two listings of one device must not crash the table
                continue
            seen.add(d.id)
            t.add_row(d.display_name, human_size(d.size), d.filesystem or "?", d.partition_style or "?",
                      d.mount_point or "(not mounted)", human_size(d.free) if d.free else "-",
                      ", ".join(d.notes), key=d.id)
        ds = [d for d in ds if d.id in seen]
        # keep the highlight on the same physical drive across rescans (never silently jump to row 0)
        keep = before or self._current_listed()
        want = keep.id if keep else None
        ids = [r.key.value for r in t.ordered_rows]
        if want in ids:
            t.move_cursor(row=ids.index(want))
        cur = self.layout_
        self.query_one("#current", Label).update(
            f"Current drive: [b]{cur.root}[/b]" if cur else
            "No drive selected. Plug in the Wii's USB drive and pick it above"
            + ("" if ds else " (none found yet - plug it in; it shows up by itself)") + ".")

    def _cur_drive(self) -> DR.Drive | None:
        """The drive highlighted in the list."""
        key = cursor_key(self.query_one("#drives", DataTable))
        return next((d for d in self.drives if d.id == key), None)

    def _current_listed(self) -> DR.Drive | None:
        """The listed drive that holds the folder ReWii is currently using, if any."""
        lay = self.layout_
        if lay is None:
            return None
        try:
            root = lay.root.resolve()
        except OSError:
            return None
        for d in self.drives:
            for mp in d.mount_points:
                try:
                    if Path(mp).resolve() == root:
                        return d
                except OSError:
                    continue
        return None

    def button_actions(self) -> dict[str, Callable[[], Any]]:
        return {"use": self.action_use, "rescan": self.reload,
                "fix": self.action_fix, "fixall": self.action_fixall}

    @work(exclusive=True, group="drv")
    async def action_use(self) -> None:
        d = self._cur_drive()
        if not d:
            self.app.notify("Plug in the Wii's USB drive and highlight it in the list", severity="warning")
            return
        if needs_format(d):
            what = ("The computer can't open this drive" if not d.mount_point else
                    f"This drive uses {d.filesystem or 'a format'}" + (" with GPT partitions"
                                                                       if d.partition_style == "GPT" else ""))
            body = (f"{what}, which the Wii can't use well. Formatting it as FAT32 fixes that - "
                    "and erases everything on it.")
            if not d.mount_point:
                if await self.confirm("Format the drive?", body, yes="Format…", no="Cancel"):
                    await self._format(d)
                return
            ch = await self.choose("Format the drive?", body + "\n\nOr use it as it is for now (the drive "
                                   "check lists what won't work).", a="Format…", b="Use it as it is")
            if ch is None:
                return
            if ch == "a":
                await self._format(d)
                return
        assert d.mount_point
        self.rapp.set_drive(Path(d.mount_point), d)
        self.reload()
        await self._offer_setup()

    async def _offer_setup(self) -> None:
        """A drive without the Wii's essential apps: offer to install them."""
        lay = self.live_layout
        if lay is None:
            return
        from ...core import health as H2
        missing = await self.bg("Looking at the drive", lambda: [f for f in H2.check_apps(lay)
                                                                 if f.fix_id == Fix.INSTALL_STARTER_APPS])
        if missing is not FAILED and missing and await self.confirm(
                "Set up the drive?", "This drive doesn't have the apps the Wii needs yet (USB Loader GX, "
                "Nintendont…). Pick and install them now?", yes="Choose apps…", no="Later"):
            await self._setup()

    # ------------------------------------------------------------------ health
    @work(thread=True, exclusive=True, group="drv-check")
    def _check(self) -> None:
        try:
            lay = self.layout_
            if not lay:
                fs: list[H.Finding] = []
            elif not lay.root.exists():
                fs = [H.Finding("gone", H.ERROR, "The drive isn't connected.", None)]
            else:
                fs = H.check(lay, self.rapp.drive_info or DR.drive_for_path(lay.root))
        except Exception as e:  # noqa: BLE001 - an unreadable drive must not close the app
            self.scan_failed("Checking the drive", e)
            return
        self.from_thread(self._fill_findings, fs)

    def _fill_findings(self, fs: list[H.Finding]) -> None:
        self.findings = fs = sorted(fs, key=lambda f: Severity(f.severity).rank)
        lv = self.query_one("#findings", ListView)
        lv.clear()
        lv.extend(finding_item(f) for f in fs)
        if fs:
            lv.index = 0
        n = {s: sum(Severity(f.severity) == s for f in fs) for s in Severity}
        parts = [f"{n[Severity.ERROR]} problem" + ("s" if n[Severity.ERROR] != 1 else "")] if n[Severity.ERROR] else []
        parts += [f"{n[Severity.WARNING]} warning" + ("s" if n[Severity.WARNING] != 1 else "")] if n[Severity.WARNING] else []
        parts += [f"{n[Severity.INFO]} note" + ("s" if n[Severity.INFO] != 1 else "")] if n[Severity.INFO] else []
        self.query_one("#checked", Label).update(
            "" if not self.layout_ else
            "[b]Drive check:[/b] " + (", ".join(parts) if parts else "[green]✔ everything looks good.[/green]"))
        self.query_one("#fixall", Button).disabled = not any(f.auto_fixable for f in fs)
        self._sync_fix_button()

    def _sel_finding(self) -> H.Finding | None:
        i = self.query_one("#findings", ListView).index
        return self.findings[i] if i is not None and i < len(self.findings) else None

    def _sync_fix_button(self) -> None:
        f = self._sel_finding()
        self.query_one("#fix", Button).disabled = not (f and (f.auto_fixable or f.fix_id in ELSEWHERE_FIXES))

    def on_list_view_highlighted(self, ev: ListView.Highlighted) -> None:
        if ev.list_view.id == "findings":
            self._sync_fix_button()

    @work(exclusive=True, group="drv")
    async def action_fix(self) -> None:
        f = self._sel_finding()
        if not f:
            return
        if f.fix_id == Fix.FORMAT_DRIVE:
            # the finding is about the drive in use - never about whatever row is highlighted
            d = self._current_listed()
            if d is None:
                await self.message("Can't tell which drive this is",
                                   "ReWii can't match the folder in use to a drive in the list. Highlight the "
                                   "drive in the list above and press 'Use drive'.")
                return
            self.action_format(d)
            return
        if f.fix_id == Fix.INSTALL_STARTER_APPS:
            self.action_setup()
            return
        if f.fix_id == Fix.DOWNLOAD_COVERS:
            lay = self.need_drive()
            if lay is None:
                return
            from ...core import covers
            s, ids = self.settings, list(f.data.get("game_ids", []))
            res = await self.job(f"Downloading cover art for {len(ids)} game(s)",
                                 lambda p, c: covers.fetch_covers(lay, ids, s.cover_types, s, p, c))
            if res is not FAILED:
                self.app.notify(f"Cover art: {res.ok} downloaded" + (f", {res.missing} not available"
                                                                     if res.missing else ""))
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

    @work(exclusive=True, group="drv")
    async def action_fixall(self) -> None:
        fs = [f for f in self.findings if f.auto_fixable]
        if not fs:
            self.app.notify("Nothing to fix automatically")
            return
        body = "ReWii will:\n" + "\n".join(f"  • {f.fix_summary}  ({f.message})" for f in fs)
        rest = [f for f in self.findings if f.fix_id in ELSEWHERE_FIXES]
        if rest:
            body += ("\n\nNot included (they need you - pick one and press 'Fix this'):\n"
                     + "\n".join(f"  • {f.message}" for f in rest))
        if await self.confirm("Fix all", body, yes="Fix all"):
            await self._apply(fs)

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
            await offer_moved_channel_rebuild(self)      # moved games' channels look in the old place

    # ------------------------------------------------------------------ format
    async def _format_in_terminal(self, d: DR.Drive) -> Any:
        """Run the elevated formatter with the terminal handed to ``sudo`` (the app is
        suspended meanwhile). Returns True, or FAILED after telling the user."""
        try:
            with self.app.suspend():
                print("\nReWii needs administrator rights to format the drive.")
                print("Type your password for sudo below (nothing appears while you type).\n")
                rc = FM.run_elevated(FM.helper_args(d.id))
                if rc != 0:
                    input("\nFormatting didn't finish. Press Enter to go back to ReWii.")
        except Exception as e:  # noqa: BLE001 - e.g. a terminal that can't be suspended
            await self.message("Formatting failed", self.explain(e), error=True)
            return FAILED
        if rc != 0:
            await self.message("Formatting failed", "Formatting was cancelled or failed"
                               + (f" (code {rc})." if rc > 0 else "."), error=True)
            return FAILED
        return True

    @work(exclusive=True, group="drv")
    async def action_format(self, d: DR.Drive) -> None:
        await self._format(d)

    async def _format(self, d: DR.Drive) -> None:
        try:
            plan = FM.plan_format(d)
        except FM.FormatRefused as e:
            await self.message("Can't format this drive", str(e), error=True)
            return
        body = plan.summary + "\n\n"
        if plan.warnings:
            body += "\n".join("• " + w for w in plan.warnings) + "\n\n"
        body += "EVERYTHING ON THIS DRIVE WILL BE ERASED. Copy anything you want to keep first " \
                "(Drive backup → Back up drive…)."
        if plan.requires_admin and not FM.is_admin():
            body += "\n\nYour computer will ask for an administrator password."
        word = (d.label or human_size(d.size)).strip()
        if not await self.confirm("Erase and format", body, yes="Erase drive", danger=True,
                                  type_to_confirm=word):
            return

        def run(progress: Any, cancel: Any) -> Any:
            if plan.is_image or not plan.requires_admin or FM.is_admin():
                if plan.is_image:
                    return FM.execute_plan(plan, d.id, progress, cancel)
                # plan again from a fresh look at the drive (mounts may have changed since the scan)
                fresh = next((x for x in DR.list_drives() if x.id == d.id), None)
                if fresh is None:
                    raise FM.FormatRefused("The drive is no longer connected. Nothing was changed.")
                return FM.execute_plan(FM.plan_format(fresh), d.id, progress, cancel)
            from ...core.progress import Reporter
            Reporter(progress, cancel).note("Formatting (approve the administrator prompt)…")
            rc = FM.run_elevated(FM.helper_args(d.id))
            if rc != 0:
                raise FM.FormatFailed("Formatting was cancelled or failed" + (f" (code {rc})" if rc > 0 else ""))
            return True

        needs_terminal = (not (plan.is_image or not plan.requires_admin or FM.is_admin())
                          and FM.relaunch_elevated_command(FM.helper_args(d.id))[0] == "sudo")
        if needs_terminal:
            # no graphical password prompt (pkexec) on this system: sudo asks in the terminal,
            # so hand the terminal over to it instead of drawing the app on top of the prompt
            res = await self._format_in_terminal(d)
        else:
            res = await self.job("Formatting", run, cancellable=plan.is_image or FM.is_admin())
        if res is FAILED:
            return
        # find the freshly mounted volume
        new = None
        for _ in range(10):
            await asyncio.sleep(0.5)
            for x in await asyncio.to_thread(DR.list_drives):
                if x.device == d.device and x.mount_point:
                    new = x
            if new:
                break
        if new and new.mount_point:
            self.rapp.set_drive(Path(new.mount_point), new)
            self.reload()
            await self._offer_setup()
            return
        await self.message("Formatted", "Done. If the drive doesn't show up, unplug it and plug it back in, "
                           "then press Rescan and 'Use drive'.")
        self.reload()

    # ------------------------------------------------------------------ set up
    @work(exclusive=True, group="drv")
    async def action_setup(self) -> None:
        await self._setup()

    async def _setup(self) -> None:
        lay = self.need_drive()
        if lay is None:
            return
        from ...core import setup
        from ._kit import choose_apps
        s = self.settings
        picked = await choose_apps(
            self, "Set up the drive",
            f"Creates the ReWii folders on {lay.root}, sets USB Loader GX's online server "
            "and installs the apps you tick. The essential ones are ticked already.", yes="Set up")
        if picked is None:
            return
        res = await self.job("Setting up the drive",
                             lambda p, c: setup.setup_drive(lay, s, p, c, which=picked), quiet=True)
        if res is not FAILED:
            lines, bad = res.lines()
            await self.message("Drive set up" if not bad else "Drive set up - with problems",
                               "\n\n".join(lines), error=bad)
        self.reload()
