"""Windows: give ReWii a window of its own, so its icon shows.

On Windows 11 a double-clicked console program opens in Windows Terminal by default.
That window - and its taskbar button and icon - belong to Terminal; nothing running
inside it can change them. In the classic console window ReWii can set its own icon
(see ``app._brand_window``). So when ReWii was double-clicked (started by Explorer) and
finds itself in Terminal, it starts itself again in a classic console window and quits.

Started from a terminal on purpose (``rewii`` typed in PowerShell, Terminal or cmd), it
stays where it is. ``REWII_OWN_WINDOW`` marks the relaunched copy, so it can never loop:
if Windows hands even that copy to Terminal, it simply runs there.
"""
from __future__ import annotations

import os
import subprocess
import sys
from collections.abc import Mapping, Sequence
from typing import Optional

RELAUNCHED = "REWII_OWN_WINDOW"
CLASSIC_CONSOLE_CLASS = "ConsoleWindowClass"      # the window class of the classic console


def console_window_class() -> Optional[str]:
    """The window class of this program's console window ("ConsoleWindowClass" for the
    classic console, something else - a pseudo window - in Windows Terminal), or None."""
    try:
        import ctypes
        hwnd = ctypes.windll.kernel32.GetConsoleWindow()  # type: ignore[attr-defined]
        if not hwnd:
            return None
        buf = ctypes.create_unicode_buffer(256)
        n = ctypes.windll.user32.GetClassNameW(hwnd, buf, 256)  # type: ignore[attr-defined]
        return buf.value if n else None
    except Exception:  # noqa: BLE001 - only decides about cosmetics
        return None


def started_by_explorer() -> bool:
    """True when the parent process is Explorer, i.e. ReWii was double-clicked."""
    try:
        import psutil
        parent = psutil.Process().parent()
        return parent is not None and parent.name().lower() == "explorer.exe"
    except Exception:  # noqa: BLE001
        return False


def should_move(platform: str, frozen: bool, window_class: Optional[str], from_explorer: bool,
                env: Mapping[str, str]) -> bool:
    """Whether to restart in a classic console window (see the module docstring)."""
    return (platform == "win32" and frozen and from_explorer and RELAUNCHED not in env
            and window_class is not None and window_class != CLASSIC_CONSOLE_CLASS)


def relaunch_command(exe: str, args: Sequence[str], system_root: str) -> list[str]:
    """``conhost.exe <ReWii> <args>``: the classic console host, by its full path (a bare
    name would also be looked for in the current folder)."""
    return [os.path.join(system_root, "System32", "conhost.exe"), exe, *args]


def move_to_own_window() -> bool:
    """Restart ReWii in a classic console window when that's needed. True if it was
    restarted there (the caller then quits); False to carry on here."""
    if not should_move(sys.platform, bool(getattr(sys, "frozen", False)), console_window_class(),
                       started_by_explorer(), os.environ):
        return False
    cmd = relaunch_command(sys.executable, sys.argv[1:], os.environ.get("SystemRoot", r"C:\Windows"))
    try:
        detached = getattr(subprocess, "DETACHED_PROCESS", 0x8) | getattr(subprocess, "CREATE_NEW_PROCESS_GROUP", 0x200)
        subprocess.Popen(cmd, env={**os.environ, RELAUNCHED: "1"}, creationflags=detached, close_fds=True)
    except OSError:
        return False             # no classic console here: just run in Terminal
    return True
