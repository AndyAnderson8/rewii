"""The first-start dialog: which Wii it is, and which drive is its USB drive."""
from __future__ import annotations

from typing import Optional

from textual import on, work
from textual.app import ComposeResult
from textual.containers import Horizontal, Vertical
from textual.widgets import Button, Label, OptionList, RadioButton, RadioSet, Static
from textual.widgets.option_list import Option

from ...core import drives as DR
from ...core.console import CONSOLE_CHOICE_LABELS, CONSOLE_TYPES
from ..widgets import Dialog, human_size

HINTS = {"wii": "the usual one, white or black",
         "family": "stands sideways, no GameCube ports",
         "mini": "small and red, no SD card slot",
         "vwii": "the Wii mode of a Wii U"}


def drive_line(d: DR.Drive) -> str:
    where = d.mount_point or "(not opened)"
    what = " · ".join(x for x in (d.model or d.label, human_size(d.size) if d.size else "", d.filesystem) if x)
    return f"{where}  {what}"


class Welcome(Dialog[tuple[str, Optional[DR.Drive]]]):
    """Returns ``(console type, drive or None)``, or None for Skip/Escape."""

    DEFAULT_CSS = """
    Welcome { align: center middle; }
    Welcome > Vertical { width: 72; max-width: 95%; height: auto; max-height: 95%; border: thick $primary;
                         background: $surface; padding: 1 2; }
    Welcome .q { text-style: bold; margin-top: 1; }
    Welcome RadioSet { width: 1fr; border: none; padding: 0; }
    Welcome OptionList { height: auto; max-height: 8; border: none; padding: 0; }
    Welcome #nodrive { color: $text-muted; }
    Welcome Horizontal { height: auto; align-horizontal: right; margin-top: 1; }
    Welcome Horizontal Button { margin-left: 1; }
    """

    def __init__(self, console_type: str = "") -> None:
        super().__init__()
        self.console_type = console_type if console_type in CONSOLE_TYPES else ""
        self.drives: list[DR.Drive] = []

    def compose(self) -> ComposeResult:
        with Vertical():
            yield Label("[b]Welcome to ReWii[/b]")
            yield Label("Which Wii is it?", classes="q")
            with RadioSet(id="console"):
                for c in CONSOLE_TYPES:
                    yield RadioButton(f"{CONSOLE_CHOICE_LABELS[c]}  [dim]{HINTS.get(c, '')}[/dim]",
                                      value=c == self.console_type, id=f"ct-{c}")
            yield Label("Which drive is its USB drive?", classes="q")
            yield OptionList(id="drives")
            yield Static("Plug it in. It shows up here.", id="nodrive")
            with Horizontal():
                yield Button("Skip", id="skip")
                yield Button("Continue", id="ok", variant="primary", disabled=not self.console_type)

    def on_mount(self) -> None:
        self.query_one("#drives", OptionList).display = False
        self._scan()
        self.set_interval(3, self._scan)           # drives plugged in while it's open show up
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
        if [d.id for d in ds] == [d.id for d in self.drives] and [drive_line(d) for d in ds] == \
                [drive_line(d) for d in self.drives]:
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

    @on(RadioSet.Changed, "#console")
    def _console_picked(self, ev: RadioSet.Changed) -> None:
        self.console_type = (ev.pressed.id or "")[3:]
        self.query_one("#ok", Button).disabled = not self.console_type

    @on(Button.Pressed)
    def _pressed(self, ev: Button.Pressed) -> None:
        if ev.button.id == "ok" and self.console_type:
            self.dismiss((self.console_type, self.chosen_drive()))
        elif ev.button.id == "skip":
            self.dismiss(None)
