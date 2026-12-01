"""Setting a drive up for the Wii, in one call - used by the app's Drive section and
``rewii setup``.

"Set up" = make ReWii's folders, record that in the drive's manifest, install the
apps the user picked from the starter kit (:data:`rewii.core.osc.STARTER_KIT`;
the essential ones by default), put the files the d2x cIOS installer needs next to
it, and point USB Loader GX at ReWii's layout.
"""
from __future__ import annotations

import time
from collections.abc import Iterable
from dataclasses import dataclass

from . import osc
from .config import Settings
from .fileops import explain_os_error
from .layout import DriveLayout
from .progress import Cancelled, CancelToken, ProgressFn

NEXT_STEPS = ("Next: on the Wii, install the d2x cIOS (Guides → Install the d2x cIOS), then "
              "add your games.")
CIOS_SLUGS = {"d2x-cios-installer", "d2x-cios-installer-vwii"}


@dataclass
class SetupReport:
    """What :func:`setup_drive` did."""
    kit: osc.StarterKitReport
    online_note: str = ""         # why the loader's online server wasn't set ("" = it was, or n/a)
    cios_note: str = ""           # why the cIOS files aren't on the drive ("" = they are, or n/a)

    def lines(self) -> tuple[list[str], bool]:
        """Plain-language lines for the user and whether anything went wrong."""
        lines, bad = osc.kit_lines(self.kit)
        if self.online_note:
            lines.append(self.online_note)
        if self.cios_note:
            lines.append(self.cios_note)
        lines.append(NEXT_STEPS)
        return lines, bad


def planned_apps(settings: Settings, which: str | Iterable[str] = "essential") -> list[osc.StarterItem]:
    """The apps :func:`setup_drive` will install for the console in ``settings``
    (``which``: "essential", "all" or app slugs, as for :func:`osc.starter_kit`)."""
    return osc.starter_kit(settings.console_type, which)


def setup_drive(layout: DriveLayout, settings: Settings, progress: ProgressFn | None = None,
                cancel: CancelToken | None = None,
                which: str | Iterable[str] = "essential") -> SetupReport:
    """Set the drive up (see the module docstring). Raises ``DriveNotConnected`` if the
    drive isn't there; a failing app or loader setting is reported, not raised."""
    layout.ensure_dirs()
    from .. import __version__
    layout.write_manifest({"created_by": "ReWii", "set_up_with": f"ReWii {__version__}",
                           "updated": time.strftime("%Y-%m-%d %H:%M")})
    kit = osc.install_starter_kit(layout, settings.console_type, which, progress, cancel)
    note = ""
    try:
        from .online import apply_loader_defaults
        if layout.gx_config.parent.exists():
            apply_loader_defaults(layout, settings.online_server or "wiimmfi")
    except Cancelled:
        raise
    except Exception as e:  # noqa: BLE001 - reported; the apps are installed anyway
        note = f"USB Loader GX's settings weren't set: {explain_os_error(e, layout.root)}"
    cios_note = ""
    picked = {i.slug for i in planned_apps(settings, which)}
    wants_cios = settings.console_type == "mini" or bool(CIOS_SLUGS & picked)
    if wants_cios:
        try:
            prepare_cios(layout, settings, progress, cancel)
        except Cancelled:
            raise
        except Exception as e:  # noqa: BLE001 - reported; the rest of the set-up stands
            cios_note = ("The files the cIOS installer needs couldn't be downloaded "
                         f"({explain_os_error(e, layout.root)}). Try again later from Guides → "
                         "Install the d2x cIOS → Get the files.")
    return SetupReport(kit, note, cios_note)


def prepare_cios(layout: DriveLayout, settings: Settings, progress: ProgressFn | None = None,
                 cancel: CancelToken | None = None) -> None:
    """Put what installing the d2x cIOS needs on the drive: the base IOS files from
    Nintendo's servers (Wii, Family Edition, Wii U), or the d2xl installer (Wii mini)."""
    if settings.console_type == "mini":
        from .sysfiles import stage_d2xl_mini
        stage_d2xl_mini(layout, progress, cancel)
    else:
        from .nus import prepare_cios_files
        prepare_cios_files(layout, settings, progress, cancel)
