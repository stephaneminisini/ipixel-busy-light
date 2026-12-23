"""Reclaim.ai provider. See docs/providers.md for the (unofficial) API it relies on."""

from __future__ import annotations

from datetime import datetime, timedelta, timezone
from typing import Any

import httpx

from ..config import ReclaimConfig
from ..status import CalendarEvent
from . import ProviderError

BASE_URL = "https://api.app.reclaim.ai"
EVENTS_PATH = "/api/events"


def _parse_time(value: str) -> datetime:
    parsed = datetime.fromisoformat(value.replace("Z", "+00:00"))
    if parsed.tzinfo is None:
        raise ValueError("naive timestamp")
    return parsed


def _to_event(item: dict[str, Any]) -> CalendarEvent:
    attendees = item.get("attendees") or []
    return CalendarEvent(
        start=_parse_time(item["eventStart"]),
        end=_parse_time(item["eventEnd"]),
        all_day=bool(item["allDay"]),
        marked_free=bool(item["free"]),
        has_other_attendees=any(not a.get("self") and not a.get("resource") for a in attendees),
        self_declined=any(
            a.get("self") and a.get("responseStatus") == "DECLINED" for a in attendees
        ),
        is_focus=item.get("category") == "FOCUS",
    )


class ReclaimProvider:
    """Reads events from the Reclaim calendars listed in ReclaimConfig."""

    def __init__(self, cfg: ReclaimConfig, http: httpx.AsyncClient) -> None:
        self._cfg = cfg
        self._http = http

    async def fetch_events(self, start: datetime, end: datetime) -> list[CalendarEvent]:
        """Return events on the configured calendars between start and end.

        Reclaim takes whole dates, so the request covers every UTC date the
        window touches plus one day.

        Raises:
            ProviderError: On network, HTTP, or response-format errors.
        """
        params: list[tuple[str, str]] = [
            ("start", start.astimezone(timezone.utc).date().isoformat()),
            ("end", (end.astimezone(timezone.utc).date() + timedelta(days=1)).isoformat()),
        ]
        params += [("calendarIds", str(cid)) for cid in self._cfg.calendar_ids]
        headers = {"Authorization": f"Bearer {self._cfg.api_key}", "Accept": "application/json"}
        try:
            response = await self._http.get(BASE_URL + EVENTS_PATH, params=params, headers=headers)
        except httpx.HTTPError as exc:
            raise ProviderError(f"Reclaim request failed ({type(exc).__name__})") from exc
        if response.status_code != 200:
            raise ProviderError(f"Reclaim request failed (HTTP {response.status_code})")
        try:
            items = response.json()
            if not isinstance(items, list):
                raise TypeError("expected a list")
            wanted = set(self._cfg.calendar_ids)
            return [_to_event(i) for i in items if i.get("calendarId") in wanted]
        except (ValueError, KeyError, TypeError, AttributeError) as exc:
            raise ProviderError("unexpected Reclaim response format") from exc
