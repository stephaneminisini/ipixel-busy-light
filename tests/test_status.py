from __future__ import annotations

from datetime import datetime, timedelta, timezone
from zoneinfo import ZoneInfo

from ipixel_status_sign.status import CalendarEvent, Status, StatusKind, decide_status

NOW = datetime(2026, 12, 23, 15, 0, tzinfo=timezone.utc)
GAP = timedelta(minutes=5)


def at(minutes: int) -> datetime:
    return NOW + timedelta(minutes=minutes)


def ev(start: int, end: int, **flags: bool) -> CalendarEvent:
    """Event relative to NOW; defaults describe a normal meeting with others."""
    values = {
        "all_day": False,
        "marked_free": False,
        "has_other_attendees": True,
        "self_declined": False,
        "is_focus": False,
    }
    values.update(flags)
    return CalendarEvent(start=at(start), end=at(end), **values)


def focus(start: int, end: int, **flags: bool) -> CalendarEvent:
    return ev(start, end, has_other_attendees=False, is_focus=True, **flags)


def test_no_events_is_free() -> None:
    assert decide_status([], NOW, GAP) == Status(StatusKind.FREE, None)


def test_meeting_with_others_is_busy_until_end() -> None:
    assert decide_status([ev(-10, 20)], NOW, GAP) == Status(StatusKind.BUSY, at(20))


def test_declined_meeting_is_free() -> None:
    assert decide_status([ev(-10, 20, self_declined=True)], NOW, GAP).kind == StatusKind.FREE


def test_meeting_without_other_attendees_is_free() -> None:
    assert decide_status([ev(-10, 20, has_other_attendees=False)], NOW, GAP).kind == StatusKind.FREE


def test_all_day_event_is_free() -> None:
    assert decide_status([ev(-600, 600, all_day=True)], NOW, GAP).kind == StatusKind.FREE


def test_marked_free_meeting_is_free() -> None:
    assert decide_status([ev(-10, 20, marked_free=True)], NOW, GAP).kind == StatusKind.FREE


def test_focus_block_is_focus() -> None:
    assert decide_status([focus(-10, 50)], NOW, GAP) == Status(StatusKind.FOCUS, None)


def test_focus_marked_free_is_free() -> None:
    assert decide_status([focus(-10, 50, marked_free=True)], NOW, GAP).kind == StatusKind.FREE


def test_busy_beats_focus() -> None:
    status = decide_status([focus(-30, 60), ev(-5, 25)], NOW, GAP)
    assert status == Status(StatusKind.BUSY, at(25))


def test_event_ending_exactly_now_is_not_current() -> None:
    assert decide_status([ev(-30, 0)], NOW, GAP).kind == StatusKind.FREE


def test_event_starting_exactly_now_is_current() -> None:
    assert decide_status([ev(0, 30)], NOW, GAP) == Status(StatusKind.BUSY, at(30))


def test_back_to_back_meetings_merge() -> None:
    assert decide_status([ev(0, 30), ev(30, 60)], NOW, GAP).until == at(60)


def test_gap_equal_to_merge_gap_merges() -> None:
    assert decide_status([ev(0, 30), ev(35, 60)], NOW, GAP).until == at(60)


def test_gap_larger_than_merge_gap_does_not_merge() -> None:
    assert decide_status([ev(0, 30), ev(36, 60)], NOW, GAP).until == at(30)


def test_chain_of_merged_meetings_follows_to_the_end() -> None:
    events = [ev(70, 90), ev(0, 30), ev(32, 65)]
    assert decide_status(events, NOW, GAP).until == at(90)


def test_declined_meeting_does_not_extend_run() -> None:
    events = [ev(0, 30), ev(30, 60, self_declined=True)]
    assert decide_status(events, NOW, GAP).until == at(30)


def test_overlapping_meetings_use_latest_end() -> None:
    assert decide_status([ev(-10, 20), ev(-5, 45)], NOW, GAP).until == at(45)


def test_future_meeting_alone_is_not_busy() -> None:
    assert decide_status([ev(10, 40)], NOW, GAP).kind == StatusKind.FREE


def test_mixed_timezones_compare_correctly() -> None:
    la = ZoneInfo("America/Los_Angeles")
    start = NOW.astimezone(la) - timedelta(minutes=5)
    end = NOW.astimezone(la) + timedelta(minutes=25)
    local = CalendarEvent(start, end, False, False, True, False, False)
    status = decide_status([local], NOW, GAP)
    assert status.kind == StatusKind.BUSY
    assert status.until == at(25)
