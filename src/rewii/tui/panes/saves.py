"""Saves: back up game saves from the drive and restore any version."""

from __future__ import annotations

from datetime import datetime
from typing import Any, Optional
from collections.abc import Callable

from textual import on, work
from textual.app import ComposeResult
from textual.containers import Horizontal
from textual.widgets import Button, Input, Static

from ...core import saves as SV
from ...core.layout import DriveLayout
from ..base import FAILED, Pane, action
from ..widgets import MarkTable, TitleBar, human_size

APP_NAMES = {
    SV.APP_SGM: "SaveGame Manager GX",
    SV.APP_SGM_LEGACY: "SaveGame Manager (old)",
    SV.APP_DATA_MGMT: "Wii Data Management",
    SV.APP_NINTENDONT: "Nintendont",
    SV.APP_GCMM: "GCMM",
}


class SavesPane(Pane):
    NEEDS_DRIVE = "Saves are read from the drive."

    def __init__(self, **kw: Any) -> None:
        super().__init__(**kw)
        self.drive_saves: dict[str, SV.DriveSave] = {}  # by row key: the save's path on the drive
        self.filter = ""

    def show_game(self, game_id: str) -> None:
        """Show only this game's saves (a game's details in Games links here)."""
        self.query_one("#filter", Input).value = game_id[:4]

    @on(Input.Changed, "#filter")
    def _filtered(self, ev: Input.Changed) -> None:
        if ev.value != self.filter:
            self.filter = ev.value
            self._render_saves()

    @property
    def table(self) -> MarkTable:
        return self.query_one("#drive", MarkTable)

    def compose(self) -> ComposeResult:
        yield TitleBar("Saves", "saves")
        yield Static(
            "Saves on the USB drive. Check saves to back them up into a folder; Restore puts them back.", classes="hint"
        )
        with Horizontal(classes="toolbar"):
            yield Button("Back up", id="backup", variant="primary", disabled=True)
            yield Button("Restore…", id="restore")
            yield Button(
                "Export .gci",
                id="gci",
                disabled=True,
                tooltip="Copy each GameCube save out of the selected memory cards as a .gci file.",
            )
            yield Input(placeholder="Filter…", id="filter")
            yield Static("", id="drive-count", classes="selcount")
        yield MarkTable(id="drive")
        yield Static("", id="summary", markup=False)

    def on_mount(self) -> None:
        self.table.set_columns("Game", "ID", "Type", "From", "Size", "Changed", sort=0)

    def reload(self) -> None:
        self._scan()

    @work(thread=True, exclusive=True, group="sv-scan")
    def _scan(self) -> None:
        self.scan("Reading the saves", self._read, self._fill)

    @staticmethod
    def _read(lay: Optional[DriveLayout]) -> list[SV.DriveSave]:
        return SV.discover_saves(lay) if lay is not None else []

    def _fill(self, ds: list[SV.DriveSave]) -> None:
        # keyed by path, not by position: a tick stays on its save when the list is read again
        self.drive_saves = {str(s.path): s for s in ds}
        self._render_saves()

    def _render_saves(self) -> None:
        words = self.filter.casefold().split()
        rows = []
        for key, s in self.drive_saves.items():
            hay = f"{s.title} {s.game_id} {' '.join(g.game_id + ' ' + g.title for g in s.games)}".casefold()
            if not all(w in hay for w in words):
                continue
            title = s.title + (f" ({len(s.games)} games)" if len(s.games) > 1 else "")
            rows.append(
                (
                    key,
                    [
                        title,
                        s.game_id,
                        s.kind,
                        APP_NAMES.get(s.app, s.app),
                        human_size(s.size),
                        datetime.fromtimestamp(s.mtime).strftime("%Y-%m-%d %H:%M"),
                    ],
                )
            )
        self.table.fill(rows)
        n = len(self.drive_saves)
        self.query_one("#summary", Static).update(f"{n} save(s) on the drive" if n else "No saves on the drive yet.")

    def _ticked(self) -> list[SV.DriveSave]:
        return [self.drive_saves[k] for k in self.table.selected_keys() if k in self.drive_saves]

    @on(MarkTable.MarksChanged)
    def _marks(self) -> None:
        ticked = self._ticked()
        self.query_one("#backup", Button).disabled = not ticked
        self.query_one("#gci", Button).disabled = not any(s.kind == SV.KIND_MEMCARD for s in ticked)

    def button_actions(self) -> dict[str, Callable[[], Any]]:
        return {"backup": self.action_backup, "gci": self.action_gci, "restore": self.action_restore}

    @action("sv")
    async def action_backup(self) -> None:
        saves = self._ticked()
        if not saves:
            self.app.notify("Select the saves to back up", severity="warning")
            return
        picked = await self.pick("Folder to back the saves up into", folder=True)
        if not picked:
            return
        into = picked[0]

        def run(progress: Any, cancel: Any) -> list[SV.BackupResult]:
            return [SV.backup_save(x, into, progress=progress, cancel=cancel) for x in saves]

        res = await self.job("Backing up saves", run, quiet=True)
        if res is not FAILED:
            new = sum(1 for r in res if r.created)
            await self.message(
                "Saves backed up",
                f"{new} new save version(s) in {into}"
                + ("" if new == len(res) else f"; {len(res) - new} were already there unchanged")
                + ".\n\nBack up into the same folder again to keep every version together.",
            )
            self.table.clear_marks()

    @action("sv")
    async def action_gci(self) -> None:
        cards = [s for s in self._ticked() if s.kind == SV.KIND_MEMCARD]
        if not cards:
            self.app.notify("Select Nintendont memory cards (.raw)", severity="warning")
            return
        picked = await self.pick("Where to save the .gci files", folder=True)
        if not picked:
            return
        dest = picked[0]

        def run(progress: Any, cancel: Any) -> tuple[list[str], list[str]]:
            out, errs = [], []
            dest.mkdir(parents=True, exist_ok=True)
            for card in cards:
                try:
                    slots = SV.parse_memcard(card.path).saves
                except (SV.SaveError, OSError) as e:
                    errs.append(f"{card.path.name}: {self.explain(e)}")
                    continue
                for s in slots:
                    try:
                        # by directory slot, not list position: a card with a deleted save has gaps
                        out.append(SV.export_gci(card.path, s.index, dest).name)
                    except (SV.SaveError, OSError) as e:  # one damaged save doesn't stop the rest
                        errs.append(f"{card.path.name}, {s.filename}: {self.explain(e)}")
            return out, errs

        res = await self.job("Exporting GameCube saves", run, cancellable=False, quiet=True, history=False)
        if res is FAILED:
            return
        out, errs = res
        if not out and not errs:
            await self.message("Nothing to export", "Those memory cards have no saves on them.")
            return
        body = ("\n".join(out) + f"\n\nin {dest}") if out else ""
        if errs:
            body += ("\n\n" if body else "") + "Not exported:\n" + "\n".join(errs)
        await self.message("Exported" if out else "Nothing exported", body, error=bool(errs))

    @action("sv")
    async def action_restore(self) -> None:
        layout = self.need_drive()
        if layout is None:
            return
        picked = await self.pick("Folder you backed the saves up into", folder=True)
        if not picked:
            return
        where = picked[0]
        versions = await self.bg("Reading the backups", lambda: SV.find_save_versions(where))
        if versions is FAILED:
            return
        if not versions:
            await self.message("No save backups there", f"ReWii found no save backups it made in {where}.", error=True)
            return
        newest: set[str] = set()
        seen: set[str] = set()
        for i, v in enumerate(versions):  # newest first: tick each game's latest
            if v.game_id not in seen:
                seen.add(v.game_id)
                newest.add(str(i))
        ticked = await self.checklist(
            "Restore saves",
            "Check the saves to put back on the drive. Each game's newest backup is already checked.",
            [
                (
                    str(i),
                    f"{v.title or v.game_id} [{v.game_id}], {v.when}",
                    f"{v.kind}, {human_size(v.size)}, from {APP_NAMES.get(v.app, v.app)}",
                    str(i) in newest,
                )
                for i, v in enumerate(versions)
            ],
            yes="Restore",
        )
        if not ticked:
            return
        chosen = [versions[int(k)] for k in ticked]
        wii_files = [
            v for v in chosen if v.app in (SV.APP_SGM, SV.APP_SGM_LEGACY, SV.APP_DATA_MGMT) and v.path.is_file()
        ]
        sd_root = None
        for_dm = False
        if wii_files:
            ch = await self.choose(
                "Restore for which app?",
                "Restore the Wii saves for SaveGame Manager GX (on the drive) or for "
                "the Wii Menu's Data Management (needs an SD card)?",
                a="SaveGame Manager GX",
                b="Data Management (SD)",
            )
            if ch is None:
                return
            for_dm = ch == "b"
            if for_dm:
                sd = await self.pick("Choose the SD card", folder=True)
                if not sd:
                    return
                sd_root = sd[0]
        root_drive = layout.root

        def run(progress: Any, cancel: Any) -> list[str]:
            lines = []
            for v in chosen:
                target, root = v.app, root_drive
                if v in wii_files:
                    target = SV.APP_DATA_MGMT if for_dm else SV.APP_SGM
                    root = sd_root if for_dm and sd_root is not None else root_drive
                try:
                    # a different save already there is first backed up into the same folder
                    r = SV.restore_save(v, root, target, where, progress=progress, cancel=cancel)
                    lines.append(f"{v.title or v.game_id}: {'restored' if r.copied else 'already there'}")
                except Exception as e:  # noqa: BLE001 - reported per save
                    lines.append(f"{v.title or v.game_id}: not restored ({self.explain(e)})")
            return lines

        res = await self.job("Restoring saves", run, quiet=True)
        if res is not FAILED:
            hint = (
                "\n\nOn the Wii, go to Wii Options → Data Management → Save Data → SD Card and copy them to the Wii."
                if for_dm
                else "\n\nOn the Wii, open SaveGame Manager GX, select a save and choose Install."
            )
            await self.message("Restore", "\n".join(res) + (hint if wii_files else ""))
            self.reload()
