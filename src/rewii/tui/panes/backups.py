"""Drive backup: copy the Wii drive into a folder you choose, and put a backup back."""
from __future__ import annotations

from pathlib import Path
from typing import Any
from collections.abc import Callable

from textual import work
from textual.app import ComposeResult
from textual.containers import Horizontal, Vertical
from textual.widgets import Button, Label, Static

from ...core import backup as BK
from ..base import FAILED, Pane
from ..widgets import human_size


class BackupsPane(Pane):
    DEFAULT_CSS = """
    BackupsPane #cards { height: auto; margin-top: 1; }
    BackupsPane .card { width: 1fr; height: auto; border: round $primary; padding: 1 2; margin-right: 2; }
    BackupsPane .card.-restore { border: round $secondary; margin-right: 0; }
    BackupsPane .card .head { text-style: bold; color: $accent; margin-bottom: 1; }
    BackupsPane .card .body { color: $text-muted; margin-bottom: 1; height: auto; }
    BackupsPane .card Button { width: 100%; }
    BackupsPane #last { margin-top: 1; padding: 1 2; border: round $panel-lighten-2; height: auto; }
    """

    def compose(self) -> ComposeResult:
        yield Label("Drive backup", classes="title")
        yield Static("Keep a copy of the Wii's drive on another disk, so nothing is lost if the drive "
                     "fails. Backups of the Wii itself (its NAND) are in Wii System.", classes="hint")
        with Horizontal(id="cards"):
            with Vertical(classes="card -backup"):
                yield Label("⬇  Back up the drive", classes="head")
                yield Static("Copies apps, saves, cover art, settings and channels - and games, if you "
                             "like - into a folder you choose. Backing up into the same folder again only "
                             "copies what changed.", classes="body")
                yield Button("Back up drive…", id="snap", variant="primary")
            with Vertical(classes="card -restore"):
                yield Label("⬆  Restore a backup", classes="head")
                yield Static("Puts a backup back onto the drive (or onto a new drive). Files that are the "
                             "same are skipped and nothing else on the drive is deleted.", classes="body")
                yield Button("Restore drive…", id="restore")
        yield Static("", id="last", markup=False)

    def button_actions(self) -> dict[str, Callable[[], Any]]:
        return {"snap": self.action_snap, "restore": self.action_restore}

    def reload(self) -> None:
        self._scan_last()

    @work(thread=True, exclusive=True, group="bk-last")
    def _scan_last(self) -> None:
        folder = self.settings.last_backup_folder
        text = ""
        if folder:
            try:
                found = BK.find_backups(Path(folder))
            except Exception:  # noqa: BLE001 - only a summary line
                found = []
            if found:
                b = found[0]
                text = (f"Last backup: {b.created[:16].replace('T', ' ')} - {len(b.files)} files, "
                        f"{human_size(b.size)}{', with games' if b.include_games else ''}\nin {b.dir}")
        self.from_thread(self._show_last, text)

    def _show_last(self, text: str) -> None:
        last = self.query_one("#last", Static)
        last.update(text)
        last.display = bool(text)

    def _start(self) -> Path | None:
        last = Path(self.settings.last_backup_folder) if self.settings.last_backup_folder else None
        return last if last is not None and last.is_dir() else None

    def _remember(self, folder: Path) -> None:
        self.settings.last_backup_folder = str(folder)
        self.rapp.save_settings()
        self.reload()

    @work(exclusive=True, group="bk")
    async def action_snap(self) -> None:
        lay = self.need_drive()
        if lay is None:
            return
        ch = await self.choose("Back up drive", "Include games? Games are big, and you probably still have "
                               "the game files. Without them the backup is apps, saves, covers, "
                               "settings and channels - usually small.",
                               a="Everything but games", b="Include games")
        if ch is None:
            return
        games = ch == "b"
        picked = await self.pick("Folder to put the backup in", folder=True, start=self._start())
        if not picked:
            return
        into, root, s = picked[0], lay.root, self.settings
        res = await self.job("Backing up drive", lambda p, c: BK.create_snapshot(
            root, s, BK.suggest_label(root), include_games=games, progress=p, cancel=c, into=into), quiet=True)
        if res is FAILED:
            return
        self._remember(into)
        await self.message("Backed up", f"{len(res.files)} files ({human_size(res.size)}) in\n\n  {res.dir}\n\n"
                           "Backing up into the same folder again only copies what changed.")

    @work(exclusive=True, group="bk")
    async def action_restore(self) -> None:
        lay = self.need_drive()
        if lay is None:
            return
        picked = await self.pick("Choose the backup (a 'ReWii backup …' folder, or the folder holding them)",
                                 folder=True, start=self._start())
        if not picked:
            return
        folder = picked[0]
        found = await self.bg("Reading the backup", lambda: BK.find_backups(folder))
        if found is FAILED:
            return
        if not found:
            await self.message("Not a drive backup", f"{folder} isn't a ReWii drive backup and has none "
                               "inside it.", error=True)
            return
        snap = found[0]
        if len(found) > 1:
            pick = await self.options("Which backup?", "That folder has several backups (newest first).",
                                      [(str(i), f"{b.label}, {b.created[:16].replace('T', ' ')}",
                                        f"{len(b.files)} files, {human_size(b.size)}"
                                        + (", with games" if b.include_games else ""))
                                       for i, b in enumerate(found)])
            if pick is None:
                return
            snap = found[int(pick)]
        if not await self.confirm(
                "Restore drive",
                f"Copy the backup from {snap.created[:16].replace('T', ' ')} ({len(snap.files)} files, "
                f"{human_size(snap.size)}) onto {lay.root}?\n\nFiles that are the same are skipped; files "
                "with the same name are replaced by the backup's version. Nothing else on the drive is "
                "deleted.", yes="Restore"):
            return
        root = lay.root
        rep = await self.job("Restoring", lambda p, c: BK.restore_snapshot(snap, root, progress=p, cancel=c))
        if rep is FAILED:
            return
        self._remember(snap.dir.parent if snap.dir.name.startswith(BK.BACKUP_PREFIX) else snap.dir)
        msg = f"Copied {len(rep.copied)} files ({human_size(rep.bytes_copied)}); {len(rep.skipped)} were already the same."
        if rep.failed_verify:
            msg += "\n\nThese didn't read back correctly - the drive may be failing:\n  " + \
                   "\n  ".join(rep.failed_verify[:20])
        await self.message("Restored", msg, error=bool(rep.failed_verify))
