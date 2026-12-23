"""Provider-neutral calendar events and the BUSY / FOCUS / FREE rules."""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass
from datetime import datetime, timedelta
from enum import Enum


@dataclass(frozen=True)
class CalendarEvent:
    """A calendar event reduced to what the status rules need.

    start and end must be timezone-aware. No titles or attendees are kept.
    """

    start: datetime
    end: datetime
    all_day: bool
    marked_free: bool
    has_other_attendees: bool
    self_declined: bool
    is_focus: bool


class StatusKind(str, Enum):
    BUSY = "busy"
    FOCUS = "focus"
    FREE = "free"


@dataclass(frozen=True)
class Status:
    """What the panel should show. until is set only for BUSY."""

    kind: StatusKind
    until: datetime | None


def _is_current(event: CalendarEvent, now: datetime) -> bool:
    return event.start <= now < event.end


def _is_busy(event: CalendarEvent) -> bool:
    return (
        not event.all_day
        and not event.marked_free
        and event.has_other_attendees
        and not event.self_declined
    )


def _is_focus(event: CalendarEvent) -> bool:
    return event.is_focus and not event.marked_free and not event.all_day


def decide_status(events: Sequence[CalendarEvent], now: datetime, merge_gap: timedelta) -> Status:
    """Decide the status at now.

    BUSY beats FOCUS beats FREE. For BUSY, until is the end of the whole
    run of busy events that overlap or follow each other with gaps of at
    most merge_gap.
    """
    busy = [e for e in events if _is_busy(e)]
    current_busy = [e for e in busy if _is_current(e, now)]
    if current_busy:
        until = max(e.end for e in current_busy)
        for event in sorted(busy, key=lambda e: e.start):
            if event.start <= until + merge_gap and event.end > until:
                until = event.end
        return Status(StatusKind.BUSY, until)
    if any(_is_focus(e) and _is_current(e, now) for e in events):
        return Status(StatusKind.FOCUS, None)
    return Status(StatusKind.FREE, None)
