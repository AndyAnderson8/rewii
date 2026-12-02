"""Settings: loading never raises, bad values fall back to defaults."""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from rewii.core.config import Settings


def _load(tmp_path: Path, text: str) -> Settings:
    p = tmp_path / "settings.json"
    p.write_text(text, "utf-8")
    return Settings.load(p)


@pytest.mark.parametrize("text", ["", "{not json", "[1, 2, 3]", "null", '"text"', "42", "\x00\x01"])
def test_load_never_raises_on_a_damaged_file(tmp_path, text):
    assert _load(tmp_path, text) == Settings()


def test_load_missing_or_unreadable_file_gives_defaults(tmp_path):
    assert Settings.load(tmp_path / "nope.json") == Settings()
    assert Settings.load(tmp_path) == Settings()  # a folder, not a file


def test_bad_values_fall_back_one_by_one(tmp_path):
    s = _load(
        tmp_path,
        json.dumps(
            {
                "forwarder_style": "fancy",
                "cover_lang": 7,
                "console_type": "wiiu",
                "console_region": "PAL",
                "online_server": None,
                "scrub_games": "yes",
                "cover_types": ["cover", 3, None, "disc"],
                "last_drive": ["x"],
                "last_pick_dir": "/some/where",
                "first_run_done": True,
                "unknown_key": 1,
            }
        ),
    )
    d = Settings()
    assert s.forwarder_style == d.forwarder_style and s.cover_lang == d.cover_lang
    assert s.console_type == "" and s.console_region == "PAL"
    assert s.online_server == d.online_server and s.scrub_games is d.scrub_games
    assert s.cover_types == ["cover", "disc"]
    assert s.last_drive == "" and s.last_pick_dir == "/some/where" and s.first_run_done is True


def test_settings_from_an_older_version_are_dropped(tmp_path):
    """v0.1.0 kept a library folder and more: loading ignores them, saving doesn't write them back."""
    p = tmp_path / "settings.json"
    p.write_text(
        json.dumps(
            {"library_dir": "~nosuchuser/x", "wii_ip": "10.0.0.2", "korean_region_changed": True, "console_type": "wii"}
        ),
        "utf-8",
    )
    s = Settings.load(p)
    assert s.console_type == "wii" and not hasattr(s, "library_dir")
    s.save(p)
    assert set(json.loads(p.read_text())) == set(vars(Settings()))


def test_save_load_round_trip(tmp_path):
    p = tmp_path / "cfg" / "settings.json"
    s = Settings(
        console_type="vwii",
        console_region="NTSC-U",
        last_backup_folder=str(tmp_path),
        forwarder_style="black",
        cover_types=["cover"],
    )
    s.save(p)
    assert Settings.load(p) == s
