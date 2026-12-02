"""What a guide's "Get the files" button does: put the apps that guide's steps on the
Wii need onto the drive."""
from __future__ import annotations

from ...core import guides as GD
from ..base import FAILED, Pane

#: guide.prepare -> Open Shop Channel apps to install
PREPARE_APPS: dict[str, list[str]] = {
    "cleanrip": ["CleanRip"],
}


async def install_apps(pane: Pane, slugs: list[str]) -> bool:
    """Install apps from the shop onto the drive. True only if every one is there afterwards."""
    from ...core import osc
    lay = pane.need_drive()
    if lay is None:
        return False
    plat = pane.settings.console_type
    rep = await pane.job("Installing apps", lambda p, c: osc.install_starter_kit(lay, plat, slugs, p, c),
                         quiet=True)
    if rep is FAILED:
        return False
    lines, bad = osc.kit_lines(rep)
    if bad or rep.unsupported:
        await pane.message("Some apps weren't installed", "\n\n".join(lines), error=True)
        return False
    return True


async def prepare_for_guide(pane: Pane, g: GD.Guide) -> None:
    if not g.prepare or pane.need_drive() is None:
        return
    if await install_apps(pane, PREPARE_APPS.get(g.prepare, [])):
        await pane.message("Ready", f"The files for “{g.title}” are on the drive. Follow the steps on the Wii.")
