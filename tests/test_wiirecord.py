import json

from rewii.core import wiirecord as WR
from rewii.core.layout import DriveLayout

SAMPLE = {
    "written_by": "ReWii Sync 0.1",
    "written": "2026-12-03 02:30",
    "region": "USA",
    "menu": "4.3U",
    "menu_version": 513,
    "cios_249": True,
    "free_blocks": 2794,
    "channels": [
        {"id": "GFZE", "title_id": "0001000147465a45", "version": 1, "blocks": 14, "name": "F-Zero GX"},
        {"id": "UMCE", "title_id": "00010001554d4345", "version": 3, "blocks": 12, "name": "Mario Kart Wii"},
    ],
}


def test_reads_what_sync_wrote(tmp_path):
    lay = DriveLayout(tmp_path)
    lay.rewii.mkdir()
    (lay.rewii / WR.RECORD_NAME).write_text(json.dumps(SAMPLE), "utf-8")
    rec = WR.read(lay)
    assert rec is not None and rec.menu == "4.3U" and rec.region == "USA" and rec.cios
    assert rec.free_blocks == 2794 and rec.channels == {"GFZE": 1, "UMCE": 3}
    assert rec.has("UMCE") and rec.has("UMCE", 3) and not rec.has("UMCE", 4) and not rec.has("RMCE")
    assert rec.summary() == "Wii Menu 4.3U (USA) · d2x cIOS · 2,794 blocks free · 2 channels"


def test_missing_or_damaged_record_is_no_record(tmp_path):
    lay = DriveLayout(tmp_path)
    assert WR.read(lay) is None
    lay.rewii.mkdir()
    (lay.rewii / WR.RECORD_NAME).write_text('{"channels": [', "utf-8")
    assert WR.read(lay) is None
    (lay.rewii / WR.RECORD_NAME).write_text("[1, 2]", "utf-8")
    assert WR.read(lay) is None


def test_edited_values_are_checked():
    rec = WR.parse(
        {
            "cios_249": "yes",
            "free_blocks": -5,
            "channels": [
                {"id": "TOOLONG", "version": 1},
                {"id": "ABCD", "version": True},
                "x",
                {"id": "WXYZ", "version": 2},
            ],
        }
    )
    assert rec is not None and not rec.cios and rec.free_blocks is None and rec.channels == {"WXYZ": 2}
    assert rec.menu == "unknown"
