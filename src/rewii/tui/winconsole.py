"""Windows: ReWii's icon on its console window.

In a classic console window (Windows 10, or ReWii started from cmd) ReWii can give the
window its own icon. In Windows Terminal it can't - the window, tab and taskbar button
belong to Terminal - and ReWii runs there as it is.
"""

from __future__ import annotations

from typing import Optional

CLASSIC_CONSOLE_CLASS = "ConsoleWindowClass"  # the window class of the classic console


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


def set_console_icon() -> str:
    """Give this program's console window ReWii's icon (title bar, Alt+Tab, taskbar) and the
    title "ReWii". Returns what happened, for the log.

    Two things matter here: the handles are 64-bit on 64-bit Windows (ctypes' default
    32-bit int would cut them), and the icon is loaded at the sizes Windows asks for (16 px
    for the title bar, 32 px and up for the taskbar) from ReWii's own .exe. The classic
    console window takes WM_SETICON (checked on Windows: title bar and taskbar both
    change), so the undocumented SetConsoleIcon isn't needed."""
    import ctypes
    from ctypes import wintypes

    k32, u32 = ctypes.windll.kernel32, ctypes.windll.user32  # type: ignore[attr-defined]
    k32.GetConsoleWindow.restype = wintypes.HWND
    k32.GetModuleHandleW.restype = wintypes.HMODULE
    k32.GetModuleHandleW.argtypes = [wintypes.LPCWSTR]
    u32.LoadImageW.restype = wintypes.HANDLE
    u32.LoadImageW.argtypes = [
        wintypes.HINSTANCE,
        ctypes.c_void_p,
        wintypes.UINT,
        ctypes.c_int,
        ctypes.c_int,
        wintypes.UINT,
    ]
    u32.SendMessageW.restype = ctypes.c_ssize_t
    u32.SendMessageW.argtypes = [wintypes.HWND, wintypes.UINT, ctypes.c_size_t, ctypes.c_ssize_t]
    u32.GetSystemMetrics.argtypes = [ctypes.c_int]
    k32.SetConsoleTitleW("ReWii")
    hwnd = k32.GetConsoleWindow()
    if not hwnd:
        return "no console window"
    exe = k32.GetModuleHandleW(None)
    image_icon, icon_id = 1, ctypes.c_void_p(1)  # IMAGE_ICON; PyInstaller's icon is resource 1
    small = u32.LoadImageW(exe, icon_id, image_icon, u32.GetSystemMetrics(49), u32.GetSystemMetrics(50), 0)
    big = u32.LoadImageW(exe, icon_id, image_icon, u32.GetSystemMetrics(11), u32.GetSystemMetrics(12), 0)
    if not small and not big:
        return f"no icon resource in the exe (error {k32.GetLastError()})"
    wm_seticon = 0x0080
    u32.SendMessageW(hwnd, wm_seticon, 0, small or big)  # ICON_SMALL: title bar
    u32.SendMessageW(hwnd, wm_seticon, 1, big or small)  # ICON_BIG: Alt+Tab, taskbar
    return f"WM_SETICON on a {console_window_class() or '?'} window"
