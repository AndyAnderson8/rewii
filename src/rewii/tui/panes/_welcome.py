"""The first-start dialog: the console, its region, and its USB drive."""

from __future__ import annotations

from typing import Optional

from textual import on, work
from textual.app import ComposeResult
from textual.containers import Horizontal, Vertical
from textual.widgets import Button, Label, OptionList, RadioButton, RadioSet, Static
from textual.widgets.option_list import Option

from ...core import drives as DR
from ...core.console import (
    CONSOLE_CHOICE_LABELS,
    CONSOLE_HINTS,
    CONSOLE_TYPES,
    REGION_CHOICE_LABELS,
    REGIONS,
    regions_for,
)
from ..widgets import Dialog, human_size


def drive_line(d: DR.Drive) -> str:
    where = d.mount_point or "(not opened)"
    what = " · ".join(x for x in (d.model or d.label, human_size(d.size) if d.size else "", d.filesystem) if x)
    return f"{where}  {what}"


GUIDE = "https://wii.hacks.guide"


class Welcome(Dialog[tuple[str, str, Optional[DR.Drive]]]):
    """Returns ``(console type, region, drive or None)``, or None for Skip/Escape."""

    DEFAULT_CSS = """
    Welcome { align: center middle; }
    Welcome > Vertical { width: 84; max-width: 95%; height: auto; max-height: 95%; border: thick $primary;
                         background: $surface; padding: 1 2; }
    Welcome .q { text-style: bold; margin-top: 1; }
    Welcome RadioSet { width: 1fr; border: none; padding: 0; }
    Welcome #region { layout: horizontal; }
    Welcome #region RadioButton { width: auto; margin-right: 1; }
    Welcome .hint { color: $text-muted; }
    Welcome #needs { color: $text-muted; }
    Welcome OptionList { height: auto; max-height: 8; border: none; padding: 0; }
    Welcome #nodrive { color: $text-muted; }
    Welcome Horizontal { height: auto; align-horizontal: right; margin-top: 1; }
    Welcome Horizontal Button { margin-left: 1; }
    """

    def __init__(self, console_type: str = "", region: str = "") -> None:
        super().__init__()
        self.console_type = console_type if console_type in CONSOLE_TYPES else ""
        self.wii_region = region if region in REGIONS else ""
        self.drives: list[DR.Drive] = []

    def compose(self) -> ComposeResult:
        with Vertical():
            yield Label("[b]Welcome to ReWii[/b]")
            yield Static(
                "ReWii is for a Wii that's already softmodded, with the Homebrew Channel and the "
                f"d2x cIOS installed. Not done yet? Follow [link='{GUIDE}']wii.hacks.guide[/link] first.",
                id="needs",
            )
            yield Label("Select your console", classes="q")
            with RadioSet(id="console"):
                for c in CONSOLE_TYPES:
                    yield RadioButton(
                        f"{CONSOLE_CHOICE_LABELS[c]}  [dim]{CONSOLE_HINTS.get(c, '')}[/dim]",
                        value=c == self.console_type,
                        id=f"ct-{c}",
                    )
            yield Label("Select your region", classes="q")
            yield Static("The letter after the version in Wii Settings (4.3U is U).", classes="hint")
            with RadioSet(id="region"):
                for n, r in enumerate(REGIONS):
                    yield RadioButton(REGION_CHOICE_LABELS[r], value=r == self.wii_region, id=f"rg-{n}")
            yield Label("Select your USB drive", classes="q")
            yield OptionList(id="drives")
            yield Static("Plug it in. It shows up here.", id="nodrive")
            with Horizontal():
                yield Button("Skip", id="skip")
                yield Button("Continue", id="ok", variant="primary", disabled=not self.ready)

    def on_mount(self) -> None:
        self.query_one("#drives", OptionList).display = False
        if self.console_type:
            self._show_regions()
        self._scan()
        self.set_interval(3, self._rescan)  # drives plugged in while it's open show up

    def _rescan(self) -> None:
        # not while the last scan is still going: on Windows one can take several seconds
        if not any(w.group == "welcome-scan" and not w.is_finished for w in self.workers):
            self._scan()
        self.query_one("#console", RadioSet).focus()

    @work(thread=True, exclusive=True, group="welcome-scan")
    def _scan(self) -> None:
        try:
            ds = DR.list_drives()
        except Exception:  # noqa: BLE001 - no list is shown as "plug it in"
            ds = []
        self.app.call_from_thread(self._show, ds)

    def _show(self, ds: list[DR.Drive]) -> None:
        if not self.is_attached:
            return
        ol = self.query_one("#drives", OptionList)
        before = self.chosen_drive()
        if [d.id for d in ds] == [d.id for d in self.drives] and [drive_line(d) for d in ds] == [
            drive_line(d) for d in self.drives
        ]:
            self.drives = ds
            return
        self.drives = ds
        ol.clear_options()
        ol.add_options([Option(drive_line(d), id=d.id) for d in ds])
        ids = [d.id for d in ds]
        if ds:
            ol.highlighted = ids.index(before.id) if before and before.id in ids else 0
        ol.display = bool(ds)
        self.query_one("#nodrive", Static).display = not ds

    def chosen_drive(self) -> Optional[DR.Drive]:
        ol = self.query_one("#drives", OptionList)
        i = ol.highlighted
        return self.drives[i] if i is not None and 0 <= i < len(self.drives) else None

    @property
    def ready(self) -> bool:
        return bool(self.console_type and self.wii_region)

    @on(RadioSet.Changed)
    def _picked(self, ev: RadioSet.Changed) -> None:
        bid = ev.pressed.id or ""
        if bid.startswith("ct-"):
            self.console_type = bid[3:]
            self._show_regions()
        elif bid.startswith("rg-"):
            self.wii_region = REGIONS[int(bid[3:])]
        self.query_one("#ok", Button).disabled = not self.ready

    def _show_regions(self) -> None:
        """Only the regions the chosen console was sold in (a Wii mini: Americas, Europe)."""
        allowed = regions_for(self.console_type)
        for n, r in enumerate(REGIONS):
            self.query_one(f"#rg-{n}", RadioButton).display = r in allowed
        if self.wii_region not in allowed:
            self.wii_region = ""
            for n in range(len(REGIONS)):
                self.query_one(f"#rg-{n}", RadioButton).value = False

    @on(Button.Pressed)
    def _pressed(self, ev: Button.Pressed) -> None:
        if ev.button.id == "ok" and self.ready:
            self.dismiss((self.console_type, self.wii_region, self.chosen_drive()))
        elif ev.button.id == "skip":
            self.dismiss(None)
