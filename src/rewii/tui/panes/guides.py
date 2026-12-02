"""Guides: step-by-step walkthroughs for the things done on the Wii itself.
A guide's "Install" banner puts what that guide needs on the drive."""

from __future__ import annotations

from typing import Any
from collections.abc import Callable

from textual import on
from textual.app import ComposeResult
from textual.containers import Horizontal, Vertical, VerticalScroll
from textual.widgets import Button, Label, ListItem, ListView, Markdown, Static

from ...core import guides as GD
from ..base import Pane, action
from .. import glyphs


class GuidesPane(Pane):
    DEFAULT_CSS = """
    GuidesPane #glist { width: 46; height: 1fr; border: round $primary; margin-right: 2; }
    GuidesPane #gright { width: 1fr; height: 1fr; padding: 0 1; border: round $secondary; }
    GuidesPane #gview { height: 1fr; }
    GuidesPane #main { height: 1fr; }
    /* what the guide needs on the drive: a banner above the steps, not a loose button */
    GuidesPane #prepbar { height: auto; margin-bottom: 1; padding: 0 1; border: round $accent;
                          background: $accent 10%; }
    GuidesPane #prepbar #preptext { width: 1fr; margin-bottom: 1; }
    """

    def __init__(self, **kw: Any) -> None:
        super().__init__(**kw)
        self.current = GD.GUIDES[0]

    def compose(self) -> ComposeResult:
        yield Label("Guides", classes="title")
        yield Static("Step-by-step help for the things you do on the Wii itself.", classes="hint")
        with Horizontal(id="main"):
            yield ListView(
                *[
                    ListItem(Label((f"{glyphs.STAR} " if g.essential else "  ") + g.title), id=f"g-{g.id}")
                    for g in GD.GUIDES
                ],
                id="glist",
            )
            with Vertical(id="gright"):
                with Vertical(id="prepbar"):
                    yield Static("", id="preptext")
                    yield Button("Install", id="prepare", variant="primary")
                with VerticalScroll(id="gview"):
                    yield Markdown("", id="md")

    def on_mount(self) -> None:
        self._show(GD.GUIDES[0])

    def _show(self, g: GD.Guide) -> None:
        self.current = g
        body = f"# {g.title}\n\n*{g.summary}*\n\n{g.body}"
        if g.link:
            body += f"\n\nMore detail: {g.link}"
        self.query_one("#md", Markdown).update(body)
        from ._prepare import PREPARE_APPS

        apps = " and ".join(PREPARE_APPS.get(g.prepare, []))
        self.query_one("#prepbar").display = bool(apps)
        self.query_one("#prepare", Button).disabled = not apps
        if apps:
            self.query_one("#preptext", Static).update(f"This guide needs [b]{apps}[/b] on your USB drive.")
            self.query_one("#prepare", Button).label = f"Install {apps}"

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

    @action("guide")
    async def action_prepare(self) -> None:
        g = self.current
        if not g.prepare or self.need_drive() is None:
            return
        from ._prepare import prepare_for_guide

        await prepare_for_guide(self, g)
