"""The drive fingerprint that tells ReWii the drive changed outside it."""

from rewii.core.drivewatch import drive_state


def test_the_fingerprint_changes_with_what_rewii_shows_and_nothing_else(tmp_path):
    root = tmp_path / "drive"
    game = root / "wbfs" / "Game [RAAE01]" / "RAAE01.wbfs"
    game.parent.mkdir(parents=True)
    game.write_bytes(b"x")
    first = drive_state(root)
    assert first is not None and drive_state(root) == first  # nothing changed: the same

    (root / "rewii").mkdir()
    (root / "rewii" / "history.log").write_text("ReWii's own notes")  # ReWii's records: ignored
    (root / "wbfs" / ".rewii-tmp-RBBE01.wbfs").write_bytes(b"half")  # an unfinished copy: ignored
    assert drive_state(root) == first

    game.write_bytes(b"xx")  # rewritten (FAT32 doesn't touch the folder's time)
    second = drive_state(root)
    assert second != first
    game.rename(game.with_name("RAAE01b.wbfs"))  # renamed
    third = drive_state(root)
    assert third != second
    (root / "apps" / "usbloader_gx").mkdir(parents=True)  # an app added
    assert drive_state(root) != third

    assert drive_state(tmp_path / "unplugged") is None  # not there: None, not an error
