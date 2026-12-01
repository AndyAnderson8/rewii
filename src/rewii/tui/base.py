"""Base class for the app's sections ("panes") and shared async helpers."""
from __future__ import annotations

import asyncio
import logging
import traceback
from pathlib import Path
from typing import TYPE_CHECKING, Any, Optional
from collections.abc import Callable, Sequence

from textual import on
from textual.containers import Vertical
from textual.css.query import NoMatches
from textual.widgets import Button, DataTable

from ..core.config import Settings
from ..core.fileops import explain_os_error
from ..core.findings import Severity
from ..core.layout import DriveLayout
from ..core.progress import Cancelled
from .widgets import (Checklist, Choice, Confirm, JobFailed, Message, Options, PickPath, Prompt,
                      cursor_key)

if TYPE_CHECKING:
    from .app import ReWiiApp

log = logging.getLogger("rewii")


#: The one severity -> icon mapping (drive health, SysCheck report, WAD risks).
SEVERITY_ICON = {Severity.ERROR: "✖", Severity.WARNING: "!", Severity.INFO: "i"}


def severity_icon(severity: object) -> str:
    try:
        return SEVERITY_ICON[Severity(severity)]        # type: ignore[arg-type]
    except ValueError:
        return "?"


class _Failed:
    """What :meth:`Pane.job` / :meth:`Pane.bg` return when the work failed or was
    cancelled (the user has already been told). Falsy, and distinct from a
    ``None`` result, which is a normal return value."""

    def __bool__(self) -> bool:
        return False

    def __repr__(self) -> str:
        return "FAILED"


FAILED: Any = _Failed()


def titles(names: Sequence[str], limit: int = 25) -> str:
    """An indented list of names for a confirmation dialog."""
    shown = [f"  {n}" for n in names[:limit]]
    if len(names) > limit:
        shown.append(f"  … and {len(names) - limit} more")
    return "\n".join(shown)


class Pane(Vertical):
    """A section of the app. Subclasses implement ``reload()``."""

    DEFAULT_CSS = """
    Pane { padding: 0 1; }
    Pane .title { text-style: bold; color: $accent; margin: 0 0 1 0; }
    Pane .hint { color: $text-muted; margin-bottom: 1; }
    Pane .toolbar { height: auto; margin-bottom: 1; }
    Pane .toolbar Button { margin-right: 1; min-width: 8; height: 1; border: none; line-pad: 1; }
    Pane .toolbar Button.-primary, Pane .toolbar Button.-warning, Pane .toolbar Button.-error,
    Pane .toolbar Button:focus, Pane .toolbar Button:hover { border: none; height: 1; }
    Pane .toolbar Select { width: 30; margin-right: 1; height: auto; }
    Pane .toolbar Select > SelectCurrent { border: none; height: 1; padding: 0 1; }
    Pane .toolbar Input { height: 1; border: none; width: 30; margin-right: 1; }
    Pane DataTable { height: 1fr; }
    """

    @property
    def rapp(self) -> ReWiiApp:
        return self.app  # type: ignore[return-value]

    @property
    def settings(self) -> Settings:
        return self.rapp.settings

    @property
    def layout_(self) -> Optional[DriveLayout]:
        return self.rapp.drive_layout

    def reload(self) -> None:
        """Refresh data shown in the pane (called when shown / drive changes)."""

    def focus_main(self) -> None:
        """Put the keyboard in the pane (its first table, else its first control), so
        the pane's shortcuts work right after switching to it."""
        for table in self.query(DataTable):
            table.focus()
            return
        for w in self.query("*"):
            if w.focusable and not w.disabled:
                w.focus()
                return

    def need_drive(self) -> Optional[DriveLayout]:
        """The drive in use, or None after telling the user to choose one."""
        lay = self.rapp.drive_layout
        if lay is None:
            self.app.notify("Choose your Wii's USB drive first (Drive section, or press d)",
                            severity="warning")
            return None
        if not lay.connected():
            # never carry on: writing would re-create the folder on this computer's own disk
            self.app.notify(f"The drive {lay.root} isn't connected. Plug it in (and wait until the "
                            "computer shows it), or choose another drive in the Drive section.",
                            severity="error", timeout=10)
            return None
        return lay

    @property
    def live_layout(self) -> Optional[DriveLayout]:
        """The drive in use if it is connected right now, else None (without a message)."""
        lay = self.rapp.drive_layout
        return lay if lay is not None and lay.connected() else None

    def explain(self, exc: object) -> str:
        """Plain words for an error shown to the user (see ``fileops.explain_os_error``)."""
        e = getattr(exc, "exc", exc)             # a JobFailed wraps the real exception
        lay = self.rapp.drive_layout
        if isinstance(e, BaseException):
            return explain_os_error(e, lay.root if lay is not None else None)
        return str(exc)

    # ---- buttons: one safe dispatcher for every pane
    def button_actions(self) -> dict[str, Callable[[], Any]]:
        """Button id -> what it does. Ids not listed are ignored."""
        return {}

    @on(Button.Pressed)
    def _button_pressed(self, ev: Button.Pressed) -> None:
        act = self.button_actions().get(ev.button.id or "")
        if act is not None:
            ev.stop()
            act()

    # ---- tables
    def cursor_index(self, selector: str) -> Optional[int]:
        """Index stored as the row key of the highlighted row of an index-keyed table."""
        try:
            key = cursor_key(self.query_one(selector, DataTable))
        except NoMatches:
            return None
        try:
            return int(key) if key is not None else None
        except ValueError:
            return None

    # ---- background scans (thread workers)
    def from_thread(self, fn: Callable[..., Any], *args: Any) -> None:
        """``call_from_thread`` that doesn't blow up when the app is closing.

        A scan can finish after the screen has started to come down; its result then
        has nowhere to go (the widgets are gone), which must not count as a crash."""
        def run() -> None:
            if not self.is_attached:
                return
            try:
                fn(*args)
            except NoMatches:
                if self.is_attached and self.app.is_running:
                    raise

        try:
            self.app.call_from_thread(run)
        except (RuntimeError, NoMatches):
            pass

    def scan_failed(self, what: str, exc: BaseException) -> None:
        """Report a failed background scan (call from the scan thread). The app keeps running."""
        log.error("%s failed: %s\n%s", what, exc, traceback.format_exc())
        self.from_thread(self._notify_error, f"{what} failed: {exc or type(exc).__name__}")

    def _notify_error(self, text: str) -> None:
        self.app.notify(text, severity="error", timeout=10)

    # ---- async dialog helpers; call from @work(exclusive=...) async methods
    async def confirm(self, title: str, body: str, **kw: Any) -> bool:
        """True only when the user pressed the "yes" button (Escape and "no" both cancel)."""
        return await self.app.push_screen_wait(Confirm(title, body, **kw)) is True

    async def choose(self, title: str, body: str, a: str, b: str) -> Optional[str]:
        """Either/or question: "a", "b", or None when the user cancelled."""
        return await self.app.push_screen_wait(Choice(title, body, a, b))

    async def options(self, title: str, body: str, options: Sequence[tuple[str, str, str]]) -> Optional[str]:
        """One of several answers (``(key, button, explanation)`` each), or None if cancelled."""
        return await self.app.push_screen_wait(Options(title, body, options))

    async def checklist(self, title: str, body: str, items: Sequence[tuple[str, str, str, bool]],
                        yes: str = "Continue") -> Optional[list[str]]:
        """Ticked keys of ``(key, label, explanation, ticked)`` items, or None if cancelled."""
        return await self.app.push_screen_wait(Checklist(title, body, items, yes))

    async def ensure_console(self, why: str) -> bool:
        """Make sure the console type is known, asking (and saving) it if not.
        False when the user cancelled."""
        from ..core.console import CONSOLE_CHOICE_LABELS, CONSOLE_TYPES
        if self.settings.console_type in CONSOLE_TYPES:
            return True
        hints = {"wii": "The usual Wii, white or black, with or without GameCube ports.",
                 "family": "The sideways-standing Wii without GameCube ports (2011).",
                 "mini": "The small red Wii with no internet or SD slot.",
                 "vwii": "The Wii mode inside a Wii U."}
        ct = await self.options("Which console?", why + "\n\nYou can change this later in Settings.",
                                [(c, CONSOLE_CHOICE_LABELS[c], hints.get(c, "")) for c in CONSOLE_TYPES])
        if ct is None:
            return False
        self.settings.console_type = ct
        self.rapp.save_settings()
        return True

    async def ensure_region(self, why: str) -> bool:
        """Make sure the console's region is known, asking (and saving) it if not."""
        from ..core.console import REGIONS
        s = self.settings
        if s.console_region in REGIONS:
            return True
        labels = {"NTSC-U": ("USA, Canada or Latin America", "The Wii Menu version ends in U, e.g. 4.3U."),
                  "PAL": ("Europe, Australia or elsewhere (PAL)", "Ends in E, e.g. 4.3E."),
                  "NTSC-J": ("Japan", "Ends in J, e.g. 4.3J."),
                  "NTSC-K": ("Korea", "Ends in K, e.g. 4.3K.")}
        rg = await self.options(
            "Which region is your Wii?",
            why + "\n\nNot sure? On the Wii, open Wii Settings: the version in the top-right corner "
            "ends in its region letter.", [(r, *labels[r]) for r in REGIONS])
        if rg is None:
            return False
        s.console_region = rg
        if rg == "NTSC-K":
            s.korean_region_changed, s.korean_known = False, True
        self.rapp.save_settings()
        return True

    async def ensure_profile(self, why: str) -> bool:
        """Console type and region, asking for whichever isn't known yet."""
        return await self.ensure_console(why) and await self.ensure_region(why)

    async def ensure_not_korean_changed(self) -> bool:
        """Before something that bricks a region-changed Korean Wii (Error 003): ask once
        whether this Wii was made for Korea, unless that's already known. True = go ahead."""
        s = self.settings
        if not s.korean_known:
            ans = await self.options(
                "Was this Wii made for Korea?",
                "A Wii bought in Korea and later changed to another region is bricked by this "
                "(Error 003), so ReWii needs to know. A SysCheck report (Wii System → Read SysCheck "
                "report) tells ReWii for sure.",
                [("no", "No", "It was bought outside Korea, or is still a Korean Wii."),
                 ("yes", "Yes, made for Korea and region-changed", ""),
                 ("unsure", "I'm not sure", "Stop here; run SysCheck on the Wii first.")])
            if ans in (None, "unsure"):
                return False
            s.korean_region_changed, s.korean_known = ans == "yes", True
            self.rapp.save_settings()
        return True                     # a Korean-changed Wii: the core refuses, explaining why

    async def ensure_backups_folder(self) -> bool:
        """The first time something is backed up, ask where backups should be kept (and
        remember it). False when the user cancelled or the folder can't be used."""
        s = self.settings
        if not s.backups_chosen:
            if not await self.confirm(
                    "Where should backups go?",
                    "ReWii keeps your save versions, drive backups and NAND backups in one folder on "
                    f"this computer. Next, choose that folder (for example {s.library}). It's "
                    "remembered; you can change it later in Settings.", yes="Choose folder"):
                return False
            picked = await self.pick("Folder for ReWii's backups", folder=True, start=Path.home())
            if not picked:
                return False
            s.library_dir = str(picked[0])
        try:
            s.ensure_library()
        except OSError as e:
            await self.message("Can't use that folder", f"{s.library}: {explain_os_error(e)}\n\n"
                               "Reconnect its disk, or choose another folder in Settings.", error=True)
            return False
        if not s.backups_chosen:
            s.backups_chosen = True
            self.rapp.save_settings()
        return True

    async def message(self, title: str, body: str, error: bool = False) -> None:
        await self.app.push_screen_wait(Message(title, body, error))

    async def prompt(self, title: str, label: str, value: str = "") -> Optional[str]:
        return await self.app.push_screen_wait(Prompt(title, label, value))

    async def pick(self, title: str, **kw: Any) -> Optional[list[Path]]:
        """Choose files or a folder. Starts where the last pick was (unless ``start`` is given)
        and remembers where this one was."""
        s = self.settings
        if kw.get("start") is None and s.last_pick_dir:
            kw["start"] = Path(s.last_pick_dir)
        res = await self.app.push_screen_wait(PickPath(title, **kw))
        if res:
            first = res[0]
            try:
                where = first if first.is_dir() and kw.get("folder") else first.parent
            except OSError:
                where = first.parent
            if str(where) != s.last_pick_dir:
                s.last_pick_dir = str(where)
                self.rapp.save_settings()
        return res

    async def job(self, title: str, fn: Callable[[Any, Any], Any], cancellable: bool = True,
                  quiet: bool = False) -> Any:
        """Run ``fn(progress, cancel)`` in a thread, with its progress in the bar at the
        bottom of the window (the rest of the app stays usable). One job at a time.

        Returns its result (which may be None), or :data:`FAILED` if it raised or
        was cancelled - the user has been told by then.
        """
        bar = self.rapp.job_bar
        if bar.busy:
            self.app.notify(f"Wait until “{bar.title_text}” has finished (see the bottom of the window).",
                            severity="warning")
            return FAILED
        res = await bar.run(title, fn, cancellable)
        if not self.is_attached:
            # the app closed while the job ran: stop the action quietly instead of carrying on
            # with a section that is gone
            raise asyncio.CancelledError()
        if isinstance(res, JobFailed):
            self.rapp.log_error(title, res)
            await self.message(f"{title} failed", self.explain(res), error=True)
            return FAILED
        if isinstance(res, Cancelled):
            self.app.notify(f"{title}: cancelled", severity="warning")
            return FAILED
        if not quiet:
            self.app.notify(f"{title}: done")
        return res

    async def bg(self, what: str, fn: Callable[[], Any]) -> Any:
        """Run quick blocking work off the UI thread without a dialog.

        Returns its result, or :data:`FAILED` after showing the error.
        """
        try:
            res = await asyncio.to_thread(fn)
        except Exception as e:  # noqa: BLE001 - shown to the user
            log.error("%s failed: %s\n%s", what, e, traceback.format_exc())
            await self.message(f"{what} failed", self.explain(e), error=True)
            return FAILED
        if not self.is_attached:
            raise asyncio.CancelledError()      # the app closed meanwhile (see ``job``)
        return res


def kit_lines(rep: Any) -> tuple[list[str], bool]:
    """Plain-language lines for an ``osc.StarterKitReport`` and whether anything went wrong."""
    from ..core.osc import kit_lines as core_kit_lines
    return core_kit_lines(rep)
