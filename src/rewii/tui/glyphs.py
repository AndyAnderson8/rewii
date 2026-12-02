"""Symbols the app draws, and a fallback for the classic Windows console.

ReWii opens in the classic console window when double-clicked on Windows (see
``winconsole``). Its font, Consolas, has the box-drawing characters but none of the
partial blocks (▔ ▁ ▊ ▎) Textual draws focus borders and scrollbar ends with, nor
symbols like ★ ✓ ⚠ - the console shows those as boxes with "?" in them (it never falls
back to another font). There, plain stand-ins that Consolas has are used instead;
everywhere else the nicer symbols stay.
"""
from __future__ import annotations

import sys
from functools import lru_cache


@lru_cache(maxsize=1)
def limited_font() -> bool:
    """Is this the classic Windows console (whose font lacks many symbols)?"""
    if sys.platform != "win32":
        return False
    from .winconsole import CLASSIC_CONSOLE_CLASS, console_window_class
    return console_window_class() == CLASSIC_CONSOLE_CLASS


def pick(fancy: str, plain: str) -> str:
    return plain if limited_font() else fancy


CHECK = pick("✓", "x")          # a ticked box: [✓]
STAR = pick("★", "*")           # an essential guide
WARN = pick("⚠ ", "")           # before "damaged" (the row is yellow as well)
EDIT = pick("✎", "*")           # a cheat that needs a value typed in
OK = pick("✔", "√")
ERROR = pick("✖", "×")
UP = pick("⬆", "↑")
DOWN = pick("⬇", "↓")
FOLDER = pick("📁", "►")
APP_ICON = pick("⭘", "○")       # the header's corner icon

#: Textual's border styles drawn with partial blocks -> box-drawing look-alikes
_SAFE_BORDERS = {
    "tall": "round", "panel": "round", "wide": "round", "tab": "round", "hkey": "round",
    "vkey": "round", "inner": "round", "outer": "round",
}


def adapt_textual() -> None:
    """In the classic console, make Textual draw only what Consolas has: borders that use
    partial blocks become rounded boxes, and scrollbar ends whole cells."""
    if not limited_font():
        return
    from textual import _border
    from textual.scrollbar import ScrollBarRender
    for name, like in _SAFE_BORDERS.items():
        _border.BORDER_CHARS[name] = _border.BORDER_CHARS[like]  # type: ignore[index]
        _border.BORDER_LOCATIONS[name] = _border.BORDER_LOCATIONS[like]  # type: ignore[index]
    ScrollBarRender.VERTICAL_BARS = [" "] * 8
    ScrollBarRender.HORIZONTAL_BARS = [" "] * 8
