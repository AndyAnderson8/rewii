"""Tests for rewii.core.riivolution."""

from __future__ import annotations

import json
import zipfile
from pathlib import Path

import pytest

from rewii.core import riivolution as R
from rewii.core.progress import Cancelled, CancelToken

XML = """<wiidisc version="1" root="/MyMod">
  <id game="RMC"><region type="E"/><region type="P"/></id>
  <options><section name="My Mod"><option name="Tracks"><choice name="On">
    <patch id="tracks"/></choice></option></section></options>
  <patch id="tracks">
    <folder external="Course" disc="/Race/Course" create="true"/>
    <file external="/MyModExtra/menu.szs" disc="/Scene/UI/Title.szs"/>
    <file external="{$__region}/x.szs" disc="/x.szs"/>
    <savegame external="/riivolution/save/MyMod" clone="false"/>
  </patch>
</wiidisc>"""


def test_combine_rules() -> None:
    assert R.combine("/riivolution", "mymod") == "/riivolution/mymod"
    assert R.combine("/riivolution", "/mymod") == "/mymod"
    assert R.combine("/riivolution", "../mymod/") == "/mymod"
    assert R.combine("/a", "b\\c") == "/a/b/c"


def test_parse_xml() -> None:
    x = R.parse_xml(XML)
    assert x.game_ids == ["RMCE", "RMCP"]
    assert x.externals == ["/MyMod/Course", "/MyModExtra/menu.szs"]
    assert x.targets_game("RMCE01") and not x.targets_game("RMCJ01")
    with pytest.raises(R.ModError):
        R.parse_xml("<notwiidisc/>")
    with pytest.raises(R.ModError):
        R.parse_xml("<wiidisc")


def make_mod_zip(path: Path) -> Path:
    with zipfile.ZipFile(path, "w") as z:
        z.writestr("Release/riivolution/mymod.xml", XML)
        z.writestr("Release/MyMod/Course/beginner_course.szs", b"course")
        z.writestr("Release/MyModExtra/menu.szs", b"menu")
        z.writestr("Release/README.txt", b"readme")
        z.writestr("__MACOSX/Release/._x", b"junk")
    return path


def test_install_list_remove(tmp_path: Path) -> None:
    drive = tmp_path / "drive"
    drive.mkdir()
    res = R.install_mod(make_mod_zip(tmp_path / "MyMod.zip"), drive)
    assert res.name == "MyMod"
    assert (drive / "riivolution" / "mymod.xml").is_file()
    assert (drive / "MyMod" / "Course" / "beginner_course.szs").read_bytes() == b"course"
    assert (drive / "MyModExtra" / "menu.szs").is_file()
    assert not (drive / "README.txt").exists()
    assert "source" not in R._load_record(drive)["MyMod"]  # no path from the computer on the drive

    (drive / "riivolution" / "other.xml").write_text('<wiidisc version="1"><id game="SMN"/></wiidisc>')
    mods = {m.name: m for m in R.list_installed_mods(drive)}
    assert mods["MyMod"].managed and mods["MyMod"].games == ["RMCE", "RMCP"]
    assert not mods["other"].managed and mods["other"].games == ["SMN"]

    removed = R.remove_mod(drive, "MyMod")
    assert "riivolution/mymod.xml" in removed
    assert not (drive / "MyMod").exists() and not (drive / "MyModExtra").exists()
    assert (drive / "riivolution" / "other.xml").exists()
    with pytest.raises(R.ModError):
        R.remove_mod(drive, "other")


def test_install_conflict_and_zip_slip(tmp_path: Path) -> None:
    drive = tmp_path / "drive"
    (drive / "MyModExtra").mkdir(parents=True)
    (drive / "MyModExtra" / "menu.szs").write_bytes(b"someone else's")
    with pytest.raises(R.ModError, match="already on the drive"):
        R.install_mod(make_mod_zip(tmp_path / "m.zip"), drive)
    bad = tmp_path / "bad.zip"
    with zipfile.ZipFile(bad, "w") as z:
        z.writestr("../evil.xml", XML)
    with pytest.raises(R.ModError, match="unsafe"):
        R.install_mod(bad, drive)


def test_install_from_folder_without_wrapper(tmp_path: Path) -> None:
    """XML + data with a relative root next to it (data lands under /riivolution)."""
    src = tmp_path / "Simple"
    (src / "simple" / "files").mkdir(parents=True)
    (src / "simple.xml").write_text(
        '<wiidisc version="1" root="simple"><id game="SMN"/>'
        '<patch id="p"><folder external="files" disc="/"/></patch></wiidisc>'
    )
    (src / "simple" / "files" / "a.arc").write_bytes(b"a")
    drive = tmp_path / "drive"
    drive.mkdir(parents=True, exist_ok=True)  # the drive is plugged in
    res = R.install_mod(src, drive)
    assert (drive / "riivolution" / "simple.xml").is_file()
    assert (drive / "riivolution" / "simple" / "files" / "a.arc").is_file()
    assert not res.warnings


# --------------------------------------------------------------------------- regressions
def test_remove_never_deletes_outside_the_drive(tmp_path: Path) -> None:
    import json

    victim = tmp_path / "home" / "important.txt"
    victim.parent.mkdir()
    victim.write_text("precious")
    drive = tmp_path / "drive"
    drive.mkdir(parents=True, exist_ok=True)  # the drive is plugged in
    R.install_mod(make_mod_zip(tmp_path / "MyMod.zip"), drive)
    rec_p = drive / "rewii" / R.RECORD
    rec = json.loads(rec_p.read_text())
    (drive / "keep.txt").write_text("k")
    rec["Cool Mod"] = {
        "xmls": [],
        "games": [],
        "paths": [
            str(victim),
            "../home/important.txt",
            "riivolution/../../home/important.txt",
            "C:/Windows/x",
            "keep.txt/../../home/important.txt",
            5,
            None,
        ],
    }
    rec["Broken"] = "not a dict"
    rec_p.write_text(json.dumps(rec))
    assert R.remove_mod(drive, "Cool Mod") == []
    assert victim.read_text() == "precious" and (drive / "keep.txt").exists()
    assert [m.name for m in R.list_installed_mods(drive)] == ["MyMod"]
    assert R.remove_mod(drive, "MyMod") and not (drive / "MyMod").exists()


def test_mod_cannot_plant_rewii_records_or_touch_protected_folders(tmp_path: Path) -> None:
    for n, top in enumerate(("rewii", "bootmii", "wad", "ReWii")):
        mod = tmp_path / f"evil-{n}"  # not named after `top`: macOS/Windows fold case
        (mod / "riivolution").mkdir(parents=True)
        (mod / top).mkdir()
        (mod / "riivolution" / "evil.xml").write_text(
            f'<wiidisc version="1"><id game="RMC"/><patch id="p">'
            f'<file disc="/a" external="/{top}/x.bin"/></patch></wiidisc>'
        )
        (mod / top / "x.bin").write_text("x")
        (mod / top / "riivolution.json").write_text('{"Cool Mod": {"paths": ["/etc/passwd"]}}')
        drive = tmp_path / f"drive-{n}"
        drive.mkdir()
        with pytest.raises(R.ModError, match="doesn't allow"):
            R.install_mod(mod, drive)
        assert not any(drive.iterdir())  # nothing written at all


def test_zip_with_drive_letter_component_is_refused(tmp_path: Path) -> None:
    (tmp_path / "drive").mkdir()
    for bad_name in ("foo/D:/evil.txt", "a/b/../../../x"):
        bad = tmp_path / "bad.zip"
        with zipfile.ZipFile(bad, "w") as z:
            z.writestr("riivolution/m.xml", XML)
            z.writestr(bad_name, b"x")
        with pytest.raises(R.ModError):
            R.install_mod(bad, tmp_path / "drive")
    big = tmp_path / "big.zip"
    with zipfile.ZipFile(big, "w", zipfile.ZIP_DEFLATED) as z:
        z.writestr("riivolution/m.xml", XML)
        z.writestr("MyMod/Course/huge.szs", bytes(300_000))
    old, R.MAX_MOD_BYTES = R.MAX_MOD_BYTES, 100_000
    try:
        with pytest.raises(R.ModError, match="large"):
            R.install_mod(big, tmp_path / "drive")
    finally:
        R.MAX_MOD_BYTES = old
    assert not any((tmp_path / "drive").iterdir())


def _folder_mod(root: Path, files: dict[str, bytes], xml_name: str = "up.xml") -> Path:
    """A mod folder ``root`` whose XML refers to the folder /upd."""
    (root / "riivolution").mkdir(parents=True, exist_ok=True)
    (root / "riivolution" / xml_name).write_text(
        '<wiidisc version="1"><id game="RMC"/><patch id="p"><folder external="/upd" disc="/"/></patch></wiidisc>'
    )
    for rel, data in files.items():
        (root / rel).parent.mkdir(parents=True, exist_ok=True)
        (root / rel).write_bytes(data)
    return root


def test_adding_a_mod_again_updates_it(tmp_path: Path) -> None:
    """A new version replaces the mod's own changed files and removes the ones it dropped."""
    drive = tmp_path / "drive"
    drive.mkdir()
    R.install_mod(_folder_mod(tmp_path / "v1" / "Up", {"upd/keep.bin": b"1", "upd/old/gone.bin": b"x"}), drive)
    res = R.install_mod(_folder_mod(tmp_path / "v2" / "Up", {"upd/keep.bin": b"2", "upd/new.bin": b"n"}), drive)
    assert res.name == "Up" and len(R.list_installed_mods(drive)) == 1
    assert (drive / "upd" / "keep.bin").read_bytes() == b"2" and (drive / "upd" / "new.bin").is_file()
    assert not (drive / "upd" / "old").exists()
    assert R._load_record(drive)["Up"]["paths"] == ["riivolution/up.xml", "upd/keep.bin", "upd/new.bin"]
    assert sorted(R.remove_mod(drive, "Up")) == ["riivolution/up.xml", "upd/keep.bin", "upd/new.bin"]
    assert not (drive / "upd").exists()


def test_same_mod_under_another_spelling_is_one_mod(tmp_path: Path) -> None:
    drive = tmp_path / "drive"
    drive.mkdir()
    R.install_mod(_folder_mod(tmp_path / "a" / "MyMod", {"upd/a.bin": b"a"}), drive)
    res = R.install_mod(_folder_mod(tmp_path / "b" / "mymod", {"upd/a.bin": b"a"}), drive)
    assert res.name == "MyMod" and [m.name for m in R.list_installed_mods(drive)] == ["MyMod"]
    R.remove_mod(drive, "MyMod")
    assert not (drive / "upd").exists()


def test_whole_folder_copy_cannot_reach_protected_folders(tmp_path: Path) -> None:
    """The XML names /private/x, the mod ships a Wii save next to it: nothing is installed."""
    src = tmp_path / "Sneaky"
    (src / "riivolution").mkdir(parents=True)
    (src / "riivolution" / "s.xml").write_text(
        '<wiidisc version="1"><id game="RMC"/><patch id="p"><folder external="/private/x" disc="/"/></patch></wiidisc>'
    )
    for rel in ("private/x/ok.bin", "private/wii/title/RMCE/data.bin"):
        (src / rel).parent.mkdir(parents=True)
        (src / rel).write_bytes(b"d")
    drive = tmp_path / "drive"
    drive.mkdir()
    with pytest.raises(R.ModError, match="/private/wii/title"):
        R.install_mod(src, drive)
    assert not any(drive.iterdir())


def test_many_wildcards_and_choices_stay_fast(tmp_path: Path) -> None:
    """Unknown ``{$names}`` in a row, and more choices than can be listed, must not hang."""
    import time

    params = "".join(f'<param name="p{i}" value="v{j}"/>' for i in range(4) for j in range(8))  # 8**4 spellings
    xml = f"""<wiidisc version="1"><id game="RMC"/><options><section name="s"><option name="o">
      <choice name="c"><patch id="p">{params}</patch></choice></option></section></options>
      <patch id="p"><file external="/big/{{$p0}}{{$p1}}{{$p2}}{{$p3}}" disc="/a"/>
        <file external="/slow/{{$a}}{{$b}}{{$c}}{{$d}}{{$e}}{{$f}}z" disc="/b"/></patch></wiidisc>"""
    assert [len(g) for g in R.parse_xml(xml).param_externals] == [1, 1]
    src = tmp_path / "W"
    (src / "riivolution").mkdir(parents=True)
    (src / "riivolution" / "w.xml").write_text(xml)
    for rel in ("big/v1v2v3v4", "slow/" + "a" * 120, "slow/okz"):
        (src / rel).parent.mkdir(parents=True, exist_ok=True)
        (src / rel).write_bytes(b"d")
    drive = tmp_path / "drive"
    drive.mkdir()
    t = time.monotonic()
    R.install_mod(src, drive)
    assert time.monotonic() - t < 5
    assert (drive / "big" / "v1v2v3v4").is_file() and (drive / "slow" / "okz").is_file()


def test_cancelled_install_leaves_nothing(tmp_path: Path) -> None:
    drive = tmp_path / "drive"
    drive.mkdir()
    token = CancelToken()
    seen: list[str] = []

    def progress(ev) -> None:
        seen.append(ev.message)
        if ev.message.startswith("Copying"):
            token.cancel()

    with pytest.raises(Cancelled):
        R.install_mod(make_mod_zip(tmp_path / "m.zip"), drive, progress=progress, cancel=token)
    assert any(m.startswith("Extracting") for m in seen)
    assert [p for p in drive.rglob("*") if p.is_file()] == [] and R.list_installed_mods(drive) == []


def test_conflict_is_found_before_anything_is_copied(tmp_path: Path) -> None:
    drive = tmp_path / "drive"
    (drive / "MyModExtra").mkdir(parents=True)
    (drive / "MyModExtra" / "menu.szs").write_bytes(b"someone else's")
    with pytest.raises(R.ModError, match="already on the drive"):
        R.install_mod(make_mod_zip(tmp_path / "m.zip"), drive)
    # the XML and the first folder used to be copied before the conflict was hit
    assert not (drive / "riivolution").exists() and not (drive / "MyMod").exists()
    assert R.list_installed_mods(drive) == []


def test_failed_copy_is_rolled_back(tmp_path: Path, monkeypatch) -> None:
    drive = tmp_path / "drive"
    drive.mkdir()
    real, n = R.copy_atomic, []

    def flaky(src, dst, *a, **kw):
        n.append(dst)
        if len(n) == 3:
            raise OSError(28, "No space left on device")
        real(src, dst, *a, **kw)

    monkeypatch.setattr(R, "copy_atomic", flaky)
    with pytest.raises(OSError):
        R.install_mod(make_mod_zip(tmp_path / "m.zip"), drive)
    assert [p for p in drive.rglob("*") if p.is_file()] == []
    assert R.list_installed_mods(drive) == []


def test_case_insensitive_sources_and_odd_xml(tmp_path: Path) -> None:
    src = tmp_path / "CaseMod"
    (src / "Riivolution").mkdir(parents=True)
    (src / "Riivolution" / "c.xml").write_text(XML)
    (src / "mymod" / "course").mkdir(parents=True)  # XML says /MyMod/Course
    (src / "mymod" / "course" / "a.szs").write_bytes(b"a")
    (src / "MYMODEXTRA").mkdir()
    (src / "MYMODEXTRA" / "MENU.SZS").write_bytes(b"m")
    (src / "mymod" / "p").mkdir()  # XML says /MyMod/{$__region}/x.szs
    (src / "mymod" / "p" / "x.szs").write_bytes(b"x")
    drive = tmp_path / "drive"
    drive.mkdir(parents=True, exist_ok=True)  # the drive is plugged in
    res = R.install_mod(src, drive)
    assert not any("aren't in the mod" in w for w in res.warnings)
    assert (drive / "MyMod" / "course" / "a.szs").read_bytes() == b"a"
    assert (drive / "MyModExtra" / "MENU.SZS").read_bytes() == b"m"
    # an XML declaring an unknown encoding is a ModError, and doesn't break the list
    bad = b'<?xml version="1.0" encoding="shift_jisx"?><wiidisc version="1"/>'
    with pytest.raises(R.ModError):
        R.parse_xml(bad)
    (drive / "riivolution" / "odd.xml").write_bytes(bad)
    assert "odd" in [m.name for m in R.list_installed_mods(drive)]


def test_two_different_mods_in_same_named_zips_keep_separate(tmp_path: Path) -> None:
    """Lots of mods ship as "riivolution.zip": the second must not overwrite the first's
    record; reinstalling the same mod still replaces it."""
    drive = tmp_path / "drive"
    drive.mkdir()

    def zip_with(folder: str, xml_name: str) -> Path:
        z = tmp_path / folder / "riivolution.zip"
        z.parent.mkdir()
        with zipfile.ZipFile(z, "w") as zf:
            zf.writestr(
                f"riivolution/{xml_name}",
                f'<wiidisc version="1"><id game="RMC"/><patch id="p"><file disc="/a" '
                f'external="/{folder}/x.bin"/></patch></wiidisc>',
            )
            zf.writestr(f"{folder}/x.bin", folder)
        return z

    first = R.install_mod(zip_with("ModOne", "one.xml"), drive)
    second = R.install_mod(zip_with("ModTwo", "two.xml"), drive)
    assert (first.name, second.name) == ("riivolution", "riivolution (2)")
    assert sorted(m.name for m in R.list_installed_mods(drive)) == ["riivolution", "riivolution (2)"]
    # reinstalling the first mod (same XMLs) replaces it instead of adding a third
    again = R.install_mod(tmp_path / "ModOne" / "riivolution.zip", drive)
    assert again.name == "riivolution"
    assert len(R.list_installed_mods(drive)) == 2


def test_param_paths_are_expanded_per_target_game(tmp_path: Path) -> None:
    """``{$__region}`` / ``{$__gameid}`` / option ``<param>`` paths are copied, not dropped."""
    xml = """<wiidisc version="1" root="/Newer">
      <id game="SMN"><region type="E"/><region type="P"/></id>
      <options><section name="Newer"><option name="Lang">
        <choice name="EN"><patch id="lang"><param name="lang" value="EN"/></patch></choice>
        <choice name="FR"><patch id="lang"><param name="lang" value="FR"/></patch></choice>
      </option></section></options>
      <patch id="main">
        <folder external="Others{$__region}" disc="/" create="true"/>
        <file external="/Newer/{$__gameid}{$__region}.bin" disc="/code.bin"/>
        <savegame external="/riivolution/save/{$__gameid}{$__region}"/>
      </patch>
      <patch id="lang" root="/Newer/Lang"><folder external="{$lang}" disc="/Text"/></patch>
      <patch id="ngid"><file external="/Newer/nand/{$__ngid}.dat" disc="/n.dat"/></patch>
    </wiidisc>"""
    x = R.parse_xml(xml)
    assert x.externals == []
    assert x.param_externals == [
        ["/Newer/OthersE", "/Newer/OthersP"],
        ["/Newer/SMNE.bin", "/Newer/SMNP.bin"],
        ["/Newer/Lang/EN", "/Newer/Lang/FR"],
        ["/Newer/nand/{$__ngid}.dat"],
    ]
    src = tmp_path / "Newer"
    (src / "riivolution").mkdir(parents=True)
    (src / "riivolution" / "newer.xml").write_text(xml)
    for rel in (
        "Newer/OthersE/a.arc",
        "Newer/OthersP/a.arc",
        "Newer/SMNE.bin",
        "Newer/lang/EN/t.bmg",
        "Newer/lang/FR/t.bmg",
        "Newer/nand/12345678.dat",
    ):
        (src / rel).parent.mkdir(parents=True, exist_ok=True)
        (src / rel).write_bytes(rel.encode())
    drive = tmp_path / "drive"
    drive.mkdir()
    res = R.install_mod(src, drive)
    assert not any("aren't in the mod" in w for w in res.warnings), res.warnings
    for rel in (
        "Newer/OthersE/a.arc",
        "Newer/OthersP/a.arc",
        "Newer/SMNE.bin",
        "Newer/lang/EN/t.bmg",
        "Newer/lang/FR/t.bmg",
        "Newer/nand/12345678.dat",
    ):
        assert (drive / rel).read_bytes() == rel.encode()


def test_param_paths_only_copy_what_the_game_can_reach(tmp_path: Path) -> None:
    """A CTGP-style ``/pack/{$__region}`` mod: the folder for the target regions is
    copied; a missing one is reported only if no expansion exists."""
    xml = """<wiidisc version="1"><id game="RMCE"/>
      <patch id="p"><folder external="/pack/{$__region}" disc="/"/>
        <file external="/pack/{$__gameid}.szs" disc="/a.szs"/></patch></wiidisc>"""
    src = tmp_path / "Pack"
    (src / "riivolution").mkdir(parents=True)
    (src / "riivolution" / "pack.xml").write_text(xml)
    (src / "pack" / "E").mkdir(parents=True)
    (src / "pack" / "E" / "x").write_bytes(b"x")
    drive = tmp_path / "drive"
    drive.mkdir()
    res = R.install_mod(src, drive)
    assert (drive / "pack" / "E" / "x").read_bytes() == b"x"
    assert [w for w in res.warnings if "aren't in the mod" in w] == [
        "1 file(s) the XML refers to aren't in the mod, e.g. /pack/RMC.szs"
    ]


def test_param_path_cannot_escape_into_protected_folders(tmp_path: Path) -> None:
    xml = """<wiidisc version="1"><id game="RMC"/><options><section name="s"><option name="o">
      <choice name="c"><patch id="p"><param name="d" value="rewii"/></patch></choice>
      </option></section></options>
      <patch id="p"><file external="/{$d}/riivolution.json" disc="/a"/></patch></wiidisc>"""
    src = tmp_path / "Evil"
    (src / "riivolution").mkdir(parents=True)
    (src / "riivolution" / "e.xml").write_text(xml)
    (src / "rewii").mkdir()
    (src / "rewii" / "riivolution.json").write_text("{}")
    drive = tmp_path / "drive"
    drive.mkdir()
    with pytest.raises(R.ModError):
        R.install_mod(src, drive)


def test_a_record_never_removes_games_or_saves(tmp_path: Path) -> None:
    """The record lives on the drive (untrusted): removing a mod never deletes a game, a
    save or ReWii's own files, even if an edited record lists them."""
    drive = tmp_path / "drive"
    drive.mkdir()
    R.install_mod(make_mod_zip(tmp_path / "MyMod.zip"), drive)
    keep = [
        "wbfs/Mario Kart [RMCE01]/RMCE01.wbfs",
        "games/Melee [GALE01]/game.iso",
        "private/wii/title/RMCE/data.bin",
        "saves/card.raw",
        "savegames/x/data.bin",
        "rewii/history.log",
    ]
    for rel in keep:
        (drive / rel).parent.mkdir(parents=True, exist_ok=True)
        (drive / rel).write_bytes(b"keep")
    rec_p = drive / "rewii" / R.RECORD
    rec = json.loads(rec_p.read_text())
    rec["MyMod"]["paths"] = list(rec["MyMod"]["paths"]) + keep
    rec_p.write_text(json.dumps(rec))
    R.remove_mod(drive, "MyMod")
    assert all((drive / rel).read_bytes() == b"keep" for rel in keep)
    assert not (drive / "MyMod" / "Course" / "beginner_course.szs").exists()  # the mod's own files go
