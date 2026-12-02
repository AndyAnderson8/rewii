"""Homebrew: browse, install and update apps from the Open Shop Channel."""

from __future__ import annotations

from typing import Any, Optional
from collections.abc import Callable

from textual import on, work
from textual.app import ComposeResult
from textual.containers import Horizontal
from textual.widgets import Button, DataTable, Input, Label, Select, Static, Tab, Tabs

from ...core import osc
from ...core.layout import DriveLayout
from ...core.progress import UNIT_STEPS, Cancelled, Reporter
from ..base import FAILED, Pane, action, titles

from ..widgets import MarkTable, human_size
from ._kit import CORE_GROUP

CORE = "__core__"  # the "Core apps" category: the apps a ReWii drive uses
NOT_SHOP = "Not from the shop"
SOFTMOD = "Softmod tools"


class HomebrewPane(Pane):
    NEEDS_DRIVE = "Apps are installed onto the drive."

    def __init__(self, **kw: Any) -> None:
        super().__init__(**kw)
        self.apps: list[osc.App] = []
        self.installed: dict[str, osc.InstalledApp] = {}  # slug or "dir:<folder>" -> installed
        self.updates: dict[str, osc.App] = {}
        self.text = ""
        self.cat: Optional[str] = None
        self.only_installed = True
        self._start_tab_for: Any = object()  # the drive the opening tab was last chosen for (none yet)
        self._cats: list[str] = []

    @property
    def table(self) -> MarkTable:
        return self.query_one("#t", MarkTable)

    def compose(self) -> ComposeResult:
        yield Label("Homebrew", classes="title")
        yield Static(
            "Open Shop Channel apps on the USB drive. Check apps to install, update or remove them; double-click one for details.",
            classes="hint",
        )
        with Horizontal(classes="toolbar"):
            yield Button("Install", id="install", variant="primary", disabled=True)
            yield Button("Update", id="update", disabled=True)
            yield Button("Uninstall", id="remove", disabled=True)
            yield Button("Update all", id="updall", disabled=True)
        yield Tabs(Tab("Installed on the drive", id="inst"), Tab("Browse all apps", id="all"), id="show")
        with Horizontal(classes="toolbar"):
            yield Input(placeholder="Search apps…", id="q")
            yield Select([("All categories", "")], value="", allow_blank=False, compact=True, id="cat")
            yield Static("", id="t-count", classes="selcount")
        yield MarkTable(id="t")
        yield Static("", id="summary", markup=False)

    def on_mount(self) -> None:
        self.table.set_columns("App", "Category", "Latest", "Installed", "Size", "By", sort=0)

    def button_actions(self) -> dict[str, Callable[[], Any]]:
        return {
            "install": self.action_install,
            "update": self.action_update,
            "updall": self.action_updall,
            "remove": self.action_remove,
        }

    @on(DataTable.RowSelected, "#t")
    def _open(self, ev: DataTable.RowSelected) -> None:
        self.action_details(str(ev.row_key.value))

    def _core(self) -> set[str]:
        return {i.slug for i in osc.starter_kit("essential")}

    def reload(self) -> None:
        self._load(False)

    def refresh_data(self) -> None:
        self._load(True)  # F5: fetch the shop's list again, not just the cached copy

    @work(thread=True, exclusive=True, group="hb-load")
    def _load(self, refresh: bool) -> None:
        self.scan("Reading the apps", lambda lay: self._read(lay, refresh), lambda found: self._set(*found))

    @staticmethod
    def _read(
        lay: Optional[DriveLayout], refresh: bool
    ) -> tuple[list[osc.App], dict[str, osc.InstalledApp], dict[str, osc.App], str]:
        """The shop's apps, what is on the drive, which of those have updates, and why the
        shop couldn't be reached ("" if it could). Runs in the scan thread."""
        err = ""
        try:
            apps = osc.fetch_index(refresh)
        except Exception as e:  # noqa: BLE001 - offline: show what is installed anyway
            apps, err = [], str(e) or type(e).__name__
        inst = osc.installed_apps(lay) if lay is not None else []
        installed: dict[str, osc.InstalledApp] = {}
        for i in inst:
            a = osc.match_app(i, apps)
            key = a.slug if a else "dir:" + i.folder
            # a misplaced (nested) copy never hides the real install of the same app
            if key in installed and (i.nested or not installed[key].nested):
                key = "dir:" + str(i.path)
            installed[key] = i
        return apps, installed, {a.slug: a for a in osc.update_available(inst, apps).values()}, err

    def _set(
        self, apps: list[osc.App], installed: dict[str, osc.InstalledApp], updates: dict[str, osc.App], err: str
    ) -> None:
        self.apps, self.installed, self.updates = apps, installed, updates
        cats = sorted({a.category for a in apps if a.category})
        if cats != self._cats:  # only rebuild the dropdown when it changed (keeps the choice)
            self._cats = cats
            sel = self.query_one("#cat", Select)
            with sel.prevent(Select.Changed):
                sel.set_options([("All categories", ""), ("Core apps", CORE)] + [(c.title(), c) for c in cats])
                if self.cat in cats or self.cat == CORE:
                    sel.value = self.cat
                else:
                    self.cat = None
        if err:
            self.app.notify(f"Couldn't load the app list: {err}", severity="error")
        drive = self.layout_.root if self.layout_ else None
        if drive != self._start_tab_for:
            # once per drive: open on its apps, or on the shop when it has none yet. After
            # that the tab is the user's choice (installing something must not switch it).
            self._start_tab_for = drive
            self.query_one("#show", Tabs).active = "inst" if installed else "all"
            self.only_installed = bool(installed)
        self._fill()

    def _platform(self) -> str:
        return self.settings.console_type or ""

    def _fill(self) -> None:
        rows = []
        core = self._core()
        cat = None if self.cat in (None, "", CORE) else self.cat
        for a in osc.search(self.apps, self.text, cat, self._platform() or None):
            if self.cat == CORE and a.slug not in core:
                continue
            inst = self.installed.get(a.slug)
            if self.only_installed and not inst:
                continue
            ver = inst.version if inst else ""
            if a.slug in self.updates:
                ver += "  (update)"
            rows.append((a.slug, [a.name, a.category, a.version, ver or "-", human_size(a.file_size), a.author[:20]]))
        if self.only_installed:
            words = self.text.casefold().split()
            for k, i in self.installed.items():
                if k.startswith("dir:") and all(w in i.display_name.casefold() for w in words):
                    rows.append(
                        (
                            k,
                            [
                                i.display_name,
                                "(not from the shop)" if not i.nested else "(misplaced copy)",
                                "",
                                i.version or "?",
                                "",
                                i.coder[:20],
                            ],
                        )
                    )
        # core apps first, under their own heading; then the rest (sorted within each)
        groups = {
            k: (
                CORE_GROUP
                if k in core
                else NOT_SHOP
                if k.startswith("dir:")
                else SOFTMOD
                if k in osc.SOFTMOD_TOOLS
                else "Other apps"
            )
            for k, _cells in rows
        }
        order = {CORE_GROUP: 0, "Other apps": 1, SOFTMOD: 2, NOT_SHOP: 3}
        rows.sort(key=lambda r: order[groups[r[0]]])
        self.table.fill(rows, groups=groups)
        n_up = len(self.updates)
        empty = " · nothing installed yet (see Browse all apps)" if self.only_installed and not self.installed else ""
        self.query_one("#summary", Static).update(
            f"{len(self.apps)} apps available · {len(self.installed)} installed"
            + (f" · {n_up} update(s)" if n_up else "")
            + empty
        )

    @on(Input.Changed, "#q")
    def _q(self, ev: Input.Changed) -> None:
        if ev.value != self.text:
            self.text = ev.value
            self._fill()  # filling drops the ticks of rows no longer shown

    @on(Select.Changed, "#cat")
    def _c(self, ev: Select.Changed) -> None:
        new = str(ev.value) if isinstance(ev.value, str) and ev.value else None
        if new != self.cat:
            self.cat = new
            self._fill()  # filling drops the ticks of rows no longer shown

    @on(Tabs.TabActivated, "#show")
    def _s(self, ev: Tabs.TabActivated) -> None:
        new = ev.tab.id == "inst"
        if new != self.only_installed:
            self.only_installed = new
            self._fill()  # filling drops the ticks of rows no longer shown

    @on(MarkTable.MarksChanged)
    def _marks(self) -> None:
        """Each button is on only while some ticked app is one it would act on."""
        for bid, on_ in (
            ("install", self._to_install()),
            ("update", self._to_update()),
            ("remove", self._to_remove()),
            ("updall", self.updates),
        ):
            self.query_one(f"#{bid}", Button).disabled = not on_

    def _to_install(self) -> list[osc.App]:
        return [a for a in self._sel_apps() if a.slug not in self.installed]

    def _to_update(self) -> list[osc.App]:
        return [a for a in self._sel_apps() if a.slug in self.updates]

    def _to_remove(self) -> list[osc.InstalledApp]:
        return [self.installed[k] for k in self.table.selected_keys() if k in self.installed]

    def _sel_apps(self) -> list[osc.App]:
        return [a for a in (osc.find_app(self.apps, k) for k in self.table.selected_keys()) if a]

    @action("hb-view")  # alongside a running install: looking never waits
    async def action_details(self, key: str) -> None:
        a = osc.find_app(self.apps, key)
        if a is None:
            i = self.installed.get(key)  # an app on the drive that isn't from the shop
            if i is not None:
                await self.details(
                    i.display_name,
                    (i.short_description + "\n\n" if i.short_description else "")
                    + f"Version {i.version or '?'}"
                    + (f" by {i.coder}" if i.coder else "")
                    + f"\nFolder: {i.path.name}\n\n"
                    + (
                        "A misplaced copy. The drive check can move it into place."
                        if i.nested
                        else "Not from the Open Shop Channel, so ReWii can't update it."
                    ),
                )
            return
        inst = self.installed.get(a.slug)
        body = (
            f"{a.description_short}\n\n{a.description_long[:1500]}\n\n"
            f"Version {a.version} by {a.author} · {a.category} · {human_size(a.file_size)}\n"
            f"Works on: {', '.join(a.supported_platforms) or '?'}\n"
            f"Installed: {inst.version if inst else 'no'}"
        )
        if a.writes_to_nand:
            body += "\n\nNote: this app changes the Wii's system memory. Use it with care."
        await self.details(a.name, body)

    async def _install(self, apps: list[osc.App]) -> None:
        layout = self.need_drive()
        if layout is None or not apps:
            return

        def run(progress: Any, cancel: Any) -> tuple[list[str], list[str]]:
            ok, errs = [], []
            for a in apps:
                try:
                    osc.install_app(layout, a, progress, cancel)
                    ok.append(a.name)
                except Cancelled:
                    raise
                except Exception as e:  # noqa: BLE001 - reported per app
                    errs.append(f"{a.name}: {self.explain(e)}")
            return ok, errs

        res = await self.job(f"Installing {len(apps)} app(s)", run, quiet=True)
        if res is FAILED:
            self._load(False)
            return
        ok, errs = res
        if errs:
            await self.message("Some apps weren't installed", "\n".join(errs), error=True)
        else:
            self.table.clear_marks()
        self.app.notify(f"Installed {len(ok)} app(s)")
        self._load(False)

    @action("hb")
    async def action_install(self) -> None:
        await self._confirm_install(self._to_install(), "Install")

    @action("hb")
    async def action_update(self) -> None:
        await self._confirm_install(self._to_update(), "Update")

    async def _confirm_install(self, apps: list[osc.App], verb: str) -> None:
        if not apps:
            self.app.notify("Select apps first", severity="warning")
            return
        layout = self.need_drive()
        if layout is None:
            return
        lines = []
        for a in apps:
            inst = self.installed.get(a.slug)
            was = f"  (now {inst.version or '?'})" if inst else ""
            lines.append(f"{a.name} {a.version}, {human_size(a.file_size)}{was}")
        body = f"{verb} into apps/ on {layout.root}:\n\n" + titles(lines)
        nand = [a.name for a in apps if a.writes_to_nand]
        if nand:
            body += (
                "\n\nHeads up: these change the Wii's system memory when you run them. Make "
                "sure you have a NAND backup first:\n" + titles(nand)
            )
        if not await self.confirm(
            f"{verb} {len(apps)} app(s)" if len(apps) > 1 else f"{verb} {apps[0].name}", body, yes=verb
        ):
            return
        await self._install(apps)

    @action("hb")
    async def action_updall(self) -> None:
        if not self.updates:
            self.app.notify("Everything is up to date")
            return
        ups = list(self.updates.values())
        lines = [
            f"{a.name}: {(self.installed[a.slug].version or '?') if a.slug in self.installed else '?'} → {a.version}"
            for a in ups
        ]
        if await self.confirm("Update all", "Update these apps on the drive:\n\n" + titles(lines), yes="Update"):
            await self._install(ups)

    @action("hb")
    async def action_remove(self) -> None:
        layout = self.need_drive()
        if layout is None:
            return
        targets = self._to_remove()
        if not targets:
            self.app.notify("Select installed apps", severity="warning")
            return
        if any(i.nested for i in targets):
            self.app.notify("Misplaced copies are fixed in the Drive section, not removed here", severity="warning")
            return
        kit = {x.slug: x for x in osc.starter_kit("essential")}
        core = [kit[k] for k in self.table.selected_keys() if k in kit and k in self.installed]
        if core:
            core_installs = [self.installed[x.slug] for x in core]
            others = [i.display_name for i in targets if all(i is not c for c in core_installs)]
            lines = "\n".join(f"• {x.title}: {x.without or 'part of the ReWii setup.'}" for x in core)
            it = "it" if len(core) == 1 else "them"
            ok = await self.confirm(
                "Uninstall a core app?",
                f"{'This is a core app' if len(core) == 1 else 'These are core apps'}: every ReWii drive "
                f"is set up with {it}, and the drive may not work as intended without {it}.\n\n{lines}"
                f"\n\nThe drive check will list {it} as missing."
                + (f"\n\nAlso uninstalls: {', '.join(others)}" if others else ""),
                danger=True,
                yes="Uninstall anyway",
                no="Keep",
            )
        else:
            ok = await self.confirm(
                "Uninstall apps",
                f"Remove {len(targets)} app(s) from the drive?\n\n" + titles([i.display_name for i in targets]),
                danger=True,
                yes="Uninstall",
            )
        if not ok:
            return

        def run(progress: Any, cancel: Any) -> list[str]:
            rep = Reporter(progress, cancel, total=len(targets), unit=UNIT_STEPS)
            errs = []
            for i in targets:
                rep.note(f"Removing {i.display_name}")
                try:
                    osc.remove_app(layout, i.folder)
                except Exception as e:  # noqa: BLE001 - reported per app
                    errs.append(f"{i.display_name}: {self.explain(e)}")
                rep.advance(1)
            return errs

        errs = await self.job("Removing apps", run, cancellable=False, quiet=True)
        if errs is FAILED:
            self._load(False)
            return
        if errs:
            await self.message("Some apps couldn't be removed", "\n".join(errs), error=True)
        else:
            self.table.clear_marks()
        self._load(False)
