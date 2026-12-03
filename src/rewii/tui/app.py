"""ReWii terminal app."""

from __future__ import annotations

import logging
from pathlib import Path
from typing import TYPE_CHECKING, Optional

from textual import events, on, work
from textual.app import App, ComposeResult
from textual.notifications import SeverityLevel
from textual.binding import Binding
from textual.containers import Horizontal
from textual.timer import Timer
from textual.content import Content
from textual.widgets import ContentSwitcher, Footer, Header, ListItem, ListView, Label

from .. import __version__
from ..core import config
from ..core.config import Settings
from ..core.layout import DriveLayout
from .widgets import JobBar
from . import glyphs

if TYPE_CHECKING:
    from ..core.gametdb import GameInfo, TitleDB
    from .base import Pane

log = logging.getLogger("rewii")

#: How often to look for changes made to the drive outside ReWii (see core.drivewatch)
POLL_SECONDS = 3.0
#: Sections read in the background after a drive is chosen (cheapest first)
PREFETCH = ("mods", "cheats", "saves", "homebrew", "games")

SECTIONS = [
    ("drive", "Drive"),
    ("games", "Games"),
    ("saves", "Saves"),
    ("cheats", "Cheats"),
    ("mods", "Mods"),
    ("homebrew", "Homebrew"),
    ("backups", "Backup & restore"),
    ("guides", "Guides"),
    ("settings", "Settings"),
]


def _make_pane(key: str) -> Pane:
    from .panes import backups, drive, games, guides, homebrew, mods, saves, settings

    return {
        "drive": drive.DrivePane,
        "games": games.GamesPane,
        "saves": saves.SavesPane,
        "cheats": mods.CheatsPane,
        "mods": mods.ModsPane,
        "homebrew": homebrew.HomebrewPane,
        "backups": backups.BackupsPane,
        "guides": guides.GuidesPane,
        "settings": settings.SettingsPane,
    }[key](id=key)


class ReWiiApp(App):
    TITLE = f"ReWii (v{__version__})"  # the bar at the top; the window itself is named just "ReWii"
    SUB_TITLE = ""
    CSS = """
    #sidebar { width: 22; border-right: solid $primary-background; }
    #sidebar ListItem { padding: 0 1; }
    #sidebar ListItem.-nodrive Label { color: $text-muted; }
    /* the current section stays highlighted the same way whether or not the sidebar has the
       keyboard (it used to flash bright on a click, then dim as the section took the keyboard) */
    #sidebar > ListItem.-highlight { color: $block-cursor-foreground; background: $block-cursor-background;
                                     text-style: $block-cursor-text-style; }
    #content { width: 1fr; }
    #main { height: 1fr; }
    /* one button look everywhere, dialogs included: one line, no 3-row border */
    Button { height: 1; min-width: 8; border: none; padding: 0 1; }
    Button:focus { text-style: bold reverse; }
    """
    BINDINGS = [
        Binding("q", "quit", "Quit"),
        Binding("d", "section('drive')", "Drive", show=False),
        Binding("g", "section('games')", "Games", show=False),
        Binding("f5", "reload", "Refresh"),
        Binding("question_mark", "section('guides')", "Guides", show=False),
    ]

    def __init__(self, settings: Settings | None = None, drive: Path | None = None) -> None:
        super().__init__()
        self.settings = settings or Settings.load()
        self.drive_layout: Optional[DriveLayout] = None
        self._titles: Optional[TitleDB] = None
        self.startup_problems: list[str] = []
        self.update_info: object = None  # a newer release found at start (core.update.UpdateInfo)
        start = drive or (Path(self.settings.last_drive) if self.settings.last_drive else None)
        try:
            if start and start.is_dir():
                self.drive_layout = DriveLayout(start)
            elif drive is not None:
                self.startup_problems.append(f"The drive {drive} isn't there. Choose one in the Drive section.")
        except OSError:
            pass

    # ------------------------------------------------------------------ layout
    def compose(self) -> ComposeResult:
        yield Header(show_clock=False, icon=glyphs.APP_ICON)
        with Horizontal(id="main"):
            yield ListView(*[ListItem(Label(t), id=f"nav-{k}") for k, t in SECTIONS], id="sidebar")
            with ContentSwitcher(initial="drive", id="content"):
                for k, _ in SECTIONS:
                    yield _make_pane(k)
        yield JobBar(id="jobbar")
        yield Footer()

    def on_mount(self) -> None:
        self._update_subtitle()
        self.load_titles()
        self.purge_stale_temp()
        from ..core import update

        update.remove_leftovers()
        if update.UPDATE_REPO:  # no repository configured: nothing to check, no thread
            self.check_update()
        start = self.pane("drive")  # the section ReWii opens on
        start.show_drive_state()
        start.reload()
        start.stale = False
        self.set_interval(POLL_SECONDS, self._poll_drive)
        self._prefetch()
        for msg in self.startup_problems:
            self.notify(msg, severity="error", timeout=30)
        if not self.settings.first_run_done:
            self.call_after_refresh(self.pane("drive").first_run)  # type: ignore[attr-defined]

    @property
    def job_bar(self) -> JobBar:
        return self.query_one("#jobbar", JobBar)

    def notify(
        self,
        message: str,
        *,
        title: str = "",
        severity: SeverityLevel = "information",
        timeout: float | None = None,
        markup: bool = False,
    ) -> None:
        """Notifications are plain text unless asked otherwise: they carry file, game and
        error text, whose brackets ("[USA]") or a Windows path ("E:\\") would be read as markup."""
        super().notify(message, title=title, severity=severity, timeout=timeout, markup=markup)

    async def action_quit(self) -> None:
        if self.job_bar.busy:
            self._quit_while_busy()
        else:
            self.exit()

    @work(exclusive=True, group="quit")
    async def _quit_while_busy(self) -> None:
        """Quitting while a job runs would cut it off mid-file: ask first, then wait until
        the job has really stopped (and cleaned up after itself) before closing."""
        import asyncio
        from .widgets import Confirm

        bar = self.job_bar
        if bar.busy:
            if bar.cancellable:
                ok = await self.push_screen_wait(
                    Confirm(
                        "Stop and quit?",
                        f"“{bar.title_text}” is still running. Stop it and quit? What it has "
                        "finished is kept; the item it is working on is undone.",
                        yes="Stop and quit",
                        no="Keep going",
                    )
                )
                if ok is not True:
                    return
                bar.cancel()
            else:
                ok = await self.push_screen_wait(
                    Confirm(
                        "Quit when it's done?",
                        f"“{bar.title_text}” can't be stopped part-way. ReWii will quit as soon as it has finished.",
                        yes="Quit when done",
                        no="Keep going",
                    )
                )
                if ok is not True:
                    return
            self.notify("Finishing up…")
            try:
                # a cancelled job stops after its current step; don't hang on one that can't
                await asyncio.wait_for(bar.wait(), 60 if bar.cancellable else None)
            except asyncio.TimeoutError:
                pass
        self.exit()

    def format_title(self, title: str, sub_title: str) -> Content:
        """ "ReWii (v0.2.0) - Drive E:\" - the name bright; the version, a plain hyphen and
        the drive dimmed."""
        name, sep, version = title.partition(" (")
        parts: list = [Content(name)]
        if sep:
            parts.append((f" ({version}", "dim"))
        if sub_title:
            parts += [(" - ", "dim"), Content(sub_title).stylize("dim")]
        return Content.assemble(*parts)

    def pane(self, key: str) -> Pane:
        from .base import Pane

        return self.query_one(f"#{key}", Pane)

    def _update_subtitle(self) -> None:
        d = self.drive_layout
        # the header reads "ReWii (v0.2.0) - Drive E:\" (see format_title)
        self.sub_title = f"Drive {d.root}" if d else "No drive"
        # the sections that need a drive are dimmed in the sidebar until one is chosen
        from .base import Pane

        for p in self.query(Pane):
            p.show_drive_state()
            item = self.query_one(f"#nav-{p.id}", ListItem)
            item.set_class(bool(p.NEEDS_DRIVE) and d is None, "-nodrive")

    @on(ListView.Highlighted, "#sidebar")
    def _browse(self, ev: ListView.Highlighted) -> None:
        """Arrowing through the sidebar shows each section; the keyboard stays in the
        sidebar so the next arrow key goes on to the next one."""
        lv = ev.list_view
        # only the user's own arrowing: the sidebar has the keyboard, and the event is about
        # the row highlighted now (a late one - from start-up, or from a section opened by a
        # button since - must not switch back)
        if ev.item is not None and ev.item.id and lv.has_focus and lv.highlighted_child is ev.item:
            self.action_section(ev.item.id[4:], focus=False)

    @on(ListView.Selected, "#sidebar")
    def _nav(self, ev: ListView.Selected) -> None:
        """Enter or a click: show the section and move into it."""
        self.action_section((ev.item.id or "nav-drive")[4:])

    def action_section(self, key: str, focus: bool = True) -> None:
        keys = [k for k, _ in SECTIONS]
        if key not in keys:
            return
        sw = self.query_one(ContentSwitcher)
        pane = self.pane(key)
        if sw.current != key:
            sw.current = key
            pane.show_drive_state()
            # a drive section read already (in the background) whose drive hasn't changed
            # since is shown as it is; the others (Settings, Guides...) are read every time
            if pane.stale or key not in PREFETCH:
                pane.reload()
                pane.stale = False
        lv = self.query_one("#sidebar", ListView)
        idx = keys.index(key)
        if lv.index != idx:
            lv.index = idx
        if focus:
            # move the keyboard into the section so its shortcuts (shown in the footer) work
            self.call_after_refresh(pane.focus_main)

    def show_guide(self, guide_id: str) -> None:
        """Open the Guides section with this guide showing (the "How do I…?" buttons)."""
        from .panes.guides import GuidesPane

        self.action_section("guides")
        self.query_one("#guides", GuidesPane).show_guide(guide_id)

    def action_reload(self) -> None:
        """F5: read the section again - and, where it shows downloaded lists, fetch those again."""
        sw = self.query_one(ContentSwitcher)
        if sw.current:
            pane = self.pane(sw.current)
            pane.refresh_data()
            pane.stale = False

    # ------------------------------------------------------------------ state
    def set_drive(self, root: Path | None) -> None:
        self.drive_layout = DriveLayout(root) if root else None
        self.settings.last_drive = str(root) if root else ""
        self.save_settings()
        self._update_subtitle()
        self.notify(f"Using drive {root}" if root else "No drive selected")
        self._drive_seen = None
        self._mark_stale()
        self._prefetch()

    # ------------------------------------------------------------------ drive changes
    # Sections show what was read from the drive. Changes made outside ReWii (in Explorer,
    # Finder...) are noticed by polling a cheap fingerprint (core.drivewatch); the section
    # on screen is then read again, and the others when they are next shown.
    _drive_seen: Optional[str] = None  # the drive's fingerprint at the last look
    _refresh_timer: Optional[Timer] = None

    def _mark_stale(self) -> None:
        for key, _ in SECTIONS:
            self.pane(key).stale = True

    @work(thread=True, exclusive=True, group="drive-poll")
    def _poll_drive_thread(self, root: Path) -> None:
        from ..core.drivewatch import drive_state

        state = drive_state(root)
        self.call_from_thread(self._drive_polled, root, state)

    def _poll_drive(self) -> None:
        lay = self.drive_layout
        busy = self.job_bar.busy or any(w.group == "drive-poll" and not w.is_finished for w in self.workers)
        # not while ReWii's window is in the background (a USB hard drive can spin down), and
        # a job's own changes are dealt with when it ends
        if lay is not None and not busy and self._in_front:
            self._poll_drive_thread(lay.root)

    #: Whether ReWii's window has the focus. Terminals that don't report focus changes never
    #: send AppBlur, so ReWii then keeps looking as before.
    _in_front = True

    def on_app_blur(self, _event: events.AppBlur) -> None:
        self._in_front = False

    def on_app_focus(self, _event: events.AppFocus) -> None:
        self._in_front = True
        self._poll_drive()  # catch up at once on what changed while it was in the background

    def _drive_polled(self, root: Path, state: Optional[str]) -> None:
        lay = self.drive_layout
        if lay is None or lay.root != root or state is None or self.job_bar.busy:
            return
        if self._drive_seen is not None and state != self._drive_seen:
            log.info("the drive changed outside ReWii")
            self._mark_stale()
            if self._refresh_timer is not None:
                self._refresh_timer.stop()
            # a copy in Explorer changes the drive for a while: read it again once it's quiet
            self._refresh_timer = self.set_timer(1.0, self._refresh_current)
        self._drive_seen = state

    def _refresh_current(self) -> None:
        """Read the section on screen again (not under a dialog or while a job runs)."""
        if self.job_bar.busy or self.screen.is_modal:
            self._refresh_timer = self.set_timer(1.0, self._refresh_current)
            return
        self._refresh_timer = None
        current = self.query_one(ContentSwitcher).current
        if current:
            pane = self.pane(current)
            if pane.stale:
                pane.reload()
                pane.stale = False

    def job_done(self) -> None:
        """A job ended: what it changed shows in the other sections when they're next shown
        (the section that ran it reads the drive again itself)."""
        self._drive_seen = None
        self._mark_stale()
        current = self.query_one(ContentSwitcher).current
        if current:
            self.pane(current).stale = False

    def _prefetch(self) -> None:
        """Read the drive's sections in the background, one after another, so switching to
        one shows it at once."""
        if self.drive_layout is None:
            return
        for n, key in enumerate(PREFETCH):
            self.set_timer(1.0 + 1.5 * n, lambda key=key: self._prefetch_one(key))

    def _prefetch_one(self, key: str) -> None:
        pane = self.pane(key)
        if pane.stale and self.drive_layout is not None and not self.job_bar.busy:
            pane.show_drive_state()
            pane.reload()
            pane.stale = False

    def save_settings(self) -> bool:
        """Save settings; a read-only config folder is reported, not fatal."""
        try:
            self.settings.save()
            return True
        except OSError as e:
            self.notify(f"Couldn't save settings: {e}", severity="error")
            return False

    @work(thread=True, exclusive=True, group="titles")
    def load_titles(self) -> None:
        db: Optional[TitleDB]
        try:
            from ..core.gametdb import TitleDB

            db = TitleDB.load(self.settings)
        except Exception as e:  # offline and no cache: titles come from the discs
            log.info("title database unavailable: %s", e)
            db = None
        self._titles = db
        if db is not None:
            try:
                self.call_from_thread(self._titles_ready)
            except RuntimeError:
                pass

    def _titles_ready(self) -> None:
        """Lists read before the title database arrived show raw disc titles: read them again."""
        try:
            self.pane("games").titles_ready()  # type: ignore[attr-defined]
        except Exception:  # noqa: BLE001 - pane not mounted yet
            pass

    @work(thread=True, exclusive=True, group="cleanup")
    def purge_stale_temp(self) -> None:
        """Once per start: remove what an interrupted copy/conversion left behind
        (listing games no longer does this as a side effect)."""
        try:
            from ..core.games import purge_stale_temp

            removed = purge_stale_temp(self.drive_layout)
            if removed:
                log.info("removed %d leftover temporary file(s): %s", len(removed), ", ".join(map(str, removed)))
        except Exception as e:  # noqa: BLE001 - housekeeping must never stop the app
            log.info("cleanup of temporary files failed: %s", e)

    @work(thread=True, exclusive=True, group="update")
    def check_update(self) -> None:
        try:
            from ..core.update import check_for_update

            info = check_for_update(__version__)
        except Exception:
            return
        if info and info.newer:
            try:
                self.call_from_thread(self._announce_update, info)
            except RuntimeError:
                pass

    def _announce_update(self, info: object) -> None:
        """A newer ReWii: a note, or - when the release says it fixes something urgent - a
        dialog that offers to update right away."""
        self.update_info = info
        if getattr(info, "urgent", False):
            self.pane("settings").offer_update(urgent=True)  # type: ignore[attr-defined]
        else:
            self.notify(f"ReWii {getattr(info, 'latest', '')} is available. Update it in Settings.", timeout=15)

    def title_lookup(self, game_id: str) -> Optional[str]:
        db = self._titles
        if db is None:
            return None
        try:
            g = db.get(game_id)
            return g.title if g else None
        except Exception:
            return None

    def game_info(self, game_id: str) -> Optional[GameInfo]:
        """GameTDB entry (publisher, year, synopsis…) or None."""
        db = self._titles
        try:
            return db.get(game_id) if db is not None else None
        except Exception:
            return None

    def log_error(self, what: str, failure: object) -> None:
        log.error("%s failed: %s\n%s", what, failure, getattr(failure, "tb", ""))


def setup_logging() -> Path:
    """ReWii's log, in the settings folder: what it did and every error with its details.
    Kept small: 1 MB, and the 3 before it (``rewii.log.1``...)."""
    from logging.handlers import RotatingFileHandler

    p = config.config_dir() / "rewii.log"
    handler = RotatingFileHandler(p, maxBytes=1024 * 1024, backupCount=3, encoding="utf-8")
    logging.basicConfig(
        handlers=[handler], level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s: %(message)s"
    )
    logging.getLogger("rewii").info("ReWii %s started", __version__)
    return p


def _brand_window() -> None:
    """Name the terminal window "ReWii", and on Windows give the console window ReWii's
    icon. (Windows Terminal keeps its own icon for the tab and taskbar - an app inside it
    can't change that; the classic console window does take it.)"""
    import sys

    try:
        if sys.stdout.isatty():
            sys.stdout.write("\x1b]0;ReWii\x07")
            sys.stdout.flush()
    except (OSError, ValueError):
        pass
    if sys.platform != "win32" or not getattr(sys, "frozen", False):
        return
    try:
        from .winconsole import set_console_icon

        log.info("window icon: %s", set_console_icon())
    except Exception as e:  # noqa: BLE001 - only cosmetic
        log.info("window icon: failed (%s)", e)


def run(drive: Path | None = None) -> None:
    setup_logging()
    _brand_window()
    glyphs.adapt_textual()  # the classic Windows console: only symbols its font has
    ReWiiApp(drive=drive).run()
