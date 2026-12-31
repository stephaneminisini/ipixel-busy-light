from __future__ import annotations

from datetime import datetime, timedelta, timezone
from zoneinfo import ZoneInfo

import pytest

from ipixel_busy_light.hours import ActiveHours, parse_days, parse_hours

NY = ZoneInfo("America/New_York")
MON_FRI = frozenset(range(5))
HOURS = ActiveHours(480, 1020, MON_FRI)  # 2026-12-23 is a Wednesday


@pytest.mark.parametrize(
    "value,expected",
    [
        ("08:00-17:00", (480, 1020)),
        ("8:00-17:30", (480, 1050)),
        ("00:00-24:00", (0, 1440)),
        (" 09:15 - 12:00 ", (555, 720)),
    ],
)
def test_parse_hours_valid(value: str, expected: tuple[int, int]) -> None:
    assert parse_hours(value) == expected


@pytest.mark.parametrize(
    "value",
    [
        "17:00-08:00",
        "08:00-08:00",
        "24:00-24:00",
        "08:00-24:30",
        "08:60-09:00",
        "0800-1700",
        "08:00",
        "",
        "a-b",
        "08:00-17:00-18:00",
    ],
)
def test_parse_hours_invalid(value: str) -> None:
    with pytest.raises(ValueError):
        parse_hours(value)


@pytest.mark.parametrize(
    "value,expected",
    [
        ("Mon-Fri", MON_FRI),
        ("mon - fri", MON_FRI),
        ("MON,tue", frozenset({0, 1})),
        ("Mon-Thu,Sat", frozenset({0, 1, 2, 3, 5})),
        ("Fri-Mon", frozenset({4, 5, 6, 0})),
        ("Sun", frozenset({6})),
        ("Mon-Sun", frozenset(range(7))),
    ],
)
def test_parse_days_valid(value: str, expected: frozenset[int]) -> None:
    assert parse_days(value) == expected


@pytest.mark.parametrize("value", ["", "Monday", "Mon-", "Mon,,Tue", "Xyz", "Mon-Fri-Sat"])
def test_parse_days_invalid(value: str) -> None:
    with pytest.raises(ValueError):
        parse_days(value)


def at(y: int, mo: int, d: int, h: int, mi: int, tz: object = NY) -> datetime:
    return datetime(y, mo, d, h, mi, tzinfo=tz)  # type: ignore[arg-type]


def test_active_inside_hours() -> None:
    assert HOURS.is_active(at(2026, 12, 23, 10, 0), NY)


def test_start_is_inclusive() -> None:
    assert HOURS.is_active(at(2026, 12, 23, 8, 0), NY)


def test_end_is_exclusive() -> None:
    assert not HOURS.is_active(at(2026, 12, 23, 17, 0), NY)


def test_inactive_day() -> None:
    assert not HOURS.is_active(at(2026, 12, 26, 10, 0), NY)  # Saturday


def test_uses_configured_timezone_for_day_and_time() -> None:
    # Monday 2026-12-28 02:00 UTC is Sunday 21:00 in New York.
    assert not ActiveHours(0, 1440, MON_FRI).is_active(at(2026, 12, 28, 2, 0, timezone.utc), NY)


def test_all_day_is_active_at_last_minute() -> None:
    assert ActiveHours(0, 1440, MON_FRI).is_active(at(2026, 12, 23, 23, 59), NY)


ALWAYS = ActiveHours(0, 1440, frozenset(range(7)))


def test_next_change_during_hours_is_end_of_day_window() -> None:
    assert HOURS.next_change(at(2026, 12, 23, 10, 0), NY) == at(2026, 12, 23, 17, 0)


def test_next_change_before_hours_is_start() -> None:
    assert HOURS.next_change(at(2026, 12, 23, 6, 0), NY) == at(2026, 12, 23, 8, 0)


def test_next_change_friday_night_is_monday_start() -> None:
    assert HOURS.next_change(at(2026, 12, 25, 23, 0), NY) == at(2026, 12, 28, 8, 0)


def test_next_change_across_dst_uses_local_wall_time() -> None:
    # Sat 2027-03-13; DST starts Sun 03-14 in New York, so Monday 08:00 is EDT.
    result = HOURS.next_change(at(2027, 3, 13, 12, 0), NY)
    assert result == at(2027, 3, 15, 8, 0)
    assert result.utcoffset() == timedelta(hours=-4)


def test_next_change_accepts_utc_now() -> None:
    assert HOURS.next_change(at(2026, 12, 23, 15, 0, timezone.utc), NY) == at(2026, 12, 23, 17, 0)


def test_next_change_always_on_is_none() -> None:
    assert ALWAYS.next_change(at(2026, 12, 23, 10, 0), NY) is None


def test_next_change_all_day_on_weekdays_flips_at_saturday_midnight() -> None:
    hours = ActiveHours(0, 1440, MON_FRI)
    assert hours.next_change(at(2026, 12, 25, 10, 0), NY) == at(2026, 12, 26, 0, 0)


def test_next_change_single_day_a_week_later() -> None:
    hours = ActiveHours(480, 1020, frozenset({2}))  # Wednesdays only
    assert hours.next_change(at(2026, 12, 23, 18, 0), NY) == at(2026, 12, 30, 8, 0)
