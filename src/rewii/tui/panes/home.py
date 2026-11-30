"""Home: what's going on, and the first-run setup wizard."""
from __future__ import annotations

from typing import Any
from collections.abc import Callable

from textual import work
from textual.app import ComposeResult
from textual.containers import Horizontal, VerticalScroll
from textual.widgets import Button, Label, Markdown

from ..base import Pane

WELCOME = """\
**ReWii** manages everything on the computer side of a softmodded Wii
(one with the Homebrew Channel). Everything lives on **one USB drive**:

- **Games** – Wii and GameCube games, covers, cheats
- **Channels** – put any Wii game on the Wii Menu, with a cover or black launch screen
- **Homebrew** – install and update apps from the Open Shop Channel
- **Saves, backups** – back up saves, the whole drive, and your Wii's NAND
- **Wii System** – SysCheck, cIOS, Homebrew Channel and BootMii updates, Priiloader hacks, themes, mods
- **Guides** – step-by-step help for the things done on the Wii itself

**Typical first time:** Drive → highlight your USB drive → *Use drive* (ReWii formats it and
installs USB Loader GX, Nintendont, YAWMME… if needed) → Games → *Add games*.

On the Wii, plug the drive into the **back USB port closest to the edge**.
"""


class HomePane(Pane):

    def compose(self) -> ComposeResult:
        with VerticalScroll():
            yield Label("Welcome to ReWii", classes="title")
            yield Markdown(WELCOME)
            yield Label("", id="status")
            with Horizontal(classes="toolbar"):
                yield Button("Choose drive", id="go-drive", variant="primary")
                yield Button("Games", id="go-games")
                yield Button("Homebrew", id="go-homebrew")
                yield Button("Back up", id="go-backups")
                yield Button("Guides", id="go-guides")

    def reload(self) -> None:
        d = self.layout_
        lines = [f"Backups on this computer: {self.settings.library}" if self.settings.backups_chosen
                 else "Backups on this computer: not set up yet (asked the first time you back up)"]
        if d:
            lines.append(f"Wii drive: {d.root}" + ("" if d.root.exists() else "  (not connected!)"))
        else:
            lines.append("Wii drive: none selected yet")
        prof = self.settings.console_type
        lines.append("Console: " + (f"{prof} {self.settings.console_region}" if prof else
                                    "not set (only needed for system features - see Settings)"))
        self.query_one("#status", Label).update("\n".join(lines))

    def button_actions(self) -> dict[str, Callable[[], Any]]:
        def go(key: str) -> Callable[[], Any]:
            return lambda: self.rapp.action_section(key)
        return {f"go-{k}": go(k) for k in ("drive", "games", "homebrew", "backups", "guides")}

    @work(exclusive=True, group="home")
    async def first_run(self) -> None:
        s = self.settings
        await self.message(
            "Welcome!",
            "ReWii puts your games, channels and apps straight onto the Wii's USB drive.\n\n"
            "First, two questions about your Wii (you can change the answers in Settings). Then "
            "pick its USB drive.\n\nNothing is ever written to a drive without asking you first.")
        why = "ReWii uses this to pick the right apps and system files for it."
        await self.ensure_console(why) and await self.ensure_region(why)
        s.first_run_done = True
        self.rapp.save_settings()
        self.rapp.action_section("drive")
