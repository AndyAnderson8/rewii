"""Base class for the app's sections ("panes") and shared async helpers."""

from __future__ import annotations

import asyncio
import functools
import logging
import traceback
from pathlib import Path
from typing import TYPE_CHECKING, Any, Optional, TypeVar
from collections.abc import Callable, Sequence

from textual import events, on, work
from textual.containers import Vertical
from textual.css.query import NoMatches
from textual.widgets import Button, DataTable, Static
from textual.worker import NoActiveWorker, get_current_worker

from ..core.config import Settings
from ..core.fileops import explain_os_error
from ..core.findings import Severity
from ..core.layout import DriveLayout
from ..core.progress import Cancelled
from .widgets import Checklist, Choice, Confirm, Details, JobFailed, MarkTable, Message, NoDrive, Options, PickPath

if TYPE_CHECKING:
    from .app import ReWiiApp

log = logging.getLogger("rewii")


#: How each severity looks, in one place: its icon, its colour and the word for it.
# one narrow character each, so they line up (✖ drew wider than "i")
SEVERITY_ICON = {Severity.ERROR: "×", Severity.WARNING: "!", Severity.INFO: "i"}
SEVERITY_STYLE = {Severity.ERROR: "bold red", Severity.WARNING: "bold yellow", Severity.INFO: "bold cyan"}
SEVERITY_WORD = {Severity.ERROR: "Error", Severity.WARNING: "Warning", Severity.INFO: "Info"}


def severity_icon(severity: object) -> str:
    try:
        return SEVERITY_ICON[Severity(severity)]  # type: ignore[arg-type]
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
T = TypeVar("T")

#: What a list says in place of its summary while no drive is chosen.


def action(group: str) -> Callable[[Callable[..., Any]], Callable[..., Any]]:
    """Decorator for a pane's button and key actions (``async def`` methods).

    The action runs as a worker, like ``@work``, with two differences that matter here:

    * A second action of the same ``group`` is *refused* while one is still going -
      Textual's ``exclusive=True`` would cancel the first instead, and an action that
      is waiting for its copy to finish must get to see the result (to report it, tidy
      up, refresh the list). Put actions that may run alongside (looking at details)
      in a group of their own.
    * An unexpected error is logged and shown as a message; it never closes the app.
    """

    def deco(fn: Callable[..., Any]) -> Callable[..., Any]:
        @functools.wraps(fn)
        async def guarded(self: "Pane", *args: Any, **kw: Any) -> Any:
            try:
                return await fn(self, *args, **kw)
            except Exception as e:  # noqa: BLE001 - a bug in one action must not end the session
                log.error("%s failed: %s\n%s", fn.__name__, e, traceback.format_exc())
                if self.is_attached:
                    self.app.notify(
                        f"Something went wrong: {e or type(e).__name__} (details are in the log)",
                        severity="error",
                        timeout=15,
                    )
                return None

        start = work(group=group, exit_on_error=False)(guarded)

        @functools.wraps(fn)
        def launch(self: "Pane", *args: Any, **kw: Any) -> Any:
            if self.working(group):
                bar = self.rapp.job_bar
                self.app.notify(
                    f"Wait until “{bar.title_text}” has finished (see the bottom of the window)."
                    if bar.busy
                    else "Finish what you started here first.",
                    severity="warning",
                )
                return None
            return start(self, *args, **kw)

        return launch

    return deco


def titles(names: Sequence[str], limit: int = 25) -> str:
    """An indented list of names for a confirmation dialog."""
    shown = [f"  {n}" for n in names[:limit]]
    if len(names) > limit:
        shown.append(f"  … and {len(names) - limit} more")
    return "\n".join(shown)


class Pane(Vertical):
    """A section of the app. Subclasses implement ``reload()``.

    A section that works on the Wii's drive sets ``NEEDS_DRIVE`` to what it shows there
    ("Games on the drive..."): while no drive is chosen it shows that and a "Choose drive"
    button instead of its lists and buttons (see :meth:`show_drive_state`)."""

    NEEDS_DRIVE = ""
    #: What it shows may be out of date (the drive changed since it was read): it is read
    #: again when it is next shown. Starts True: nothing has been read yet.
    stale = True

    DEFAULT_CSS = """
    Pane { padding: 0 1; }
    Pane .title { text-style: bold; color: $accent; margin: 0 0 1 0; }
    Pane .hint { color: $text-muted; margin-bottom: 1; }
    Pane .toolbar { height: auto; margin-bottom: 1; }
    Pane .toolbar Button { margin-right: 1; }      /* the one-line button look itself: App.CSS */
    Pane .toolbar Select { width: 30; margin-right: 1; }      /* compact=True: one line */
    Pane .toolbar Input { height: 1; border: none; width: 30; margin-right: 1; }
    Pane DataTable { height: 1fr; }
    Pane .selcount { height: 1; width: 1fr; color: $text-muted; content-align: right middle; }
    /* cards: the look of Drive backup's two boxes */
    Pane .cards { height: auto; grid-size: 2; grid-gutter: 1 2; grid-rows: auto; }
    Pane .card { height: auto; border: round $primary; padding: 0 2 1 2; }
    Pane .card.-alt { border: round $secondary; }
    Pane .card .head { text-style: bold; color: $accent; margin: 1 0; }
    Pane .card .body { color: $text-muted; height: auto; margin-bottom: 1; }
    Pane Tabs { margin-bottom: 1; }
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

    @on(events.Mount)
    async def _add_no_drive_panel(self) -> None:
        # a handler of its own: it runs as well as a section's on_mount
        if self.NEEDS_DRIVE:
            await self.mount(NoDrive(self.NEEDS_DRIVE), after=0)
            self.show_drive_state()

    def show_drive_state(self) -> None:
        """Show the section's content, or - with no drive chosen - the "No Wii drive
        chosen yet" panel in its place (keeping the title)."""
        if not self.NEEDS_DRIVE:
            return
        try:
            panel = self.query_one(NoDrive)
        except NoMatches:
            return
        none = self.rapp.drive_layout is None
        if panel.display == none:
            return
        hidden: dict[int, bool] = self.__dict__.setdefault("_hidden_for_no_drive", {})
        for w in list(self.children)[1:]:  # the first child is the title
            if w is panel:
                continue
            if none:
                hidden[id(w)] = bool(w.display)
                w.display = False
            else:
                w.display = hidden.pop(id(w), True)
        panel.display = none

    def working(self, group: str) -> bool:
        """True while one of this pane's workers of ``group`` hasn't finished."""
        return any(w.group == group and w.node is self and not w.is_finished for w in self.app.workers)

    def refresh_data(self) -> None:
        """F5. Like :meth:`reload`; panes that show downloaded lists fetch them again too."""
        self.reload()

    def focus_main(self) -> None:
        """Put the keyboard in the pane (its first table, else its first control), so
        the pane's shortcuts work right after switching to it. Only what is shown counts:
        with no drive chosen, that is the "Choose drive" button, not the hidden list."""
        shown = [w for w in self.screen.focus_chain if self in w.ancestors]
        target = next((w for w in shown if isinstance(w, DataTable)), shown[0] if shown else None)
        if target is not None:
            target.focus()

    def need_drive(self) -> Optional[DriveLayout]:
        """The drive in use, or None after telling the user to choose one."""
        lay = self.rapp.drive_layout
        if lay is None:
            self.app.notify("Choose your Wii's USB drive first (Drive section, or press d)", severity="warning")
            return None
        if not lay.connected():
            # never carry on: writing would re-create the folder on this computer's own disk
            self.app.notify(
                f"The drive {lay.root} isn't connected. Plug it in (and wait until the "
                "computer shows it), or choose another one in the Drive section.",
                severity="error",
                timeout=10,
            )
            return None
        return lay

    @property
    def live_layout(self) -> Optional[DriveLayout]:
        """The drive in use if it is connected right now, else None (without a message)."""
        lay = self.rapp.drive_layout
        return lay if lay is not None and lay.connected() else None

    def explain(self, exc: object) -> str:
        """Plain words for an error shown to the user (see ``fileops.explain_os_error``)."""
        e = getattr(exc, "exc", exc)  # a JobFailed wraps the real exception
        lay = self.rapp.drive_layout
        if isinstance(e, BaseException):
            return explain_os_error(e, lay.root if lay is not None else None)
        return str(exc)

    # ---- buttons: one safe dispatcher for every pane
    def button_actions(self) -> dict[str, Callable[[], Any]]:
        """Button id -> what it does. Ids not listed are ignored."""
        return {}

    @on(MarkTable.MarksChanged)
    def _show_selected_count(self, ev: MarkTable.MarksChanged) -> None:
        """Every ticked list has a "N selected" line above it (``#<list id>-count``)."""
        t = ev.table
        try:
            line = self.query_one(f"#{t.id}-count", Static)
        except NoMatches:
            return
        n = len(t.selected_keys())
        line.update(f"{n} selected" if n else "")

    @on(Button.Pressed)
    def _button_pressed(self, ev: Button.Pressed) -> None:
        if ev.button.id == "nodrive-go":
            ev.stop()
            self.rapp.action_section("drive")
            return
        act = self.button_actions().get(ev.button.id or "")
        if act is not None:
            ev.stop()
            act()

    # ---- background scans (thread workers)
    def from_thread(self, fn: Callable[..., Any], *args: Any) -> None:
        """Run ``fn(*args)`` on the UI thread, from a scan thread - unless the result is no
        longer wanted: a newer scan has replaced this one (a thread can't be stopped, so
        the old one still finishes; its result must not overwrite the new list), or the
        app is closing. An error in ``fn`` is reported, never raised into the thread."""
        try:
            worker = get_current_worker()
        except NoActiveWorker:
            worker = None

        def run() -> None:
            if not self.is_attached or (worker is not None and worker.is_cancelled):
                return
            try:
                fn(*args)
            except Exception as e:  # noqa: BLE001 - showing a list must never close the app
                if self.is_attached and self.app.is_running:
                    log.error("%s failed: %s\n%s", getattr(fn, "__name__", fn), e, traceback.format_exc())
                    self._notify_error(f"Couldn't show the list: {e or type(e).__name__}")

        try:
            self.app.call_from_thread(run)
        except (RuntimeError, NoMatches):
            pass

    def scan(self, what: str, read: Callable[[Optional[DriveLayout]], T], show: Callable[[T], None]) -> None:
        """The body of a pane's scan thread: ``read`` what's on the drive (it gets the drive
        in use if it is connected, else None), then ``show`` it on the UI thread. A failed
        read is reported and the app keeps running."""
        try:
            result = read(self.live_layout)
        except Exception as e:  # noqa: BLE001 - an unreadable drive must not close the app
            self.scan_failed(what, e)
            return
        self.from_thread(show, result)

    def scan_failed(self, what: str, exc: BaseException) -> None:
        """Report a failed background scan (call from the scan thread). The app keeps running."""
        log.error("%s failed: %s\n%s", what, exc, traceback.format_exc())
        self.from_thread(self._notify_error, f"{what} failed: {exc or type(exc).__name__}")

    def _notify_error(self, text: str) -> None:
        self.app.notify(text, severity="error", timeout=10)

    # ---- async dialog helpers; call from @action methods
    async def confirm(self, title: str, body: str, **kw: Any) -> bool:
        """True only when the user pressed the "yes" button (Escape and "no" both cancel)."""
        return await self.app.push_screen_wait(Confirm(title, body, **kw)) is True

    async def choose(self, title: str, body: str, a: str, b: str) -> Optional[str]:
        """Either/or question: "a", "b", or None when the user cancelled."""
        return await self.app.push_screen_wait(Choice(title, body, a, b))

    async def options(
        self, title: str, body: str, options: Sequence[tuple[str, str, str]], cancel: str = "Cancel"
    ) -> Optional[str]:
        """One of several answers (``(key, button, explanation)`` each), or None if cancelled."""
        return await self.app.push_screen_wait(Options(title, body, options, cancel))

    async def checklist(
        self, title: str, body: str, items: Sequence[tuple[str, Any, str, bool]], yes: str = "Continue", **kw: Any
    ) -> Optional[list[str]]:
        """Ticked keys of ``(key, label, explanation, ticked)`` items, or None if cancelled
        (``columns`` / ``legend``: see :class:`Checklist`)."""
        return await self.app.push_screen_wait(Checklist(title, body, items, yes, **kw))

    async def ensure_console(self, why: str) -> bool:
        """Make sure the console type is known, asking (and saving) it if not.
        False when the user cancelled."""
        from ..core.console import CONSOLE_CHOICE_LABELS, CONSOLE_HINTS, CONSOLE_TYPES

        if self.settings.console_type in CONSOLE_TYPES:
            return True
        ct = await self.options(
            "Which console?",
            why + "\n\nYou can change this later in Settings.",
            [(c, CONSOLE_CHOICE_LABELS[c], CONSOLE_HINTS[c].capitalize() + ".") for c in CONSOLE_TYPES],
        )
        if ct is None:
            return False
        self.settings.console_type = ct
        self.rapp.save_settings()
        return True

    async def details(
        self, title: str, body: str, actions: Sequence[tuple[str, str, str]] = (), error: bool = False
    ) -> Optional[str]:
        """One item's details with its own action buttons; the chosen action's key, or None."""
        return await self.app.push_screen_wait(Details(title, body, actions, error))

    async def message(self, title: str, body: str, error: bool = False) -> None:
        await self.app.push_screen_wait(Message(title, body, error))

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

    async def job(
        self,
        title: str,
        fn: Callable[[Any, Any], Any],
        cancellable: bool = True,
        quiet: bool = False,
        history: bool = True,
    ) -> Any:
        """Run ``fn(progress, cancel)`` in a thread, with its progress in the bar at the
        bottom of the window (the rest of the app stays usable). One job at a time.
        ``history=False`` for jobs that don't change the drive in use (they aren't written
        to its history.log).

        Returns its result (which may be None), or :data:`FAILED` if it raised or
        was cancelled - the user has been told by then.
        """
        bar = self.rapp.job_bar
        if bar.busy:
            self.app.notify(
                f"Wait until “{bar.title_text}” has finished (see the bottom of the window).", severity="warning"
            )
            return FAILED
        # shielded: if this action is cancelled while it waits, the job itself carries on to
        # its end (and the bar stays busy until then) instead of being left half-tracked
        log.info("job started: %s", title)
        res = await asyncio.shield(bar.run(title, fn, cancellable))
        outcome = (
            ("failed: " + str(res))
            if isinstance(res, JobFailed)
            else ("cancelled" if isinstance(res, Cancelled) else "done")
        )
        log.info("job %s: %s", outcome, title)
        lay = self.rapp.drive_layout
        if lay is not None and history:  # the drive's own record of what was done to it
            await asyncio.to_thread(lay.note_history, f"{title}: {outcome}")
        if not self.is_attached:
            # the app closed while the job ran: stop the action quietly instead of carrying on
            # with sections that are gone
            raise asyncio.CancelledError()
        self.rapp.job_done()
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
            raise asyncio.CancelledError()  # the app closed meanwhile (see ``job``)
        return res
