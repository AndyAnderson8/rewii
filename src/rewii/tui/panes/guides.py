"""Guides: step-by-step walkthroughs for the things done on the Wii itself.

Only walkthroughs live here; the actions (SysCheck, cIOS files, themes…) are in Wii System.
A guide's "Get the files" button puts what that guide needs on the drive.
"""
from __future__ import annotations

from typing import TYPE_CHECKING, Any, cast
from collections.abc import Callable

from textual import on, work
from textual.app import ComposeResult
from textual.containers import Horizontal, Vertical, VerticalScroll
from textual.widgets import Button, Label, ListItem, ListView, Markdown, Static

from ...core import guides as GD
from ..base import Pane

if TYPE_CHECKING:
    from .system import SystemPane


class GuidesPane(Pane):
    DEFAULT_CSS = """
    GuidesPane #glist { width: 46; height: 1fr; border: round $primary; margin-right: 2; }
    GuidesPane #gright { width: 1fr; height: 1fr; padding: 0 1; border: round $secondary; }
    GuidesPane #gview { height: 1fr; }
    GuidesPane #main { height: 1fr; }
    GuidesPane #prepbar { height: auto; margin-bottom: 1; }
    GuidesPane #prepbar Static { width: 1fr; color: $text-muted; padding-left: 1; }
    """

    def compose(self) -> ComposeResult:
        yield Label("Guides", classes="title")
        yield Static("Step-by-step help for the things you do on the Wii itself. ★ = do these first.",
                     classes="hint")
        with Horizontal(id="main"):
            yield ListView(*[ListItem(Label(("★ " if g.essential else "  ") + g.title), id=f"g-{g.id}")
                             for g in GD.GUIDES], id="glist")
            with Vertical(id="gright"):
                with Horizontal(id="prepbar", classes="toolbar"):
                    yield Button("Get the files", id="prepare", variant="primary")
                    yield Static("Puts what this guide needs on your drive.")
                with VerticalScroll(id="gview"):
                    yield Markdown("", id="md")
        self.current = GD.GUIDES[0]

    def on_mount(self) -> None:
        self._show(GD.GUIDES[0])

    def _show(self, g: GD.Guide) -> None:
        self.current = g
        body = f"# {g.title}\n\n*{g.summary}*\n\n{g.body}"
        if g.link:
            body += f"\n\nMore detail: {g.link}"
        ct = self.settings.console_type
        if ct and ct not in g.consoles:
            body = "> **Not for your console type** (see Settings).\n\n" + body
        self.query_one("#md", Markdown).update(body)
        self.query_one("#prepbar").display = bool(g.prepare)
        self.query_one("#prepare", Button).disabled = not g.prepare

    @on(ListView.Highlighted, "#glist")
    def _hl(self, ev: ListView.Highlighted) -> None:
        if ev.item and ev.item.id:
            self._show(GD.get(ev.item.id[2:]))

    def show_guide(self, gid: str) -> None:
        g = GD.get(gid)
        lv = self.query_one("#glist", ListView)
        lv.index = [x.id for x in GD.GUIDES].index(gid)
        self._show(g)

    def button_actions(self) -> dict[str, Callable[[], Any]]:
        return {"prepare": self.action_prepare}

    def focus_main(self) -> None:
        self.query_one("#glist", ListView).focus()

    @work(exclusive=True, group="guide")
    async def action_prepare(self) -> None:
        g = self.current
        if not g.prepare or self.need_drive() is None:
            return
        # the download/install steps are shared with the Wii System section's buttons
        system = cast("SystemPane", self.rapp.pane("system"))
        await system.prepare_for_guide(g)
