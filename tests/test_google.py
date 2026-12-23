from __future__ import annotations

import re
import stat
import sys
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

import httplib2
import pytest
from googleapiclient.errors import HttpError

from ipixel_busy_light.config import GoogleCalendarRef, GoogleConfig
from ipixel_busy_light.providers import ProviderError
from ipixel_busy_light.providers.google import GoogleProvider, build_service, google_login

START = datetime(2026, 12, 23, 0, 0, tzinfo=timezone.utc)
END = datetime(2026, 12, 25, 0, 0, tzinfo=timezone.utc)
SELF = {"self": True, "responseStatus": "accepted"}
OTHER = {"responseStatus": "accepted"}
ROOM = {"resource": True, "responseStatus": "accepted"}


def timed(start: str, end: str, **fields: Any) -> dict[str, Any]:
    return {"start": {"dateTime": start}, "end": {"dateTime": end}, **fields}


def config(tmp_path: Path, calendars: tuple[GoogleCalendarRef, ...] | None = None) -> GoogleConfig:
    return GoogleConfig(
        oauth_client_file=tmp_path / "client_secret.json",
        token_dir=tmp_path / "tokens",
        calendars=calendars or (GoogleCalendarRef("work", "primary"),),
        focus_title_pattern=re.compile("(?i)^focus time$"),
    )


class FakeRequest:
    def __init__(self, result: Any) -> None:
        self._result = result

    def execute(self) -> Any:
        if isinstance(self._result, Exception):
            raise self._result
        return self._result


class FakeEvents:
    def __init__(self, pages: list[Any]) -> None:
        self.pages = pages
        self.calls: list[dict[str, Any]] = []

    def list(self, **kwargs: Any) -> FakeRequest:
        self.calls.append(kwargs)
        return FakeRequest(self.pages[len(self.calls) - 1])


class FakeService:
    def __init__(self, pages: list[Any]) -> None:
        self.events_api = FakeEvents(pages)

    def events(self) -> FakeEvents:
        return self.events_api


def provider_with(tmp_path: Path, pages: list[Any]) -> tuple[GoogleProvider, FakeService]:
    service = FakeService(pages)
    return GoogleProvider(config(tmp_path), lambda account: service), service


async def test_maps_google_fields(tmp_path: Path) -> None:
    items = [
        timed("2026-12-23T09:00:00-08:00", "2026-12-23T09:30:00-08:00", attendees=[SELF, OTHER]),
        timed("2026-12-23T10:00:00Z", "2026-12-23T11:00:00Z", transparency="transparent"),
        {"start": {"date": "2026-12-23"}, "end": {"date": "2026-12-24"}},
        timed("2026-12-23T12:00:00Z", "2026-12-23T13:00:00Z", attendees=[SELF, ROOM]),
        timed(
            "2026-12-23T13:00:00Z",
            "2026-12-23T14:00:00Z",
            attendees=[{"self": True, "responseStatus": "declined"}, OTHER],
        ),
        timed("2026-12-23T15:00:00Z", "2026-12-23T16:00:00Z", eventType="focusTime"),
        timed("2026-12-23T16:00:00Z", "2026-12-23T17:00:00Z", summary="Focus time"),
        timed("2026-12-23T18:00:00Z", "2026-12-23T19:00:00Z", status="cancelled"),
    ]
    provider, _ = provider_with(tmp_path, [{"items": items}])
    events = await provider.fetch_events(START, END)
    assert len(events) == 7
    meeting, free, all_day, room_only, declined, native_focus, titled_focus = events
    assert meeting.start == datetime(2026, 12, 23, 17, 0, tzinfo=timezone.utc)
    assert meeting.has_other_attendees and not meeting.self_declined
    assert free.marked_free and not free.has_other_attendees
    assert all_day.all_day
    assert not room_only.has_other_attendees
    assert declined.self_declined
    assert native_focus.is_focus and titled_focus.is_focus
    assert not meeting.is_focus
    assert all(e.start.tzinfo is not None and e.end.tzinfo is not None for e in events)


async def test_queries_each_configured_calendar_with_single_events(tmp_path: Path) -> None:
    refs = (GoogleCalendarRef("work", "primary"), GoogleCalendarRef("other", "team@example.com"))
    services: dict[str, FakeService] = {
        "work": FakeService([{"items": []}]),
        "other": FakeService([{"items": []}]),
    }
    provider = GoogleProvider(config(tmp_path, refs), lambda account: services[account])
    await provider.fetch_events(START, END)
    work_call = services["work"].events_api.calls[0]
    other_call = services["other"].events_api.calls[0]
    assert work_call["calendarId"] == "primary"
    assert other_call["calendarId"] == "team@example.com"
    assert work_call["singleEvents"] is True
    assert work_call["timeMin"] == "2026-12-23T00:00:00+00:00"
    assert work_call["timeMax"] == "2026-12-25T00:00:00+00:00"
    assert work_call["fields"] == (
        "items(start,end,transparency,eventType,status,summary,"
        "attendees(self,responseStatus,resource)),nextPageToken"
    )


async def test_follows_pagination(tmp_path: Path) -> None:
    page1 = {
        "items": [timed("2026-12-23T10:00:00Z", "2026-12-23T11:00:00Z")],
        "nextPageToken": "p2",
    }
    page2 = {"items": [timed("2026-12-23T12:00:00Z", "2026-12-23T13:00:00Z")]}
    provider, service = provider_with(tmp_path, [page1, page2])
    events = await provider.fetch_events(START, END)
    assert len(events) == 2
    assert service.events_api.calls[1]["pageToken"] == "p2"


async def test_http_error_raises_provider_error(tmp_path: Path) -> None:
    error = HttpError(httplib2.Response({"status": "500"}), b"oops")
    provider, _ = provider_with(tmp_path, [error])
    with pytest.raises(ProviderError):
        await provider.fetch_events(START, END)


async def test_malformed_event_raises_provider_error(tmp_path: Path) -> None:
    provider, _ = provider_with(tmp_path, [{"items": [{"start": {}, "end": {}}]}])
    with pytest.raises(ProviderError):
        await provider.fetch_events(START, END)


async def test_service_factory_errors_become_provider_errors(tmp_path: Path) -> None:
    def factory(account: str) -> Any:
        raise ProviderError("no token")

    with pytest.raises(ProviderError):
        await GoogleProvider(config(tmp_path), factory).fetch_events(START, END)


def test_missing_token_tells_user_to_run_login(tmp_path: Path) -> None:
    with pytest.raises(ProviderError) as exc:
        build_service(config(tmp_path), "work")
    assert "ipixel-busy-light google-login work" in str(exc.value)


class FakeCreds:
    def to_json(self) -> str:
        return '{"token": "t"}'


class FakeFlow:
    def run_local_server(self, port: int) -> FakeCreds:
        assert port == 0
        return FakeCreds()


def test_google_login_writes_token_with_private_permissions(tmp_path: Path) -> None:
    cfg = config(tmp_path)
    path = google_login(cfg, "work", flow_factory=lambda client_file, scopes: FakeFlow())
    assert path == cfg.token_dir / "work.token.json"
    assert path.read_text() == '{"token": "t"}'
    if sys.platform == "win32":
        return  # POSIX modes do not exist; privacy comes from the user profile's ACLs
    assert stat.S_IMODE(path.stat().st_mode) == 0o600
    assert stat.S_IMODE(cfg.token_dir.stat().st_mode) == 0o700


@pytest.mark.parametrize(
    "error",
    [httplib2.ServerNotFoundError("dns"), OSError("net down"), TimeoutError("slow")],
)
async def test_network_errors_raise_provider_error(tmp_path: Path, error: Exception) -> None:
    provider, _ = provider_with(tmp_path, [error])
    with pytest.raises(ProviderError):
        await provider.fetch_events(START, END)


async def test_auth_error_mid_run_names_login_and_rebuilds_service(tmp_path: Path) -> None:
    from google.auth.exceptions import RefreshError

    built: list[str] = []
    services = [FakeService([RefreshError("revoked")]), FakeService([{"items": []}])]

    def factory(account: str) -> FakeService:
        built.append(account)
        return services[len(built) - 1]

    provider = GoogleProvider(config(tmp_path), factory)
    with pytest.raises(ProviderError) as exc:
        await provider.fetch_events(START, END)
    assert "ipixel-busy-light google-login work" in str(exc.value)
    assert await provider.fetch_events(START, END) == []
    assert built == ["work", "work"]
