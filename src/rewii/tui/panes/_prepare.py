"""What a guide's "Get the files" button does: put the apps (and files) that guide's
steps on the Wii need onto the drive."""
from __future__ import annotations

from ...core import guides as GD
from ..base import FAILED, Pane, kit_lines

#: guide.prepare -> Open Shop Channel apps to install
PREPARE_APPS: dict[str, list[str]] = {
    "cleanrip": ["CleanRip"],
}
#: guides whose files are more than an app from the shop
PREPARE_SPECIAL = {"cios"}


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
    lines, bad = kit_lines(rep)
    if bad or rep.unsupported:
        await pane.message("Some apps weren't installed", "\n\n".join(lines), error=True)
        return False
    return True


async def prepare_cios(pane: Pane) -> bool:
    """The d2x cIOS installer app and the files it needs (the d2xl installer on a Wii mini)."""
    from ...core import setup
    lay = pane.need_drive()
    if lay is None or not await pane.ensure_console("The cIOS files differ per console."):
        return False
    s = pane.settings
    if s.console_type != "mini":
        slug = "d2x-cios-installer-vwii" if s.console_type == "vwii" else "d2x-cios-installer"
        if not await install_apps(pane, [slug]):
            return False
    res = await pane.job("Getting the cIOS files", lambda p, c: setup.prepare_cios(lay, s, p, c))
    return res is not FAILED


async def prepare_for_guide(pane: Pane, g: GD.Guide) -> None:
    if not g.prepare or pane.need_drive() is None:
        return
    if g.prepare == "cios":
        ok = await prepare_cios(pane)
    else:
        ok = await install_apps(pane, PREPARE_APPS.get(g.prepare, []))
    if ok:
        await pane.message("Ready", f"The files for “{g.title}” are on the drive. Follow the steps on the Wii.")
