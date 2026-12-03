"""Settings."""

from __future__ import annotations

from typing import Any
from collections.abc import Callable

from textual import on
from textual.app import ComposeResult
from textual.containers import Horizontal, VerticalScroll
from textual.widgets import Button, Label, Select, Static, Switch

from ...core.config import CONSOLE_TYPES, COVER_LANGS, FORWARDER_STYLE_LABELS, FORWARDER_STYLES
from ...core.console import CONSOLE_CHOICE_LABELS, REGION_CHOICE_LABELS, regions_for
from ... import __version__
from ..base import FAILED, Pane, action


class SettingsPane(Pane):
    DEFAULT_CSS = """
    /* one line per setting, like the rest of the app (compact dropdowns, a one-line switch) */
    SettingsPane .row { height: auto; margin-bottom: 1; }
    SettingsPane .row Label { width: 24; }
    SettingsPane .row Select { width: 36; }
    SettingsPane .row Switch { width: 6; height: 1; border: none; padding: 0; }
    SettingsPane .row .note { width: 1fr; padding: 0 0 0 2; color: $text-muted; }
    SettingsPane .group { text-style: bold; color: $accent; margin: 1 0; }
    SettingsPane #upd { width: 1fr; color: $text-muted; }
    """

    def compose(self) -> ComposeResult:
        s = self.settings
        yield Label("Settings", classes="title")
        with VerticalScroll():
            yield Label("Games and channels", classes="group")
            with Horizontal(classes="row"):
                yield Label("Channel loading screen")
                yield Select(
                    [(FORWARDER_STYLE_LABELS[x], x) for x in FORWARDER_STYLES],
                    value=s.forwarder_style if s.forwarder_style in FORWARDER_STYLES else "cover",
                    allow_blank=False,
                    compact=True,
                    id="style",
                )
                yield Static("For channels you create from now on.", classes="note")
            with Horizontal(classes="row"):
                yield Label("Cover art language")
                yield Select(
                    [(x, x) for x in COVER_LANGS],
                    value=s.cover_lang if s.cover_lang in COVER_LANGS else "EN",
                    allow_blank=False,
                    compact=True,
                    id="lang",
                )
            with Horizontal(classes="row"):
                yield Label("Shrink games")
                yield Switch(s.scrub_games, id="scrub")
                yield Static(
                    "Leaves out unused space (Wii games as WBFS, GameCube games as CISO). Games play the same.",
                    classes="note",
                )
            yield Label("Your Wii", classes="group")
            with Horizontal(classes="row"):
                yield Label("Console type")
                yield Select(
                    [(CONSOLE_CHOICE_LABELS[c], c) for c in CONSOLE_TYPES],
                    value=s.console_type if s.console_type in CONSOLE_TYPES else Select.NULL,
                    prompt="Not set",
                    compact=True,
                    id="ctype",
                )
                yield Static("Picks the apps that work on it, and checks WADs against it.", classes="note")
            with Horizontal(classes="row"):
                yield Label("Region")
                yield Select(
                    [(REGION_CHOICE_LABELS[r], r) for r in regions_for(s.console_type)],
                    value=s.console_region if s.console_region in regions_for(s.console_type) else Select.NULL,
                    prompt="Not set",
                    compact=True,
                    id="region",
                )
                yield Static("The letter after the version in Wii Settings (4.3U is U).", classes="note")
            with Horizontal(classes="toolbar"):
                # under what it saves, as at the end of a form (Updates below acts at once)
                yield Button("Save", id="save", variant="primary")
            yield Label("Updates", classes="group")
            with Horizontal(classes="toolbar"):
                yield Button("Check for updates", id="check")
                yield Button("Update now", id="update", variant="primary", disabled=True)
                yield Static(f"Current version: v{__version__}", id="upd", classes="note")

    def button_actions(self) -> dict[str, Callable[[], Any]]:
        return {"save": self._save, "check": self.action_check, "update": self.offer_update}

    # ------------------------------------------------------------------ updates
    def _show_update(self, info: Any) -> None:
        line = self.query_one("#upd", Static)
        btn = self.query_one("#update", Button)
        if info is None:
            line.update(f"Current version: v{__version__} · couldn't check for updates (no internet?)")
            btn.disabled = True
        elif info.newer:
            line.update(
                f"Current version: v{__version__} · v{info.latest} is available"
                + (" (an urgent fix)" if info.urgent else "")
            )
            btn.disabled = False
        else:
            line.update(f"Current version: v{__version__} · up to date")
            btn.disabled = True

    @action("settings-update")
    async def action_check(self) -> None:
        from ...core.update import check_for_update

        self.query_one("#upd", Static).update("Checking…")
        info = await self.bg("Checking for updates", lambda: check_for_update(__version__))
        if info is FAILED:
            info = None
        self.rapp.update_info = info if info is not None and info.newer else None
        self._show_update(info)

    @action("settings-update")
    async def offer_update(self, urgent: bool = False) -> None:
        """Download the new version and put it in place of this one (asks first)."""
        from ...core import update

        info: Any = self.rapp.update_info
        if info is None:
            return
        self._show_update(info)
        notes = (info.notes or "").strip()
        body = (
            f"Version v{info.latest} is available (current version: v{__version__})."
            + ("\n\nIt fixes something urgent, so please update." if urgent or info.urgent else "")
            + (f"\n\n{notes[:1200]}" if notes else "")
        )
        if not update.can_update_itself():
            await self.message("Update available", body + f"\n\nDownload it from {info.url}")
            return
        if not await self.confirm(
            "Update ReWii",
            body + "\n\nReWii downloads it, checks it and replaces itself; then restart ReWii.",
            yes="Update now",
            no="Later",
        ):
            return
        res = await self.job(
            f"Downloading ReWii {info.latest}", lambda p, c: update.install_update(info, p, c), history=False
        )
        if res is not FAILED:
            await self.message("Updated", f"ReWii {info.latest} is installed. Quit and start ReWii again to use it.")

    def focus_main(self) -> None:
        self.query_one("#style", Select).focus()

    def _current(self) -> dict[str, Any]:
        s = self.settings
        return {
            "#style": s.forwarder_style,
            "#lang": s.cover_lang,
            "#scrub": bool(s.scrub_games),
            "#ctype": s.console_type,
            "#region": s.console_region,
        }

    def on_mount(self) -> None:
        self._shown = self._current()  # the settings the controls were last set from

    def reload(self) -> None:
        """Bring the controls up to date with settings that changed elsewhere (the first-start
        question sets the console) - and only those: a control you changed but haven't saved
        yet keeps your choice when you leave the section and come back."""
        now = self._current()
        for wid, value in now.items():
            if value == self._shown.get(wid):
                continue
            w = self.query_one(wid)
            if isinstance(w, Switch):
                w.value = value
            elif isinstance(w, Select):
                if value:
                    w.value = value
                else:
                    w.clear()
        self._shown = now

    @staticmethod
    def _choice(sel: Select, allowed: tuple[str, ...], blank_ok: bool = False) -> str | None:
        """The dropdown's value as a setting, or None when it isn't a valid one."""
        v = sel.value
        if isinstance(v, str) and v in allowed:
            return v
        return "" if blank_ok else None

    @on(Select.Changed, "#ctype")
    def _console_changed(self, ev: Select.Changed) -> None:
        """Only the regions that console was sold in (a Wii mini: Americas, Europe)."""
        allowed = regions_for(ev.value if isinstance(ev.value, str) else "")
        sel = self.query_one("#region", Select)
        keep = sel.value if sel.value in allowed else Select.NULL
        with sel.prevent(Select.Changed):
            sel.set_options([(REGION_CHOICE_LABELS[r], r) for r in allowed])
            sel.value = keep

    def _save(self) -> None:
        s = self.settings
        # read and check everything first; settings are only touched once it is all valid
        style = self._choice(self.query_one("#style", Select), FORWARDER_STYLES)
        lang = self._choice(self.query_one("#lang", Select), COVER_LANGS)
        ctype = self._choice(self.query_one("#ctype", Select), CONSOLE_TYPES, blank_ok=True)
        region = self._choice(self.query_one("#region", Select), regions_for(ctype or ""), blank_ok=True)
        if style is None or lang is None or ctype is None or region is None:
            self.app.notify("Pick a value for every setting first", severity="error")
            return
        s.forwarder_style, s.cover_lang = style, lang
        s.scrub_games = self.query_one("#scrub", Switch).value
        s.console_type, s.console_region = ctype, region
        self._shown = self._current()
        if self.rapp.save_settings():
            self.app.notify("Settings saved")
