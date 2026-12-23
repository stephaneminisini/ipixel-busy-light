"""Calendar providers turn a calendar service's events into CalendarEvents."""

from __future__ import annotations

from datetime import datetime
from typing import Protocol

from ..status import CalendarEvent


class ProviderError(Exception):
    """Raised when a calendar provider cannot return events.

    Messages never contain credentials or event content.
    """


class CalendarProvider(Protocol):
    async def fetch_events(self, start: datetime, end: datetime) -> list[CalendarEvent]:
        """Return events overlapping [start, end).

        Raises:
            ProviderError: If the calendar service cannot be read.
        """
        ...
