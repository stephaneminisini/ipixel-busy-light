"""Command-line entry point: run, status, say, busy, clear, scan, google-login."""

from __future__ import annotations

import argparse
import asyncio
import logging
import os
import signal
import sys
from collections.abc import Callable
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from bleak.exc import BleakError
from dotenv import load_dotenv

from .config import RGB, Config, ConfigError, load_config
from .logging_setup import configure_logging
from .override import (
    BUSY,
    COLOR_NAMES,
    MESSAGE,
    OVERRIDE_FILE,
    PANEL_FILE,
    Override,
    OverrideFileError,
    clear_override,
    compute_expires,
    parse_color,
    parse_duration,
    parse_until,
    read_override,
    read_panel_size,
    write_override,
)
from .panel import IPixelPanel
from .providers import CalendarProvider, ProviderError
from .render import MessageTooLong, format_clock, render_message
from .scan import find_panels
from .service import FETCH_WINDOW, StatusService
from .status import decide_status

RECLAIM_HTTP_TIMEOUT_SECONDS = 30

log = logging.getLogger(__name__)


class UsageError(Exception):
    """Raised for a command argument that cannot be used; the message is for the user."""


def make_provider(cfg: Config) -> CalendarProvider:
    """Build the configured calendar provider."""
    if cfg.provider == "google":
        from .providers.google import GoogleProvider, build_service

        assert cfg.google is not None
        google_cfg = cfg.google
        return GoogleProvider(google_cfg, lambda account: build_service(google_cfg, account))

    import httpx

    from .providers.reclaim import ReclaimProvider

    assert cfg.reclaim is not None
    return ReclaimProvider(cfg.reclaim, httpx.AsyncClient(timeout=RECLAIM_HTTP_TIMEOUT_SECONDS))


def _now() -> datetime:
    return datetime.now(timezone.utc)


def _clock_text(cfg: Config, instant: datetime, now: datetime) -> str:
    """Format a time like the panel does, with the weekday if it is not today."""
    tz = cfg.display.timezone
    day = instant.astimezone(tz)
    prefix = "" if day.date() == now.astimezone(tz).date() else f"{day:%a} "
    return prefix + format_clock(instant, tz, cfg.display.time_format)


def _end_text(cfg: Config, override: Override) -> str:
    """Say when a new override ends, naming the end that really applies."""
    now, typed = override.set_at, override.shown_until
    if override.expires is None:
        return "until you run clear"
    end = _clock_text(cfg, override.expires, now)
    if override.expires == typed:
        return f"until {end}"
    edge = "end" if cfg.active_hours.is_active(now, cfg.display.timezone) else "start"
    text = f"until the {edge} of active hours ({end})"
    return text if typed is None else f"{text}, which comes before {_clock_text(cfg, typed, now)}"


def _typed_end(cfg: Config, args: argparse.Namespace, now: datetime) -> datetime | None:
    """Return the end given with --for or --until, or None.

    Raises:
        UsageError: If the value cannot be used.
    """
    if args.duration is not None:
        try:
            return now + parse_duration(args.duration)
        except ValueError as exc:
            raise UsageError("--for must look like 30m, 2h or 1h30m") from exc
    if args.until is not None:
        try:
            return parse_until(args.until, now, cfg.display.timezone)
        except ValueError as exc:
            raise UsageError("--until must be HH:MM (24-hour), later today") from exc
    return None


def _message(cfg: Config, args: argparse.Namespace) -> tuple[str, RGB]:
    """Return the checked text and colour for `say`.

    Raises:
        UsageError: If the text or colour cannot be shown on the panel.
    """
    text = args.text.strip()
    if not text:
        raise UsageError("the message is empty")
    if not text.isprintable() or max(text) > "\xff":
        raise UsageError("the message may only use Latin-1 characters, on one line")
    try:
        color = cfg.display.message_color if args.color is None else parse_color(args.color)
    except ValueError as exc:
        names = ", ".join(COLOR_NAMES)
        raise UsageError(f"--color must be #RRGGBB or one of: {names}") from exc
    size = read_panel_size(Path.cwd() / PANEL_FILE)
    if size is None:
        raise UsageError("start the service once so the panel size is known")
    try:
        render_message(text, color, cfg.display, *size)
    except MessageTooLong as exc:
        raise UsageError("the message is too long for the panel to scroll; shorten it") from exc
    return text, color


def _set_override(cfg: Config, args: argparse.Namespace) -> int:
    """Handle `say` and `busy`: check everything, then write the override file."""
    now = _now()
    try:
        shown_until = _typed_end(cfg, args, now)
        if args.command == "say":
            kind, (text, color) = MESSAGE, _message(cfg, args)
        else:
            kind, text, color = BUSY, "", cfg.display.busy_color
    except UsageError as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 2
    expires = compute_expires(now, shown_until, cfg.active_hours, cfg.display.timezone)
    override = Override(kind, text, color, expires, shown_until, now)
    try:
        write_override(Path.cwd() / OVERRIDE_FILE, override)
    except OSError as exc:
        print(f"error: cannot write {OVERRIDE_FILE}: {exc}", file=sys.stderr)
        return 1
    what = f'"{text}"' if kind == MESSAGE else cfg.display.busy_text
    print(f"showing {what} {_end_text(cfg, override)}")
    return 0


def _clear() -> int:
    try:
        cleared = clear_override(Path.cwd() / OVERRIDE_FILE)
    except OSError as exc:
        print(f"error: cannot delete {OVERRIDE_FILE}: {exc}", file=sys.stderr)
        return 1
    print("cleared, back to the calendar" if cleared else "no override to clear")
    return 0


def _override_status(cfg: Config, now: datetime) -> str | None:
    """Describe the active override, or None if there is none the service would show."""
    try:
        override = read_override(Path.cwd() / OVERRIDE_FILE)
    except OverrideFileError:
        return None
    if override is None or override.is_expired(now):
        return None
    what = f'message "{override.text}"' if override.kind == MESSAGE else "busy (override)"
    if override.shown_until is None:
        return what
    return f"{what} until {_clock_text(cfg, override.shown_until, now)}"


async def _status(cfg: Config) -> int:
    now = _now()
    override = _override_status(cfg, now)
    if override is not None:
        print(override)
        return 0
    if not cfg.active_hours.is_active(now, cfg.display.timezone):
        print("off")
        return 0
    try:
        events = await make_provider(cfg).fetch_events(now - FETCH_WINDOW, now + FETCH_WINDOW)
    except ProviderError as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 1
    status = decide_status(events, now, cfg.busy_merge_gap)
    until = status.until.astimezone(cfg.display.timezone).isoformat() if status.until else ""
    print(f"{status.kind.value} {until}".strip())
    return 0


def _install_stop_handlers(
    loop: asyncio.AbstractEventLoop,
    stop: asyncio.Event,
    register: Callable[..., Any] = signal.signal,
) -> None:
    """Set `stop` on SIGTERM/SIGINT. Windows event loops lack add_signal_handler,
    so fall back to the signal module there (Ctrl+C in a console)."""
    for sig in (signal.SIGTERM, signal.SIGINT):
        try:
            loop.add_signal_handler(sig, stop.set)
        except NotImplementedError:
            register(sig, lambda *_: loop.call_soon_threadsafe(stop.set))


async def _run(cfg: Config) -> int:
    service = StatusService(
        cfg,
        make_provider(cfg),
        IPixelPanel(cfg.panel_address, cfg.panel_brightness),
        _now,
        override_path=Path.cwd() / OVERRIDE_FILE,
        panel_file=Path.cwd() / PANEL_FILE,
    )
    stop = asyncio.Event()
    _install_stop_handlers(asyncio.get_running_loop(), stop)
    if not sys.platform.startswith("linux"):
        await service.run(stop)
        return 0
    from .sleep import SleepUnavailable, SleepWatcher  # Linux only (logind over D-Bus)

    watcher = SleepWatcher(service.on_suspend, service.on_resume)
    try:
        await watcher.start()
    except SleepUnavailable as exc:
        log.warning("sleep_watcher_unavailable", extra={"error": str(exc)})
    try:
        await service.run(stop)
    finally:
        await watcher.stop()
    return 0


async def _scan() -> int:
    try:
        panels = await find_panels()
    except BleakError as exc:
        print(f"error: Bluetooth scan failed: {exc}", file=sys.stderr)
        return 1
    if not panels:
        print(
            "No panel found. Check that Bluetooth is on, the panel is powered, and the "
            "phone app is closed (the panel accepts one connection).",
            file=sys.stderr,
        )
        return 1
    for name, address in panels:
        print(f"{name}  {address}")
    print("Put the address in PANEL_BLE_ADDRESS in .env.")
    return 0


def _google_login(cfg: Config, account: str) -> int:
    if cfg.google is None:
        print("error: google-login needs CALENDAR_PROVIDER=google", file=sys.stderr)
        return 2
    accounts = {ref.account for ref in cfg.google.calendars}
    if account not in accounts:
        known = ", ".join(sorted(accounts))
        print(f"error: account '{account}' is not in GOOGLE_CALENDARS ({known})", file=sys.stderr)
        return 2
    from .providers.google import google_login

    path = google_login(cfg.google, account)
    print(f"saved token for '{account}' to {path}")
    return 0


def _add_override_commands(sub: Any) -> None:
    say = sub.add_parser("say", help="show a message instead of the calendar status")
    say.add_argument("text", help="the message; it scrolls if it does not fit")
    say.add_argument("--color", help=f"#RRGGBB or one of: {', '.join(COLOR_NAMES)}")
    busy = sub.add_parser("busy", help="show BUSY whatever the calendar says")
    for command in (say, busy):
        end = command.add_mutually_exclusive_group()
        end.add_argument("--for", dest="duration", metavar="TIME", help="e.g. 30m, 2h or 1h30m")
        end.add_argument("--until", metavar="HH:MM", help="24-hour time, later today")
    sub.add_parser("clear", help="end the message or BUSY and go back to the calendar")


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="ipixel-busy-light")
    sub = parser.add_subparsers(dest="command", required=True)
    sub.add_parser("run", help="run the busy light service")
    sub.add_parser("status", help="print the current status without touching the panel")
    sub.add_parser("scan", help="find nearby panels and print their Bluetooth addresses")
    _add_override_commands(sub)
    login = sub.add_parser("google-login", help="authorise one Google account")
    login.add_argument("account", help="account label from GOOGLE_CALENDARS")
    args = parser.parse_args(argv)
    if args.command == "scan":  # runs before setup, so it needs no .env
        return asyncio.run(_scan())

    load_dotenv(os.path.join(os.getcwd(), ".env"))
    try:
        cfg = load_config(os.environ)
    except ConfigError as exc:
        print("configuration errors:", file=sys.stderr)
        for problem in exc.problems:
            print(f"  - {problem}", file=sys.stderr)
        return 2
    try:
        configure_logging(cfg.log_level, cfg.log_file)
    except OSError as exc:
        print(f"error: cannot open LOG_FILE: {exc}", file=sys.stderr)
        return 2

    if args.command == "status":
        return asyncio.run(_status(cfg))
    if args.command in ("say", "busy"):
        return _set_override(cfg, args)
    if args.command == "clear":
        return _clear()
    if args.command == "google-login":
        return _google_login(cfg, args.account)
    return asyncio.run(_run(cfg))


if __name__ == "__main__":
    sys.exit(main())
