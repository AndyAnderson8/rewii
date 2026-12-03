"""Setting a drive up for the Wii, in one call - used by the app's Drive section and
``rewii setup``.

"Set up" = make ReWii's folders, record that in the drive's manifest, install the
apps the user picked from the starter kit (:data:`rewii.core.osc.STARTER_KIT`;
the essential ones by default), put ReWii Sync and its channel on the drive
(:mod:`rewii.core.syncapp`), and point USB Loader GX at ReWii's layout.
"""

from __future__ import annotations

import time
from collections.abc import Iterable
from dataclasses import dataclass

from . import osc, syncapp
from .config import Settings
from .fileops import explain_os_error
from .layout import DriveLayout
from .progress import Cancelled, CancelToken, ProgressFn

NEXT_STEPS = "Next, add your games with Games → Add games."


@dataclass
class SetupReport:
    """What :func:`setup_drive` did."""

    kit: osc.StarterKitReport
    online_note: str = ""  # why the loader's online server wasn't set ("" = it was, or n/a)
    sync_note: str = ""  # what happened to ReWii Sync ("" = it was already there)
    sync_ok: bool = True  # Sync and its channel are on the drive

    def lines(self) -> tuple[list[str], bool]:
        """Plain-language lines for the user and whether anything went wrong."""
        lines, bad = osc.kit_lines(self.kit)
        bad = bad or not self.sync_ok
        if self.sync_note:
            lines.append(self.sync_note)
        if self.online_note:
            lines.append(self.online_note)
        lines.append(NEXT_STEPS)
        return lines, bad


def setup_drive(
    layout: DriveLayout,
    settings: Settings,
    progress: ProgressFn | None = None,
    cancel: CancelToken | None = None,
    which: str | Iterable[str] = "essential",
) -> SetupReport:
    """Set the drive up (see the module docstring). Raises ``DriveNotConnected`` if the
    drive isn't there; a failing app or loader setting is reported, not raised."""
    layout.ensure_dirs()
    from .. import __version__

    layout.write_manifest(
        {"created_by": "ReWii", "set_up_with": f"ReWii {__version__}", "updated": time.strftime("%Y-%m-%d %H:%M")}
    )
    kit = osc.install_starter_kit(layout, settings.console_type, which, progress, cancel)
    if cancel is not None:
        cancel.check()
    # (a copy of ReWii run from source may not have built Sync: then there's nothing to put)
    sync_ok, sync_note = syncapp.put_on_drive(layout) if syncapp.bundled() is not None else (True, "")
    note = ""
    try:
        from .online import apply_loader_defaults

        if layout.gx_config.parent.exists():
            apply_loader_defaults(layout, settings.online_server or "wiimmfi")
    except Cancelled:
        raise
    except Exception as e:  # noqa: BLE001 - reported; the apps are installed anyway
        note = f"USB Loader GX's settings weren't set: {explain_os_error(e, layout.root)}"
    return SetupReport(kit, note, sync_note, sync_ok)
