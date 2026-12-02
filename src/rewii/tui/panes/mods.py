"""Cheats (codes for the games on the drive) and Mods (Riivolution) - two sections."""
from __future__ import annotations

from typing import Any, Optional
from collections.abc import Callable

from textual import on, work
from textual.app import ComposeResult
from textual.containers import Horizontal
from rich.text import Text
from textual.widgets import Button, DataTable, Label, Static

from ...core import games as G
from ...core.layout import DriveLayout
from ..base import FAILED, NO_DRIVE, Pane, action, titles
from ..widgets import MarkTable


async def choose_cheats(pane: Pane, g: G.Game) -> bool:
    """Download a game's cheat list and let the user pick; saves them on the drive.
    True when the cheats on the drive changed. Used by Cheats and by a game's details."""
    lay = pane.need_drive()
    if lay is None:
        return False
    from ...core import cheats
    from ..widgets import CheatPicker
    # a quick download: it doesn't take the job bar, so it works while a long copy is running
    cf = await pane.bg(f"Getting cheats for {g.title}", lambda: cheats.fetch_cheats(lay, g.game_id))
    if cf is FAILED:
        return False
    if cf is None:
        await pane.message("No cheats", f"No cheat codes are available for {g.title} [{g.game_id}].")
        return False

    def current() -> tuple[list[int], dict[int, dict[str, str]]]:
        gct = cheats.gct_path(lay, g.game_id)
        if not gct.is_file():
            return [], {}
        data = gct.read_bytes()
        return cheats.selected_in_gct(cf, data), cheats.values_in_gct(cf, data)

    pre = await pane.bg("Reading the saved cheats", current)
    sel0, vals0 = ([], {}) if pre is FAILED else pre
    res = await pane.app.push_screen_wait(CheatPicker(g.title, cf.cheats, sel0, vals0))
    if res is None:
        return False
    sel, values = res
    saved = await pane.bg("Saving cheats", lambda: cheats.build_gct(
        lay, g.game_id, [cf.cheats[i] for i in sel], values))
    if saved is FAILED:
        return False
    if not sel:
        pane.app.notify(f"Cheats turned off for {g.title}")
    elif g.is_wii:
        await pane.message("Cheats saved", f"{len(sel)} cheat(s) saved for {g.title}.\n\n"
                           "In USB Loader GX, open the game's settings and set Ocarina to On.")
    else:
        await pane.message("Cheats saved", f"{len(sel)} cheat(s) saved for {g.title}.\n\n"
                           "USB Loader GX: turn on Cheats in the game's Nintendont settings. A GameCube "
                           "channel uses them if you create it again (Games → Create channels).")
    return True


class CheatsPane(Pane):
    NEEDS_DRIVE = "Cheats are chosen for the games on the drive."

    def __init__(self, **kw: Any) -> None:
        super().__init__(**kw)
        self.games: dict[str, G.Game] = {}       # by row key

    def compose(self) -> ComposeResult:
        yield Label("Cheats", classes="title")
        yield Static("Cheat codes for the games on the drive. Double-click a game to choose its cheats.", classes="hint")
        yield MarkTable(id="cheatlist")
        yield Static("", id="summary", markup=False)

    def on_mount(self) -> None:
        self.query_one("#cheatlist", MarkTable).set_columns("Game", "ID", "Cheats", checkboxes=False, sort=0)

    def reload(self) -> None:
        self._scan()

    @work(thread=True, exclusive=True, group="cheats-scan")
    def _scan(self) -> None:
        self.scan("Reading the games", self._read, lambda found: self._fill(*found))

    def _read(self, lay: Optional[DriveLayout]) -> tuple[list[G.Game], set[str]]:
        from ...core import cheats
        if lay is None:
            return [], set()
        games = [g for g in G.scan_drive(lay, self.rapp.title_lookup) if g.disc_number == 0]
        return games, {g.game_id for g in games if cheats.gct_path(lay, g.game_id).is_file()}

    def _fill(self, games: list[G.Game], on: set[str]) -> None:
        self.games = {g.key: g for g in games}
        self.query_one("#cheatlist", MarkTable).fill(
            [(key, [g.title, g.game_id, Text("On", style="bold green") if g.game_id in on else "Off"])
             for key, g in self.games.items()])
        self.query_one("#summary", Static).update(
            NO_DRIVE if not self.layout_ else f"{len(games)} games · cheats on for {len(on)}")

    @on(DataTable.RowSelected, "#cheatlist")
    def _open(self, ev: DataTable.RowSelected) -> None:
        g = self.games.get(str(ev.row_key.value))
        if g is not None:
            self.action_choose(g)

    @action("cheats")
    async def action_choose(self, g: G.Game) -> None:
        if await choose_cheats(self, g):
            self.reload()


class ModsPane(Pane):
    NEEDS_DRIVE = "Mods are added to the drive."

    def __init__(self, **kw: Any) -> None:
        super().__init__(**kw)
        self.mods: dict[str, Any] = {}           # by name (the row key)

    def compose(self) -> ComposeResult:
        yield Label("Mods", classes="title")
        yield Static("Riivolution mods (e.g., new levels and tracks). They play from the game disc with the Riivolution app.", classes="hint")
        with Horizontal(classes="toolbar"):
            yield Button("Add a mod…", id="addmod", variant="primary")
            yield Button("Remove", id="rmmod", disabled=True)
            yield Static("", id="modlist-count", classes="selcount")
        yield MarkTable(id="modlist")
        yield Static("", id="summary", markup=False)

    def on_mount(self) -> None:
        self.query_one("#modlist", MarkTable).set_columns("Mod", "For games", "Added by", sort=0)

    def button_actions(self) -> dict[str, Callable[[], Any]]:
        return {"addmod": self.action_addmod, "rmmod": self.action_rmmod}

    def reload(self) -> None:
        self._scan()

    @work(thread=True, exclusive=True, group="mods-scan")
    def _scan(self) -> None:
        self.scan("Reading the mods", self._read, self._fill)

    @staticmethod
    def _read(lay: Optional[DriveLayout]) -> list[Any]:
        from ...core import riivolution as RV
        return RV.list_installed_mods(lay) if lay is not None else []

    def _fill(self, mods: list[Any]) -> None:
        self.mods = {m.name: m for m in mods}
        self.query_one("#modlist", MarkTable).fill(
            [(m.name, [m.name, ", ".join(m.games) or "any", "ReWii" if m.managed else "you (by hand)"])
             for m in mods])
        self.query_one("#summary", Static).update(
            NO_DRIVE if not self.layout_ else f"{len(mods)} mod(s) on the drive")

    def _ticked(self) -> list[Any]:
        """The ticked mods that ReWii added (the ones it can remove)."""
        keys = self.query_one("#modlist", MarkTable).selected_keys()
        return [self.mods[k] for k in keys if k in self.mods and self.mods[k].managed]

    @on(MarkTable.MarksChanged)
    def _marks(self) -> None:
        self.query_one("#rmmod", Button).disabled = not self._ticked()

    # ------------------------------------------------------------------ mods
    @action("mods")
    async def action_addmod(self) -> None:
        lay = self.need_drive()
        if lay is None:
            return
        from ...core import riivolution as RV
        picked = await self.pick("Choose a Riivolution mod (.zip file, or its folder)", exts={".zip"}, either=True)
        if not picked:
            return
        src = picked[0]
        res = await self.job("Adding the mod", lambda p, c: RV.install_mod(src, lay, progress=p, cancel=c),
                             quiet=True)
        self.reload()
        if res is FAILED:
            return
        body = f"{res.name}: {len(res.placed)} file(s)/folder(s) put on the drive."
        if res.warnings:
            body += "\n\nCheck these:\n" + "\n".join(f"• {w}" for w in res.warnings)
        body += ("\n\nOn the Wii: insert the game disc, start Riivolution from the Homebrew Channel and "
                 "turn the mod on.")
        await self.message("Mod added", body, error=bool(res.warnings))

    @action("mods")
    async def action_rmmod(self) -> None:
        lay = self.need_drive()
        if lay is None:
            return
        from ...core import riivolution as RV
        mods = self._ticked()
        if not mods:
            self.app.notify("Select mods ReWii added (mods added by hand have to be removed by hand)",
                            severity="warning")
            return
        if not await self.confirm("Remove mods", "Remove these mods from the drive? Files other mods use "
                                  "stay.\n" + titles([x.name for x in mods]), danger=True, yes="Remove"):
            return

        def run() -> int:
            return sum(len(RV.remove_mod(lay, x.name)) for x in mods)

        n = await self.bg("Removing mods", run)
        self.query_one("#modlist", MarkTable).clear_marks()
        self.reload()
        if n is not FAILED:
            self.app.notify(f"Removed {len(mods)} mod(s) ({n} files)")
