from __future__ import annotations

import json
from datetime import datetime, timedelta, timezone
from pathlib import Path

import httpx
import pytest

from ipixel_status_sign.config import ReclaimConfig
from ipixel_status_sign.providers import ProviderError
from ipixel_status_sign.providers.reclaim import ReclaimProvider

FIXTURE = json.loads((Path(__file__).parent / "fixtures" / "reclaim_events.json").read_text())
START = datetime(2026, 12, 23, 6, 0, tzinfo=timezone.utc)
END = START + timedelta(days=2)
CFG = ReclaimConfig(api_key="test-key", calendar_ids=(111111, 222222))
PST = timezone(timedelta(hours=-8))


def provider(handler) -> ReclaimProvider:  # type: ignore[no-untyped-def]
    return ReclaimProvider(CFG, httpx.AsyncClient(transport=httpx.MockTransport(handler)))


def ok(request: httpx.Request) -> httpx.Response:
    return httpx.Response(200, json=FIXTURE)


async def test_maps_fixture_to_calendar_events() -> None:
    events = await provider(ok).fetch_events(START, END)
    assert len(events) == 6
    meeting, declined, all_day, marked_free, focus, buffer = events
    assert meeting.start == datetime(2026, 12, 23, 9, 0, tzinfo=PST)
    assert meeting.end == datetime(2026, 12, 23, 9, 30, tzinfo=PST)
    assert meeting.has_other_attendees and not meeting.self_declined and not meeting.is_focus
    assert declined.self_declined
    assert all_day.all_day
    assert marked_free.marked_free and not marked_free.self_declined
    assert focus.is_focus and not focus.has_other_attendees
    assert not buffer.has_other_attendees


async def test_filters_to_configured_calendars() -> None:
    events = await provider(ok).fetch_events(START, END)
    assert all(e.end - e.start < timedelta(hours=8) or e.all_day for e in events)
    assert len(events) == 6  # the 999999 event is dropped


async def test_sends_bearer_token_calendar_ids_and_date_range() -> None:
    seen: list[httpx.Request] = []

    def handler(request: httpx.Request) -> httpx.Response:
        seen.append(request)
        return httpx.Response(200, json=[])

    await provider(handler).fetch_events(START, END)
    request = seen[0]
    assert request.url.host == "api.app.reclaim.ai"
    assert request.url.path == "/api/events"
    assert request.headers["Authorization"] == "Bearer test-key"
    assert request.url.params.get_list("calendarIds") == ["111111", "222222"]
    assert request.url.params["start"] == "2026-12-23"
    assert request.url.params["end"] == "2026-12-26"


@pytest.mark.parametrize("status", [401, 500])
async def test_http_error_raises_provider_error(status: int) -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(status, text="nope")

    with pytest.raises(ProviderError) as exc:
        await provider(handler).fetch_events(START, END)
    assert str(status) in str(exc.value)
    assert "test-key" not in str(exc.value)


async def test_connection_error_raises_provider_error() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        raise httpx.ConnectError("down", request=request)

    with pytest.raises(ProviderError):
        await provider(handler).fetch_events(START, END)


@pytest.mark.parametrize(
    "payload",
    [
        {"not": "a list"},
        [{"calendarId": 111111}],
        [
            {
                "calendarId": 111111,
                "eventStart": "x",
                "eventEnd": "y",
                "allDay": False,
                "free": False,
            }
        ],
    ],
)
async def test_malformed_payload_raises_provider_error(payload: object) -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(200, json=payload)

    with pytest.raises(ProviderError):
        await provider(handler).fetch_events(START, END)


async def test_non_json_body_raises_provider_error() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(200, text="<html>")

    with pytest.raises(ProviderError):
        await provider(handler).fetch_events(START, END)
