"""Settings."""
from __future__ import annotations

from typing import Any
from collections.abc import Callable

from textual.app import ComposeResult
from textual.containers import Horizontal, VerticalScroll
from textual.widgets import Button, Label, Select, Static, Switch

from ...core.config import CONSOLE_TYPES, COVER_LANGS, FORWARDER_STYLES, REGIONS
from ...core.console import CONSOLE_CHOICE_LABELS
from ..base import Pane

CONSOLE_LABELS = CONSOLE_CHOICE_LABELS
REGION_LABELS = {"NTSC-U": "USA, Canada, Latin America (U)", "PAL": "Europe, Australia (E)",
                 "NTSC-J": "Japan (J)", "NTSC-K": "Korea (K)"}


class SettingsPane(Pane):
    DEFAULT_CSS = """
    SettingsPane .row { height: auto; margin-bottom: 1; }
    SettingsPane .row Label { width: 30; padding-top: 1; }
    SettingsPane .row Select { width: 60; }
    SettingsPane .explain { color: $text-muted; margin: 0 0 1 30; }
    """

    def compose(self) -> ComposeResult:
        s = self.settings
        with VerticalScroll():
            yield Label("Settings", classes="title")
            with Horizontal(classes="row"):
                yield Label("Channel launch screen")
                yield Select([("Cover art while loading", "cover"), ("Black screen", "black")],
                             value=s.forwarder_style if s.forwarder_style in FORWARDER_STYLES else "cover",
                             allow_blank=False, id="style")
            yield Static("What you see after opening a game's channel, until the game starts. "
                         "Applies to channels made from now on.", classes="explain")
            with Horizontal(classes="row"):
                yield Label("Shrink Wii games")
                yield Switch(s.scrub_games, id="scrub")
            yield Static("Leaves out a game's unused space and its update data when adding it. Saves "
                         "a lot of room; games play the same.", classes="explain")
            with Horizontal(classes="row"):
                yield Label("Cover art language")
                yield Select([(x, x) for x in COVER_LANGS],
                             value=s.cover_lang if s.cover_lang in COVER_LANGS else "EN",
                             allow_blank=False, id="lang")
            yield Label("Your Wii", classes="title")
            yield Static("Used to pick the right system files (cIOS, updates, themes) and apps - wrong "
                         "ones can brick a Wii. Asked when ReWii first starts.", classes="hint")
            with Horizontal(classes="row"):
                yield Label("Console type")
                yield Select([(CONSOLE_LABELS[c], c) for c in CONSOLE_TYPES],
                             value=s.console_type if s.console_type in CONSOLE_TYPES else Select.NULL,
                             prompt="Not set", id="ctype")
            with Horizontal(classes="row"):
                yield Label("Region")
                yield Select([(REGION_LABELS[r], r) for r in REGIONS],
                             value=s.console_region if s.console_region in REGIONS else Select.NULL,
                             prompt="Not set", id="region")
            with Horizontal(classes="toolbar"):
                yield Button("Save", id="save", variant="primary")

    def button_actions(self) -> dict[str, Callable[[], Any]]:
        return {"save": self._save}

    def focus_main(self) -> None:
        self.query_one("#style", Select).focus()

    def reload(self) -> None:
        """Show the current settings - they can change elsewhere (the first-start questions,
        a SysCheck report), and Save must never write stale values back."""
        s = self.settings
        self.query_one("#scrub", Switch).value = bool(s.scrub_games)
        fixed: list[tuple[str, str, tuple[str, ...]]] = [
            ("#style", s.forwarder_style, FORWARDER_STYLES), ("#lang", s.cover_lang, COVER_LANGS)]
        for wid, value, allowed in fixed:
            if value in allowed:
                self.query_one(wid, Select).value = value
        optional: list[tuple[str, str, tuple[str, ...]]] = [
            ("#ctype", s.console_type, CONSOLE_TYPES), ("#region", s.console_region, REGIONS)]
        for wid, value, allowed in optional:
            sel = self.query_one(wid, Select)
            if value in allowed:
                sel.value = value
            else:
                sel.clear()

    @staticmethod
    def _choice(sel: Select, allowed: tuple[str, ...], blank_ok: bool = False) -> str | None:
        """The dropdown's value as a setting, or None when it isn't a valid one."""
        v = sel.value
        if isinstance(v, str) and v in allowed:
            return v
        return "" if blank_ok else None

    def _save(self) -> None:
        s = self.settings
        # read and check everything first; settings are only touched once it is all valid
        style = self._choice(self.query_one("#style", Select), FORWARDER_STYLES)
        lang = self._choice(self.query_one("#lang", Select), COVER_LANGS)
        ctype = self._choice(self.query_one("#ctype", Select), CONSOLE_TYPES, blank_ok=True)
        region = self._choice(self.query_one("#region", Select), REGIONS, blank_ok=True)
        if style is None or lang is None or ctype is None or region is None:
            self.app.notify("Pick a value for every setting first", severity="error")
            return
        s.forwarder_style, s.cover_lang = style, lang
        s.scrub_games = self.query_one("#scrub", Switch).value
        if (ctype, region) != (s.console_type, s.console_region):
            s.korean_known = s.korean_known and region == s.console_region
        s.console_type, s.console_region = ctype, region
        if self.rapp.save_settings():
            self.app.notify("Settings saved")
