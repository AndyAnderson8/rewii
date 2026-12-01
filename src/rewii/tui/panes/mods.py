"""Cheats (codes for the games on the drive) and Mods (Riivolution) - two sections."""
from __future__ import annotations

from typing import Any
from collections.abc import Callable

from textual import on, work
from textual.app import ComposeResult
from textual.containers import Horizontal
from rich.text import Text
from textual.widgets import Button, DataTable, Label, Static

from ...core import games as G
from ..base import FAILED, Pane, titles
from ..widgets import MarkTable, set_count_label


class _Common(Pane):
    """What the Cheats and Mods sections share: the games and mods on the drive."""

    def __init__(self, **kw: Any) -> None:
        super().__init__(**kw)
        self.games: list[G.Game] = []
        self.cheats_on: set[str] = set()
        self.mods: list[Any] = []

    def reload(self) -> None:
        self._scan()

    @work(thread=True, exclusive=True, group="mods-scan")
    def _scan(self) -> None:
        from ...core import cheats
        from ...core import riivolution as RV
        games: list[G.Game] = []
        on: set[str] = set()
        mods: list[Any] = []
        try:
            lay = self.layout_
            if lay is not None and lay.connected():
                games = [g for g in G.scan_drive(lay, self.rapp.title_lookup) if g.disc_number == 0]
                on = {g.game_id for g in games if cheats.gct_path(lay, g.game_id).is_file()}
                mods = RV.list_installed_mods(lay)
        except Exception as e:  # noqa: BLE001 - an unreadable drive must not close the app
            self.scan_failed("Reading cheats and mods", e)
            return
        self.from_thread(self._fill, games, on, mods)

    def _fill(self, games: list[G.Game], on: set[str], mods: list[Any]) -> None:
        self.games, self.cheats_on, self.mods = games, on, mods
        self._show()

    def _show(self) -> None:
        raise NotImplementedError

    def _game(self, key: str) -> G.Game | None:
        return next((g for g in self.games if g.key == key), None)

    def _mod(self, name: str) -> Any:
        return next((m for m in self.mods if m.name == name), None)


async def choose_cheats(pane: Pane, g: G.Game) -> bool:
    """Download a game's cheat list and let the user pick; saves them on the drive.
    True when the cheats on the drive changed. Used by Cheats and by a game's details."""
    lay = pane.need_drive()
    if lay is None:
        return False
    from ...core import cheats
    from ..widgets import CheatPicker
    cf = await pane.job(f"Getting cheats for {g.title}", lambda p, c: cheats.fetch_cheats(lay, g.game_id),
                        cancellable=False, quiet=True)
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


class CheatsPane(_Common):
    def compose(self) -> ComposeResult:
        yield Label("Cheats", classes="title")
        yield Static("Cheat codes (Ocarina / Gecko) for the games on the drive: infinite lives, unlocked "
                     "characters… Double-click a game to choose its cheats (or turn them off). USB Loader "
                     "GX uses them when Ocarina is on in the game's settings; a GameCube channel uses "
                     "them if you create it again.", classes="hint")
        yield MarkTable(id="cheatlist")
        yield Static("", id="summary", markup=False)

    def on_mount(self) -> None:
        self.query_one("#cheatlist", MarkTable).set_columns("Game", "ID", "Cheats", checkboxes=False)

    def _show(self) -> None:
        self.query_one("#cheatlist", MarkTable).fill(
            [(g.key, [g.title, g.game_id, Text("On", style="bold green") if g.game_id in self.cheats_on else "Off"])
             for g in self.games])
        self.query_one("#summary", Static).update(
            "No drive selected - choose one in the Drive section." if not self.layout_ else
            f"{len(self.games)} games · cheats on for {len(self.cheats_on)}")

    @on(DataTable.RowSelected, "#cheatlist")
    def _open(self, ev: DataTable.RowSelected) -> None:
        g = self._game(str(ev.row_key.value))
        if g is not None:
            self.action_choose(g)

    @work(exclusive=True, group="mods")
    async def action_choose(self, g: G.Game) -> None:
        if await choose_cheats(self, g):
            self.reload()


class ModsPane(_Common):
    def compose(self) -> ComposeResult:
        yield Label("Mods", classes="title")
        yield Static("Riivolution mods change a game - new levels, tracks, translations. ReWii puts them "
                     "on the drive; you play them from the game's disc with the Riivolution app "
                     "(install it in Homebrew). They don't work with games started from the drive.",
                     classes="hint")
        with Horizontal(classes="toolbar"):
            yield Button("Add a mod…", id="addmod", variant="primary")
            yield Button("Remove", id="rmmod", disabled=True)
            yield Static("", id="modlist-count", classes="selcount")
        yield MarkTable(id="modlist")
        yield Static("", id="summary", markup=False)

    def on_mount(self) -> None:
        self.query_one("#modlist", MarkTable).set_columns("Mod", "For games", "Added by")

    def button_actions(self) -> dict[str, Callable[[], Any]]:
        return {"addmod": self.action_addmod, "rmmod": self.action_rmmod}

    def _show(self) -> None:
        self.query_one("#modlist", MarkTable).fill(
            [(m.name, [m.name, ", ".join(m.games) or "any", "ReWii" if m.managed else "you (by hand)"])
             for m in self.mods])
        self.query_one("#summary", Static).update(
            "No drive selected - choose one in the Drive section." if not self.layout_ else
            f"{len(self.mods)} mod(s) on the drive")
        self._marks()

    @on(MarkTable.MarksChanged)
    def _marks(self) -> None:
        m = self.query_one("#modlist", MarkTable)
        mods = [x for x in (self._mod(k) for k in m.selected_keys()) if x is not None]
        set_count_label(self.query_one("#rmmod", Button), "", sum(1 for x in mods if x.managed))

    # ------------------------------------------------------------------ mods
    @work(exclusive=True, group="mods")
    async def action_addmod(self) -> None:
        lay = self.need_drive()
        if lay is None:
            return
        from ...core import riivolution as RV
        picked = await self.pick("Choose a Riivolution mod (.zip file, or its folder)", exts={".zip"}, either=True)
        if not picked:
            return
        src = picked[0]
        res = await self.job("Adding the mod", lambda p, c: RV.install_mod(src, lay, settings=None),
                             cancellable=False, quiet=True)
        self.reload()
        if res is FAILED:
            return
        body = f"{res.name}: {len(res.placed)} file(s)/folder(s) put on the drive."
        if res.warnings:
            body += "\n\nCheck these:\n" + "\n".join(f"• {w}" for w in res.warnings)
        body += ("\n\nOn the Wii: insert the game disc, start Riivolution from the Homebrew Channel and "
                 "turn the mod on.")
        await self.message("Mod added", body, error=bool(res.warnings))

    @work(exclusive=True, group="mods")
    async def action_rmmod(self) -> None:
        lay = self.need_drive()
        if lay is None:
            return
        from ...core import riivolution as RV
        m = self.query_one("#modlist", MarkTable)
        mods = [x for x in (self._mod(k) for k in m.selected_keys()) if x and x.managed]
        if not mods:
            self.app.notify("Tick mods ReWii added (mods added by hand have to be removed by hand)",
                            severity="warning")
            return
        if not await self.confirm("Remove mods", "Remove these mods from the drive? Files other mods use "
                                  "stay.\n" + titles([x.name for x in mods]), danger=True, yes="Remove"):
            return

        def run() -> int:
            return sum(len(RV.remove_mod(lay, x.name)) for x in mods)

        n = await self.bg("Removing mods", run)
        m.clear_marks()
        self.reload()
        if n is not FAILED:
            self.app.notify(f"Removed {len(mods)} mod(s) ({n} files)")
