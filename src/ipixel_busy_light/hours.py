"""Active hours: when the panel shows a status. Outside them it stays blank."""

from __future__ import annotations

import re
from dataclasses import dataclass
from datetime import datetime, time, timedelta
from zoneinfo import ZoneInfo

MINUTES_PER_DAY = 24 * 60
DAY_NAMES = ("mon", "tue", "wed", "thu", "fri", "sat", "sun")
_TIME_RE = re.compile(r"^(\d{1,2}):(\d{2})$")


@dataclass(frozen=True)
class ActiveHours:
    """Local-time window on chosen weekdays.

    Attributes:
        start_minute: Minutes after local midnight when the window opens.
        end_minute: Minutes after local midnight when it closes (exclusive,
            up to 1440 for "end of day").
        days: Active weekdays, Monday = 0 as in datetime.weekday().
    """

    start_minute: int
    end_minute: int
    days: frozenset[int]

    def is_active(self, now: datetime, tz: ZoneInfo) -> bool:
        """Return True if the aware instant `now` falls inside the window in `tz`."""
        local = now.astimezone(tz)
        minute = local.hour * 60 + local.minute
        return local.weekday() in self.days and self.start_minute <= minute < self.end_minute

    def next_change(self, now: datetime, tz: ZoneInfo) -> datetime | None:
        """Return the first instant after `now`, in `tz`, at which is_active flips.

        None when it never flips (always on).
        """
        active = self.is_active(now, tz)
        today = now.astimezone(tz).date()
        for offset in range(9):  # a one-day-a-week window flips within 8 days
            for minute in (self.start_minute, self.end_minute):
                day = today + timedelta(days=offset + minute // MINUTES_PER_DAY)
                clock = time(minute % MINUTES_PER_DAY // 60, minute % 60)
                change = datetime.combine(day, clock, tzinfo=tz)
                # timestamp(): same-zone comparison would ignore clock changes.
                if change.timestamp() > now.timestamp() and self.is_active(change, tz) != active:
                    return change
        return None


def _minute_of_day(text: str) -> int:
    match = _TIME_RE.match(text.strip())
    if not match:
        raise ValueError(text)
    hour, minute = int(match.group(1)), int(match.group(2))
    if minute > 59 or hour > 24 or (hour == 24 and minute != 0):
        raise ValueError(text)
    return hour * 60 + minute


def parse_hours(value: str) -> tuple[int, int]:
    """Parse "HH:MM-HH:MM" into (start, end) minutes after midnight.

    Raises:
        ValueError: If the format is wrong or start is not before end.
    """
    parts = value.split("-")
    if len(parts) != 2:
        raise ValueError(value)
    start, end = _minute_of_day(parts[0]), _minute_of_day(parts[1])
    if start >= end:
        raise ValueError(value)
    return start, end


def _day(text: str) -> int:
    name = text.strip().lower()
    if name not in DAY_NAMES:
        raise ValueError(text)
    return DAY_NAMES.index(name)


def parse_days(value: str) -> frozenset[int]:
    """Parse "Mon-Fri", "Mon,Wed,Fri" or "Fri-Mon" (wraps) into weekday numbers.

    Raises:
        ValueError: If an item is empty, not a three-letter day name or a range
            of two of them.
    """
    days: set[int] = set()
    for item in value.split(","):
        bounds = item.split("-")
        if len(bounds) == 1:
            days.add(_day(bounds[0]))
        elif len(bounds) == 2:
            first, last = _day(bounds[0]), _day(bounds[1])
            days.update((first + step) % 7 for step in range((last - first) % 7 + 1))
        else:
            raise ValueError(item)
    return frozenset(days)
