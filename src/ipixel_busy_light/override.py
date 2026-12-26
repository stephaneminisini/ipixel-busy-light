"""Manual overrides: the file the commands write and the service watches.

The say / busy / clear commands never talk to the panel. They write
OVERRIDE_FILE next to .env; the running service picks it up.
"""

from __future__ import annotations

import json
import os
import re
import tempfile
from dataclasses import dataclass
from datetime import datetime, time, timedelta
from pathlib import Path
from zoneinfo import ZoneInfo

from .config import RGB
from .hours import ActiveHours

OVERRIDE_FILE = ".override.json"
PANEL_FILE = ".panel.json"
MESSAGE = "message"
BUSY = "busy"
COLOR_NAMES: dict[str, RGB] = {
    "red": (255, 0, 0),
    "green": (0, 192, 0),
    "blue": (0, 96, 255),
    "yellow": (255, 208, 0),
    "orange": (255, 128, 0),
    "purple": (128, 0, 255),
    "pink": (255, 64, 160),
    "cyan": (0, 208, 255),
    "white": (255, 255, 255),
}
_DURATION_RE = re.compile(r"(?:([0-9]{1,4})h)?(?:([0-9]{1,4})m)?")
_CLOCK_RE = re.compile(r"([0-9]{1,2}):([0-9]{2})")
_HEX_RE = re.compile(r"#?([0-9A-Fa-f]{2})([0-9A-Fa-f]{2})([0-9A-Fa-f]{2})")


class OverrideFileError(Exception):
    """Raised when the override file exists but cannot be read or understood."""


@dataclass(frozen=True)
class Override:
    """What the owner asked the panel to show instead of the calendar.

    Attributes:
        kind: MESSAGE or BUSY.
        text: The message; "" for BUSY.
        color: Colour of the message.
        expires: When it ends by itself, or None for "until cleared".
        shown_until: The end the owner typed, if any; the only end ever displayed.
        set_at: When the command ran.
    """

    kind: str
    text: str
    color: RGB
    expires: datetime | None
    shown_until: datetime | None
    set_at: datetime

    def is_expired(self, now: datetime) -> bool:
        return self.expires is not None and now >= self.expires


def parse_duration(value: str) -> timedelta:
    """Parse "30m", "2h" or "1h30m".

    Raises:
        ValueError: If the format is wrong or the duration is zero.
    """
    match = _DURATION_RE.fullmatch(value)
    if match is None:
        raise ValueError(value)
    duration = timedelta(hours=int(match.group(1) or 0), minutes=int(match.group(2) or 0))
    if not duration:
        raise ValueError(value)
    return duration


def parse_until(value: str, now: datetime, tz: ZoneInfo) -> datetime:
    """Parse "HH:MM" (24-hour) as a time later today in `tz`.

    Raises:
        ValueError: If the format is wrong or the time has already passed.
    """
    match = _CLOCK_RE.fullmatch(value)
    if match is None:
        raise ValueError(value)
    clock = time(int(match.group(1)), int(match.group(2)))
    until = datetime.combine(now.astimezone(tz).date(), clock, tzinfo=tz)
    if until.timestamp() <= now.timestamp():
        raise ValueError(value)
    return until


def parse_color(value: str) -> RGB:
    """Parse a colour name from COLOR_NAMES, "#RRGGBB" or "RRGGBB".

    Raises:
        ValueError: If it is none of these.
    """
    named = COLOR_NAMES.get(value.lower())
    if named is not None:
        return named
    match = _HEX_RE.fullmatch(value)
    if match is None:
        raise ValueError(value)
    red, green, blue = (int(part, 16) for part in match.groups())
    return red, green, blue


def compute_expires(
    now: datetime, shown_until: datetime | None, hours: ActiveHours, tz: ZoneInfo
) -> datetime | None:
    """Return the earlier of the typed end and the next change of active hours,
    or None if neither applies."""
    ends = [end for end in (shown_until, hours.next_change(now, tz)) if end is not None]
    return min(ends, key=datetime.timestamp, default=None)


def is_drawable(text: str) -> bool:
    """Return True if the panel font can draw text on one line: printable Latin-1."""
    return text.isprintable() and all(char <= "\xff" for char in text)


def _instant(value: object) -> datetime:
    if not isinstance(value, str):
        raise ValueError("not a time")
    instant = datetime.fromisoformat(value)
    if instant.tzinfo is None:
        raise ValueError("no UTC offset")
    return instant


def _optional_instant(value: object) -> datetime | None:
    return None if value is None else _instant(value)


def _rgb(value: object) -> RGB:
    if not isinstance(value, list) or len(value) != 3:
        raise ValueError("not a colour")
    if not all(type(part) is int and 0 <= part <= 255 for part in value):
        raise ValueError("not a colour")
    return value[0], value[1], value[2]


def parse_override(raw: bytes) -> Override:
    """Decode the content of an override file.

    Raises:
        OverrideFileError: If it is not a valid override.
    """
    try:
        data = json.loads(raw)
        kind, text = data["kind"], data["text"]
        if kind not in (MESSAGE, BUSY) or not isinstance(text, str):
            raise ValueError("bad kind or text")
        if kind == MESSAGE and not (text and is_drawable(text)):
            raise ValueError("empty or undrawable message")
        return Override(
            kind=kind,
            text=text,
            color=_rgb(data["color"]),
            expires=_optional_instant(data["expires"]),
            shown_until=_optional_instant(data["shown_until"]),
            set_at=_instant(data["set_at"]),
        )
    except (ValueError, KeyError, TypeError, RecursionError) as exc:
        raise OverrideFileError("not a valid override file") from exc


def read_override(path: Path) -> Override | None:
    """Return the override stored at path, or None if there is no file.

    Raises:
        OverrideFileError: If the file cannot be read or is not valid.
    """
    try:
        raw = path.read_bytes()
    except FileNotFoundError:
        return None
    except OSError as exc:
        raise OverrideFileError("cannot read the override file") from exc
    return parse_override(raw)


def _write_atomic(path: Path, data: dict[str, object]) -> None:
    """Write JSON so that a reader sees the old content or the new, never half."""
    fd, temp = tempfile.mkstemp(dir=path.parent, prefix=path.name, suffix=".tmp")
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as handle:
            json.dump(data, handle)
        os.replace(temp, path)
    except BaseException:
        os.unlink(temp)
        raise


def write_override(path: Path, override: Override) -> None:
    """Store override at path, replacing any previous one.

    Raises:
        OSError: If the file cannot be written.
    """

    def iso(instant: datetime | None) -> str | None:
        return None if instant is None else instant.isoformat()

    _write_atomic(
        path,
        {
            "kind": override.kind,
            "text": override.text,
            "color": list(override.color),
            "expires": iso(override.expires),
            "shown_until": iso(override.shown_until),
            "set_at": iso(override.set_at),
        },
    )


def clear_override(path: Path) -> bool:
    """Delete the override; return False if there was none.

    Raises:
        OSError: If the file exists but cannot be deleted.
    """
    try:
        path.unlink()
    except FileNotFoundError:
        return False
    return True


def write_panel_size(path: Path, width: int, height: int) -> None:
    """Record the panel's size so `say` can check a message without connecting.

    Raises:
        OSError: If the file cannot be written.
    """
    _write_atomic(path, {"width": width, "height": height})


def read_panel_size(path: Path) -> tuple[int, int] | None:
    """Return (width, height), or None if it is not recorded or not valid."""
    try:
        data = json.loads(path.read_bytes())
        width, height = data["width"], data["height"]
    except (OSError, ValueError, KeyError, TypeError):
        return None
    if type(width) is not int or type(height) is not int or width < 1 or height < 1:
        return None
    return width, height
