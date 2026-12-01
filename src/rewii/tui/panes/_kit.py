"""Choosing which apps to put on the drive (Drive → Use drive / the drive check's
"Install apps…")."""
from __future__ import annotations

from typing import Optional

from rich.text import Text

from ...core import osc
from ...core.console import console_label
from ...core.layout import DriveLayout
from ..base import Pane
from ..widgets import CORE_STYLE, core_legend

CONSOLE_WHY = ("ReWii needs to know which console you have to pick the right cIOS installer "
               "(the wrong one can brick it).")


def _on_drive(layout: DriveLayout) -> dict[str, str]:
    """Folder name (lower case) -> version, for the working apps on the drive."""
    try:
        return {i.folder.lower(): i.version for i in osc.installed_apps(layout) if i.bootable}
    except OSError:
        return {}


async def choose_apps(pane: Pane, layout: DriveLayout, title: str, intro: str, yes: str) -> Optional[list[str]]:
    """Ask for the console type if it isn't known, then let the user tick apps from ReWii's
    list. Core apps are coloured (with a legend) and start ticked when they're missing;
    each row says whether the app is already on the drive. Returns the ticked slugs, or None."""
    if not await pane.ensure_console(CONSOLE_WHY):
        return None
    ct = pane.settings.console_type
    kit = osc.starter_kit(ct, "all")
    have = await pane.bg("Looking at the drive", lambda: _on_drive(layout))
    have = have or {}
    items = []
    for x in kit:
        on = x.folder.lower() in have
        style = CORE_STYLE if x.essential else ""
        status = (Text(f"on the drive {have[x.folder.lower()]}".strip(), style="green") if on
                  else Text("missing", style="yellow") if x.essential else Text("-", style="dim"))
        why = (x.why + ". " + ("The drive can't play games without it." if x.required else
                               "Part of the ReWii setup." if x.essential else "Optional."))
        # tick what's missing from the core set; what's there already is updated only if ticked
        items.append((x.slug, [Text(x.title, style=style), Text(x.why), status], why, x.essential and not on))
    body = f"{intro}\nFor: {console_label(ct)} (change in Settings)."
    legend = core_legend("the apps a ReWii drive uses. Missing ones are ticked; untick any you don't want.")
    while True:
        picked = await pane.checklist(title, body, items, yes=yes, columns=("App", "What it's for", "Status"),
                                      legend=legend)
        if picked is None:
            return None
        left_out = [x.title for x in kit if x.required and x.slug not in picked and x.folder.lower() not in have]
        if not left_out or await pane.confirm(
                "Leave out a core app?",
                f"Without {', '.join(left_out)} the drive can't play games. Leave it out anyway?",
                yes="Leave it out", no="Go back"):
            return picked
