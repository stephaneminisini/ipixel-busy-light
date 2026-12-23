"""Google Calendar provider and the one-off per-account login.

Requires the optional "google" extra.
"""

from __future__ import annotations

import asyncio
import os
from collections.abc import Callable
from datetime import date, datetime, time, timezone
from pathlib import Path
from typing import Any

import httplib2
from google.auth.exceptions import GoogleAuthError, RefreshError
from google.auth.transport.requests import Request
from google.oauth2.credentials import Credentials
from google_auth_oauthlib.flow import InstalledAppFlow
from googleapiclient.discovery import build
from googleapiclient.errors import HttpError

from ..config import GoogleConfig
from ..status import CalendarEvent
from . import ProviderError

SCOPES = ["https://www.googleapis.com/auth/calendar.readonly"]
EVENT_FIELDS = (
    "items(start,end,transparency,eventType,status,summary,"
    "attendees(self,responseStatus,resource)),nextPageToken"
)


def token_path(cfg: GoogleConfig, account: str) -> Path:
    return cfg.token_dir / f"{account}.token.json"


def _login_hint(account: str) -> str:
    return f"run: ipixel-busy-light google-login {account}"


def _write_private(path: Path, text: str) -> None:
    path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
    os.chmod(path.parent, 0o700)
    fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    with os.fdopen(fd, "w") as handle:
        handle.write(text)
    os.chmod(path, 0o600)


def build_service(cfg: GoogleConfig, account: str) -> Any:
    """Build a Calendar v3 service for account from its stored token.

    Raises:
        ProviderError: If the token is missing, unreadable, or cannot be
            refreshed; the message says which login command to run.
    """
    path = token_path(cfg, account)
    if not path.is_file():
        raise ProviderError(f"no Google token for account '{account}'; {_login_hint(account)}")
    try:
        creds = Credentials.from_authorized_user_file(str(path), SCOPES)
        if not creds.valid:
            creds.refresh(Request())
            _write_private(path, creds.to_json())
    except (RefreshError, GoogleAuthError, ValueError, OSError) as exc:
        raise ProviderError(
            f"Google token for account '{account}' is invalid ({type(exc).__name__}); "
            f"{_login_hint(account)}"
        ) from exc
    return build("calendar", "v3", credentials=creds, cache_discovery=False)


def google_login(
    cfg: GoogleConfig,
    account: str,
    flow_factory: Callable[[str, list[str]], Any] = InstalledAppFlow.from_client_secrets_file,
) -> Path:
    """Run the browser consent flow for account and store its token (mode 0600).

    Returns:
        The path of the written token file.
    """
    flow = flow_factory(str(cfg.oauth_client_file), SCOPES)
    creds = flow.run_local_server(port=0)
    path = token_path(cfg, account)
    _write_private(path, creds.to_json())
    return path


def _parse_time(value: dict[str, str]) -> tuple[datetime, bool]:
    if "dateTime" in value:
        parsed = datetime.fromisoformat(value["dateTime"].replace("Z", "+00:00"))
        if parsed.tzinfo is None:
            raise ValueError("naive dateTime")
        return parsed, False
    return datetime.combine(date.fromisoformat(value["date"]), time(0), timezone.utc), True


def _to_event(item: dict[str, Any], cfg: GoogleConfig) -> CalendarEvent:
    start, all_day = _parse_time(item["start"])
    end, _ = _parse_time(item["end"])
    attendees = item.get("attendees", [])
    return CalendarEvent(
        start=start,
        end=end,
        all_day=all_day,
        marked_free=item.get("transparency") == "transparent",
        has_other_attendees=any(not a.get("self") and not a.get("resource") for a in attendees),
        self_declined=any(
            a.get("self") and a.get("responseStatus") == "declined" for a in attendees
        ),
        is_focus=item.get("eventType") == "focusTime"
        or bool(cfg.focus_title_pattern.search(item.get("summary") or "")),
    )


class GoogleProvider:
    """Reads the calendars listed in GoogleConfig, one service per account."""

    def __init__(self, cfg: GoogleConfig, service_factory: Callable[[str], Any]) -> None:
        self._cfg = cfg
        self._service_factory = service_factory
        self._services: dict[str, Any] = {}

    async def fetch_events(self, start: datetime, end: datetime) -> list[CalendarEvent]:
        """Return events overlapping [start, end) from every configured calendar.

        Raises:
            ProviderError: On API, token, or response-format errors.
        """
        return await asyncio.to_thread(self._fetch_all, start, end)

    def _service(self, account: str) -> Any:
        if account not in self._services:
            self._services[account] = self._service_factory(account)
        return self._services[account]

    def _fetch_all(self, start: datetime, end: datetime) -> list[CalendarEvent]:
        events: list[CalendarEvent] = []
        for ref in self._cfg.calendars:
            try:
                for item in self._items(self._service(ref.account), ref.calendar_id, start, end):
                    if item.get("status") != "cancelled":
                        events.append(_to_event(item, self._cfg))
            except HttpError as exc:
                status = getattr(exc.resp, "status", "unknown")
                raise ProviderError(
                    f"Google Calendar request failed for account '{ref.account}' (HTTP {status})"
                ) from exc
            except GoogleAuthError as exc:
                # Rebuild the service next poll so a fresh google-login is picked up.
                self._services.pop(ref.account, None)
                raise ProviderError(
                    f"Google sign-in for account '{ref.account}' failed "
                    f"({type(exc).__name__}); {_login_hint(ref.account)}"
                ) from exc
            except (httplib2.HttpLib2Error, OSError) as exc:
                raise ProviderError(
                    f"Google Calendar unreachable for account '{ref.account}' "
                    f"({type(exc).__name__})"
                ) from exc
            except (KeyError, TypeError, ValueError) as exc:
                raise ProviderError(
                    f"unexpected Google Calendar response for account '{ref.account}'"
                ) from exc
        return events

    @staticmethod
    def _items(service: Any, calendar_id: str, start: datetime, end: datetime) -> list[Any]:
        items: list[Any] = []
        page_token: str | None = None
        while True:
            params: dict[str, Any] = {
                "calendarId": calendar_id,
                "timeMin": start.isoformat(),
                "timeMax": end.isoformat(),
                "singleEvents": True,
                "orderBy": "startTime",
                "fields": EVENT_FIELDS,
            }
            if page_token:
                params["pageToken"] = page_token
            page = service.events().list(**params).execute()
            items.extend(page.get("items", []))
            page_token = page.get("nextPageToken")
            if not page_token:
                return items
