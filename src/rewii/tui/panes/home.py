"""Home: what's going on, and the first-run setup wizard."""
from __future__ import annotations

from typing import Any
from collections.abc import Callable

from textual.app import ComposeResult
from textual.containers import Horizontal, VerticalScroll
from textual.widgets import Button, Label, Markdown

from ... import __version__
from ..base import Pane, action

WELCOME = """\
Everything lives on **one USB drive** - plug it into the Wii, which needs the
Homebrew Channel:

- **Games** – Wii and GameCube games (with cover art), and channels for the Wii Menu
- **Saves, Cheats, Mods** – back up saves, pick cheat codes, add Riivolution mods
- **Homebrew** – install and update apps from the Open Shop Channel
- **Drive backup** – keep a copy of the whole drive on another disk
- **Guides** – step-by-step help for the things done on the Wii itself

Softmodding the Wii itself is out of scope: see https://wii.hacks.guide.

**Typical first time:** Drive → highlight your USB drive → *Use drive* (ReWii formats it and
installs USB Loader GX, Nintendont, YAWMME… if needed) → Games → *Add games*.

On the Wii, plug the drive into the **back USB port closest to the edge**.
"""


class HomePane(Pane):

    def compose(self) -> ComposeResult:
        with VerticalScroll():
            yield Label(f"ReWii (v{__version__})", classes="title")
            yield Label("Games, channels, homebrew and saves for your softmodded Wii's USB drive.", classes="hint")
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
        lines: list[str] = []
        if d:
            lines.append(f"Wii drive: {d.root}" + ("" if d.root.exists() else "  (not connected!)"))
        else:
            lines.append("Wii drive: none selected yet")
        from ...core.console import console_label
        prof = self.settings.console_type
        lines.append("Console: " + (console_label(prof) if prof else "not set yet (see Settings)"))
        self.query_one("#status", Label).update("\n".join(lines))

    def button_actions(self) -> dict[str, Callable[[], Any]]:
        def go(key: str) -> Callable[[], Any]:
            return lambda: self.rapp.action_section(key)
        return {f"go-{k}": go(k) for k in ("drive", "games", "homebrew", "backups", "guides")}

    @action("home")
    async def first_run(self) -> None:
        s = self.settings
        await self.message(
            "Welcome!",
            "ReWii puts your games, channels and apps straight onto the Wii's USB drive.\n\n"
            "First, one question about your Wii (you can change the answer in Settings). Then "
            "pick its USB drive.\n\nNothing is ever written to a drive without asking you first.")
        why = "ReWii uses this to pick the right apps and system files for it."
        await self.ensure_console(why)
        s.first_run_done = True
        self.rapp.save_settings()
        self.rapp.action_section("drive")
