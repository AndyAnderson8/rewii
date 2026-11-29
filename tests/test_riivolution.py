"""Tests for rewii.core.riivolution."""
from __future__ import annotations

import zipfile
from pathlib import Path

import pytest

from rewii.core import riivolution as R
from rewii.core.config import Settings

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
    assert x.patches == {"tracks": "/MyMod"}
    assert x.externals == ["/MyMod/Course", "/MyModExtra/menu.szs"]
    assert x.savegame_paths == ["/riivolution/save/MyMod"]
    assert x.targets_game("RMCE01") and not x.targets_game("RMCJ01")
    assert x.top_dirs() == {"MyMod", "MyModExtra"}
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
    st = Settings(library_dir=str(tmp_path / "lib"))
    res = R.install_mod(make_mod_zip(tmp_path / "MyMod.zip"), drive, st, game_id="RMCJ01")
    assert res.name == "MyMod"
    assert (drive / "riivolution" / "mymod.xml").is_file()
    assert (drive / "MyMod" / "Course" / "beginner_course.szs").read_bytes() == b"course"
    assert (drive / "MyModExtra" / "menu.szs").is_file()
    assert not (drive / "README.txt").exists()
    assert any("not RMCJ01" in w for w in res.warnings)
    assert res.library_copy and (res.library_copy / "MyMod.zip").is_file()

    (drive / "riivolution" / "other.xml").write_text(
        '<wiidisc version="1"><id game="SMN"/></wiidisc>')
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
    with pytest.raises(R.ModError, match="already exists"):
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
        '<patch id="p"><folder external="files" disc="/"/></patch></wiidisc>')
    (src / "simple" / "files" / "a.arc").write_bytes(b"a")
    drive = tmp_path / "drive"
    drive.mkdir(parents=True, exist_ok=True)   # the drive is plugged in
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
    drive.mkdir(parents=True, exist_ok=True)   # the drive is plugged in
    R.install_mod(make_mod_zip(tmp_path / "MyMod.zip"), drive)
    rec_p = drive / "rewii" / R.RECORD
    rec = json.loads(rec_p.read_text())
    (drive / "keep.txt").write_text("k")
    rec["Cool Mod"] = {"xmls": [], "games": [], "paths": [
        str(victim), "../home/important.txt", "riivolution/../../home/important.txt",
        "C:/Windows/x", "keep.txt/../../home/important.txt", 5, None]}
    rec["Broken"] = "not a dict"
    rec_p.write_text(json.dumps(rec))
    assert R.remove_mod(drive, "Cool Mod") == []
    assert victim.read_text() == "precious" and (drive / "keep.txt").exists()
    assert [m.name for m in R.list_installed_mods(drive)] == ["MyMod"]
    assert R.remove_mod(drive, "MyMod") and not (drive / "MyMod").exists()


def test_mod_cannot_plant_rewii_records_or_touch_protected_folders(tmp_path: Path) -> None:
    for n, top in enumerate(("rewii", "bootmii", "wad", "ReWii")):
        mod = tmp_path / f"evil-{n}"                     # not named after `top`: macOS/Windows fold case
        (mod / "riivolution").mkdir(parents=True)
        (mod / top).mkdir()
        (mod / "riivolution" / "evil.xml").write_text(
            f'<wiidisc version="1"><id game="RMC"/><patch id="p">'
            f'<file disc="/a" external="/{top}/x.bin"/></patch></wiidisc>')
        (mod / top / "x.bin").write_text("x")
        (mod / top / "riivolution.json").write_text('{"Cool Mod": {"paths": ["/etc/passwd"]}}')
        drive = tmp_path / f"drive-{n}"
        drive.mkdir()
        with pytest.raises(R.ModError, match="doesn't allow"):
            R.install_mod(mod, drive)
        assert not any(drive.iterdir())                 # nothing written at all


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


def test_reinstall_from_library_copy_keeps_it(tmp_path: Path) -> None:
    drive = tmp_path / "drive"
    drive.mkdir()
    st = Settings(library_dir=str(tmp_path / "lib"))
    lib = R.install_mod(make_mod_zip(tmp_path / "MyMod.zip"), drive, st).library_copy
    assert lib is not None and (lib / "MyMod.zip").is_file()
    # from the zip inside the library copy, and from the library folder itself
    res = R.install_mod(lib / "MyMod.zip", drive, st)
    assert res.library_copy == lib and (lib / "MyMod.zip").is_file()
    folder = tmp_path / "Folder"
    (folder / "riivolution").mkdir(parents=True)
    (folder / "riivolution" / "f.xml").write_text('<wiidisc version="1"><id game="RMC"/></wiidisc>')
    lib2 = R.install_mod(folder, drive, st).library_copy
    res = R.install_mod(lib2, drive, st)
    assert res.library_copy == lib2 and (lib2 / "riivolution" / "f.xml").is_file()
    # a normal re-install replaces the copy, leaving no temporary folders behind
    (folder / "riivolution" / "f.xml").write_text('<wiidisc version="1"><id game="RSB"/></wiidisc>')
    R.install_mod(folder, drive, st, overwrite=True)
    assert "RSB" in (lib2 / "riivolution" / "f.xml").read_text()
    assert sorted(p.name for p in lib2.parent.iterdir()) == ["Folder", "MyMod"]


def test_conflict_is_found_before_anything_is_copied(tmp_path: Path) -> None:
    drive = tmp_path / "drive"
    (drive / "MyModExtra").mkdir(parents=True)
    (drive / "MyModExtra" / "menu.szs").write_bytes(b"someone else's")
    with pytest.raises(R.ModError, match="already exists"):
        R.install_mod(make_mod_zip(tmp_path / "m.zip"), drive)
    # the XML and the first folder used to be copied before the conflict was hit
    assert not (drive / "riivolution").exists() and not (drive / "MyMod").exists()
    assert R.list_installed_mods(drive) == []


def test_failed_copy_is_rolled_back(tmp_path: Path, monkeypatch) -> None:
    drive = tmp_path / "drive"
    drive.mkdir()
    real, n = R.copy_atomic, []

    def flaky(src, dst):
        n.append(dst)
        if len(n) == 3:
            raise OSError(28, "No space left on device")
        real(src, dst)
    monkeypatch.setattr(R, "copy_atomic", flaky)
    with pytest.raises(OSError):
        R.install_mod(make_mod_zip(tmp_path / "m.zip"), drive)
    assert [p for p in drive.rglob("*") if p.is_file()] == []
    assert R.list_installed_mods(drive) == []


def test_case_insensitive_sources_and_odd_xml(tmp_path: Path) -> None:
    src = tmp_path / "CaseMod"
    (src / "Riivolution").mkdir(parents=True)
    (src / "Riivolution" / "c.xml").write_text(XML)
    (src / "mymod" / "course").mkdir(parents=True)          # XML says /MyMod/Course
    (src / "mymod" / "course" / "a.szs").write_bytes(b"a")
    (src / "MYMODEXTRA").mkdir()
    (src / "MYMODEXTRA" / "MENU.SZS").write_bytes(b"m")
    (src / "mymod" / "p").mkdir()                             # XML says /MyMod/{$__region}/x.szs
    (src / "mymod" / "p" / "x.szs").write_bytes(b"x")
    drive = tmp_path / "drive"
    drive.mkdir(parents=True, exist_ok=True)   # the drive is plugged in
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
    record and library copy; reinstalling the same mod still replaces it."""
    from rewii.core.config import Settings
    s = Settings(library_dir=str(tmp_path / "lib"))
    s.ensure_library()
    drive = tmp_path / "drive"
    drive.mkdir()

    def zip_with(folder: str, xml_name: str) -> Path:
        z = tmp_path / folder / "riivolution.zip"
        z.parent.mkdir()
        with zipfile.ZipFile(z, "w") as zf:
            zf.writestr(f"riivolution/{xml_name}",
                        f'<wiidisc version="1"><id game="RMC"/><patch id="p"><file disc="/a" '
                        f'external="/{folder}/x.bin"/></patch></wiidisc>')
            zf.writestr(f"{folder}/x.bin", folder)
        return z

    first = R.install_mod(zip_with("ModOne", "one.xml"), drive, s)
    second = R.install_mod(zip_with("ModTwo", "two.xml"), drive, s)
    assert (first.name, second.name) == ("riivolution", "riivolution (2)")
    assert sorted(m.name for m in R.list_installed_mods(drive)) == ["riivolution", "riivolution (2)"]
    assert (s.mods_dir / "riivolution").exists() and (s.mods_dir / "riivolution (2)").exists()
    # reinstalling the first mod (same XMLs) replaces it instead of adding a third
    again = R.install_mod(tmp_path / "ModOne" / "riivolution.zip", drive, s, overwrite=True)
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
    assert x.param_externals == [["/Newer/OthersE", "/Newer/OthersP"],
                                 ["/Newer/SMNE.bin", "/Newer/SMNP.bin"],
                                 ["/Newer/Lang/EN", "/Newer/Lang/FR"],
                                 ["/Newer/nand/{$__ngid}.dat"]]
    assert x.savegame_paths == []               # created by the game, not shipped
    src = tmp_path / "Newer"
    (src / "riivolution").mkdir(parents=True)
    (src / "riivolution" / "newer.xml").write_text(xml)
    for rel in ("Newer/OthersE/a.arc", "Newer/OthersP/a.arc", "Newer/SMNE.bin",
                "Newer/lang/EN/t.bmg", "Newer/lang/FR/t.bmg", "Newer/nand/12345678.dat"):
        (src / rel).parent.mkdir(parents=True, exist_ok=True)
        (src / rel).write_bytes(rel.encode())
    drive = tmp_path / "drive"
    drive.mkdir()
    res = R.install_mod(src, drive)
    assert not any("aren't in the mod" in w for w in res.warnings), res.warnings
    for rel in ("Newer/OthersE/a.arc", "Newer/OthersP/a.arc", "Newer/SMNE.bin",
                "Newer/lang/EN/t.bmg", "Newer/lang/FR/t.bmg", "Newer/nand/12345678.dat"):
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
        "1 file(s) the XML refers to aren't in the mod, e.g. /pack/RMC.szs"]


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
