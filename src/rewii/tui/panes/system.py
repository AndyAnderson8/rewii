"""Wii System: things for the Wii itself (its NAND), in tabs, most important first - SysCheck,
NAND backup and rescue kit; cIOS, the 4.3 update, Priiloader; themes. Walkthroughs are in Guides."""
from __future__ import annotations

from typing import Any
from collections.abc import Callable

from textual import on, work
from textual.app import ComposeResult
from textual.containers import Grid, Vertical, VerticalScroll
from textual.widgets import Button, ContentSwitcher, Label, Static, Tab, Tabs

from ...core import guides as GD
from ...core.findings import Fix
from ..base import FAILED, Pane, kit_lines, severity_icon

# guide.prepare -> OSC slugs to install
PREPARE_APPS = {
    "nanddumper": ["nanddumper_ios"],
    "priiloader": ["priiloader", "LoadPriiloader"],
    "syscheck": ["SysCheckME"],
    "cleanrip": ["CleanRip"],
}
#: guide.prepare -> the SystemPane method that prepares it (instead of an app list)
PREPARE_ACTIONS = {"cios": "_cios", "hackmii": "_hackmii", "priiloader-hacks": "_hacks"}
#: SysCheck fix -> the guide that explains it
SYSCHECK_FIX_GUIDE: dict[str, str] = {
    Fix.INSTALL_PRIILOADER: "priiloader", Fix.INSTALL_D2X_CIOS: "cios",
    Fix.UPDATE_43: "recovery", Fix.RESTORE_IOS: "recovery", Fix.UPDATE_HBC: "update-hbc",
    Fix.INSTALL_HBC: "update-hbc", Fix.INSTALL_BOOTMII: "update-hbc"}


#: The tabs, most important first: (id, tab name, intro, [(button id, title, what it does, button)])
TABS: list[tuple[str, str, str, list[tuple[str, str, str, str]]]] = [
    ("protect", "Check & protect", "Do these first: find out what's on your Wii, and keep a backup of it "
     "so a brick can be undone.", [
        ("syscheck", "Check your Wii", "Reads the report SysCheck makes on the Wii: what's installed, "
         "what's missing, and what to do about it.", "Read SysCheck report…"),
        ("nandsave", "Back up the Wii itself", "Keeps the backup of the Wii's internal memory (its NAND) "
         "that nanddumper made, checked, in a folder you choose. Do this before changing anything.",
         "Save NAND backup…"),
        ("nandkit", "Rescue kit", "Puts a saved NAND backup and BootMii on an SD card, so BootMii can "
         "restore a bricked Wii. The one thing that needs an SD card.", "Make SD rescue kit…"),
    ]),
    ("software", "System software", "Files you install on the Wii itself (not on the drive), with an "
     "installer app ReWii puts on the drive. The Guides walk you through each.", [
        ("cios", "cIOS", "Needed to play games from the USB drive. Puts the d2x cIOS installer and the "
         "files it needs on the drive; you then run it on the Wii.", "Get cIOS files"),
        ("update", "Wii Menu 4.3", "Only for Wiis on an older Wii Menu (SysCheck tells you). Puts the "
         "official 4.3 update on the drive for YAWMME.", "Get 4.3 update files"),
        ("hacks", "Priiloader patches", "Priiloader guards against bricks and can patch the Wii Menu (skip "
         "the health warning, region-free discs…). Update its list of patches, or add one.",
         "Priiloader patches…"),
    ]),
    ("look", "Wii Menu themes", "Optional: change how the Wii Menu looks.", [
        ("themes", "Themes", "A theme (.csm file) changes the Wii Menu's colours, backgrounds and "
         "sounds. ReWii checks it matches your Wii Menu and puts it on the drive; the csm-installer "
         "app (ReWii can install it) applies it on the Wii. Have Priiloader installed first.",
         "Add a theme…"),
    ]),
]


class SystemPane(Pane):
    DEFAULT_CSS = """
    SystemPane ContentSwitcher { height: 1fr; }
    SystemPane .intro { color: $text-muted; margin-bottom: 1; }
    """

    def compose(self) -> ComposeResult:
        yield Label("Wii System", classes="title")
        yield Static("Things for the Wii itself (its internal memory), not the USB drive. Step-by-step "
                     "help is in Guides.", classes="hint")
        yield Tabs(*[Tab(name, id=tid) for tid, name, _i, _c in TABS], id="systabs")
        with ContentSwitcher(initial=f"{TABS[0][0]}-view"):
            for tid, _name, intro, cards in TABS:
                with VerticalScroll(id=f"{tid}-view"):
                    yield Static(intro, classes="intro")
                    with Grid(classes="cards"):
                        for n, (bid, head, body, button) in enumerate(cards):
                            with Vertical(classes="card" + (" -alt" if n % 2 else "")):
                                yield Label(head, classes="head")
                                yield Static(body, classes="body")
                                yield Button(button, id=bid, variant="primary" if n == 0 else "default")

    @on(Tabs.TabActivated, "#systabs")
    def _tab(self, ev: Tabs.TabActivated) -> None:
        self.query_one(ContentSwitcher).current = f"{ev.tab.id}-view"

    def button_actions(self) -> dict[str, Callable[[], Any]]:
        return {"syscheck": self.action_syscheck, "cios": self.action_cios,
                "update": self.action_update, "themes": self.action_themes,
                "hacks": self.action_hacks,
                "nandsave": self.action_nandsave, "nandkit": self.action_nandkit}

    @work(exclusive=True, group="sys")
    async def action_nandsave(self) -> None:
        from ._nand import save_nand_backup
        await save_nand_backup(self)

    @work(exclusive=True, group="sys")
    async def action_nandkit(self) -> None:
        from ._nand import make_rescue_kit
        await make_rescue_kit(self)

    # ------------------------------------------------------------------ prepare
    async def _install_slugs(self, slugs: list[str]) -> bool:
        """Install apps from the shop onto the drive. True only if every one is there afterwards."""
        from ...core import osc
        lay = self.need_drive()
        if lay is None:
            return False
        plat = self.settings.console_type
        rep = await self.job("Installing apps", lambda p, c: osc.install_starter_kit(lay, plat, slugs, p, c),
                             quiet=True)
        if rep is FAILED:
            return False
        lines, bad = kit_lines(rep)
        if bad or rep.unsupported:
            await self.message("Some apps weren't installed", "\n\n".join(lines), error=True)
            return False
        return True

    async def prepare_for_guide(self, g: GD.Guide) -> None:
        """What a guide's "Get the files" button does (the Guides section calls this)."""
        if not g.prepare or self.need_drive() is None:
            return
        if g.prepare in PREPARE_ACTIONS:
            await getattr(self, PREPARE_ACTIONS[g.prepare])()
            return
        slugs = PREPARE_APPS.get(g.prepare)
        if slugs and await self._install_slugs(slugs):
            await self.message("Ready", f"The files for “{g.title}” are on the drive. Follow the steps on the Wii.")

    async def _cios(self) -> None:
        from ...core import nus
        from ...core.wad import Refused
        s, lay = self.settings, self.need_drive()
        if lay is None or not await self.ensure_profile("The cIOS files differ per console and region."):
            return
        if s.console_type == "mini":
            from ...core import sysfiles
            if not await self.confirm("Wii mini cIOS", "The Wii mini uses the d2xl cIOS installer (from "
                                      "wii.hacks.guide). Put it on the drive?\n\nOn the Wii: Homebrew Channel → "
                                      "d2x cIOS Installer (mini) → base 57, slot 249 → Install."):
                return
            await self.job("Getting the d2xl installer", lambda p, c: sysfiles.stage_d2xl_mini(lay, p, c),
                           cancellable=False)
            return
        try:
            entries = nus.cios_entries(s)
        except Refused as e:
            await self.message("Not available", str(e), error=True)
            return
        if not await self.confirm("cIOS files", "Download these from Nintendo's servers to the drive:\n  " +
                                  "\n  ".join(e.filename for e in entries) +
                                  "\n\nand install the d2x cIOS installer app?", yes="Download"):
            return
        res = await self.job("Downloading cIOS base files", lambda p, c: nus.prepare_cios_files(lay, s, p, c))
        if res is FAILED:
            return
        slug = "d2x-cios-installer-vwii" if s.console_type == "vwii" else "d2x-cios-installer"
        if await self._install_slugs([slug]):
            self.rapp.show_guide("cios")
            await self.message("Ready", "Now follow the cIOS guide on the Wii.")

    @work(exclusive=True, group="sys")
    async def action_cios(self) -> None:
        if self.need_drive() is not None:
            await self._cios()

    @work(exclusive=True, group="sys")
    async def action_update(self) -> None:
        lay = self.need_drive()
        if lay is None:
            return
        from ...core import nus
        from ...core.wad import Refused
        s = self.settings
        if not await self.ensure_profile("The update differs per console and region.") \
                or not await self.ensure_not_korean_changed():
            return
        try:
            entries = nus.update_43_entries(s)
        except Refused as e:
            await self.message("Not available", str(e), error=True)
            return
        if not await self.confirm(
                "Update to System Menu 4.3",
                "Only needed if your Wii is on an older System Menu (SysCheck tells you).\n\nDownloads:\n  " +
                "\n  ".join(e.filename for e in entries) +
                "\n\ninto the drive's wad/ folder. Install them with YAWMME: the two IOS first, then the System "
                "Menu. Have Priiloader and a NAND backup first!", yes="Download"):
            return
        await self.job("Downloading update files", lambda p, c: nus.prepare_update_43(lay, s, p, c))

    # ------------------------------------------------------------------ HBC / Priiloader / BootMii
    async def _hackmii(self) -> None:
        lay = self.need_drive()
        if lay is None:
            return
        from ...core import sysfiles
        res = await self.job("Getting the HackMii installer", lambda p, c: sysfiles.stage_hackmii(lay, p, c),
                             cancellable=False)
        if res is not FAILED:
            self.rapp.show_guide("update-hbc")
            await self.message("Ready", "The HackMii installer is on the drive. Follow the steps in the guide.")

    async def _hacks(self) -> None:
        lay = self.need_drive()
        if lay is None:
            return
        from ...core import sysfiles
        from ..widgets import PromptText

        def names() -> list[str]:
            p = sysfiles.hacks_path(lay)
            return sysfiles.hack_names(p.read_text("utf-8", "replace")) if p.is_file() else []

        have = await self.bg("Reading the hack list", names)
        if have is FAILED:
            return
        ch = await self.choose(
            "Priiloader hacks",
            (f"The drive has {len(have)} hacks in apps/priiloader/hacks_hash.ini." if have else
             "No Priiloader hack list on the drive yet.") +
            "\n\nUpdate to the newest official list, or add a patch you generated?",
            a="Update list", b="Add a patch")
        if ch is None:
            return
        if ch == "a":
            res = await self.job("Updating hack list", lambda pr, c: sysfiles.update_priiloader_hacks(lay, pr, c),
                                 cancellable=False, quiet=True)
            if res is not FAILED:
                await self.message("Hack list updated", f"Priiloader {res[1]} hack list saved to {res[0]}.\n\n"
                                   "Turn hacks on in Priiloader → System Menu Hacks.")
            return
        text = await self.app.push_screen_wait(PromptText(
            "Add a Priiloader patch", "Paste the patch text (it starts with a [Name] line):"))
        if not text:
            return
        if await self.bg("Adding the patch", lambda: sysfiles.add_custom_hack(lay, text)) is FAILED:
            return
        await self.message("Patch added", "Now enable it on the Wii: hold RESET at power-on → Priiloader → "
                           "System Menu Hacks.")

    @work(exclusive=True, group="sys")
    async def action_hacks(self) -> None:
        await self._hacks()

    # ------------------------------------------------------------------ syscheck
    @work(exclusive=True, group="sys")
    async def action_syscheck(self) -> None:
        from ...core import syscheck as SC
        lay = self.layout_
        path = SC.find_syscheck(lay) if lay else None
        if path is None:
            picked = await self.pick("Find syscheck.csv", exts={".csv", ".txt"})
            if not picked:
                return
            path = picked[0]
        report = path
        r = await self.bg("Reading the SysCheck report", lambda: SC.read_syscheck(report))
        if r is FAILED:
            return
        lines = [f"System Menu: {r.sysmenu or '?'}   Region: {r.region or '?'}   Console: {r.console_type or '?'}",
                 f"Homebrew Channel: {'.'.join(map(str, r.hbc_version)) if r.hbc_version else 'not found'}   "
                 f"Priiloader: {'yes' if r.priiloader else 'no'}"]
        cios = [i for slot, i in sorted(r.ios.items()) if 200 <= slot <= 255 and not i.stub and i.base]
        if cios:
            lines.append("cIOS: " + ", ".join(f"{i.slot}[{i.base}] {i.info}".strip() for i in cios))
        lines.append("")
        lines += [f"{severity_icon(f.severity)} {f.message}" for f in r.findings] or ["✔ Everything needed is installed."]
        s = self.settings
        ct, rg = SC.profile_from_syscheck(r, s.console_type)
        changed = bool(ct and rg and (ct != s.console_type or rg != s.console_region))
        if changed:
            lines.append(f"\nSettings will be updated: console {ct}, region {rg}.")
            s.console_type, s.console_region = ct, rg
        if changed or r.korean_region_changed != s.korean_region_changed or not s.korean_known:
            s.korean_region_changed, s.korean_known = r.korean_region_changed, True
            self.rapp.save_settings()
        await self.message("SysCheck report", "\n".join(lines))
        fixes = [f.fix for f in r.findings if f.fix in SYSCHECK_FIX_GUIDE]
        if fixes:
            self.rapp.show_guide(SYSCHECK_FIX_GUIDE[fixes[0]])

    # ------------------------------------------------------------------ themes / mods
    @work(exclusive=True, group="sys")
    async def action_themes(self) -> None:
        lay = self.need_drive()
        if lay is None:
            return
        from ...core import themes as TH
        staged = await self.bg("Reading the themes folder", lambda: TH.list_staged_themes(lay))
        if staged is FAILED:
            return
        if staged:
            # what is already waiting on the drive for csm-installer
            rows = "\n".join(
                f"  {t.path.name}" + (f"   ({', '.join(x for x in (t.version_label, t.region_name) if x)})"
                                      if t.version_label or t.region_name else "")
                for t in staged)
            ch = await self.choose("Themes", f"Themes on the drive (in themes/), ready for csm-installer:\n{rows}",
                                   a="Add a theme…", b="Done")
            if ch != "a":
                return
        picked = await self.pick("Choose a .csm theme", exts={".csm", ".app"})
        if not picked:
            return
        src, s = picked[0], self.settings
        if not await self.ensure_profile("Themes are made for one Wii Menu version and region."):
            return
        st = await self.bg("Checking the theme", lambda: TH.stage_theme(
            src, lay, console_type=s.console_type, region=s.console_region))
        if st is FAILED:
            return
        notes = "".join(f"\n• {w}" for w in st.warnings)
        has_app = (lay.apps / "csm-installer").is_dir()
        await self.message("Theme ready", f"Copied to {st.dest}.\n\nOn the Wii: Homebrew Channel → csm-installer "
                           "→ pick the theme." + (f"\n\nImportant:{notes}" if notes else ""))
        if not has_app and await self.confirm("csm-installer", "The csm-installer app applies themes on the Wii. "
                                              "Put it on the drive now?", yes="Install it", no="Not now"):
            await self._install_slugs(["csm-installer"])

