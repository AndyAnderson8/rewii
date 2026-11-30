"""Choosing which recommended apps to put on the drive - shared by Drive's "Set up"
and Homebrew's "Recommended apps…"."""
from __future__ import annotations

from typing import Optional

from ...core import osc
from ...core.console import console_label
from ..base import Pane

CONSOLE_WHY = ("ReWii needs to know which console you have to pick the right cIOS installer "
               "(the wrong one can brick it).")


async def choose_apps(pane: Pane, title: str, intro: str, yes: str) -> Optional[list[str]]:
    """Ask for the console type if it isn't known, then let the user tick apps from the
    recommended list (essential ones start ticked). Returns the ticked slugs, or None."""
    if not await pane.ensure_console(CONSOLE_WHY):
        return None
    ct = pane.settings.console_type
    kit = osc.starter_kit(ct, "all")
    width = max(len(x.title) for x in kit) + 2
    items = [(x.slug, f"{x.title:<{width}}{x.why}",
              ("Essential" + (" - without it the drive can't play games." if x.required else ".")
               if x.essential else "Optional extra."), x.essential)
             for x in kit]
    body = f"{intro}\nFor: {console_label(ct)} (change in Settings)."
    while True:
        picked = await pane.checklist(title, body, items, yes=yes)
        if picked is None:
            return None
        left_out = [x.title for x in kit if x.required and x.slug not in picked]
        if not left_out or await pane.confirm(
                "Leave out an essential app?",
                f"Without {', '.join(left_out)} the drive can't play games. Leave it out anyway?",
                yes="Leave it out", no="Go back"):
            return picked
