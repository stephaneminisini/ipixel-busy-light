"""Load and validate configuration from environment variables.

Every setting is required; there are no defaults. All problems are
collected and reported together in a single ConfigError.
"""

from __future__ import annotations

import re
import sys
from collections.abc import Callable, Mapping
from dataclasses import dataclass
from datetime import timedelta
from pathlib import Path
from typing import TypeVar
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from .hours import ActiveHours, parse_days, parse_hours

T = TypeVar("T")
RGB = tuple[int, int, int]

PROVIDERS = ("reclaim", "google")
TIME_FORMATS = ("12h", "24h")
ROTATIONS = ("0", "90", "180", "270")
LOG_LEVELS = ("DEBUG", "INFO", "WARNING", "ERROR")
MIN_POLL_SECONDS = 15
_MAC_RE = re.compile(r"^([0-9A-Fa-f]{2}:){5}[0-9A-Fa-f]{2}$")
_COLOR_RE = re.compile(r"^#[0-9A-Fa-f]{6}$")
_LABEL_RE = re.compile(r"^[a-z0-9_-]+$")


class ConfigError(Exception):
    """Raised when one or more configuration variables are missing or invalid.

    Attributes:
        problems: One human-readable message per problem. Messages name the
            variable but never echo its value.
    """

    def __init__(self, problems: list[str]) -> None:
        self.problems = problems
        super().__init__("\n".join(problems))


@dataclass(frozen=True)
class DisplayConfig:
    busy_text: str
    focus_text: str
    free_text: str
    busy_color: RGB
    focus_color: RGB
    free_color: RGB
    message_color: RGB
    time_format: str  # "12h" | "24h"
    timezone: ZoneInfo
    rotation: int  # degrees the panel is turned clockwise: 0 | 90 | 180 | 270


@dataclass(frozen=True)
class ReclaimConfig:
    api_key: str
    calendar_ids: tuple[int, ...]


@dataclass(frozen=True)
class GoogleCalendarRef:
    account: str
    calendar_id: str


@dataclass(frozen=True)
class GoogleConfig:
    oauth_client_file: Path
    token_dir: Path
    calendars: tuple[GoogleCalendarRef, ...]
    focus_title_pattern: re.Pattern[str]


@dataclass(frozen=True)
class Config:
    provider: str  # "reclaim" | "google"
    panel_address: str
    panel_brightness: int
    poll_interval_seconds: int
    busy_merge_gap: timedelta
    log_level: str
    active_hours: ActiveHours
    log_file: Path | None  # Windows only; None elsewhere (logs go to stderr)
    display: DisplayConfig
    reclaim: ReclaimConfig | None
    google: GoogleConfig | None


class _Reader:
    """Reads variables from an env mapping and records every problem."""

    def __init__(self, env: Mapping[str, str]) -> None:
        self._env = env
        self.problems: list[str] = []

    def raw(self, name: str) -> str | None:
        value = self._env.get(name)
        if value is None or not value.strip():
            self.problems.append(f"{name} is missing or empty")
            return None
        return value.strip()

    def parse(self, name: str, parser: Callable[[str], T], expected: str) -> T | None:
        value = self.raw(name)
        if value is None:
            return None
        try:
            return parser(value)
        except ValueError:
            self.problems.append(f"{name} is invalid: expected {expected}")
            return None


def _choice(options: tuple[str, ...]) -> Callable[[str], str]:
    def parse(value: str) -> str:
        if value not in options:
            raise ValueError(value)
        return value

    return parse


def _int_range(low: int, high: int | None = None) -> Callable[[str], int]:
    def parse(value: str) -> int:
        number = int(value)
        if number < low or (high is not None and number > high):
            raise ValueError(value)
        return number

    return parse


def _matching(pattern: re.Pattern[str]) -> Callable[[str], str]:
    def parse(value: str) -> str:
        if not pattern.match(value):
            raise ValueError(value)
        return value

    return parse


def _latin1_text(value: str) -> str:
    try:
        value.encode("latin-1")
    except UnicodeEncodeError as exc:
        raise ValueError(value) from exc
    return value


def _color(value: str) -> RGB:
    if not _COLOR_RE.match(value):
        raise ValueError(value)
    return (int(value[1:3], 16), int(value[3:5], 16), int(value[5:7], 16))


def _timezone(value: str) -> ZoneInfo:
    try:
        return ZoneInfo(value)
    except (ZoneInfoNotFoundError, ValueError) as exc:
        raise ValueError(value) from exc


def _id_list(value: str) -> tuple[int, ...]:
    ids = tuple(int(part.strip()) for part in value.split(","))
    if not ids:
        raise ValueError(value)
    return ids


def _google_calendars(value: str) -> tuple[GoogleCalendarRef, ...]:
    refs = []
    for part in value.split(","):
        account, sep, calendar_id = part.strip().partition(":")
        if not sep or not _LABEL_RE.match(account) or not calendar_id.strip():
            raise ValueError(part)
        refs.append(GoogleCalendarRef(account, calendar_id.strip()))
    return tuple(refs)


def _regex(value: str) -> re.Pattern[str]:
    try:
        return re.compile(value)
    except re.error as exc:
        raise ValueError(value) from exc


def _existing_file(value: str) -> Path:
    path = Path(value).expanduser()
    if not path.is_file():
        raise ValueError(value)
    return path


def _load_reclaim(r: _Reader) -> ReclaimConfig | None:
    api_key = r.raw("RECLAIM_API_KEY")
    ids = r.parse("RECLAIM_CALENDAR_IDS", _id_list, "comma-separated integer calendar IDs")
    if api_key is None or ids is None:
        return None
    return ReclaimConfig(api_key=api_key, calendar_ids=ids)


def _load_google(r: _Reader) -> GoogleConfig | None:
    client = r.parse("GOOGLE_OAUTH_CLIENT_FILE", _existing_file, "path to an existing file")
    token_dir = r.parse("GOOGLE_TOKEN_DIR", lambda v: Path(v).expanduser(), "a directory path")
    calendars = r.parse(
        "GOOGLE_CALENDARS",
        _google_calendars,
        "comma-separated account_label:calendar_id pairs (labels: a-z, 0-9, _ or -)",
    )
    pattern = r.parse("GOOGLE_FOCUS_TITLE_PATTERN", _regex, "a valid regular expression")
    if client is None or token_dir is None or calendars is None or pattern is None:
        return None
    return GoogleConfig(client, token_dir, calendars, pattern)


def _load_log_file(r: _Reader, env: Mapping[str, str], platform: str) -> Path | None:
    if platform == "win32":
        return r.parse("LOG_FILE", lambda v: Path(v).expanduser(), "a file path")
    if (env.get("LOG_FILE") or "").strip():
        r.problems.append("LOG_FILE is only used on Windows; remove it (logs go to stderr)")
    return None


def load_config(env: Mapping[str, str], platform: str = sys.platform) -> Config:
    """Build a Config from environment variables.

    Args:
        env: Mapping of variable names to values, typically os.environ.
        platform: The OS, as in sys.platform; injectable for tests. LOG_FILE is
            required on "win32" and rejected elsewhere.

    Returns:
        The validated configuration.

    Raises:
        ConfigError: If any required variable is missing or invalid. All
            problems are listed together.
    """
    r = _Reader(env)
    provider = r.parse("CALENDAR_PROVIDER", _choice(PROVIDERS), "reclaim or google")
    address = r.parse("PANEL_BLE_ADDRESS", _matching(_MAC_RE), "a MAC address like AA:BB:...")
    brightness = r.parse("PANEL_BRIGHTNESS", _int_range(0, 100), "an integer from 0 to 100")
    rotation = r.parse(
        "PANEL_ROTATION",
        lambda value: int(_choice(ROTATIONS)(value)),
        "0, 90, 180 or 270 (degrees clockwise)",
    )
    timezone = r.parse("TIMEZONE", _timezone, "an IANA time zone name")
    time_format = r.parse("TIME_FORMAT", _choice(TIME_FORMATS), "12h or 24h")
    poll = r.parse(
        "POLL_INTERVAL_SECONDS",
        _int_range(MIN_POLL_SECONDS),
        f"an integer of at least {MIN_POLL_SECONDS}",
    )
    gap = r.parse("BUSY_MERGE_GAP_MINUTES", _int_range(0), "an integer of 0 or more")
    texts = [
        r.parse(name, _latin1_text, "text using only Latin-1 characters (the panel font's range)")
        for name in ("BUSY_TEXT", "FOCUS_TEXT", "FREE_TEXT")
    ]
    colors = [
        r.parse(name, _color, "a #RRGGBB colour")
        for name in ("BUSY_COLOR", "FOCUS_COLOR", "FREE_COLOR", "MESSAGE_COLOR")
    ]
    log_level = r.parse("LOG_LEVEL", _choice(LOG_LEVELS), "DEBUG, INFO, WARNING or ERROR")
    hours = r.parse(
        "ACTIVE_HOURS", parse_hours, "HH:MM-HH:MM with start before end, e.g. 08:00-17:00"
    )
    days = r.parse("ACTIVE_DAYS", parse_days, "day names or ranges, e.g. Mon-Fri or Mon,Wed,Fri")
    log_file = _load_log_file(r, env, platform)

    reclaim = _load_reclaim(r) if provider == "reclaim" else None
    google = _load_google(r) if provider == "google" else None

    if r.problems:
        raise ConfigError(r.problems)

    # All values are present here; the checks above guarantee it.
    display = DisplayConfig(
        busy_text=texts[0],  # type: ignore[arg-type]
        focus_text=texts[1],  # type: ignore[arg-type]
        free_text=texts[2],  # type: ignore[arg-type]
        busy_color=colors[0],  # type: ignore[arg-type]
        focus_color=colors[1],  # type: ignore[arg-type]
        free_color=colors[2],  # type: ignore[arg-type]
        message_color=colors[3],  # type: ignore[arg-type]
        time_format=time_format,  # type: ignore[arg-type]
        timezone=timezone,  # type: ignore[arg-type]
        rotation=rotation,  # type: ignore[arg-type]
    )
    return Config(
        provider=provider,  # type: ignore[arg-type]
        panel_address=address,  # type: ignore[arg-type]
        panel_brightness=brightness,  # type: ignore[arg-type]
        poll_interval_seconds=poll,  # type: ignore[arg-type]
        busy_merge_gap=timedelta(minutes=gap),  # type: ignore[arg-type]
        log_level=log_level,  # type: ignore[arg-type]
        active_hours=ActiveHours(hours[0], hours[1], days),  # type: ignore[index,arg-type]
        log_file=log_file,
        display=display,
        reclaim=reclaim,
        google=google,
    )
