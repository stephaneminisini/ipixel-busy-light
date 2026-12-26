from __future__ import annotations

import json
from datetime import datetime, timedelta
from pathlib import Path
from zoneinfo import ZoneInfo

import pytest

from ipixel_busy_light.hours import ActiveHours
from ipixel_busy_light.override import (
    COLOR_NAMES,
    OVERRIDE_FILE,
    PANEL_FILE,
    Override,
    OverrideFileError,
    clear_override,
    compute_expires,
    parse_color,
    parse_duration,
    parse_until,
    read_override,
    read_panel_size,
    write_override,
    write_panel_size,
)

NY = ZoneInfo("America/New_York")
NOW = datetime(2026, 12, 23, 10, 0, tzinfo=NY)  # Wednesday
OFFICE = ActiveHours(480, 1020, frozenset(range(5)))
ALWAYS = ActiveHours(0, 1440, frozenset(range(7)))


def at(hour: int, minute: int = 0) -> datetime:
    return datetime(2026, 12, 23, hour, minute, tzinfo=NY)


@pytest.mark.parametrize("value,minutes", [("30m", 30), ("2h", 120), ("1h30m", 90), ("90m", 90)])
def test_parse_duration(value: str, minutes: int) -> None:
    assert parse_duration(value) == timedelta(minutes=minutes)


@pytest.mark.parametrize(
    "value", ["0m", "0h0m", "5x", "", "h", "1.5h", "-5m", "30", "5m\n", "99999999999h"]
)
def test_parse_duration_invalid(value: str) -> None:
    with pytest.raises(ValueError):
        parse_duration(value)


def test_parse_until_today() -> None:
    assert parse_until("14:00", NOW, NY) == at(14)


@pytest.mark.parametrize("value", ["09:00", "10:00", "25:00", "24:00", "2pm", "14", "14:60", ""])
def test_parse_until_invalid_or_past(value: str) -> None:
    with pytest.raises(ValueError):
        parse_until(value, NOW, NY)


@pytest.mark.parametrize(
    "value,rgb",
    [
        ("#FF8800", (255, 136, 0)),
        ("ff8800", (255, 136, 0)),
        ("Red", (255, 0, 0)),
        ("purple", COLOR_NAMES["purple"]),
    ],
)
def test_parse_color(value: str, rgb: tuple[int, int, int]) -> None:
    assert parse_color(value) == rgb


@pytest.mark.parametrize("value", ["#FF88", "mauve", "", "#GG0000", "##FF8800"])
def test_parse_color_invalid(value: str) -> None:
    with pytest.raises(ValueError):
        parse_color(value)


def test_color_names_cover_the_documented_set() -> None:
    documented = "red green blue yellow orange purple pink cyan white"
    assert set(COLOR_NAMES) == set(documented.split())


def test_expires_is_end_of_hours_without_typed_end() -> None:
    assert compute_expires(NOW, None, OFFICE, NY) == at(17)


def test_expires_is_typed_end_when_earlier() -> None:
    assert compute_expires(NOW, at(14), OFFICE, NY) == at(14)


def test_expires_is_end_of_hours_when_typed_end_is_later() -> None:
    assert compute_expires(NOW, at(19), OFFICE, NY) == at(17)


def test_expires_none_when_always_on_and_no_typed_end() -> None:
    assert compute_expires(NOW, None, ALWAYS, NY) is None


def test_round_trip(tmp_path: Path) -> None:
    path = tmp_path / OVERRIDE_FILE
    override = Override("message", "Caf\u00e9 at 2", (255, 136, 0), at(14), None, NOW)
    write_override(path, override)
    assert read_override(path) == override
    assert [p.name for p in tmp_path.iterdir()] == [OVERRIDE_FILE]  # no temp file left


def test_write_replaces_previous(tmp_path: Path) -> None:
    path = tmp_path / OVERRIDE_FILE
    write_override(path, Override("message", "Hi", (255, 136, 0), None, None, NOW))
    busy = Override("busy", "", (255, 0, 0), at(14), at(14), NOW)
    write_override(path, busy)
    assert read_override(path) == busy


def test_read_missing_is_none(tmp_path: Path) -> None:
    assert read_override(tmp_path / OVERRIDE_FILE) is None


def test_read_non_utf8_raises(tmp_path: Path) -> None:
    (tmp_path / OVERRIDE_FILE).write_bytes(b"\xff\xfe{")
    with pytest.raises(OverrideFileError):
        read_override(tmp_path / OVERRIDE_FILE)


@pytest.mark.parametrize("content", ["", "{", "[]", "3", '{"kind": "dance"}', '{"kind": "busy"}'])
def test_read_malformed_raises(tmp_path: Path, content: str) -> None:
    (tmp_path / OVERRIDE_FILE).write_text(content)
    with pytest.raises(OverrideFileError):
        read_override(tmp_path / OVERRIDE_FILE)


@pytest.mark.parametrize(
    "change",
    [
        {"kind": "dance"},
        {"text": ""},
        {"text": 5},
        {"text": "5 \u20ac"},
        {"text": "two\nlines"},
        {"color": [1, 2]},
        {"color": [1, 2, 256]},
        {"color": "red"},
        {"expires": "soon"},
        {"expires": "2026-12-23T14:00:00"},  # no offset
        {"shown_until": 5},
        {"set_at": None},
    ],
)
def test_read_bad_field_raises(tmp_path: Path, change: dict[str, object]) -> None:
    path = tmp_path / OVERRIDE_FILE
    write_override(path, Override("message", "Hi", (1, 2, 3), at(14), at(14), NOW))
    path.write_text(json.dumps(json.loads(path.read_text()) | change))
    with pytest.raises(OverrideFileError):
        read_override(path)


def test_clear(tmp_path: Path) -> None:
    path = tmp_path / OVERRIDE_FILE
    write_override(path, Override("busy", "", (255, 0, 0), None, None, NOW))
    assert clear_override(path) is True
    assert clear_override(path) is False


def test_is_expired() -> None:
    override = Override("busy", "", (255, 0, 0), NOW, None, NOW - timedelta(hours=1))
    assert override.is_expired(NOW)
    assert not override.is_expired(NOW - timedelta(seconds=1))
    assert not Override("busy", "", (255, 0, 0), None, None, NOW).is_expired(NOW)


def test_panel_size_round_trip(tmp_path: Path) -> None:
    write_panel_size(tmp_path / PANEL_FILE, 64, 16)
    assert read_panel_size(tmp_path / PANEL_FILE) == (64, 16)


@pytest.mark.parametrize(
    "content", [None, "nope", "[]", '{"width": 64}', '{"width":0,"height":16}']
)
def test_panel_size_missing_or_malformed_is_none(tmp_path: Path, content: str | None) -> None:
    if content is not None:
        (tmp_path / PANEL_FILE).write_text(content)
    assert read_panel_size(tmp_path / PANEL_FILE) is None


def test_read_deeply_nested_raises_override_error(tmp_path: Path) -> None:
    (tmp_path / OVERRIDE_FILE).write_text("[" * 200_000)
    with pytest.raises(OverrideFileError):
        read_override(tmp_path / OVERRIDE_FILE)
