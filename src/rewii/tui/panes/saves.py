"""Saves: back up game saves from the drive and restore any version."""
from __future__ import annotations


from datetime import datetime
from typing import Any
from collections.abc import Callable

from textual import on, work
from textual.app import ComposeResult
from textual.containers import Horizontal
from textual.widgets import Button, Input, Static

from ...core import saves as SV
from ..base import FAILED, Pane
from ..widgets import MarkTable, TitleBar, human_size, set_count_label

APP_NAMES = {SV.APP_SGM: "SaveGame Manager GX", SV.APP_SGM_LEGACY: "SaveGame Manager (old)",
             SV.APP_DATA_MGMT: "Wii Data Management", SV.APP_NINTENDONT: "Nintendont",
             SV.APP_GCMM: "GCMM"}


class SavesPane(Pane):
    DEFAULT_CSS = """
    SavesPane #filter { width: 30; }
    """

    def __init__(self, **kw: Any) -> None:
        super().__init__(**kw)
        self.drive_saves: list[SV.DriveSave] = []
        self.filter = ""

    def show_game(self, game_id: str) -> None:
        """Show only this game's saves (a game's details in Games links here)."""
        self.query_one("#filter", Input).value = game_id[:4]

    @on(Input.Changed, "#filter")
    def _filtered(self, ev: Input.Changed) -> None:
        if ev.value != self.filter:
            self.filter = ev.value
            self.table.clear_marks()
            self._render_saves()

    @property
    def table(self) -> MarkTable:
        return self.query_one("#drive", MarkTable)

    def compose(self) -> ComposeResult:
        yield TitleBar("Saves", "saves")
        yield Static("Game saves on the Wii's drive: Wii saves that SaveGame Manager GX put there, and "
                     "Nintendont's GameCube memory cards. Tick saves to back them up into a folder you "
                     "choose (each backup keeps the earlier versions). Restore puts saves from such a "
                     "folder back on the drive.", classes="hint")
        with Horizontal(classes="toolbar"):
            yield Button("Back up", id="backup", variant="primary", disabled=True)
            yield Button("Restore…", id="restore")
            yield Button("Export .gci", id="gci", disabled=True,
                         tooltip="Copy each GameCube save out of the ticked memory cards as a .gci file.")
            yield Input(placeholder="Filter…", id="filter")
            yield Static("", id="drive-count", classes="selcount")
        yield MarkTable(id="drive")
        yield Static("", id="summary", markup=False)

    def on_mount(self) -> None:
        self.table.set_columns("Game", "ID", "Type", "From", "Size", "Changed")

    def reload(self) -> None:
        self._scan()

    @work(thread=True, exclusive=True, group="sv-scan")
    def _scan(self) -> None:
        try:
            lay = self.layout_
            ds = SV.discover_saves(lay) if lay and lay.root.exists() else []
        except Exception as e:  # noqa: BLE001 - an unreadable folder must not close the app
            self.scan_failed("Reading the saves", e)
            return
        self.from_thread(self._fill, ds)

    def _fill(self, ds: list[SV.DriveSave]) -> None:
        self.drive_saves = ds
        self._render_saves()

    def _render_saves(self) -> None:
        ds = self.drive_saves
        words = self.filter.casefold().split()
        rows = []
        for i, s in enumerate(ds):
            hay = f"{s.title} {s.game_id} {' '.join(g.game_id + ' ' + g.title for g in s.games)}".casefold()
            if not all(w in hay for w in words):
                continue
            title = s.title + (f" ({len(s.games)} games)" if len(s.games) > 1 else "")
            rows.append((str(i), [title, s.game_id, s.kind, APP_NAMES.get(s.app, s.app), human_size(s.size),
                                  datetime.fromtimestamp(s.mtime).strftime("%Y-%m-%d %H:%M")]))
        self.table.fill(rows)
        self.query_one("#summary", Static).update(
            "No drive selected - choose one in the Drive section." if not self.layout_ else
            f"{len(ds)} save(s) on the drive" if ds else
            "No saves on the drive yet. On the Wii, use SaveGame Manager GX to copy saves to the drive "
            "(Guides → Back up and restore game saves).")
        self._marks()

    def _ticked(self) -> list[SV.DriveSave]:
        return [self.drive_saves[int(k)] for k in self.table.selected_keys() if int(k) < len(self.drive_saves)]

    @on(MarkTable.MarksChanged)
    def _marks(self) -> None:
        ticked = self._ticked()
        set_count_label(self.query_one("#backup", Button), "Back up", len(ticked))
        set_count_label(self.query_one("#gci", Button), "Export .gci",
                        sum(1 for s in ticked if s.kind == SV.KIND_MEMCARD))

    def button_actions(self) -> dict[str, Callable[[], Any]]:
        return {"backup": self.action_backup, "gci": self.action_gci, "restore": self.action_restore}

    @work(exclusive=True, group="sv")
    async def action_backup(self) -> None:
        saves = self._ticked()
        if not saves:
            self.app.notify("Tick the saves to back up", severity="warning")
            return
        picked = await self.pick("Folder to back the saves up into", folder=True)
        if not picked:
            return
        into = picked[0]

        def run(progress: Any, cancel: Any) -> list[SV.BackupResult]:
            return [SV.backup_save(x, None, progress=progress, cancel=cancel, root=into) for x in saves]

        res = await self.job("Backing up saves", run, quiet=True)
        if res is not FAILED:
            new = sum(1 for r in res if r.created)
            await self.message("Saves backed up", f"{new} new save version(s) in {into}"
                               + ("" if new == len(res) else f"; {len(res) - new} were already there unchanged")
                               + ".\n\nBack up into the same folder again to keep every version together.")
            self.table.clear_marks()

    @work(exclusive=True, group="sv")
    async def action_gci(self) -> None:
        cards = [s for s in self._ticked() if s.kind == SV.KIND_MEMCARD]
        if not cards:
            self.app.notify("Tick Nintendont memory cards (.raw)", severity="warning")
            return
        picked = await self.pick("Where to save the .gci files", folder=True)
        if not picked:
            return
        dest = picked[0]

        def run(progress: Any, cancel: Any) -> list[str]:
            out = []
            dest.mkdir(parents=True, exist_ok=True)
            for sv in cards:
                card = SV.parse_memcard(sv.path)
                out += [SV.export_gci(sv.path, n, dest).name for n in range(len(card.saves))]
            return out

        out = await self.job("Exporting GameCube saves", run, cancellable=False, quiet=True)
        if out is FAILED:
            return
        if not out:
            await self.message("Nothing to export", "Those memory cards have no saves on them.")
            return
        await self.message("Exported", "\n".join(out) + f"\n\nin {dest}")

    @work(exclusive=True, group="sv")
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
            await self.message("No save backups there", f"ReWii found no save backups it made in {where}.",
                               error=True)
            return
        newest: set[str] = set()
        seen: set[str] = set()
        for i, v in enumerate(versions):                  # newest first: tick each game's latest
            if v.game_id not in seen:
                seen.add(v.game_id)
                newest.add(str(i))
        ticked = await self.checklist(
            "Restore saves", "Tick the saves to put back on the drive. Each game's newest backup is ticked.",
            [(str(i), f"{v.title or v.game_id} [{v.game_id}] - {v.created[:16].replace('T', ' ')}",
              f"{v.kind}, {human_size(v.size)}, from {APP_NAMES.get(v.app, v.app)}", str(i) in newest)
             for i, v in enumerate(versions)], yes="Restore")
        if not ticked:
            return
        chosen = [versions[int(k)] for k in ticked]
        wii_files = [v for v in chosen if v.app in (SV.APP_SGM, SV.APP_SGM_LEGACY, SV.APP_DATA_MGMT)
                     and v.path.is_file()]
        sd_root = None
        for_dm = False
        if wii_files:
            ch = await self.choose("Restore for which app?",
                                   "Restore the Wii saves for SaveGame Manager GX (on the USB drive) or for "
                                   "the Wii Menu's Data Management (needs an SD card)?",
                                   a="SaveGame Manager GX", b="Data Management (SD)")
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
                    r = SV.restore_save(v, root, target, None, progress=progress, cancel=cancel, root=where)
                    lines.append(f"{v.title or v.game_id}: {'restored' if r.copied else 'already there'}")
                except Exception as e:  # noqa: BLE001 - reported per save
                    lines.append(f"{v.title or v.game_id}: not restored - {self.explain(e)}")
            return lines

        res = await self.job("Restoring saves", run, quiet=True)
        if res is not FAILED:
            hint = ("\n\nOn the Wii: Wii Options → Data Management → Save Data → SD Card → copy them to "
                    "the Wii." if for_dm else "\n\nOn the Wii: SaveGame Manager GX → select a save → Install.")
            await self.message("Restore", "\n".join(res) + (hint if wii_files else ""))
            self.reload()
