"""Home: what ReWii is, where you are with it (drive, console, next step), and the
first-start question."""
from __future__ import annotations

from typing import Any, Optional
from collections.abc import Callable

from textual import work
from textual.app import ComposeResult
from textual.containers import Grid, Horizontal, Vertical, VerticalScroll
from textual.widgets import Button, Label, Markdown, Static

from ... import __version__
from ...core.layout import DriveLayout
from ..base import Pane, action

TAGLINE = "Games, channels, homebrew and saves for your softmodded Wii's USB drive."

SECTIONS_GUIDE = """\
- **Games** – Wii and GameCube games (with cover art), and channels for the Wii Menu
- **Saves, Cheats, Mods** – back up saves, pick cheat codes, add Riivolution mods
- **Homebrew** – install and update apps from the Open Shop Channel
- **Drive backup** – keep a copy of the whole drive on another disk
- **Guides** – step-by-step help for what's done on the Wii itself (the softmod itself:
  https://wii.hacks.guide)

On the Wii, plug the drive into the **back USB port closest to the edge**.
"""


class HomePane(Pane):
    DEFAULT_CSS = """
    HomePane #setup { height: auto; border: round $primary; padding: 0 2; margin-bottom: 1; }
    HomePane #setup .head { text-style: bold; color: $accent; margin: 1 0; }
    HomePane #facts { grid-size: 3; grid-columns: 12 1fr auto; grid-rows: 1; grid-gutter: 1 2; height: auto; }
    HomePane #facts .what { color: $text-muted; }
    HomePane #next { height: auto; margin: 1 0; }
    HomePane #next-text { width: 1fr; padding-top: 0; }
    """

    def compose(self) -> ComposeResult:
        with VerticalScroll():
            yield Label(f"ReWii (v{__version__})", classes="title")
            yield Static(TAGLINE, classes="hint")
            with Vertical(id="setup"):
                yield Label("Your setup", classes="head")
                with Grid(id="facts"):
                    yield Label("Wii drive", classes="what")
                    yield Label("", id="drive")
                    yield Button("Change…", id="go-drive")
                    yield Label("Console", classes="what")
                    yield Label("", id="console")
                    yield Button("Change…", id="go-settings")
                with Horizontal(id="next", classes="toolbar"):
                    yield Button("", id="next-step", variant="primary")
                    yield Static("", id="next-text")
            yield Markdown(SECTIONS_GUIDE)

    def reload(self) -> None:
        from ...core.console import console_label
        d = self.layout_
        self.query_one("#drive", Label).update(
            f"[b]{d.root}[/b]" + ("" if d.connected() else "  [red](not connected)[/red]") if d
            else "[yellow]None chosen yet[/yellow]")
        ct = self.settings.console_type
        self.query_one("#console", Label).update(console_label(ct) if ct else "[yellow]Not set yet[/yellow]")
        self._next_step()

    @work(thread=True, exclusive=True, group="home-next")
    def _next_step(self) -> None:
        """Work out the one thing to do next (the drive may have to be looked at)."""
        self.scan("Looking at the drive", self._read_next, self._show_next)

    def _read_next(self, lay: Optional[DriveLayout]) -> tuple[str, str, str]:
        """(button text, where it goes, the line next to it)."""
        if self.layout_ is None:
            return "Choose drive", "drive", "First, pick the Wii's USB drive in the Drive section."
        if lay is None:
            return "Choose drive", "drive", "The drive in use isn't connected. Plug it in, or choose another."
        from ...core import health as H
        from ...core.findings import Fix
        if any(f.fix_id == Fix.INSTALL_STARTER_APPS for f in H.check_apps(lay)):
            return "Set up the drive", "drive", "The drive is missing some of the apps the Wii needs."
        return "Add games", "games", "Ready. Add games, or look around the sections on the left."

    def _show_next(self, found: tuple[str, str, str]) -> None:
        text, self._next_target, line = found
        self.query_one("#next-step", Button).label = text
        self.query_one("#next-text", Static).update(line)

    _next_target = "drive"

    def button_actions(self) -> dict[str, Callable[[], Any]]:
        return {"go-drive": lambda: self.rapp.action_section("drive"),
                "go-settings": lambda: self.rapp.action_section("settings"),
                "next-step": lambda: self.rapp.action_section(self._next_target)}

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
        self.reload()
        self.rapp.action_section("drive")
