"""Homebrew: browse, install and update apps from the Open Shop Channel."""
from __future__ import annotations

from typing import Any, Optional
from collections.abc import Callable

from textual import on, work
from textual.app import ComposeResult
from textual.containers import Horizontal
from textual.widgets import Button, Input, Label, Select, Static, Tab, Tabs

from ...core import osc
from ...core.progress import UNIT_STEPS, Cancelled, Reporter
from ..base import FAILED, Pane, titles
from ..widgets import MarkTable, human_size, set_count_label


REC = "__recommended__"      # the "★ Recommended" category: what ReWii suggests for every Wii


class HomebrewPane(Pane):
    DEFAULT_CSS = """
    HomebrewPane #show { margin-bottom: 1; }
    """

    def __init__(self, **kw: Any) -> None:
        super().__init__(**kw)
        self.apps: list[osc.App] = []
        self.installed: dict[str, osc.InstalledApp] = {}     # slug or "dir:<folder>" -> installed
        self.updates: dict[str, osc.App] = {}
        self.text = ""
        self.cat: Optional[str] = None
        self.only_installed = True
        self._tab_chosen = False
        self._loaded = False
        self._auto_tab: Optional[str] = None
        self._cats: list[str] = []

    @property
    def table(self) -> MarkTable:
        return self.query_one("#t", MarkTable)

    def compose(self) -> ComposeResult:
        yield Label("Homebrew", classes="title")
        yield Static("Apps from the Open Shop Channel, installed into apps/ on the drive. They show up "
                     "in the Homebrew Channel. ★ marks the apps ReWii recommends for every Wii (pick the "
                     "'★ Recommended' category to see just those). Tick apps with the boxes, then use the "
                     "buttons. Nothing changes until you confirm.",
                     classes="hint")
        with Horizontal(classes="toolbar"):
            yield Button("Install", id="install", variant="primary", disabled=True)
            yield Button("Update", id="update", disabled=True)
            yield Button("Uninstall", id="remove", disabled=True)
            yield Button("Details", id="details", disabled=True)
            yield Button("Update all", id="updall", disabled=True)
            yield Button("Update Homebrew Channel…", id="hbc",
                         tooltip="Puts the official HackMii installer on the drive, to update the Homebrew "
                         "Channel (and BootMii) inside the Wii.")
        yield Tabs(Tab("Installed on the drive", id="inst"), Tab("Browse all apps", id="all"), id="show")
        with Horizontal(classes="toolbar"):
            yield Input(placeholder="Search apps…", id="q")
            yield Select([("All categories", "")], value="", allow_blank=False, id="cat")
        yield Static("", id="t-count", classes="selcount")
        yield MarkTable(id="t")
        yield Static("", id="summary", markup=False)

    def on_mount(self) -> None:
        self.table.set_columns("★", "App", "Category", "Latest", "Installed", "Size", "By")

    def button_actions(self) -> dict[str, Callable[[], Any]]:
        return {"install": self.action_install, "update": self.action_update,
                "updall": self.action_updall, "remove": self.action_remove, "hbc": self.action_hbc,
                "details": self.action_details}

    def _recommended(self) -> set[str]:
        return {i.slug for i in osc.starter_kit(self._platform(), "all")}

    @work(exclusive=True, group="hb")
    async def action_hbc(self) -> None:
        lay = self.need_drive()
        if lay is None:
            return
        from ...core import sysfiles
        res = await self.job("Getting the HackMii installer", lambda p, c: sysfiles.stage_hackmii(lay, p, c),
                             cancellable=False)
        if res is not FAILED:
            self.rapp.show_guide("update-hbc")
            await self.message("Ready", "The HackMii installer is on the drive. Follow the steps in the guide.")

    def reload(self) -> None:
        self._load(False)

    @work(thread=True, exclusive=True, group="hb-load")
    def _load(self, refresh: bool) -> None:
        err = ""
        try:
            try:
                apps = osc.fetch_index(refresh)
            except Exception as e:  # noqa: BLE001 - offline: show what is installed anyway
                apps, err = [], str(e) or type(e).__name__
            lay = self.layout_
            inst = osc.installed_apps(lay) if lay else []
            installed: dict[str, osc.InstalledApp] = {}
            for i in inst:
                a = osc.match_app(i, apps)
                key = a.slug if a else "dir:" + i.folder
                # a misplaced (nested) copy never hides the real install of the same app
                if key in installed and (i.nested or not installed[key].nested):
                    key = "dir:" + str(i.path)
                installed[key] = i
            updates = {a.slug: a for a in osc.update_available(inst, apps).values()}
        except Exception as e:  # noqa: BLE001 - an unreadable drive must not close the app
            self.scan_failed("Reading the apps", e)
            return
        self.from_thread(self._set, apps, installed, updates, err)

    def _set(self, apps: list[osc.App], installed: dict[str, osc.InstalledApp],
             updates: dict[str, osc.App], err: str) -> None:
        self.apps, self.installed, self.updates = apps, installed, updates
        cats = sorted({a.category for a in apps if a.category})
        if cats != self._cats:           # only rebuild the dropdown when it changed (keeps the choice)
            self._cats = cats
            sel = self.query_one("#cat", Select)
            with sel.prevent(Select.Changed):
                sel.set_options([("All categories", ""), ("★ Recommended", REC)] + [(c.title(), c) for c in cats])
                if self.cat in cats or self.cat == REC:
                    sel.value = self.cat
                else:
                    self.cat = None
        if err:
            self.app.notify(f"Couldn't load the app list: {err}", severity="error")
        if not self._tab_chosen:
            # start on the drive's apps, or on the shop when there are none yet
            want = "inst" if installed else "all"
            self.only_installed = want == "inst"
            tabs = self.query_one("#show", Tabs)
            if tabs.active != want:
                self._auto_tab = want
                tabs.active = want
        self._loaded = True
        self._fill()

    def _platform(self) -> str:
        return self.settings.console_type or ""

    def _fill(self) -> None:
        rows = []
        rec = self._recommended()
        cat = None if self.cat in (None, "", REC) else self.cat
        for a in osc.search(self.apps, self.text, cat, self._platform() or None):
            if self.cat == REC and a.slug not in rec:
                continue
            inst = self.installed.get(a.slug)
            if self.only_installed and not inst:
                continue
            ver = inst.version if inst else ""
            if a.slug in self.updates:
                ver += "  (update)"
            rows.append((a.slug, ["★" if a.slug in rec else "", a.name, a.category, a.version, ver or "-",
                                  human_size(a.file_size), a.author[:20]]))
        if self.only_installed:
            words = self.text.casefold().split()
            for k, i in self.installed.items():
                if k.startswith("dir:") and all(w in i.display_name.casefold() for w in words):
                    rows.append((k, ["", i.display_name, "(not from the shop)" if not i.nested else "(misplaced copy)",
                                     "", i.version or "?", "", i.coder[:20]]))
        self.table.fill(rows)
        n_up = len(self.updates)
        empty = (" · nothing installed yet - see 'Browse all apps'"
                 if self.only_installed and not self.installed else "")
        self.query_one("#summary", Static).update(
            f"{len(self.apps)} apps available · {len(self.installed)} installed" +
            (f" · {n_up} update(s)" if n_up else "") + ("" if self.layout_ else " · no drive selected") + empty)
        self._sync_buttons()

    def _refilter(self) -> None:
        self.table.clear_marks()       # ticks never apply to rows you can no longer see
        self._fill()

    @on(Input.Changed, "#q")
    def _q(self, ev: Input.Changed) -> None:
        if ev.value != self.text:
            self.text = ev.value
            self._refilter()

    @on(Select.Changed, "#cat")
    def _c(self, ev: Select.Changed) -> None:
        new = str(ev.value) if isinstance(ev.value, str) and ev.value else None
        if new != self.cat:
            self.cat = new
            self._refilter()

    @on(Tabs.TabActivated, "#show")
    def _s(self, ev: Tabs.TabActivated) -> None:
        new = ev.tab.id == "inst"
        if self._loaded and ev.tab.id != self._auto_tab:
            self._tab_chosen = True           # the user picked it: keep it from now on
        self._auto_tab = None
        if new != self.only_installed:
            self.only_installed = new
            self._refilter()

    @on(MarkTable.MarksChanged)
    def _marks(self) -> None:
        self._sync_buttons()

    def _to_install(self) -> list[osc.App]:
        return [a for a in self._sel_apps() if a.slug not in self.installed]

    def _to_update(self) -> list[osc.App]:
        return [a for a in self._sel_apps() if a.slug in self.updates]

    def _to_remove(self) -> list[osc.InstalledApp]:
        return [self.installed[k] for k in self.table.selected_keys() if k in self.installed]

    def _sync_buttons(self) -> None:
        """Each button says how many of the ticked apps it would act on."""
        for bid, word, n in (("install", "Install", len(self._to_install())),
                             ("update", "Update", len(self._to_update())),
                             ("remove", "Uninstall", len(self._to_remove())),
                             ("updall", "Update all", len(self.updates))):
            set_count_label(self.query_one(f"#{bid}", Button), word, n)
        self.query_one("#details", Button).disabled = len(self.table.selected_keys()) != 1

    def _sel_apps(self) -> list[osc.App]:
        return [a for a in (osc.find_app(self.apps, k) for k in self.table.selected_keys()) if a]

    def _cur_app(self) -> Optional[osc.App]:
        k = self.table.current_key()
        return osc.find_app(self.apps, k) if k else None


    @work(exclusive=True, group="hb")
    async def action_details(self) -> None:
        apps = self._sel_apps()
        if len(apps) != 1:
            self.app.notify("Tick one app to see its details", severity="warning")
            return
        a = apps[0]
        inst = self.installed.get(a.slug)
        body = (f"{a.description_short}\n\n{a.description_long[:1500]}\n\n"
                f"Version {a.version} by {a.author} · {a.category} · {human_size(a.file_size)}\n"
                f"Works on: {', '.join(a.supported_platforms) or '?'}\n"
                f"Installed: {inst.version if inst else 'no'}")
        if a.writes_to_nand:
            body += "\n\nNote: this app changes the Wii's system memory - use with care."
        await self.message(a.name, body)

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

    @work(exclusive=True, group="hb")
    async def action_install(self) -> None:
        await self._confirm_install(self._to_install(), "Install")

    @work(exclusive=True, group="hb")
    async def action_update(self) -> None:
        await self._confirm_install(self._to_update(), "Update")

    async def _confirm_install(self, apps: list[osc.App], verb: str) -> None:
        if not apps:
            self.app.notify("Tick apps first", severity="warning")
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
            body += ("\n\nHeads up: these change the Wii's system memory when you run them - make "
                     "sure you have a NAND backup first:\n" + titles(nand))
        if not await self.confirm(f"{verb} {len(apps)} app(s)" if len(apps) > 1 else f"{verb} {apps[0].name}",
                                  body, yes=verb):
            return
        await self._install(apps)

    @work(exclusive=True, group="hb")
    async def action_updall(self) -> None:
        if not self.updates:
            self.app.notify("Everything is up to date")
            return
        ups = list(self.updates.values())
        lines = [f"{a.name}: {(self.installed[a.slug].version or '?') if a.slug in self.installed else '?'}"
                 f" → {a.version}" for a in ups]
        if await self.confirm("Update all", "Update these apps on the drive:\n\n" + titles(lines), yes="Update"):
            await self._install(ups)

    @work(exclusive=True, group="hb")
    async def action_remove(self) -> None:
        layout = self.need_drive()
        if layout is None:
            return
        targets = self._to_remove()
        if not targets:
            self.app.notify("Select installed apps", severity="warning")
            return
        if any(i.nested for i in targets):
            self.app.notify("Misplaced copies are fixed in the Drive section, not removed here",
                            severity="warning")
            return
        if not await self.confirm("Uninstall apps", f"Remove {len(targets)} app(s) from the drive?\n\n" +
                                  titles([i.display_name for i in targets]), danger=True, yes="Uninstall"):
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
