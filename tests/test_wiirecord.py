import json

from rewii.core import wiirecord as WR
from rewii.core.layout import DriveLayout

H1, H2 = "1" * 40, "2" * 40
SAMPLE = {
    "written_by": "ReWii Sync 0.1",
    "written": "2026-12-03 02:30",
    "region": "USA",
    "menu": "4.3U",
    "menu_version": 513,
    "cios_249": True,
    "free_blocks": 2794,
    "channels": [
        {"id": "GFZE", "title_id": "0001000147465a45", "version": 1, "blocks": 14, "contents": [], "name": "F-Zero"},
        {"id": "UMCE", "title_id": "00010001554d4345", "version": 3, "contents": [H1, H2], "name": "Mario Kart Wii"},
    ],
}


def write(lay: DriveLayout, text: str) -> None:
    lay.rewii.mkdir(exist_ok=True)
    (lay.rewii / WR.RECORD_NAME).write_text(text, "utf-8")


def test_reads_what_sync_wrote(tmp_path):
    lay = DriveLayout(tmp_path)
    write(lay, json.dumps(SAMPLE))
    rec = WR.read(lay)
    assert rec is not None and rec.menu == "4.3U" and rec.region == "USA" and rec.cios
    assert rec.free_blocks == 2794
    assert rec.channels == {"0001000147465a45": WR.Installed(1), "00010001554d4345": WR.Installed(3, (H1, H2))}
    assert rec.has_channel("UMCE") and rec.has_channel("GFZE") and not rec.has_channel("RMCE")
    assert rec.summary() == "Wii Menu 4.3U (USA) · d2x cIOS · 2,794 blocks free · 2 channels"


def test_a_wad_is_on_the_wii_when_its_contents_are():
    rec = WR.parse(SAMPLE)
    assert rec is not None
    assert rec.has_wad("00010001554D4345", 3, [H1, H2.upper()])
    assert not rec.has_wad("00010001554d4345", 3, [H1, "3" * 40])  # rebuilt: same version, new contents
    assert not rec.has_wad("00010001554d4345", 4, [H1])
    # no contents recorded: the version decides
    assert rec.has_wad("0001000147465a45", 1, [H1]) and not rec.has_wad("0001000147465a45", 2, [H1])
    assert not rec.has_wad("0001000152524452", 1, [])


def test_missing_damaged_or_foreign_record_is_no_record(tmp_path):
    lay = DriveLayout(tmp_path)
    assert WR.read(lay) is None
    for text in ('{"channels": [', "[1, 2]", "{}", '{"written_by": "Someone else"}', "[" * 200_000, "\xff"):
        write(lay, text)
        assert WR.read(lay) is None, text[:20]
    write(lay, json.dumps(SAMPLE) + " " * WR.MAX_RECORD_BYTES)  # too big to be Sync's
    assert WR.read(lay) is None


def test_edited_values_are_checked():
    rec = WR.parse(
        {
            "written_by": "ReWii Sync 0.1",
            "cios_249": "yes",
            "free_blocks": 10**4000,
            "channels": [
                {"title_id": "00010001TOOLONG", "version": 1},
                {"title_id": "0000000100000002", "version": 1},  # not a channel
                {"title_id": "0001000141424344", "version": True},
                {"title_id": "0001000141424345", "version": 70000},
                "x",
                {"title_id": "0001000157585958", "version": 2, "contents": ["not a hash", 5]},
            ],
        }
    )
    assert rec is not None and not rec.cios and rec.free_blocks is None
    assert rec.channels == {"0001000157585958": WR.Installed(2)} and rec.menu == "unknown"
    for channels in (5, True, "x", {"a": 1}, None):
        rec = WR.parse({"written_by": "ReWii Sync 0.1", "channels": channels})
        assert rec is not None and rec.channels == {}
