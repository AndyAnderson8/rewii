"""Command line: exit codes and error paths. User mistakes give one ``error:`` line, never a traceback."""
from __future__ import annotations

import io
from pathlib import Path

import pytest

from fakedisc import make_wii_iso
from rewii import __main__ as entry
from rewii import cli
from rewii.core.config import Settings


@pytest.fixture(autouse=True)
def _isolated(tmp_path, monkeypatch):
    s = Settings(library_dir=str(tmp_path / "lib"))
    monkeypatch.setattr(Settings, "load", classmethod(lambda cls, path=None: s))
    monkeypatch.setattr(cli, "_title_db", lambda settings: None)    # no GameTDB download
    monkeypatch.setattr("sys.stdin", io.StringIO(""))               # not a terminal
    return s


@pytest.fixture
def drive(tmp_path) -> Path:
    d = tmp_path / "drive"
    f = d / "wbfs" / "Alpha [RAAE01]" / "RAAE01.iso"
    f.parent.mkdir(parents=True)
    make_wii_iso(f, "RAAE01", "Alpha")
    return d


def run(capsys, *argv: str) -> tuple[int, str, str]:
    try:
        rc = entry.main(list(argv))
    except SystemExit as e:                     # argparse usage errors
        rc = e.code if isinstance(e.code, int) else 1
    out = capsys.readouterr()
    assert "Traceback" not in out.err
    return rc, out.out, out.err


def test_missing_files_are_one_line_errors(capsys, tmp_path, drive):
    missing = str(tmp_path / "nope.iso")
    for argv in (["info", missing], ["games", "add", missing, "--drive", str(drive)],
                 ["channel", missing, "--drive", str(drive)], ["games", "migrate", missing], ["verify", missing]):
        rc, out, err = run(capsys, *argv)
        assert rc == 1, argv
        assert "nope.iso" in err + out, argv


def test_not_a_game_and_no_wbfs_partition(capsys, tmp_path):
    junk = tmp_path / "junk.iso"
    junk.write_bytes(b"\0" * 4096)
    assert run(capsys, "info", str(junk))[0] == 1
    assert run(capsys, "games", "add", str(junk), "--drive", str(tmp_path))[0] == 1
    rc, _out, err = run(capsys, "games", "migrate", str(junk))
    assert rc == 1 and "no WBFS partition" in err


def test_info_ok(capsys, drive):
    rc, out, _ = run(capsys, "info", str(drive / "wbfs" / "Alpha [RAAE01]" / "RAAE01.iso"))
    assert rc == 0 and "RAAE01" in out


def test_drive_must_be_given_and_exist(capsys, tmp_path, drive):
    assert run(capsys, "games", "list")[0] == 2                              # none given, none remembered
    for argv in (["games", "list", "--drive", str(tmp_path / "gone")], ["health", "--drive", str(tmp_path / "gone")],
                 ["games", "fix-layout", "--drive", str(tmp_path / "gone")],
                 ["games", "add", "x.iso", "--drive", str(tmp_path / "gone")],
                 ["games", "remove", "RAAE01", "-y", "--drive", str(tmp_path / "gone")]):
        rc, _out, err = run(capsys, *argv)
        assert rc == 2 and "isn't there" in err, argv
    rc, out, _ = run(capsys, "games", "list", "--drive", str(drive))
    assert rc == 0 and "RAAE01" in out


def test_remove_needs_yes_without_a_terminal(capsys, drive):
    game = drive / "wbfs" / "Alpha [RAAE01]" / "RAAE01.iso"
    rc, _out, err = run(capsys, "games", "remove", "RAAE01", "--drive", str(drive))
    assert rc == 2 and "-y" in err and game.exists()
    rc, _out, err = run(capsys, "games", "remove", "ZZZZ99", "-y", "--drive", str(drive))
    assert rc == 1 and "not on the drive" in err and game.exists()
    rc, out, _ = run(capsys, "games", "remove", "raae01", "-y", "--drive", str(drive))
    assert rc == 0 and "removed" in out and not game.exists()


def test_remove_asks_on_a_terminal(capsys, drive, monkeypatch):
    game = drive / "wbfs" / "Alpha [RAAE01]" / "RAAE01.iso"

    class Tty(io.StringIO):
        def isatty(self) -> bool:
            return True
    monkeypatch.setattr("sys.stdin", Tty("n\n"))
    assert run(capsys, "games", "remove", "RAAE01", "--drive", str(drive))[0] == 0
    assert game.exists()
    monkeypatch.setattr("sys.stdin", Tty("y\n"))
    assert run(capsys, "games", "remove", "RAAE01", "--drive", str(drive))[0] == 0
    assert not game.exists()


def test_verify_exit_code(capsys, drive, tmp_path):
    assert run(capsys, "verify", str(drive / "wbfs" / "Alpha [RAAE01]" / "RAAE01.iso"))[0] == 0
    junk = tmp_path / "junk.iso"
    junk.write_bytes(b"\0" * 4096)
    assert run(capsys, "verify", str(junk))[0] == 1


def test_health_on_a_real_folder(capsys, drive):
    rc, out, _ = run(capsys, "health", "--drive", str(drive), "--fix")
    assert rc in (0, 1) and out


def test_channel_goes_into_the_drive_wad_folder_or_out(capsys, tmp_path, monkeypatch, drive):
    from rewii.core import channels
    from rewii.core.forwarder import ChannelInfo
    calls = []

    def fake_build(path, settings, **kw):
        calls.append((kw["layout"].root if kw["layout"] else None, kw["out_dir"]))
        return ChannelInfo("RAAE01", "Alpha", "UAAE", "black", tmp_path / "x.wad", 3)
    monkeypatch.setattr(channels, "build_channel", fake_build)
    game = str(drive / "wbfs" / "Alpha [RAAE01]" / "RAAE01.iso")
    rc, _out, err = run(capsys, "channel", game)
    assert rc == 2 and "--drive" in err and calls == []                  # never guesses where
    assert run(capsys, "channel", game, "--drive", str(drive))[0] == 0
    out_dir = tmp_path / "usb" / "wad"
    out_dir.parent.mkdir()
    assert run(capsys, "channel", game, "--out", str(out_dir))[0] == 0
    assert calls == [(drive, None), (None, out_dir)]


def test_bugs_are_not_swallowed(monkeypatch, drive):
    from rewii.core import games

    def bug(*a, **k):
        raise RuntimeError("a real bug")
    monkeypatch.setattr(games, "scan_drive", bug)
    with pytest.raises(RuntimeError):
        entry.main(["games", "list", "--drive", str(drive)])


def test_is_user_error():
    from rewii.core.games import GameError
    assert cli.is_user_error(FileNotFoundError(2, "x")) and cli.is_user_error(GameError("x"))
    assert not cli.is_user_error(RuntimeError("x")) and not cli.is_user_error(KeyError("x"))


# --------------------------------------------------------------------------- opening the app
def test_app_drive_forms(capsys, tmp_path, monkeypatch):
    opened = []
    monkeypatch.setattr("rewii.tui.app.run", lambda drive=None: opened.append(drive))
    assert entry.main([]) == 0
    assert entry.main(["--drive", str(tmp_path)]) == 0
    assert entry.main([f"--drive={tmp_path}"]) == 0
    assert opened == [None, tmp_path, tmp_path]
    for argv in (["--drive"], ["--drive="], ["--drive", str(tmp_path / "gone")], [f"--drive={tmp_path / 'gone'}"],
                 ["--drive", str(tmp_path), "games", "list"]):
        rc, _out, err = run(capsys, *argv)
        assert rc == 2 and err.startswith("error:"), argv
    assert len(opened) == 3


def test_setup_command_uses_the_core_setup(drive, capsys, monkeypatch, _isolated):
    from rewii.core import osc
    calls = []

    def fake_kit(layout, platform="", which="essential", progress=None, cancel=None, **k):
        calls.append((layout.root, platform, which))
        return osc.StarterKitReport(installed=["usbloader_gx"])
    monkeypatch.setattr(osc, "install_starter_kit", fake_kit)
    rc, _out, err = run(capsys, "setup", "--drive", str(drive), "-y")
    assert rc == 2 and "--console" in err and calls == []           # which console? never guessed
    assert entry.main(["setup", "--drive", str(drive), "--console", "vwii"]) == 2   # asks for -y
    assert calls == [] and not (drive / "rewii").exists()
    out = capsys.readouterr().out
    assert "usbloader_gx" in out and "d2x-cios-installer-vwii" in out
    assert _isolated.console_type == "vwii"                          # remembered
    assert entry.main(["setup", "--drive", str(drive), "-y"]) == 0
    out = capsys.readouterr().out
    assert calls == [(drive, "vwii", "essential")] and "Installed: usbloader_gx" in out and "Next:" in out
    assert entry.main(["setup", "--drive", str(drive), "-y", "--apps", "CleanRip,sntp"]) == 0
    assert calls[-1] == (drive, "vwii", ["CleanRip", "sntp"])
    assert (drive / "rewii" / "drive.json").is_file() and (drive / "apps").is_dir() and (drive / "wad").is_dir()
    assert entry.main(["setup", "--drive", str(drive / "gone"), "-y"]) == 2


def test_selftest_is_hidden_and_passes(capsys):
    assert entry.main(["selftest"]) == 0
    out = capsys.readouterr().out
    assert out.count("ok  ") == 4 and "FAIL" not in out and "selftest passed" in out
    with pytest.raises(SystemExit):
        entry.main(["--help"])
    assert "selftest" not in capsys.readouterr().out


def test_selftest_reports_a_missing_bundled_file(capsys, monkeypatch):
    from rewii.core import selftest
    monkeypatch.setattr(selftest, "BUNDLED_ASSETS", (*selftest.BUNDLED_ASSETS, "not_shipped.bin"))
    assert entry.main(["selftest"]) == 1
    cap = capsys.readouterr()
    assert "FAIL  bundled files" in cap.out and "not_shipped.bin" in cap.out and "FAILED" in cap.err


def test_version_comes_from_the_package_metadata():
    import tomllib
    import rewii
    pyproject = tomllib.loads((Path(__file__).parent.parent / "pyproject.toml").read_text("utf-8"))
    assert rewii.__version__ == pyproject["project"]["version"]


def test_channel_out_refuses_a_folder_whose_parent_is_missing(capsys, tmp_path, drive):
    """`--out /media/WII/wad` while the drive isn't mounted must not create /media/WII/wad
    on the computer."""
    gone = tmp_path / "not-mounted" / "wad"
    code, _out, err = run(capsys, "channel", "--out", str(gone), str(make_wii_iso(tmp_path / "g.iso")))
    assert code == 2 and "is the drive plugged in" in err
    assert not gone.parent.exists()
