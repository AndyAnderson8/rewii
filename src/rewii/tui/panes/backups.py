"""Drive backup: copy the Wii drive into a folder you choose, and put a backup back."""
from __future__ import annotations

from pathlib import Path
from typing import Any
from collections.abc import Callable

from textual import work
from textual.app import ComposeResult
from textual.containers import Horizontal
from textual.widgets import Button, Label, Static

from ...core import backup as BK
from ..base import FAILED, Pane
from ..widgets import human_size


class BackupsPane(Pane):
    def compose(self) -> ComposeResult:
        yield Label("Drive backup", classes="title")
        yield Static("Copy everything on the Wii's drive - apps, saves, covers, settings, channels and "
                     "(if you like) games - into a folder you choose, for example on another disk. "
                     "Restore copies a backup back onto the drive. NAND backups of the Wii itself are "
                     "in Wii System.", classes="hint")
        with Horizontal(classes="toolbar"):
            yield Button("Back up drive…", id="snap", variant="primary")
            yield Button("Restore drive…", id="restore")
        yield Static("", id="summary", markup=False)

    def button_actions(self) -> dict[str, Callable[[], Any]]:
        return {"snap": self.action_snap, "restore": self.action_restore}

    def reload(self) -> None:
        last = self.settings.last_backup_folder
        self.query_one("#summary", Static).update(f"Last backup folder: {last}" if last else "")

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
