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


def _note(text: str) -> None:
    """Write to ReWii's log before logging is set up (this runs first thing)."""
    try:
        from ..core import config
        with open(config.config_dir() / "rewii.log", "a", encoding="utf-8") as f:
            f.write(f"window: {text}\n")
    except OSError:
        pass


def console_window_class() -> Optional[str]:
    """The window class of this program's console window ("ConsoleWindowClass" for the
    classic console, something else - a pseudo window - in Windows Terminal), or None."""
    try:
        import ctypes
        from ctypes import wintypes
        k32 = ctypes.windll.kernel32  # type: ignore[attr-defined]
        k32.GetConsoleWindow.restype = wintypes.HWND
        hwnd = k32.GetConsoleWindow()
        if not hwnd:
            return None
        buf = ctypes.create_unicode_buffer(256)
        u32 = ctypes.windll.user32  # type: ignore[attr-defined]
        u32.GetClassNameW.argtypes = [wintypes.HWND, wintypes.LPWSTR, ctypes.c_int]
        n = u32.GetClassNameW(hwnd, buf, 256)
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
    if sys.platform != "win32":
        return False
    cls, explorer = console_window_class(), started_by_explorer()
    _note(f"console window {cls!r}, started by Explorer: {explorer}, relaunched: {RELAUNCHED in os.environ}")
    if not should_move(sys.platform, bool(getattr(sys, "frozen", False)), cls, explorer, os.environ):
        return False
    cmd = relaunch_command(sys.executable, sys.argv[1:], os.environ.get("SystemRoot", r"C:\Windows"))
    try:
        detached = getattr(subprocess, "DETACHED_PROCESS", 0x8) | getattr(subprocess, "CREATE_NEW_PROCESS_GROUP", 0x200)
        subprocess.Popen(cmd, env={**os.environ, RELAUNCHED: "1"}, creationflags=detached, close_fds=True)
    except OSError as e:
        _note(f"couldn't open a console window of its own ({e}); staying here")
        return False             # no classic console here: just run in Terminal
    _note("re-opened in a console window of its own")
    return True


def set_console_icon() -> str:
    """Give this program's console window ReWii's icon (title bar, Alt+Tab, taskbar) and the
    title "ReWii". Returns what happened, for the log.

    Three things matter here: the handles are 64-bit on 64-bit Windows (ctypes' default
    32-bit int would cut them), the icon is loaded at the sizes Windows asks for (16 px for
    the title bar, 32 px and up for the taskbar) from ReWii's own .exe, and the console's
    own SetConsoleIcon is used as well as WM_SETICON - a console window belongs to the
    console host, which may ignore the message."""
    import ctypes
    from ctypes import wintypes
    k32, u32 = ctypes.windll.kernel32, ctypes.windll.user32  # type: ignore[attr-defined]
    k32.GetConsoleWindow.restype = wintypes.HWND
    k32.GetModuleHandleW.restype = wintypes.HMODULE
    k32.GetModuleHandleW.argtypes = [wintypes.LPCWSTR]
    u32.LoadImageW.restype = wintypes.HANDLE
    u32.LoadImageW.argtypes = [wintypes.HINSTANCE, ctypes.c_void_p, wintypes.UINT, ctypes.c_int, ctypes.c_int,
                               wintypes.UINT]
    u32.SendMessageW.restype = ctypes.c_ssize_t
    u32.SendMessageW.argtypes = [wintypes.HWND, wintypes.UINT, ctypes.c_size_t, ctypes.c_ssize_t]
    u32.GetSystemMetrics.argtypes = [ctypes.c_int]
    k32.SetConsoleTitleW("ReWii")
    hwnd = k32.GetConsoleWindow()
    if not hwnd:
        return "no console window"
    exe = k32.GetModuleHandleW(None)
    image_icon, icon_id = 1, ctypes.c_void_p(1)               # IMAGE_ICON; PyInstaller's icon is resource 1
    small = u32.LoadImageW(exe, icon_id, image_icon, u32.GetSystemMetrics(49), u32.GetSystemMetrics(50), 0)
    big = u32.LoadImageW(exe, icon_id, image_icon, u32.GetSystemMetrics(11), u32.GetSystemMetrics(12), 0)
    if not small and not big:
        return f"no icon resource in the exe (error {k32.GetLastError()})"
    wm_seticon = 0x0080
    u32.SendMessageW(hwnd, wm_seticon, 0, small or big)      # ICON_SMALL: title bar
    u32.SendMessageW(hwnd, wm_seticon, 1, big or small)      # ICON_BIG: Alt+Tab, taskbar
    used = "WM_SETICON"
    set_icon = getattr(k32, "SetConsoleIcon", None)          # long-standing, if undocumented
    if set_icon is not None:
        set_icon.argtypes = [wintypes.HICON]
        set_icon.restype = wintypes.BOOL
        if set_icon(small or big):
            used += " + SetConsoleIcon"
    return f"{used} on a {console_window_class() or '?'} window"
