"""Headless tests for the terminal app (Textual pilot). No network, no real drives."""

from __future__ import annotations

import asyncio
import sys
from pathlib import Path

import pytest
from textual.widgets import Button, Input, Label, Select, Static

from fakedisc import make_wii_iso
from rewii.core import backup as BK
from rewii.core import drives as DR
from rewii.core import games as G
from rewii.core import osc
from rewii.core import wad as W
from rewii.core.cheats import Cheat
from rewii.core.config import Settings
from rewii.tui import widgets as Wd
from rewii.tui import app as app_module
from rewii.tui.app import ReWiiApp
from rewii.tui.base import FAILED
from rewii.tui.panes.games import build_rows

SIZE = (160, 50)


@pytest.fixture(autouse=True)
def _isolated(tmp_path, monkeypatch):
    """Settings/cache in the temp dir, no background downloads, no sockets, no real drives."""
    monkeypatch.setattr(Settings, "path", classmethod(lambda cls: tmp_path / "cfg" / "settings.json"))
    monkeypatch.setattr(ReWiiApp, "load_titles", lambda self: None)
    monkeypatch.setattr(ReWiiApp, "check_update", lambda self: None)
    monkeypatch.setattr(osc, "fetch_index", lambda refresh=False: [])
    monkeypatch.setattr(DR, "list_drives", lambda *a, **k: [])
    # no background reading of other sections or polling of the drive, unless a test turns
    # them on (they make timing-sensitive tests flaky on a busy machine)
    monkeypatch.setattr(app_module, "PREFETCH", ())
    monkeypatch.setattr(app_module, "POLL_SECONDS", 3600.0)
    # the network is blocked for every test in conftest.py (sockets themselves must keep
    # working: on Windows the event loop needs a loopback socket pair)


@pytest.fixture(autouse=True)
def _no_real_drives(monkeypatch):
    """The Drive section lists the computer's drives (and refreshes the list by itself);
    tests never look at the real ones - on Windows that is slow, and a scan still running
    when a test ends fails it. Tests that need drives patch ``list_drives`` themselves."""
    monkeypatch.setattr(DR, "list_drives", lambda *a, **k: [])


def make_app(tmp_path: Path, drive: bool = True, **settings) -> ReWiiApp:
    (tmp_path / "drive").mkdir(exist_ok=True)
    settings.setdefault("first_run_done", True)
    settings.setdefault("auto_covers", False)  # no background downloads unless a test wants them
    s = Settings(**settings)
    return ReWiiApp(settings=s, drive=(tmp_path / "drive") if drive else None)


def items(table) -> list[str]:
    """The row keys of a list, without its group headings."""
    return table.item_keys()


async def settle(pilot, n: int = 4) -> None:
    """Let workers/threads make progress, then wait for the screen to catch up (once)."""
    for _ in range(n):
        await asyncio.sleep(0.01)
    await pilot.pause()


async def until(pilot, cond, what: str = "condition", tries: int = 200) -> None:
    for _ in range(tries * 2):
        if cond():
            return
        await asyncio.sleep(0.01)
    raise AssertionError(f"timed out waiting for {what}")


async def dialog(pilot, kind=None):
    """Wait for a modal dialog (optionally of a given class) and return it."""
    app = pilot.app
    await until(
        pilot,
        lambda: len(app.screen_stack) > 1 and (kind is None or isinstance(app.screen, kind)),
        f"dialog {kind.__name__ if kind else ''}",
    )
    await settle(pilot, 2)
    return app.screen


async def closed(pilot) -> None:
    await until(pilot, lambda: len(pilot.app.screen_stack) == 1, "dialogs to close")


def drive_game(tmp_path: Path, gid: str, title: str) -> Path:
    f = tmp_path / "drive" / "wbfs" / f"{title} [{gid}]" / f"{gid}.iso"
    f.parent.mkdir(parents=True)
    make_wii_iso(f, gid, title)
    return f


async def open_games(pilot, tmp_path, n_rows: int):
    app = pilot.app
    app.action_section("games")
    pane = app.pane("games")
    await until(pilot, lambda: len(items(pane.table)) == n_rows, f"{n_rows} game rows")
    await settle(pilot)
    return pane


# --------------------------------------------------------------------------- marking / selection
async def test_ticked_rows_hidden_by_the_filter_are_not_acted_on(tmp_path):
    files = {
        t: drive_game(tmp_path, gid, t) for gid, t in (("RAAE01", "Alpha"), ("RBBE01", "Beta"), ("RCCE01", "Gamma"))
    }
    app = make_app(tmp_path)
    async with app.run_test(size=SIZE) as pilot:
        pane = await open_games(pilot, tmp_path, 3)
        assert app.focused is pane.table  # shortcuts work right after switching section
        await pilot.press("space", "space")
        assert pane.table.marked == {"RAAE01:0", "RBBE01:0"}
        assert [r.any.title for r in pane._selected()] == ["Alpha", "Beta"]  # display order

        assert not pane.query_one("#remove", Button).disabled
        assert "2 selected" in str(pane.query_one("#table-count", Static).render())
        pane.query_one("#filter", Input).value = "gamma"
        await settle(pilot)
        assert len(items(pane.table)) == 1
        assert pane.table.marked == set() and pane._selected() == []  # only ticks count
        assert pane.query_one("#remove", Button).disabled
        pane.table.toggle_all()  # the header checkbox
        await settle(pilot)
        assert [r.any.title for r in pane._selected()] == ["Gamma"]

        pane.query_one("#remove", Button).press()
        dlg = await dialog(pilot, Wd.Confirm)
        assert "Delete 1 game(s)" in dlg.body and "Gamma" in dlg.body  # titles are always listed
        assert "Alpha" not in dlg.body and "Beta" not in dlg.body
        dlg.query_one("#yes", Button).press()
        await until(pilot, lambda: not files["Gamma"].exists(), "Gamma to be deleted")
        await until(pilot, lambda: not app.job_bar.busy, "the delete job to finish")
        await closed(pilot)
    assert files["Alpha"].exists() and files["Beta"].exists()
    assert app.return_code in (None, 0)


async def test_marktable_selection_is_marked_and_visible_in_display_order(tmp_path):
    app = make_app(tmp_path)
    async with app.run_test(size=SIZE):
        t = Wd.MarkTable()
        await app.mount(t)
        t.set_columns("Name")
        t.fill([("a", ["A"]), ("b", ["B"]), ("c", ["C"])])
        assert t.selected_keys() == []  # the highlighted row is NOT selected
        t.marked = {"c", "a", "gone"}
        assert t.selected_keys() == ["a", "c"]
        t.fill([("c", ["C"]), ("b", ["B"])])  # "a" is filtered out
        assert t.marked == {"c"} and t.selected_keys() == ["c"]
        t.clear_marks()
        t.fill([])
        assert t.selected_keys() == []


def _game(gid: str, path: str, title: str = "T", platform: str = "wii") -> G.Game:
    return G.Game(gid, title, title, platform, 0, "NTSC-U", "ISO", Path(path), [Path(path)], 1, "drive")


def _wad(path: str, game_id: str | None, ascii_id: str = "UAAE", contents: tuple[str, ...] = ()) -> W.WadInfo:
    w = W.WadInfo(
        path=Path(path),
        title_id="00010001" + ascii_id.encode().hex(),
        title_ascii=ascii_id,
        title_type="Channel",
        name=Path(path).stem,
        region="NTSC-U",
        id_region="NTSC-U",
        version=1,
        required_ios=58,
        file_size=10,
        installed_size=10,
        num_contents=2,
        common_key_index=0,
        platform="wii",
        signed=False,
        tmd_fakesigned=True,
        ticket_fakesigned=True,
        hashes_ok=None,
        content_hashes=contents,
    )
    w.__dict__["forwarder_game_id"] = game_id  # what reading the WAD's loader would say
    return w


def test_rows_pair_games_with_their_channels_and_list_other_wads():
    games = [
        _game("RAAE01", "/d/a.wbfs"),
        _game("RAAE01", "/d/a2.wbfs"),
        _game("??????", "/d/x.rvz"),
        _game("??????", "/d/y.rvz"),
        _game("RBBE01", "/d/b.wbfs"),
        _game("RCCE01", "/d/c.wbfs"),
        _game("GDDE01", "/d/d.iso", platform="gc"),
        _game("SSQE01", "/d/mp9.wbfs"),
    ]
    wads = [
        _wad("/d/wad/A.wad", "RAAE01"),
        _wad("/d/wad/Gone.wad", "RZZE01", "UZZE"),
        _wad("/d/wad/Zelda VC.wad", None, "NACE"),
    ]
    rows = build_rows(games, wads, known={"RBBE01": "UBBE"}, moved={"GDDE01"})
    assert len({r.key for r in rows}) == len(rows) == 10
    a = [r for r in rows if r.game and r.game.game_id == "RAAE01"]
    assert len(a) == 2 and all(r.duplicate for r in a)  # each row = the file it shows
    assert all(r.channel == "ready" and r.channel_wads == [Path("/d/wad/A.wad")] for r in a)
    unknown = [r for r in rows if r.game and r.game.game_id == "??????"]
    assert len(unknown) == 2 and not any(r.duplicate for r in unknown)
    by = {r.game.game_id: r for r in rows if r.game and r.game.game_id != "??????"}
    assert by["RBBE01"].channel == "made earlier" and by["RCCE01"].channel == "none"
    assert by["GDDE01"].channel == "needs rebuild" and by["SSQE01"].channel == "not possible"
    extra = [r for r in rows if r.wad is not None]
    assert [r.title for r in extra] == ["Gone", "Zelda VC"]  # not a channel of a game on the drive
    assert extra[0].wad_game_id == "RZZE01" and extra[1].wad_game_id is None


def test_rows_say_which_channels_sync_saw_on_the_wii():
    from rewii.core.wiirecord import Installed, WiiRecord, channel_title_id

    built, rebuilt = ("aa" * 20, "bb" * 20), ("aa" * 20, "cc" * 20)
    games = [
        _game("RAAE01", "/d/a.wbfs"),
        _game("RAAE01", "/d/a2.wbfs"),  # the same game twice: one WAD
        _game("RBBE01", "/d/b.wbfs"),
        _game("RCCE01", "/d/c.wbfs"),
    ]
    wads = [_wad("/d/wad/A.wad", "RAAE01", "UAAE", built), _wad("/d/wad/Zelda VC.wad", None, "NACE")]

    def record(**channels: Installed) -> WiiRecord:
        return WiiRecord("", "USA", "4.3U", True, 100, {channel_title_id(k): v for k, v in channels.items()})

    wii = record(UAAE=Installed(1, built), NACE=Installed(1), UBBE=Installed(2))
    rows = build_rows(games, wads, known={"RBBE01": "UBBE", "RCCE01": "UCCE"}, wii=wii)
    a = [r for r in rows if r.game and r.game.game_id == "RAAE01"]
    assert all(r.channel == "on the Wii" and r.wads_on_wii == [Path("/d/wad/A.wad")] for r in a)  # its WAD can go
    by = {r.game.game_id: r for r in rows if r.game}
    assert by["RBBE01"].channel == "on the Wii"  # made earlier, and Sync saw it installed
    assert by["RCCE01"].channel == "made earlier"  # not on the Wii, as far as Sync knows
    vc = next(r for r in rows if r.wad is not None)
    assert vc.channel == "on the Wii"  # Sync didn't record its contents: its version counts
    # the channel was rebuilt (same ID and version, new contents): the new WAD is waiting
    wads[0] = _wad("/d/wad/A.wad", "RAAE01", "UAAE", rebuilt)
    rows = build_rows(games, wads, wii=wii)
    assert next(r for r in rows if r.game and r.game.game_id == "RAAE01").channel == "ready"
    # an older copy on the Wii, recorded without contents: the WAD is still waiting
    rows = build_rows(games, [_wad("/d/wad/A.wad", "RAAE01")], wii=record(UAAE=Installed(0)))
    assert next(r for r in rows if r.game and r.game.game_id == "RAAE01").channel == "ready"


async def test_delete_failure_is_reported_not_fatal(tmp_path, monkeypatch):
    drive_game(tmp_path, "RAAE01", "Alpha")

    def boom(layout, game):
        raise PermissionError(13, "Permission denied", str(game.path))

    monkeypatch.setattr(G, "remove_game", boom)
    app = make_app(tmp_path)
    async with app.run_test(size=SIZE) as pilot:
        pane = await open_games(pilot, tmp_path, 1)
        await pilot.press("space")
        pane.action_remove()
        (await dialog(pilot, Wd.Confirm)).query_one("#yes", Button).press()
        msg = await dialog(pilot, Wd.Message)
        assert "wasn't allowed to change" in msg.body
        assert app.is_running
        await pilot.press("escape")
        await closed(pilot)
    assert app.return_code in (None, 0)


# --------------------------------------------------------------------------- scans
async def test_scan_thread_exception_does_not_exit_the_app(tmp_path, monkeypatch):
    def boom(*a, **k):
        raise PermissionError(13, "Permission denied", "lib")

    monkeypatch.setattr(G, "scan_drive", boom)
    monkeypatch.setattr(W, "scan_wads", boom)
    monkeypatch.setattr(BK, "find_backups", boom)
    app = make_app(tmp_path)
    async with app.run_test(size=SIZE, notifications=True) as pilot:
        for key in ("games", "backups", "saves", "drive", "homebrew"):
            app.action_section(key)
            await settle(pilot, 8)
        await until(pilot, lambda: any("failed" in n.message for n in app._notifications), "an error notice")
        assert app.is_running
    assert app.return_code in (None, 0)


async def test_games_are_read_again_when_titles_arrive(tmp_path):
    drive_game(tmp_path, "RAAE01", "Alpha")
    app = make_app(tmp_path)
    async with app.run_test(size=SIZE) as pilot:
        pane = await open_games(pilot, tmp_path, 1)
        app.title_lookup = lambda gid: "Official Alpha"  # the database "arrives"
        app._titles_ready()
        await until(pilot, lambda: pane.rows["RAAE01:0"].any.title == "Official Alpha", "rescan with titles")


async def test_confirm_returns_none_on_escape_and_choice_has_cancel(tmp_path):
    app = make_app(tmp_path)
    got = []
    async with app.run_test(size=SIZE) as pilot:
        app.push_screen(Wd.Confirm("t", "b"), got.append)
        await dialog(pilot, Wd.Confirm)
        await pilot.press("escape")
        await closed(pilot)
        app.push_screen(Wd.Confirm("t", "b"), got.append)
        (await dialog(pilot, Wd.Confirm)).query_one("#no", Button).press()
        await closed(pilot)
        app.push_screen(Wd.Choice("t", "b", "First", "Second"), got.append)
        await dialog(pilot, Wd.Choice)
        await pilot.press("escape")
        await closed(pilot)
        app.push_screen(Wd.Choice("t", "b", "First", "Second"), got.append)
        (await dialog(pilot, Wd.Choice)).query_one("#b", Button).press()
        await closed(pilot)
    assert got == [None, False, None, "b"]


async def test_escape_on_either_or_prompts_cancels_the_operation(tmp_path, monkeypatch):
    calls = []
    monkeypatch.setattr(osc, "install_starter_kit", lambda *a, **k: calls.append("kit"))
    monkeypatch.setattr(BK, "create_snapshot", lambda *a, **k: calls.append("snapshot"))
    app = make_app(tmp_path)
    async with app.run_test(size=SIZE) as pilot:
        app.action_section("drive")
        await settle(pilot)
        app.run_worker(app.pane("drive")._setup(), group="drv")
        await dialog(pilot, Wd.Options)  # which console? (not set yet)
        await pilot.press("escape")
        await closed(pilot)
        app.action_section("backups")
        await settle(pilot)
        app.pane("backups").query_one("#snap", Button).press()
        await dialog(pilot, Wd.Choice)
        await pilot.press("escape")
        await closed(pilot)
        await settle(pilot)
    assert calls == []


async def test_setup_asks_the_console_then_installs_the_ticked_apps(tmp_path, monkeypatch):
    """Set-up asks the console type first (the shop's apps differ per console)."""
    from rewii.core import online

    calls = []

    def fake_kit(layout, platform="", which="essential", progress=None, cancel=None, **k):
        calls.append((platform, list(which)))
        return osc.StarterKitReport(installed=list(which))

    monkeypatch.setattr(osc, "install_starter_kit", fake_kit)
    monkeypatch.setattr(online, "apply_loader_defaults", lambda *a, **k: None)
    app = make_app(tmp_path)
    async with app.run_test(size=SIZE) as pilot:
        app.action_section("drive")
        await settle(pilot)
        app.run_worker(app.pane("drive")._setup(), group="drv")
        opts = await dialog(pilot, Wd.Options)
        assert [o[0] for o in opts.options] == ["wii", "vwii", "mini", "family"]
        opts.query_one("#opt0", Button).press()  # a Wii
        box = await dialog(pilot, Wd.Checklist)
        lst = box.query_one("#list", Wd.MarkTable)
        essential = {x.slug for x in osc.starter_kit("essential")}
        assert set(lst.selected_keys()) == essential and "usbloader_gx" in essential
        lst.toggle("CleanRip")  # an optional extra
        lst.toggle("yawmME")  # leave an essential one out
        box.query_one("#ok", Button).press()
        await until(pilot, lambda: calls, "set-up")
        await dialog(pilot, Wd.Message)
    assert app.settings.console_type == "wii"
    platform, which = calls[0]
    assert platform == "wii" and "usbloader_gx" in which and "CleanRip" in which
    assert "yawmME" not in which


async def test_leaving_out_a_required_app_asks_first(tmp_path, monkeypatch):
    calls = []
    monkeypatch.setattr(osc, "install_starter_kit", lambda *a, **k: calls.append(a) or osc.StarterKitReport())
    app = make_app(tmp_path, console_type="wii")
    async with app.run_test(size=SIZE) as pilot:
        app.action_section("drive")
        await settle(pilot)
        app.run_worker(app.pane("drive")._setup(), group="drv")
        box = await dialog(pilot, Wd.Checklist)  # console known: no question
        box.query_one("#list", Wd.MarkTable).clear_marks()
        box.query_one("#ok", Button).press()
        warn = await dialog(pilot, Wd.Confirm)
        assert "Nintendont" in warn.body
        warn.query_one("#no", Button).press()  # go back
        box = await dialog(pilot, Wd.Checklist)
        await pilot.press("escape")
        await closed(pilot)
        await settle(pilot)
    assert calls == []


async def test_removing_wads_from_the_drive_asks_first(tmp_path, monkeypatch):
    info = W.WadInfo(
        path=tmp_path / "drive" / "wad" / "Game.wad",
        title_id="0001000146424345",
        title_ascii="FBCE",
        title_type="Channel",
        name="Some Channel",
        region="NTSC-U",
        id_region="NTSC-U",
        version=1,
        required_ios=58,
        file_size=10,
        installed_size=10,
        num_contents=1,
        common_key_index=0,
        platform="wii",
        signed=True,
        tmd_fakesigned=False,
        ticket_fakesigned=False,
        hashes_ok=None,
    )
    monkeypatch.setattr(W, "list_staged", lambda layout: W.ScanResult([info]))
    removed = []
    monkeypatch.setattr(W, "unstage", lambda layout, items: removed.extend(items) or list(items))
    app = make_app(tmp_path)
    async with app.run_test(size=SIZE) as pilot:
        pane = await open_games(pilot, tmp_path, 1)  # WADs are listed with the games
        assert pane.rows[f"wad:{info.path}"].channel == "ready"
        pane.table.toggle(f"wad:{info.path}")
        await settle(pilot)
        pane.query_one("#remove", Button).press()
        dlg = await dialog(pilot, Wd.Confirm)
        assert "Some Channel (WAD in wad/)" in dlg.body and "not affected" in dlg.body
        await pilot.press("escape")
        await closed(pilot)
        assert removed == []
        pane.query_one("#remove", Button).press()
        (await dialog(pilot, Wd.Confirm)).query_one("#yes", Button).press()
        await until(pilot, lambda: removed == [info.path], "the WAD to be removed")
        await until(pilot, lambda: not app.job_bar.busy, "the remove job to finish")
        await settle(pilot)
        await closed(pilot)


async def test_job_tells_failure_apart_from_a_none_result(tmp_path):
    app = make_app(tmp_path)
    out = {}
    async with app.run_test(size=SIZE) as pilot:
        pane = app.pane("guides")

        async def go():
            out["none"] = await pane.job("Quiet work", lambda p, c: None, quiet=True)
            out["bad"] = await pane.job("Broken work", lambda p, c: 1 / 0)
            out["bg"] = await pane.bg("Reading", lambda: {}["missing"])

        task = asyncio.ensure_future(app.run_worker(go()).wait())
        msg = await dialog(pilot, Wd.Message)
        assert "division by zero" in msg.body
        await pilot.press("escape")
        await until(pilot, lambda: len(app.screen_stack) > 1 and app.screen is not msg, "second error")
        await pilot.press("escape")
        await task
    assert out["none"] is None and out["bad"] is FAILED and out["bg"] is FAILED and not FAILED


# --------------------------------------------------------------------------- cheat picker
async def test_cheatpicker_two_placeholder_cheats_keep_typed_values(tmp_path):
    cheats = [
        Cheat("Inf lives", [("04123456", "000000XX")]),
        Cheat("Speed", [("04123460", "0000YYYY")]),
        Cheat("Plain", [("04123470", "00000001")]),
    ]
    app = make_app(tmp_path)
    got = []
    async with app.run_test(size=SIZE) as pilot:
        scr = Wd.CheatPicker("Game", cheats, [])
        app.push_screen(scr, got.append)
        await dialog(pilot, Wd.CheatPicker)
        sl = scr.query_one(Wd.MarkTable)
        await pilot.click(sl, offset=(1, 1))  # the first cheat's checkbox
        await until(pilot, lambda: len(scr.query(Input)) == 1, "first value box")
        scr.query(Input).first().value = "63"
        await pilot.click(sl, offset=(30, 2))  # clicking a cheat's name doesn't tick it
        await settle(pilot)
        assert sl.marked == {"0"}
        sl.toggle("1")  # used to crash with DuplicateIds
        await until(pilot, lambda: len(scr.query(Input)) == 2, "second value box")
        boxes = list(scr.query(Input))
        assert boxes[0].value == "63"  # what was typed is kept
        boxes[1].value = "1F4"
        sl.toggle("2")
        await settle(pilot)
        assert [b.value for b in scr.query(Input)] == ["63", "1F4"]
        scr.query_one("#save", Button).press()
        await closed(pilot)
    # values are keyed by position in the selection (two cheats may share a name)
    assert got == [([0, 1, 2], {0: {"X": "63"}, 1: {"Y": "1F4"}})]
    assert app.return_code in (None, 0)


# --------------------------------------------------------------------------- settings
async def test_settings_save_keeps_a_profile_set_elsewhere(tmp_path):
    app = make_app(tmp_path)
    async with app.run_test(size=SIZE) as pilot:
        app.action_section("settings")
        await settle(pilot)
        # what the first-start question and "Send to Wii" do while Settings is not showing
        app.action_section("guides")
        app.settings.console_type, app.settings.console_region = "wii", "PAL"
        app.settings.wii_ip = "192.168.1.50"
        app.action_section("settings")
        await settle(pilot)
        pane = app.pane("settings")
        assert pane.query_one("#ctype", Select).value == "wii"
        pane.query_one("#lang", Select).value = "FR"
        pane.query_one("#save", Button).press()
        await settle(pilot)
        s = app.settings
        assert (s.console_type, s.console_region, s.cover_lang, s.wii_ip) == ("wii", "PAL", "FR", "192.168.1.50")
        saved = Settings.load()
        assert (saved.console_type, saved.console_region, saved.cover_lang) == ("wii", "PAL", "FR")


async def test_first_start_asks_the_console_and_the_drive(tmp_path, monkeypatch):
    from textual.widgets import OptionList
    from rewii.tui.panes._welcome import Welcome

    usb = DR.Drive(
        "d1",
        "/dev/sdz",
        64 * 10**9,
        model="Stick",
        volumes=[DR.Volume("/dev/sdz1", 64 * 10**9, filesystem="FAT32", mount_points=[str(tmp_path / "drive")])],
    )
    monkeypatch.setattr(DR, "list_drives", lambda *a, **k: [usb])
    app = make_app(tmp_path, drive=False, first_run_done=False)
    async with app.run_test(size=SIZE) as pilot:
        dlg = await dialog(pilot, Welcome)
        assert app.query_one("#content").current == "drive"  # no Home section any more
        assert dlg.query_one("#ok", Button).disabled  # the console must be chosen
        await until(pilot, lambda: dlg.query_one("#drives", OptionList).option_count == 1, "the drive list")
        dlg.query_one("#ct-vwii").value = True
        await settle(pilot)
        assert dlg.query_one("#ok", Button).disabled  # ...and the region
        dlg.query_one("#rg-1").value = True  # E - Europe
        await until(pilot, lambda: not dlg.query_one("#ok", Button).disabled, "Continue to be enabled")
        dlg.query_one("#ok", Button).press()
        await until(pilot, lambda: app.drive_layout is not None, "the drive to be used")
        setup = await dialog(pilot, Wd.Confirm)  # an empty drive: offered set-up
        assert "Set up" in setup.t
        setup.query_one("#no", Button).press()
        await until(pilot, lambda: not any(w.group == "drv" and w.is_running for w in app.workers), "the use flow")
    s = Settings.load()
    assert (s.console_type, s.console_region, s.first_run_done) == ("vwii", "PAL", True)
    assert app.drive_layout.root == tmp_path / "drive"


async def test_skipping_the_first_start_does_not_ask_again(tmp_path):
    from rewii.tui.panes._welcome import Welcome

    app = make_app(tmp_path, first_run_done=False)
    async with app.run_test(size=SIZE) as pilot:
        (await dialog(pilot, Welcome)).query_one("#skip", Button).press()
        await until(pilot, lambda: app.settings.first_run_done, "the first start to finish")
    assert Settings.load().console_type == ""


@pytest.mark.parametrize("section,guide_id", [("saves", "saves")])
async def test_how_do_i_opens_the_matching_guide(tmp_path, section, guide_id):
    from textual.widgets import ContentSwitcher, Markdown
    from rewii.core import guides as GD

    app = make_app(tmp_path)
    async with app.run_test(size=SIZE) as pilot:
        app.action_section(section)
        await settle(pilot)
        pane = app.pane(section)
        assert len(pane.query(Wd.HowTo)) == 1  # one help control per screen
        assert not [b for b in pane.query(Button) if "how" in str(b.label).lower() and b.id != "howto"]
        pane.query_one("#howto", Button).press()
        await settle(pilot)
        assert app.query_one(ContentSwitcher).current == "guides"
        guides = app.pane("guides")
        assert guides.current.id == guide_id
        await settle(pilot)  # list highlight must not move it elsewhere
        assert guides.current.id == guide_id
        assert GD.get(guide_id).title in guides.query_one("#md", Markdown).source


async def test_help_key_opens_guides_and_there_is_no_wii_system_section(tmp_path):
    from textual.widgets import ContentSwitcher

    app = make_app(tmp_path)
    async with app.run_test(size=SIZE) as pilot:
        await pilot.press("question_mark")
        await settle(pilot)
        assert app.query_one(ContentSwitcher).current == "guides"
        assert "system" not in [k for k, _ in __import__("rewii.tui.app", fromlist=["SECTIONS"]).SECTIONS]


async def test_mods_are_listed_and_removed(tmp_path, monkeypatch):
    import zipfile
    from rewii.core import riivolution as RV

    app = make_app(tmp_path)
    drive = tmp_path / "drive"
    z = tmp_path / "MyMod.zip"
    with zipfile.ZipFile(z, "w") as zf:
        zf.writestr("riivolution/mymod.xml", '<wiidisc version="1"><id game="RMC"/><options/></wiidisc>')
        zf.writestr("MyMod/file.szs", b"data")
    RV.install_mod(z, drive)
    assert [m.name for m in RV.list_installed_mods(drive)] == ["MyMod"]
    async with app.run_test(size=SIZE) as pilot:
        app.action_section("mods")  # mods have their own section
        mods = app.pane("mods")
        await until(pilot, lambda: len(items(mods.query_one("#modlist"))) == 1, "the mod")
        assert mods.query_one("#rmmod", Button).disabled
        mods.query_one("#modlist").toggle("MyMod")
        await settle(pilot)
        mods.query_one("#rmmod", Button).press()
        dlg = await dialog(pilot, Wd.Confirm)
        assert "MyMod" in dlg.body
        dlg.query_one("#yes", Button).press()
        await until(pilot, lambda: not RV.list_installed_mods(drive), "the mod to be removed")
    assert RV.list_installed_mods(drive) == [] and not (drive / "MyMod" / "file.szs").exists()


# --------------------------------------------------------------------------- file picker
async def test_pickpath_space_ticks_files(tmp_path):
    pick = tmp_path / "pick"
    pick.mkdir()
    for n in ("a.wad", "b.wad", "c.txt"):
        (pick / n).write_bytes(b"x")
    app = make_app(tmp_path)
    got = []
    async with app.run_test(size=SIZE) as pilot:
        scr = Wd.PickPath("Pick", start=pick, exts={".wad"}, multiple=True)
        app.push_screen(scr, got.append)
        await dialog(pilot, Wd.PickPath)
        t = scr.query_one(Wd.MarkTable)
        assert t.row_keys() == ["f:a.wad", "f:b.wad"]  # only the files asked for
        assert app.focused is t
        await pilot.press("space", "space")
        assert t.selected_keys() == ["f:a.wad", "f:b.wad"]
        await pilot.press("up", "space")  # cursor is back on a.wad: untick it
        assert t.selected_keys() == ["f:b.wad"]
        await pilot.click(t, offset=(1, 0))  # header box: all
        await settle(pilot)
        t.toggle("f:a.wad")
        await settle(pilot)
        scr.query_one("#select", Button).press()
        await closed(pilot)
    assert got == [[pick / "b.wad"]]


async def test_pickpath_opens_folders_and_remembers_where_it_was(tmp_path):
    sub = tmp_path / "Games" / "Wii"
    sub.mkdir(parents=True)
    (sub / "Mario.iso").write_bytes(b"x")
    app = make_app(tmp_path)
    async with app.run_test(size=SIZE) as pilot:
        pane = app.pane("guides")
        got = []

        async def go():
            got.append(await pane.pick("Pick", start=tmp_path, exts={".iso"}))
            got.append(await pane.pick("Again", exts={".iso"}))

        task = asyncio.ensure_future(app.run_worker(go()).wait())
        scr = await dialog(pilot, Wd.PickPath)
        t = scr.query_one(Wd.MarkTable)
        t.move_cursor(row=t.row_keys().index("d:Games"))
        await pilot.press("enter")  # a folder opens
        await settle(pilot)
        scr.query_one("#path", Input).value = str(sub)  # or type a path
        scr.query_one("#path", Input).focus()
        await pilot.press("enter")
        await settle(pilot)
        assert scr.query_one(Wd.MarkTable).row_keys() == ["f:Mario.iso"]
        await pilot.press("tab")
        scr.query_one(Wd.MarkTable).focus()
        await pilot.press("enter")  # one file: clicking/Enter picks it
        again = await dialog(pilot, Wd.PickPath)
        assert again is not scr and again.cwd == sub  # starts where the last pick was
        await pilot.press("escape")
        await task
    assert got == [[sub / "Mario.iso"], None] and app.settings.last_pick_dir == str(sub)


@pytest.mark.skipif(sys.platform == "win32", reason="uses /dev/null as the device")
async def test_pickpath_any_path_takes_a_typed_device_and_either_takes_a_folder(tmp_path):
    app = make_app(tmp_path)
    got = []
    async with app.run_test(size=SIZE) as pilot:
        scr = Wd.PickPath("Device", start=tmp_path)  # plain file mode refuses a device
        app.push_screen(scr, got.append)
        await dialog(pilot, Wd.PickPath)
        scr.query_one("#path", Input).value = "/dev/null"
        scr.query_one("#path", Input).focus()
        await pilot.press("enter")
        await settle(pilot)
        assert app.screen is scr
        await pilot.press("escape")
        await closed(pilot)

        scr = Wd.PickPath("Device", start=tmp_path, any_path=True)
        app.push_screen(scr, got.append)
        await dialog(pilot, Wd.PickPath)
        scr.query_one("#path", Input).value = "/dev/null"
        scr.query_one("#path", Input).focus()
        await pilot.press("enter")
        await closed(pilot)

        scr = Wd.PickPath("Mod", start=tmp_path, exts={".zip"}, either=True)
        app.push_screen(scr, got.append)
        await dialog(pilot, Wd.PickPath)
        scr.query_one("#path", Input).value = str(tmp_path / "drive")
        scr.query_one("#select", Button).press()
        await closed(pilot)
    assert got == [None, [Path("/dev/null")], [tmp_path / "drive"]]


# --------------------------------------------------------------------------- smoke
GROUPS = {"games-act", "games-view", "hb", "hb-view", "sv", "bk", "drv", "cheats", "mods", "guide", "settings-update"}


async def _dismiss_all(app) -> None:
    for _ in range(300):
        await asyncio.sleep(0.005)
        if len(app.screen_stack) == 1:
            if not any(w.group in GROUPS and w.is_running for w in app.workers):
                return
        elif app.screen.is_mounted:
            app.screen.dismiss(None)


async def test_every_button_survives_an_empty_drive(tmp_path, monkeypatch):
    """Press every toolbar button with nothing on the drive; dismiss whatever opens."""
    monkeypatch.setattr("subprocess.Popen", lambda *a, **k: None)
    app = make_app(tmp_path)
    async with app.run_test(size=(90, 30)) as pilot:
        for key in ("drive", "games", "saves", "cheats", "mods", "homebrew", "backups", "guides", "settings"):
            app.action_section(key)
            await asyncio.sleep(0.02)
            for b in list(app.pane(key).query(Button)):
                if b.disabled:
                    continue
                b.press()
                await pilot.pause()
                await _dismiss_all(app)
                assert len(app.screen_stack) == 1, f"{key}.{b.id} left a dialog open"
                assert app.is_running, f"{key}.{b.id} closed the app"
            app.action_section(key)  # buttons may have switched section
    assert app.return_code in (None, 0)


async def test_every_button_survives_having_no_drive(tmp_path, monkeypatch):
    monkeypatch.setattr("subprocess.Popen", lambda *a, **k: None)
    app = make_app(tmp_path, drive=False)
    async with app.run_test(size=(90, 30)) as pilot:
        for key in ("drive", "games", "saves", "cheats", "mods", "homebrew", "backups", "guides", "settings"):
            app.action_section(key)
            await asyncio.sleep(0.02)
            for b in list(app.pane(key).query(Button)):
                if not b.disabled:
                    b.press()  # most just say "choose a drive first"
            await pilot.pause()
            await _dismiss_all(app)
            assert len(app.screen_stack) == 1 and app.is_running, key
    assert app.return_code in (None, 0)


# --------------------------------------------------------------------------- found on a real FAT32 drive
async def test_a_vanished_drive_is_never_recreated_by_the_app(tmp_path, monkeypatch):
    """After the drive is unplugged, "Set up" used to re-create its folder on the
    computer's own disk, install the apps there and report success."""
    import shutil

    calls: list[str] = []
    monkeypatch.setattr(osc, "install_starter_kit", lambda *a, **k: calls.append("kit"))
    monkeypatch.setattr(BK, "create_snapshot", lambda *a, **k: calls.append("snapshot"))
    app = make_app(tmp_path)
    async with app.run_test(size=SIZE, notifications=True) as pilot:
        app.action_section("drive")
        await settle(pilot)
        shutil.rmtree(tmp_path / "drive")  # unplugged
        app.run_worker(app.pane("drive")._setup(), group="drv")
        await settle(pilot, 10)
        assert len(app.screen_stack) == 1  # no "Set up the drive?" dialog at all
        app.action_section("backups")
        await settle(pilot)
        app.pane("backups").query_one("#snap", Button).press()
        await settle(pilot, 10)
        assert len(app.screen_stack) == 1
        notes = [n.message for n in app._notifications]
        assert sum("isn't connected" in m for m in notes) >= 2
        assert app.pane("games").live_layout is None and app.pane("games").need_drive() is None
    assert calls == [] and not (tmp_path / "drive").exists()


async def test_drive_backup_goes_to_a_chosen_folder_and_comes_back(tmp_path):
    app = make_app(tmp_path)
    drive = tmp_path / "drive"
    (drive / "apps" / "hb").mkdir(parents=True)
    (drive / "apps" / "hb" / "boot.dol").write_bytes(b"app")
    elsewhere = tmp_path / "OtherDisk"
    elsewhere.mkdir()
    async with app.run_test(size=SIZE) as pilot:
        app.action_section("backups")
        await settle(pilot)
        pane = app.pane("backups")
        assert {b.id for b in pane.query(Button)} - {"nodrive-go"} == {"snap", "restore"}  # nothing else
        pane.query_one("#snap", Button).press()
        (await dialog(pilot, Wd.Choice)).query_one("#a", Button).press()  # without games
        (await dialog(pilot, Wd.PickPath)).dismiss([elsewhere])
        done = await dialog(pilot, Wd.Message)
        assert "ReWii backup" in done.body
        done.query_one("#ok", Button).press()
        await closed(pilot)
        assert app.settings.last_backup_folder == str(elsewhere)
        (drive / "apps" / "hb" / "boot.dol").write_bytes(b"broken")
        pane.query_one("#restore", Button).press()
        (await dialog(pilot, Wd.PickPath)).dismiss([elsewhere])  # the folder holding backups
        (await dialog(pilot, Wd.Confirm)).query_one("#yes", Button).press()
        await dialog(pilot, Wd.Message)
    assert (drive / "apps" / "hb" / "boot.dol").read_bytes() == b"app"


async def test_sudo_password_prompt_gets_the_terminal(tmp_path, monkeypatch):
    """Without a graphical admin prompt (pkexec), sudo asks in the terminal: the app must
    step aside (suspend) while it does, instead of drawing over the prompt."""
    import contextlib
    from rewii.core import formatting as FM

    app = make_app(tmp_path)
    calls = []
    async with app.run_test(size=SIZE) as pilot:
        pane = app.pane("drive")

        @contextlib.contextmanager
        def fake_suspend():
            calls.append("suspended")
            yield
            calls.append("resumed")

        monkeypatch.setattr(app, "suspend", fake_suspend)
        monkeypatch.setattr(
            FM,
            "run_format_helper",
            lambda drive_id, in_terminal=False: (calls.append(("sudo", in_terminal)), (0, ""))[1],
        )
        d = DR.Drive(id="sdb:X:1", device="/dev/sdb", size=10**10, removable=True, is_usb=True)
        assert await pane._format_in_terminal(d) is True
        assert calls == ["suspended", ("sudo", True), "resumed"]  # it may use the terminal
        await settle(pilot)


async def test_homebrew_tabs_and_install_always_asks_first(tmp_path, monkeypatch):
    from textual.widgets import Tabs

    shop = [
        osc.App("hbapp", "HB App", version="2.0", category="utilities", supported_platforms=["wii"], file_size=1000),
        osc.App("newapp", "New App", version="1.0", category="games", supported_platforms=["wii"]),
    ]
    monkeypatch.setattr(osc, "fetch_index", lambda refresh=False: shop)
    installs = []
    monkeypatch.setattr(osc, "install_app", lambda lay, a, *x, **k: installs.append(a.slug))
    app = make_app(tmp_path, console_type="wii")
    async with app.run_test(size=SIZE) as pilot:
        app.action_section("homebrew")
        pane = app.pane("homebrew")
        await until(pilot, lambda: pane.apps, "the app list")
        await settle(pilot)
        # nothing installed yet: it opens on the shop
        assert pane.query_one("#show", Tabs).active == "all" and not pane.only_installed
        assert pane.query_one("#install", Button).disabled and pane.query_one("#updall", Button).disabled
        assert not pane.query("#wiiload") and not pane.query("#refresh") and not pane.query("#kit")
        pane.table.toggle("newapp")
        await settle(pilot)
        assert (
            not pane.query_one("#install", Button).disabled
            and str(pane.query_one("#install", Button).label) == "Install"
        )
        assert pane.query_one("#update", Button).disabled and pane.query_one("#remove", Button).disabled
        pane.query_one("#install", Button).press()
        box = await dialog(pilot, Wd.Confirm)  # even one app asks first
        assert "New App 1.0" in box.body and "apps/" in box.body
        box.query_one("#no", Button).press()
        await closed(pilot)
        assert installs == []
        # an installed app with a newer version in the shop
        pane.installed = {"hbapp": osc.InstalledApp("hbapp", tmp_path, version="1.0")}
        pane.updates = {"hbapp": shop[0]}
        pane.query_one("#show", Tabs).active = "inst"
        await settle(pilot)
        assert pane.only_installed and items(pane.table) == ["hbapp"]
        pane.table.toggle("hbapp")
        await settle(pilot)
        assert not pane.query_one("#update", Button).disabled and not pane.query_one("#remove", Button).disabled
        assert not pane.query_one("#updall", Button).disabled and not pane.query("#details")
        assert pane.query_one("#install", Button).disabled  # no reinstall
        pane.query_one("#update", Button).press()
        box = await dialog(pilot, Wd.Confirm)
        assert "(now 1.0)" in box.body
        box.query_one("#yes", Button).press()
        await until(pilot, lambda: installs, "the install")
    assert installs == ["hbapp"]


async def test_drive_check_runs_by_itself_and_explains_each_fix(tmp_path, monkeypatch):
    from rewii.core import health as H
    from textual.widgets import ListView

    app = make_app(tmp_path)
    nested = tmp_path / "drive" / "apps" / "apps" / "hbapp"
    nested.mkdir(parents=True)
    (nested / "boot.dol").write_bytes(b"x")
    (tmp_path / "drive" / "._junk").write_bytes(b"x")
    fixed = []
    monkeypatch.setattr(H, "fix", lambda lay, f, *a, **k: fixed.append(f.id) or [f"fixed {f.id}"])
    async with app.run_test(size=SIZE) as pilot:
        app.action_section("drive")
        pane = app.pane("drive")
        await until(pilot, lambda: pane.findings, "the drive check")
        await settle(pilot)
        assert not pane.query("#check")  # no "Check drive" button any more
        ids = [f.id for f in pane.findings]
        assert "nested_apps" in ids and "mac_junk" in ids
        assert [f.severity.rank for f in pane.findings] == sorted(f.severity.rank for f in pane.findings)
        lv = pane.query_one("#findings", ListView)
        text = str(lv.children[ids.index("nested_apps")].query_one(".text", Static).render())
        assert "apps/apps" in text and "Fix:" not in text  # the button says what the fix does
        assert "warning" in str(pane.query_one("#checked", Label).render())
        # every problem has its own button saying what it does; no "Fix this" / "Fix all"
        assert not pane.query("#fix") and not pane.query("#fixall")
        junk = lv.children[ids.index("mac_junk")].query_one(".fixbtn", Button)
        assert str(junk.label) == "Delete them"
        assert str(lv.children[ids.index("missing_apps")].query_one(".fixbtn", Button).label) == "Install apps…"
        junk.press()
        await until(pilot, lambda: fixed == ["mac_junk"], "the fix")
        await until(pilot, lambda: not app.job_bar.busy, "the fix job to finish")
        await dialog(pilot, Wd.Message)
    assert fixed == ["mac_junk"]


async def test_saves_are_backed_up_to_a_chosen_folder_and_restored_from_it(tmp_path, monkeypatch):
    """No backups folder: ticked saves go into a folder picked each time, and Restore
    finds them there again (each game's newest version is ticked)."""
    from rewii.core import saves as SV

    drive = tmp_path / "drive"
    raw = drive / "saves" / "ninmem.raw"
    raw.parent.mkdir(parents=True)
    raw.write_bytes(b"card v1")
    save = SV.DriveSave(raw, SV.KIND_MEMCARD, SV.APP_NINTENDONT, "ninmem", "Memory card", 7, raw.stat().st_mtime)
    monkeypatch.setattr(SV, "discover_saves", lambda lay, *a, **k: [save])
    monkeypatch.setattr(SV, "restore_destination", lambda v, root, app: raw)
    app = make_app(tmp_path)
    keep = tmp_path / "MySaves"
    keep.mkdir()
    async with app.run_test(size=SIZE) as pilot:
        app.action_section("saves")
        pane = app.pane("saves")
        await until(pilot, lambda: len(items(pane.table)) == 1, "the save")
        assert not pane.query("#all") and not pane.query("#pc") and pane.query_one("#backup", Button).disabled
        pane.table.toggle(str(raw))  # rows are keyed by the save's path
        await settle(pilot)
        pane.query_one("#backup", Button).press()
        (await dialog(pilot, Wd.PickPath)).dismiss([keep])
        (await dialog(pilot, Wd.Message)).query_one("#ok", Button).press()
        await closed(pilot)
        assert [v.title for v in SV.find_save_versions(keep)] == ["Memory card"]
        raw.write_bytes(b"card v2 broken")
        pane.query_one("#restore", Button).press()
        (await dialog(pilot, Wd.PickPath)).dismiss([keep])
        box = await dialog(pilot, Wd.Checklist)
        assert box.query_one(Wd.MarkTable).selected_keys() == ["0"]
        box.query_one("#ok", Button).press()
        await dialog(pilot, Wd.Message)
    assert raw.read_bytes() == b"card v1"
    assert len(SV.find_save_versions(keep)) == 2  # what was replaced was kept there too
    assert not (tmp_path / "lib").exists()  # no backups folder involved


async def test_use_drive_offers_formatting_and_set_up(tmp_path, monkeypatch):
    """Drive has just "Use drive" and "Rescan": using a drive the Wii can't read offers to
    format it; a readable drive without the Wii's apps offers to set it up."""
    from rewii.tui.panes import drive as DP

    usb = tmp_path / "usb"
    usb.mkdir()
    fat = DR.Drive(
        "fat",
        "/dev/sdx",
        32 * 10**9,
        model="Stick",
        partition_style="MBR",
        volumes=[DR.Volume("/dev/sdx1", 32 * 10**9, DR.FAT32, mount_points=[str(usb)])],
    )
    ntfs = DR.Drive(
        "ntfs",
        "/dev/sdy",
        10**12,
        model="Disk",
        partition_style="MBR",
        volumes=[DR.Volume("/dev/sdy1", 10**12, DR.NTFS, mount_points=[str(tmp_path / "n")])],
    )
    raw = DR.Drive("raw", "/dev/sdz", 10**12, model="Blank")
    monkeypatch.setattr(DR, "list_drives", lambda *a, **k: [fat, ntfs, raw])
    formatted, set_up = [], []

    async def fake_format(self, d):
        formatted.append(d.id)

    async def fake_setup(self):
        set_up.append(self.layout_.root)

    monkeypatch.setattr(DP.DrivePane, "_format", fake_format)
    monkeypatch.setattr(DP.DrivePane, "_setup", fake_setup)
    app = make_app(tmp_path, drive=False)
    async with app.run_test(size=SIZE) as pilot:
        app.action_section("drive")
        pane = app.pane("drive")
        await until(pilot, lambda: len(items(pane.query_one("#drives"))) == 3, "the drive list")
        assert {b.id for b in pane.query(Button)} >= {"use", "rescan"}
        assert not pane.query("#folder") and not pane.query("#setup") and not pane.query("#format")
        t = pane.query_one("#drives")
        t.move_cursor(row=t.row_keys().index("raw"))  # unformatted
        pane.query_one("#use", Button).press()
        (await dialog(pilot, Wd.Confirm)).query_one("#yes", Button).press()
        await until(pilot, lambda: formatted == ["raw"], "the format to start")
        await closed(pilot)
        t.move_cursor(row=t.row_keys().index("ntfs"))  # NTFS: format, or use as is
        pane.query_one("#use", Button).press()
        (await dialog(pilot, Wd.Choice)).query_one("#cancel", Button).press()
        await closed(pilot)
        assert formatted == ["raw"] and app.drive_layout is None
        t.move_cursor(row=t.row_keys().index("fat"))  # FAT32, no apps yet
        pane.query_one("#use", Button).press()
        ask = await dialog(pilot, Wd.Confirm)
        assert "Set up" in ask.t
        ask.query_one("#yes", Button).press()
        await until(pilot, lambda: set_up, "the set-up")
    assert app.drive_layout.root == usb and set_up == [usb]


async def test_only_the_checkbox_ticks_a_row(tmp_path):
    for gid, t in (("RAAE01", "Alpha"), ("RBBE01", "Beta")):
        drive_game(tmp_path, gid, t)
    app = make_app(tmp_path)
    async with app.run_test(size=SIZE) as pilot:
        pane = await open_games(pilot, tmp_path, 2)
        t = pane.table
        # row 0 is the "Wii games" heading
        await pilot.click(t, offset=(20, 3))  # on the second game's title: just highlights
        await settle(pilot)
        assert len(app.screen_stack) == 1  # nothing pops up
        assert t.marked == set() and t.current_key() == "RBBE01:0"
        await pilot.click(t, offset=(1, 2))  # the first game's checkbox
        await settle(pilot)
        assert t.marked == {"RAAE01:0"}
        await pilot.click(t, offset=(1, 0))  # the header checkbox: all
        await settle(pilot)
        assert t.marked == {"RAAE01:0", "RBBE01:0"}
        await pilot.click(t, offset=(1, 0))  # and none
        await settle(pilot)
        assert t.marked == set()


async def test_jobs_run_in_the_bottom_bar_and_the_app_stays_usable(tmp_path):
    import threading

    app = make_app(tmp_path)
    gate = threading.Event()
    out = {}
    async with app.run_test(size=SIZE, notifications=True) as pilot:
        pane = app.pane("guides")

        async def go():
            out["first"] = await pane.job("Long work", lambda p, c: gate.wait(10) and "done")

        task = asyncio.ensure_future(app.run_worker(go()).wait())
        await until(pilot, lambda: app.job_bar.busy, "the job to start")
        assert len(app.screen_stack) == 1 and app.job_bar.display  # no dialog in the way
        app.action_section("games")  # still usable
        await settle(pilot)
        assert app.query_one("#content").current == "games"
        second = await pane.job("Other work", lambda p, c: "nope")  # one job at a time
        assert second is FAILED
        await settle(pilot)
        assert any("Long work" in n.message for n in app._notifications)
        gate.set()
        await task
        await settle(pilot)
        assert not app.job_bar.busy and not app.job_bar.has_class("-running")
    assert out["first"] == "done"


async def test_cheats_and_mods_lists_the_drive_games_and_opens_their_cheats(tmp_path, monkeypatch):
    from rewii.core import cheats

    drive_game(tmp_path, "RAAE01", "Alpha")
    asked = []
    monkeypatch.setattr(cheats, "fetch_cheats", lambda lay, gid, **k: asked.append(gid))  # none exist
    app = make_app(tmp_path)
    async with app.run_test(size=SIZE, notifications=True) as pilot:
        app.action_section("cheats")
        pane = app.pane("cheats")
        t = pane.query_one("#cheatlist", Wd.MarkTable)
        await until(pilot, lambda: len(items(t)) == 1, "the game")
        assert (
            not [b for b in pane.query(Button) if b.id != "nodrive-go"] and t._mark_col is None
        )  # no checkboxes, no buttons
        assert "Off" in str(t.get_row_at(0))
        await settle(pilot, 10)
        await pilot.click(t, offset=(10, 1), times=2)  # double-click: its cheats
        msg = await dialog(pilot, Wd.Message)
        assert "No cheat codes" in msg.body and asked == ["RAAE01"]


async def test_added_games_are_checked_for_damage_and_flagged(tmp_path, monkeypatch):
    src = tmp_path / "src"
    src.mkdir()
    iso = make_wii_iso(src / "alpha.iso", "RAAE01", "Alpha")
    monkeypatch.setattr(G, "verify_game", lambda p, *a, **k: G.VerifyResult(False, message="3 damaged clusters"))
    from rewii.core import covers

    monkeypatch.setattr(covers, "fetch_covers", lambda *a, **k: covers.CoverReport({}))
    app = make_app(tmp_path)
    async with app.run_test(size=SIZE) as pilot:
        pane = await open_games(pilot, tmp_path, 0)
        assert not pane.query("#verify")  # no "Check for damage" button
        pane.query_one("#add", Button).press()
        (await dialog(pilot, Wd.PickPath)).dismiss([iso])
        msg = await dialog(pilot, Wd.Message)
        assert "damaged" in msg.body and "3 damaged clusters" in msg.body
        msg.query_one("#ok", Button).press()
        await until(pilot, lambda: len(items(pane.table)) == 1, "the game in the list")
        await until(pilot, lambda: "damaged" in pane._status(next(iter(pane.rows.values()))), "the flag")
    # remembered on the drive, until the file changes
    lay_games = G.scan_drive(app.drive_layout)
    assert G.damaged_games(app.drive_layout, lay_games) == {str(lay_games[0].path): "3 damaged clusters"}


async def test_double_click_opens_a_game_with_links_to_cheats_and_saves(tmp_path, monkeypatch):
    from textual.widgets import ContentSwitcher
    from rewii.core import saves as SV

    drive_game(tmp_path, "RAAE01", "Alpha")
    save = SV.DriveSave(tmp_path / "x", SV.KIND_DATABIN, SV.APP_SGM, "RAAE", "Alpha", 1, 0.0)
    monkeypatch.setattr(SV, "discover_saves", lambda lay, *a, **k: [save])
    app = make_app(tmp_path)
    async with app.run_test(size=SIZE) as pilot:
        pane = await open_games(pilot, tmp_path, 1)
        assert not pane.query("#details")
        await pilot.click(pane.table, offset=(20, 2))  # one click: nothing opens
        await settle(pilot)
        assert len(app.screen_stack) == 1
        await pilot.click(pane.table, offset=(20, 2), times=2)  # double-click: details
        box = await dialog(pilot, Wd.Details)
        assert "RAAE01" in box.body and [a[0] for a in box.actions] == ["cheats", "saves"]
        # one row of buttons for this game, Close last; no explanation lines between them
        assert [str(b.label) for b in box.query(Button)] == ["Cheats…", "Saves (1)", "Close"]
        box.query_one("#act1", Button).press()  # Saves
        await closed(pilot)
        await settle(pilot)
        assert app.query_one(ContentSwitcher).current == "saves"
        assert app.pane("saves").query_one("#filter", Input).value == "RAAE"


async def test_cancelling_an_add_keeps_what_was_added_and_says_so(tmp_path, monkeypatch):
    from rewii.core.progress import Cancelled

    src = tmp_path / "src"
    src.mkdir()
    a = make_wii_iso(src / "a.iso", "RAAE01", "Alpha")
    b = make_wii_iso(src / "b.iso", "RBBE01", "Beta")
    c = make_wii_iso(src / "c.iso", "RCCE01", "Gamma")
    real = G.install_game

    def install(layout, p, **k):
        if p == b:
            raise Cancelled()  # the user pressed Cancel here
        return real(layout, p, **k)

    monkeypatch.setattr(G, "install_game", install)
    monkeypatch.setattr(G, "verify_game", lambda *a, **k: G.VerifyResult(True, message="ok"))
    from rewii.core import covers

    monkeypatch.setattr(covers, "fetch_covers", lambda *a, **k: covers.CoverReport({}))
    app = make_app(tmp_path)
    async with app.run_test(size=SIZE) as pilot:
        pane = await open_games(pilot, tmp_path, 0)
        pane.query_one("#add", Button).press()
        (await dialog(pilot, Wd.PickPath)).dismiss([a, b, c])
        msg = await dialog(pilot, Wd.Message)
        assert "Added 1 of 3" in msg.body and "b.iso" in msg.body and "1 more" in msg.body
        msg.query_one("#ok", Button).press()
        await until(pilot, lambda: len(items(pane.table)) == 1, "the added game")
        # adding it again: skipped up front, and said so
        monkeypatch.setattr(G, "install_game", real)
        await until(pilot, lambda: not app.job_bar.busy, "the cover job")
        await settle(pilot)
        pane.query_one("#add", Button).press()
        (await dialog(pilot, Wd.PickPath)).dismiss([a])
        msg = await dialog(pilot, Wd.Message)
        assert msg.t == "Already on the drive" and "ALPHA" in msg.body.upper()


# --------------------------------------------------------------------------- December 2026 review
async def test_a_second_action_never_cancels_the_copy_that_is_running(tmp_path, monkeypatch):
    """Pressing another button while games are being added used to cancel the first action's
    wait: the copy went on untracked, a second job could start beside it, and the first
    never reported. Now the second is refused, looking at details still works, and the
    first finishes its job properly."""
    import threading

    drive_game(tmp_path, "RAAE01", "Alpha")
    src = make_wii_iso(tmp_path / "new.iso", "RBBE01", "Beta")
    gate, started = threading.Event(), threading.Event()
    real = G.install_game

    def slow(layout, path, **kw):
        started.set()
        assert gate.wait(20)
        return real(layout, path, **kw)

    monkeypatch.setattr(G, "install_game", slow)
    app = make_app(tmp_path)
    async with app.run_test(size=SIZE, notifications=True) as pilot:
        pane = await open_games(pilot, tmp_path, 1)
        pane.action_add()
        (await dialog(pilot, Wd.PickPath)).dismiss([src])
        await until(pilot, started.is_set, "the copy to start")
        pane.table.toggle("RAAE01:0")
        await settle(pilot)
        pane.action_remove()  # same kind of action: refused at once
        await settle(pilot)
        assert len(app.screen_stack) == 1 and app.job_bar.busy
        assert any("Wait until" in n.message for n in app._notifications)
        pane.action_details("RAAE01:0")  # looking is fine meanwhile
        (await dialog(pilot, Wd.Details)).dismiss(None)
        await closed(pilot)
        assert app.job_bar.busy and pane.working("games-act")  # ...and the add is still being waited for
        gate.set()
        await until(pilot, lambda: len(items(pane.table)) == 2, "the new game in the list")
        await until(pilot, lambda: any("Added 1 game" in n.message for n in app._notifications), "the report")
        await _dismiss_all(app)
    assert app.return_code in (None, 0)


async def test_quitting_waits_for_the_job_to_stop_and_clean_up(tmp_path):
    import time

    app = make_app(tmp_path)
    state = {}

    def work(progress, cancel):
        while not cancel.cancelled:
            time.sleep(0.01)
        time.sleep(0.2)  # undoing the half-done item takes a moment
        state["cleaned"] = True

    async with app.run_test(size=SIZE) as pilot:
        pane = app.pane("guides")
        app.run_worker(pane.job("Copying", work))
        await until(pilot, lambda: app.job_bar.busy, "the job to start")
        await app.action_quit()
        dlg = await dialog(pilot, Wd.Confirm)
        assert "Stop it and quit" in dlg.body
        dlg.query_one("#yes", Button).press()
        await until(pilot, lambda: not app.is_running or app._exit, "the app to quit", tries=400)
        assert state.get("cleaned")  # it didn't exit under the job
    # a job that can't be stopped is waited for instead of being cut off
    app = make_app(tmp_path)
    async with app.run_test(size=SIZE) as pilot:
        pane = app.pane("guides")
        app.run_worker(pane.job("Removing", lambda p, c: time.sleep(0.3) or state.update(done=True), cancellable=False))
        await until(pilot, lambda: app.job_bar.busy, "the job to start")
        await app.action_quit()
        dlg = await dialog(pilot, Wd.Confirm)
        assert "can't be stopped" in dlg.body
        dlg.query_one("#yes", Button).press()
        await until(pilot, lambda: not app.is_running or app._exit, "the app to quit", tries=400)
        assert state.get("done")


async def test_a_slow_scan_of_the_old_drive_does_not_overwrite_the_new_list(tmp_path, monkeypatch):
    import threading

    drive_game(tmp_path, "RAAE01", "Alpha")
    other = tmp_path / "other"
    f = other / "wbfs" / "Beta [RBBE01]" / "RBBE01.iso"
    f.parent.mkdir(parents=True)
    make_wii_iso(f, "RBBE01", "Beta")
    gate = threading.Event()
    real = G.scan_drive

    def scan(lay, lookup=None):
        if lay.root == tmp_path / "drive":
            gate.wait(20)  # the first drive is slow to read
        return real(lay, lookup)

    monkeypatch.setattr(G, "scan_drive", scan)
    app = make_app(tmp_path)
    async with app.run_test(size=SIZE) as pilot:
        app.action_section("games")
        pane = app.pane("games")
        await settle(pilot)
        app.set_drive(other)
        pane.reload()
        await until(pilot, lambda: len(items(pane.table)) == 1, "the new drive's game")
        assert [r.title for r in pane.rows.values()] == ["Beta"]
        gate.set()  # now the old scan finishes...
        await settle(pilot, 20)
        assert [r.title for r in pane.rows.values()] == ["Beta"]  # ...and is ignored


async def test_sorted_list_keeps_the_highlight_on_the_same_row_and_sorts_sizes_as_sizes(tmp_path):
    from textual.app import App

    class Demo(App):
        def compose(self):
            yield Wd.MarkTable(id="t")

    rows = [
        ("a", ["Alpha", "900 KB"]),
        ("b", ["Beta", "1.2 GB"]),
        ("c", ["Gamma", "35.0 MB"]),
        ("d", ["Delta", "2 MB"]),
    ]
    app = Demo()
    async with app.run_test(size=(80, 20)) as pilot:
        t = app.query_one("#t", Wd.MarkTable)
        t.set_columns("Name", "Size")
        t.fill(rows)
        size_col = list(t._labels)[1]
        t.sort_by(size_col)
        assert t.row_keys() == ["a", "d", "c", "b"]  # by size, not as text
        t.sort_by(size_col)
        assert t.row_keys() == ["b", "c", "d", "a"] and "▼" in str(t.columns[size_col].label)
        t.move_cursor(row=t.row_keys().index("c"))
        t.toggle("c")
        t.fill(rows + [("e", ["Epsilon", "5.0 GB"])])  # the list is read again
        await pilot.pause()
        assert t.row_keys() == ["e", "b", "c", "d", "a"]  # still sorted
        assert t.current_key() == "c" and t.selected_keys() == ["c"]  # highlight and tick stay put


async def test_picker_select_means_the_open_folder_not_the_first_file(tmp_path):
    mod = tmp_path / "MyMod"
    mod.mkdir()
    (mod / "another.zip").write_bytes(b"z")
    app = make_app(tmp_path)
    got = []
    async with app.run_test(size=SIZE) as pilot:
        app.push_screen(Wd.PickPath("Choose a mod", start=mod, exts={".zip"}, either=True), got.append)
        dlg = await dialog(pilot, Wd.PickPath)
        assert dlg.query_one("#list", Wd.MarkTable).current_key() == "f:another.zip"  # merely highlighted
        dlg.query_one("#select", Button).press()
        await closed(pilot)
        app.push_screen(Wd.PickPath("Choose a mod", start=mod, exts={".zip"}, either=True), got.append)
        dlg = await dialog(pilot, Wd.PickPath)
        dlg.query_one("#path", Input).value = "~no-such-user-xyz/x"  # must not crash
        await dlg.query_one("#path", Input).action_submit()
        await settle(pilot)
        dlg.dismiss(None)
        dlg.dismiss([mod])  # a second, late answer is ignored
        await closed(pilot)
    assert got == [[mod], None]


async def test_picker_ticks_do_not_follow_into_another_folder(tmp_path):
    """Game folders all hold a "game.iso": ticking one must not tick the next folder's."""
    for name in ("Mario", "Zelda"):
        (tmp_path / "g" / name).mkdir(parents=True)
        (tmp_path / "g" / name / "game.iso").write_bytes(b"x")
    app = make_app(tmp_path)
    async with app.run_test(size=SIZE) as pilot:
        app.push_screen(Wd.PickPath("Add games", start=tmp_path / "g" / "Mario", exts={".iso"}, multiple=True))
        dlg = await dialog(pilot, Wd.PickPath)
        t = dlg.query_one("#list", Wd.MarkTable)
        t.toggle("f:game.iso")
        dlg._show(tmp_path / "g" / "Zelda")
        await settle(pilot)
        assert t.selected_keys() == [] and "Ticked" not in str(dlg.query_one("#picked", Static).render())
        dlg.dismiss(None)
        await closed(pilot)


async def test_settings_keep_an_unsaved_choice_and_still_show_changes_made_elsewhere(tmp_path):
    app = make_app(tmp_path)
    async with app.run_test(size=SIZE) as pilot:
        app.action_section("settings")
        pane = app.pane("settings")
        await settle(pilot)
        pane.query_one("#lang", Select).value = "FR"  # changed, not saved yet
        app.action_section("guides")
        app.settings.console_type = "vwii"  # answered in a dialog elsewhere
        app.action_section("settings")
        await settle(pilot)
        assert pane.query_one("#lang", Select).value == "FR"  # it used to snap back to EN
        assert pane.query_one("#ctype", Select).value == "vwii"
        pane.query_one("#save", Button).press()
        await settle(pilot)
    assert Settings.load().cover_lang == "FR" and Settings.load().console_type == "vwii"


async def test_homebrew_stays_on_the_tab_you_are_on_and_f5_fetches_the_shop_again(tmp_path, monkeypatch):
    from textual.widgets import Tabs

    shop = [osc.App("newapp", "New App", version="1.0", category="games", supported_platforms=["wii"])]
    asked = []
    monkeypatch.setattr(osc, "fetch_index", lambda refresh=False: asked.append(refresh) or shop)
    app = make_app(tmp_path, console_type="wii")
    async with app.run_test(size=SIZE) as pilot:
        app.action_section("homebrew")
        pane = app.pane("homebrew")
        await until(pilot, lambda: pane.apps, "the app list")
        await settle(pilot)
        tabs = pane.query_one("#show", Tabs)
        assert tabs.active == "all"  # nothing installed: opens on the shop
        d = tmp_path / "drive" / "apps" / "newapp"
        d.mkdir(parents=True)
        (d / "boot.dol").write_bytes(b"x")  # ...something gets installed
        pane.reload()
        await until(pilot, lambda: pane.installed, "the installed app")
        await settle(pilot)
        assert tabs.active == "all"  # the view doesn't jump away
        await pilot.press("f5")
        await until(pilot, lambda: True in asked, "a fresh fetch of the shop's list")


# --------------------------------------------------------------------------- round 8
async def test_clicking_a_header_sorts_and_clicking_again_reverses(tmp_path):
    """Each header click used to be handled twice, so the order never reversed."""
    drive_game(tmp_path, "RAAE01", "Alpha")
    drive_game(tmp_path, "RBBE01", "Beta")
    drive_game(tmp_path, "RCCE01", "Gamma")
    app = make_app(tmp_path)
    async with app.run_test(size=SIZE) as pilot:
        pane = await open_games(pilot, tmp_path, 3)
        t = pane.table
        x = sum(c.get_render_width(t) for c in list(t.columns.values())[:2]) - 2  # inside "Title"
        titles = lambda: [pane.rows[k].title for k in items(t)]
        # sorted by title from the start
        assert titles() == ["Alpha", "Beta", "Gamma"] and "▲" in str(list(t.columns.values())[1].label)
        await pilot.click(t, offset=(x, 0))
        await settle(pilot)
        assert titles() == ["Gamma", "Beta", "Alpha"] and "▼" in str(list(t.columns.values())[1].label)
        assert t.row_keys()[0] == t.GROUP_PREFIX + "0"  # the heading stays on top
        await pilot.click(t, offset=(x, 0))
        await settle(pilot)
        assert titles() == ["Alpha", "Beta", "Gamma"] and "▲" in str(list(t.columns.values())[1].label)


async def test_drive_check_is_about_the_highlighted_drive_and_says_which(tmp_path, monkeypatch):
    other = tmp_path / "other"
    (other / "apps").mkdir(parents=True)
    mk = lambda i, mp, name: DR.Drive(
        id=f"d{i}",
        device=f"/dev/sd{i}",
        size=64 * 10**9,
        model=name,
        removable=True,
        is_usb=True,
        partition_style="MBR",
        volumes=[DR.Volume(f"/dev/sd{i}1", 64 * 10**9, "FAT32", mount_points=[str(mp)])],
    )
    drives = [
        mk("b", tmp_path / "drive", "In Use Stick"),
        mk("c", other, "Other Stick"),
        DR.Drive(
            id="dd",
            device="/dev/sdd",
            size=8 * 10**9,
            model="Closed Stick",
            removable=True,
            is_usb=True,
            partition_style="MBR",
            volumes=[DR.Volume("/dev/sdd1", 8 * 10**9, "exFAT")],
        ),
    ]
    monkeypatch.setattr(DR, "list_drives", lambda *a, **k: drives)
    app = make_app(tmp_path)
    async with app.run_test(size=SIZE) as pilot:
        app.action_section("drive")
        pane = app.pane("drive")
        t = pane.query_one("#drives", Wd.MarkTable)
        await until(pilot, lambda: len(items(t)) == 3, "the drives")
        checked = lambda: str(pane.query_one("#checked", Label).render())
        await until(pilot, lambda: "In Use Stick" in checked(), "the check of the drive in use")
        assert "the drive in use" in checked()
        t.move_cursor(row=t.row_keys().index("dc"))
        await until(pilot, lambda: "Other Stick" in checked() and "not in use" in checked(), "the other drive's check")
        assert pane.checked is drives[1]
        t.move_cursor(row=t.row_keys().index("dd"))  # can't be opened: only its format is judged
        await until(pilot, lambda: "Closed Stick" in checked(), "the closed drive's check")
        await settle(pilot)
        assert {f.id for f in pane.findings} >= {"fs_exfat", "not_open"}


async def test_set_up_shows_what_is_on_the_drive_and_marks_core_apps(tmp_path, monkeypatch):
    from rich.text import Text

    gx = tmp_path / "drive" / "apps" / "usbloader_gx"
    gx.mkdir(parents=True)
    (gx / "boot.dol").write_bytes(b"x")
    app = make_app(tmp_path, console_type="wii")
    async with app.run_test(size=SIZE) as pilot:
        app.run_worker(app.pane("drive")._setup(), group="drv")
        dlg = await dialog(pilot, Wd.Checklist)
        t = dlg.query_one("#list", Wd.MarkTable)
        row = lambda k: [c.plain if isinstance(c, Text) else str(c) for c in t.get_row(k)]
        assert row("usbloader_gx")[3].startswith("on the drive") and "missing" in row("Nintendont")[3]
        assert row("wiixplorer")[3] == "-"  # optional: no nagging
        assert "usbloader_gx" not in t.marked and "Nintendont" in t.marked  # only what's missing
        assert "wiixplorer" not in t.marked
        keys = t.row_keys()  # core apps first, under a heading
        assert t.is_heading(keys[0]) and "Core apps" in t.get_row(keys[0])[1].plain
        assert keys.index("Nintendont") < keys.index("wiixplorer")
        assert any(t.is_heading(k) and "Optional" in t.get_row(k)[1].plain for k in keys)
        dlg.dismiss(None)
        await closed(pilot)


async def test_jobs_are_written_to_the_drive_history(tmp_path):
    app = make_app(tmp_path)
    async with app.run_test(size=SIZE) as pilot:
        pane = app.pane("guides")
        await pane.job("Adding 1 game(s) to the drive", lambda p, c: None, quiet=True)
        await settle(pilot)
    hist = (tmp_path / "drive" / "rewii" / "history.log").read_text()
    assert "ReWii " in hist and "Adding 1 game(s) to the drive: done" in hist
    import json

    assert json.loads((tmp_path / "drive" / "rewii" / "drive.json").read_text())["last_used_with"].startswith("ReWii ")
    assert app.title.startswith("ReWii (v") and app.sub_title.startswith("Drive ")
    assert str(app.format_title(app.title, app.sub_title)) == f"{app.title} - {app.sub_title}"
    assert str(app.format_title(app.title, "")) == app.title


async def test_arrow_keys_in_the_sidebar_switch_sections_and_stay_in_the_sidebar(tmp_path):
    from textual.widgets import ContentSwitcher, ListView

    app = make_app(tmp_path)
    async with app.run_test(size=SIZE) as pilot:
        lv = app.query_one("#sidebar", ListView)
        lv.focus()
        await settle(pilot)
        assert app.query_one(ContentSwitcher).current == "drive"  # where ReWii opens
        await pilot.press("down")
        await settle(pilot)
        assert app.query_one(ContentSwitcher).current == "games" and app.focused is lv
        await pilot.press("down")
        await settle(pilot)
        assert app.query_one(ContentSwitcher).current == "saves" and app.focused is lv
        await pilot.press("up")
        await settle(pilot)
        assert app.query_one(ContentSwitcher).current == "games" and app.focused is lv
        await pilot.press("enter")  # Enter goes into the section
        await settle(pilot)
        assert app.focused is app.pane("games").table


async def test_a_late_sidebar_highlight_never_switches_back(tmp_path):
    """On a slow machine the sidebar's start-up "Drive is highlighted" can arrive after a
    section was opened; it must not switch the view back."""
    from textual.widgets import ContentSwitcher, ListView

    app = make_app(tmp_path)
    async with app.run_test(size=SIZE) as pilot:
        lv = app.query_one("#sidebar", ListView)
        app.action_section("games")
        lv.post_message(ListView.Highlighted(lv, lv.children[0]))  # the stale one
        await settle(pilot)
        assert app.query_one(ContentSwitcher).current == "games"


async def test_sections_that_need_a_drive_say_so_until_one_is_chosen(tmp_path):
    from textual.widgets import ListItem

    app = make_app(tmp_path, drive=False)
    async with app.run_test(size=SIZE) as pilot:
        for key in ("games", "saves", "cheats", "mods", "homebrew", "backups"):
            app.action_section(key)
            await settle(pilot)
            pane = app.pane(key)
            panel = pane.query_one(Wd.NoDrive)
            assert panel.display, key
            assert not [w for w in pane.children[1:] if w is not panel and w.display], key  # only the title stays
            assert app.query_one(f"#nav-{key}", ListItem).has_class("-nodrive")
        assert not app.query_one("#nav-guides", ListItem).has_class("-nodrive")
        app.pane("games").query_one("#nodrive-go", Button).press()
        await settle(pilot)
        from textual.widgets import ContentSwitcher

        assert app.query_one(ContentSwitcher).current == "drive"
        app.set_drive(tmp_path / "drive")  # a drive is chosen
        await settle(pilot)
        pane = app.pane("games")
        assert not pane.query_one(Wd.NoDrive).display and pane.query_one("#table").display
        assert not app.query_one("#nav-games", ListItem).has_class("-nodrive")


async def test_the_keyboard_cursor_steps_over_group_headings(tmp_path):
    app = make_app(tmp_path)
    async with app.run_test(size=SIZE) as pilot:
        t = Wd.MarkTable()
        await app.screen.mount(t)
        t.set_columns("Name")
        t.fill([("a", ["A"]), ("b", ["B"]), ("c", ["C"])], groups={"a": "One", "b": "One", "c": "Two"})
        t.focus()
        await settle(pilot)
        keys = t.row_keys()
        assert t.is_heading(keys[0]) and t.current_key() == "a"
        assert "One" in t.get_row(keys[0])[1].plain and t.get_row(keys[0])[1].style == ""  # styled spans
        await pilot.press("down", "down")
        assert t.current_key() == "c"  # over the "Two" heading
        await pilot.press("up")
        assert t.current_key() == "b"
        await pilot.press("up", "up")
        assert t.current_key() == "a"  # never onto the first heading


async def test_uninstalling_a_core_app_warns_what_stops_working(tmp_path, monkeypatch):
    shop = [
        osc.App("Nintendont", "Nintendont", version="6.5", category="utilities", supported_platforms=["wii"]),
        osc.App("wiixplorer", "WiiXplorer", version="r259", category="utilities", supported_platforms=["wii"]),
    ]
    monkeypatch.setattr(osc, "fetch_index", lambda refresh=False: shop)
    for a in ("Nintendont", "wiixplorer"):
        d = tmp_path / "drive" / "apps" / a
        d.mkdir(parents=True)
        (d / "boot.dol").write_bytes(b"x")
    app = make_app(tmp_path, console_type="wii")
    async with app.run_test(size=SIZE) as pilot:
        app.action_section("homebrew")
        pane = app.pane("homebrew")
        await until(pilot, lambda: set(items(pane.table)) == {"Nintendont", "wiixplorer"}, "the apps")
        pane.table.set_marks(["Nintendont", "wiixplorer"])
        await settle(pilot)
        pane.query_one("#remove", Button).press()
        dlg = await dialog(pilot, Wd.Confirm)
        assert dlg.t == "Uninstall a core app?" and "GameCube games no longer start" in dlg.body
        assert "Also uninstalls: wiixplorer" in dlg.body and "set up with it," in dlg.body
        dlg.query_one("#no", Button).press()
        await closed(pilot)
    assert (tmp_path / "drive" / "apps" / "Nintendont" / "boot.dol").exists()


async def test_homebrew_lists_rewii_sync_as_a_core_app(tmp_path, monkeypatch):
    """Sync isn't in the Open Shop Channel, but it installs, updates and uninstalls in
    Homebrew like the other core apps."""
    from textual.widgets import Tabs

    from rewii.core import syncapp
    from rewii.tui.panes import homebrew as HB

    def meta(v: str) -> bytes:
        return f"<app><name>ReWii Sync</name><version>{v}</version></app>".encode()

    ours = syncapp.SyncApp({"boot.dol": b"dol", "meta.xml": meta("0.2"), "icon.png": b"png"})
    monkeypatch.setattr(syncapp, "bundled", lambda: ours)
    monkeypatch.setattr(osc, "fetch_index", lambda refresh=False: [])
    put = []

    def put_on_drive(lay):
        put.append(lay.root)
        d = syncapp.app_dir(lay)
        d.mkdir(parents=True, exist_ok=True)
        (d / "boot.dol").write_bytes(b"dol")
        (d / "meta.xml").write_bytes(meta("0.1"))  # as if an older one: it needs an update next
        return True, ""

    monkeypatch.setattr(syncapp, "put_on_drive", put_on_drive)
    app = make_app(tmp_path, console_type="wii")
    async with app.run_test(size=SIZE) as pilot:
        app.action_section("homebrew")
        pane = app.pane("homebrew")
        await until(pilot, lambda: pane.sync is not None, "Sync's state")
        await settle(pilot)
        assert items(pane.table) == [HB.SYNC]  # the shop is empty, Sync is still there
        pane.query_one("#cat", Select).value = HB.CORE
        await settle(pilot)
        assert items(pane.table) == [HB.SYNC]
        pane.query_one("#cat", Select).value = ""
        await settle(pilot)
        pane.table.toggle(HB.SYNC)
        await settle(pilot)
        assert not pane.query_one("#install", Button).disabled and pane.query_one("#update", Button).disabled
        pane.query_one("#install", Button).press()
        box = await dialog(pilot, Wd.Confirm)
        assert box.t == "Install ReWii Sync" and "ReWii Sync 0.2 and its channel" in box.body
        box.query_one("#yes", Button).press()
        await until(pilot, lambda: HB.SYNC in pane.installed, "Sync on the drive")
        await settle(pilot)
        assert put == [tmp_path / "drive"]
        # an older Sync on the drive: an update, listed on the Installed tab
        pane.query_one("#show", Tabs).active = "inst"
        await settle(pilot)
        assert items(pane.table) == [HB.SYNC] and pane.sync is not None and pane.sync.needs_update
        assert not pane.query_one("#updall", Button).disabled
        pane.table.toggle(HB.SYNC)
        await settle(pilot)
        assert not pane.query_one("#update", Button).disabled and pane.query_one("#install", Button).disabled
        pane.query_one("#remove", Button).press()
        box = await dialog(pilot, Wd.Confirm)
        assert box.t == "Uninstall a core app?" and "ReWii Sync: The Homebrew Channel can't open Sync" in box.body
        box.query_one("#yes", Button).press()
        await until(pilot, lambda: HB.SYNC not in pane.installed, "Sync removed")
    assert not (tmp_path / "drive" / "apps" / "ReWiiSync").exists()


async def test_drives_list_the_one_in_use_first_then_wii_drives(tmp_path, monkeypatch):
    def drive(i, mp):
        Path(mp).mkdir(parents=True, exist_ok=True)
        return DR.Drive(
            f"d{i}",
            f"/dev/sd{i}",
            10**9,
            model=f"Disk {i}",
            volumes=[DR.Volume(f"/dev/sd{i}1", 10**9, filesystem="FAT32", mount_points=[str(mp)])],
        )

    (tmp_path / "b" / "apps").mkdir(parents=True)  # looks like a Wii drive
    ds = [drive("a", tmp_path / "a"), drive("b", tmp_path / "b"), drive("z", tmp_path / "drive")]
    monkeypatch.setattr(DR, "list_drives", lambda *a, **k: ds)
    app = make_app(tmp_path)  # uses tmp_path/drive
    async with app.run_test(size=SIZE) as pilot:
        pane = app.pane("drive")
        t = pane.query_one("#drives", Wd.MarkTable)
        await until(pilot, lambda: len(t.row_keys()) == 3, "the drives")
        assert t.row_keys() == ["dz", "db", "da"]
        assert "in use" in t.get_row("dz")[1].plain


async def test_a_group_heading_ticks_everything_under_it(tmp_path):
    app = make_app(tmp_path)
    async with app.run_test(size=SIZE) as pilot:
        t = Wd.MarkTable()
        await app.screen.mount(t)
        t.set_columns("Name")
        t.fill([("a", ["A"]), ("b", ["B"]), ("c", ["C"])], groups={"a": "One", "b": "One", "c": "Two"})
        await settle(pilot)
        one, two = [k for k in t.row_keys() if t.is_heading(k)]
        t.toggle(one)
        assert t.selected_keys() == ["a", "b"] and t.get_row(one)[0] == Wd.CHECKED
        t.toggle("a")  # one item off: the group box clears
        assert t.get_row(one)[0] == Wd.UNCHECKED and t.selected_keys() == ["b"]
        t.toggle(one)
        assert t.selected_keys() == ["a", "b"]
        t.toggle(one)
        assert t.selected_keys() == []
        await pilot.click(t, offset=(1, t.row_keys().index(two) + 1))  # the heading's box (under the header)
        await settle(pilot)
        assert t.selected_keys() == ["c"] and t.current_key() != two
        gap = t.row_keys().index(two) - 1  # the blank row above it
        assert t.is_gap(t.row_keys()[gap])
        before = t.current_key()
        await pilot.click(t, offset=(1, gap + 1))
        await pilot.click(t, offset=(10, gap + 1))
        await settle(pilot)
        assert t.selected_keys() == ["c"] and t.current_key() == before  # nothing ticked or highlighted


async def test_a_change_made_outside_rewii_shows_in_the_open_section(tmp_path):
    from rewii.core.drivewatch import drive_state

    app = make_app(tmp_path)
    root = tmp_path / "drive"
    async with app.run_test(size=SIZE) as pilot:
        app.action_section("games")
        pane = app.pane("games")
        await until(pilot, lambda: pane._scanned, "the first read")
        assert not pane.rows
        app._drive_polled(root, drive_state(root))  # the first look: what the drive is like now
        assert app._drive_seen is not None and app._refresh_timer is None
        drive_game(tmp_path, "RAAE01", "Alpha")  # e.g. copied on in Explorer
        app._drive_polled(root, drive_state(root))  # the next look sees it
        assert app._refresh_timer is not None and pane.stale and app.pane("saves").stale
        await until(pilot, lambda: len(pane.rows) == 1, "the list to update", tries=400)
        assert not pane.stale


async def test_the_drive_is_looked_at_in_the_background(tmp_path, monkeypatch):
    seen = []
    monkeypatch.setattr(ReWiiApp, "_drive_polled", lambda self, root, state: seen.append(state))
    app = make_app(tmp_path)
    async with app.run_test(size=SIZE) as pilot:
        app._poll_drive()
        await until(pilot, lambda: seen, "a look at the drive", tries=400)
    assert isinstance(seen[0], str)


async def test_drive_sections_are_read_in_the_background_and_shown_at_once(tmp_path, monkeypatch):
    monkeypatch.setattr(app_module, "PREFETCH", ("games",))
    drive_game(tmp_path, "RAAE01", "Alpha")
    app = make_app(tmp_path)
    reads = []
    async with app.run_test(size=SIZE) as pilot:
        pane = app.pane("games")
        real = pane.reload
        monkeypatch.setattr(pane, "reload", lambda: reads.append(1) or real())
        await until(pilot, lambda: len(pane.rows) == 1, "the background read", tries=600)
        assert reads == [1]
        app.action_section("games")  # nothing changed since: shown as it was read
        await settle(pilot)
        assert reads == [1] and len(pane.rows) == 1
        app.action_section("saves")
        app.job_done()  # a job (in Saves) changed the drive: Games is read again when next shown
        app.action_section("games")
        await settle(pilot)
        assert reads == [1, 1]


async def test_a_wii_mini_only_offers_the_regions_it_was_sold_in(tmp_path):
    from textual.widgets import RadioButton
    from rewii.tui.panes._welcome import Welcome

    app = make_app(tmp_path, first_run_done=False)
    async with app.run_test(size=SIZE) as pilot:
        dlg = await dialog(pilot, Welcome)
        dlg.query_one("#rg-2", RadioButton).value = True  # Japan
        await settle(pilot)
        dlg.query_one("#ct-mini", RadioButton).value = True
        await settle(pilot)
        shown = [dlg.query_one(f"#rg-{n}", RadioButton).display for n in range(4)]
        assert shown == [True, True, False, False] and dlg.wii_region == ""  # Japan was dropped
        assert dlg.query_one("#ok", Button).disabled
        dlg.dismiss(None)
        await closed(pilot)
        app.action_section("settings")
        pane = app.pane("settings")
        await settle(pilot)
        pane.query_one("#ctype", Select).value = "mini"
        await settle(pilot)
        assert [v for _label, v in pane.query_one("#region", Select)._options if v != Select.NULL] == ["NTSC-U", "PAL"]


async def test_the_drive_is_not_watched_while_rewii_is_in_the_background(tmp_path, monkeypatch):
    from textual import events

    looks = []
    monkeypatch.setattr(ReWiiApp, "_poll_drive_thread", lambda self, root: looks.append(root))
    app = make_app(tmp_path)
    async with app.run_test(size=SIZE) as pilot:
        app.post_message(events.AppBlur())
        await settle(pilot)
        app._poll_drive()
        assert looks == []  # in the background: no looking
        app.post_message(events.AppFocus())
        await settle(pilot)
        assert looks == [tmp_path / "drive"]  # back in front: one look straight away


# --------------------------------------------------------------------------- cover art and channels
async def test_missing_cover_art_is_downloaded_once_when_the_setting_is_on(tmp_path, monkeypatch):
    from rewii.core import covers

    got: list[list[str]] = []

    def fetch(layout, ids, *a, **k):
        got.append(sorted(ids))
        return covers.CoverReport({})

    monkeypatch.setattr(covers, "fetch_covers", fetch)
    drive_game(tmp_path, "RAAE01", "Alpha")
    app = make_app(tmp_path, auto_covers=True)
    async with app.run_test(size=SIZE) as pilot:
        pane = await open_games(pilot, tmp_path, 1)
        await until(pilot, lambda: got == [["RAAE01"]], "the cover download")
        await until(pilot, lambda: not app.job_bar.busy, "the job to end")
        pane.reload()  # seen again in the same session: not tried again
        await settle(pilot)
        assert got == [["RAAE01"]]


async def test_missing_cover_art_is_left_alone_when_the_setting_is_off(tmp_path, monkeypatch):
    from rewii.core import covers

    got: list[object] = []
    monkeypatch.setattr(covers, "fetch_covers", lambda *a, **k: got.append(a) or covers.CoverReport({}))
    drive_game(tmp_path, "RAAE01", "Alpha")
    app = make_app(tmp_path, auto_covers=False)
    async with app.run_test(size=SIZE) as pilot:
        await open_games(pilot, tmp_path, 1)
        await settle(pilot, 8)
    assert got == []


async def test_create_channels_picks_the_loading_screen_and_remembers_it(tmp_path, monkeypatch):
    """The loading screen is chosen in the Create channels dialog (starting on the last one
    used), and a game that already has a channel is said to get it replaced."""
    from types import SimpleNamespace

    from rewii.core import channels as CH

    styles: list[str] = []

    def build(path, settings, **k):
        styles.append(settings.forwarder_style)
        out = tmp_path / "drive" / "wad" / "Alpha - X - RAAE01.wad"
        out.parent.mkdir(exist_ok=True)
        out.write_bytes(b"wad")
        return SimpleNamespace(path=out)

    monkeypatch.setattr(CH, "build_channel", build)
    monkeypatch.setattr(CH, "cached_channel_cover", lambda gid: b"png")
    drive_game(tmp_path, "RAAE01", "Alpha")
    app = make_app(tmp_path, forwarder_style="black")
    async with app.run_test(size=SIZE) as pilot:
        pane = await open_games(pilot, tmp_path, 1)
        await pilot.press("space")
        pane.query_one("#channel", Button).press()
        d = await dialog(pilot, Wd.ChannelSetup)
        sel = d.query_one("#style", Select)
        preview = d.query_one("#preview", Button)
        assert sel.value == "black" and preview.disabled  # only the cover style has a preview
        sel.value = "cover"
        await settle(pilot)
        assert not preview.disabled
        sel.value = "original"
        await settle(pilot)
        assert preview.disabled
        d.query_one("#create", Button).press()
        msg = await dialog(pilot, Wd.Message)
        assert msg.t == "Channels ready"
        msg.query_one("#ok", Button).press()
        await closed(pilot)
        assert styles == ["original"] and app.settings.forwarder_style == "original"
        # again: starts on the remembered style, and says the channel is replaced
        await settle(pilot, 8)
        row = next(iter(pane.rows.values()))
        row.channel_wads = [tmp_path / "drive" / "wad" / "Alpha - X - RAAE01.wad"]
        pane.table.marked = {next(iter(pane.rows))}
        pane.table.focus()
        await pilot.press("w")  # Create channels
        d = await dialog(pilot, Wd.ChannelSetup)
        assert d.query_one("#style", Select).value == "original"
        assert "already have a channel" in d.body
        d.query_one("#cancel", Button).press()
        await closed(pilot)
    assert styles == ["original"]


def test_damage_verdicts_from_an_older_check_are_forgotten(tmp_path):
    """A game flagged by an earlier, stricter damage check (stored clusters the game never
    reads used to count) isn't shown as damaged any more, though its file is unchanged."""
    import json

    from rewii.core.layout import DriveLayout

    drive_game(tmp_path, "RAAE01", "Alpha")
    lay = DriveLayout(tmp_path / "drive")
    games = G.scan_drive(lay)
    G.record_check(lay, games[0], G.VerifyResult(False, message="36 damaged clusters"))
    assert G.damaged_games(lay, games)
    path = lay.rewii / G.CHECKS_NAME
    data = json.loads(path.read_text("utf-8"))
    for rec in data.values():
        del rec["v"]  # as written before the check had a version
    path.write_text(json.dumps(data), "utf-8")
    assert G.damaged_games(lay, games) == {}


async def test_a_clean_drive_check_says_so_in_the_findings_box(tmp_path):
    from textual.widgets import ListView

    app = make_app(tmp_path)
    async with app.run_test(size=SIZE) as pilot:
        app.action_section("drive")
        pane = app.pane("drive")
        await settle(pilot)
        pane._fill_findings([])
        await settle(pilot)
        lv = pane.query_one("#findings", ListView)
        assert [c.id for c in lv.children] == ["all-ok"]
        assert "Everything looks good" in str(lv.query_one("#all-ok .text", Static).render())
        head = str(pane.query_one("#checked", Label).render())
        assert head.startswith("Drive check for") and "good" not in head and not head.rstrip().endswith(":")
