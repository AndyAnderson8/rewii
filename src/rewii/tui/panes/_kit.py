"""Choosing which apps to put on the drive (Drive → Use drive / the drive check's
"Install apps…")."""

from __future__ import annotations

from typing import Optional

from rich.text import Text

from ...core import osc
from ...core.console import console_label
from ...core.layout import DriveLayout
from ..base import Pane

#: The heading over the apps a ReWii drive is set up with (Homebrew uses it too)
CORE_GROUP = "Core apps"

CONSOLE_WHY = (
    "ReWii needs to know which console you have to install only apps that run on it "
    "(and to check that WADs are safe for it)."
)


def _on_drive(layout: DriveLayout) -> dict[str, str]:
    """Folder name (lower case) -> version, for the working apps on the drive."""
    try:
        return {i.folder.lower(): i.version for i in osc.installed_apps(layout) if i.bootable}
    except OSError:
        return {}


async def choose_apps(pane: Pane, layout: DriveLayout, title: str, intro: str, yes: str) -> Optional[list[str]]:
    """Ask for the console type if it isn't known, then let the user tick apps from ReWii's
    list. Core apps are listed first, under their own heading, and start ticked when missing;
    each row says whether the app is already on the drive. Returns the ticked slugs, or None."""
    if not await pane.ensure_console(CONSOLE_WHY):
        return None
    ct = pane.settings.console_type
    kit = osc.starter_kit("all")
    have = await pane.bg("Looking at the drive", lambda: _on_drive(layout))
    have = have or {}
    items = []
    for x in kit:
        on = x.folder.lower() in have
        status = (
            Text(f"on the drive {have[x.folder.lower()]}".strip(), style="green")
            if on
            else Text("missing", style="yellow")
            if x.essential
            else Text("-", style="dim")
        )
        why = (
            x.why
            + ". "
            + (
                "The drive can't play games without it."
                if x.required
                else "Part of the ReWii setup."
                if x.essential
                else "Optional."
            )
        )
        # tick what's missing from the core set; what's there already is updated only if ticked
        items.append((x.slug, [x.title, Text(x.why), status], why, x.essential and not on))
    body = f"{intro}\nFor: {console_label(ct)} (change in Settings)."
    groups = {x.slug: CORE_GROUP if x.essential else "Optional apps" for x in kit}
    while True:
        picked = await pane.checklist(
            title, body, items, yes=yes, columns=("App", "What it's for", "Status"), groups=groups
        )
        if picked is None:
            return None
        left_out = [x.title for x in kit if x.required and x.slug not in picked and x.folder.lower() not in have]
        if not left_out or await pane.confirm(
            "Leave out a core app?",
            f"Without {', '.join(left_out)} the drive can't play games. Leave it out anyway?",
            yes="Leave it out",
            no="Go back",
        ):
            return picked
