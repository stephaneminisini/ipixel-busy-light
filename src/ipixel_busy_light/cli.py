"""Command-line entry point: run, status, google-login."""

from __future__ import annotations

import argparse
import asyncio
import logging
import os
import signal
import sys
from datetime import datetime, timezone

from dotenv import load_dotenv

from .config import Config, ConfigError, load_config
from .logging_setup import configure_logging
from .panel import IPixelPanel
from .providers import CalendarProvider, ProviderError
from .service import FETCH_WINDOW, StatusService
from .sleep import SleepUnavailable, SleepWatcher
from .status import decide_status

RECLAIM_HTTP_TIMEOUT_SECONDS = 30

log = logging.getLogger(__name__)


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


async def _status(cfg: Config) -> int:
    now = _now()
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


async def _run(cfg: Config) -> int:
    service = StatusService(
        cfg, make_provider(cfg), IPixelPanel(cfg.panel_address, cfg.panel_brightness), _now
    )
    stop = asyncio.Event()
    loop = asyncio.get_running_loop()
    for sig in (signal.SIGTERM, signal.SIGINT):
        loop.add_signal_handler(sig, stop.set)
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


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="ipixel-busy-light")
    sub = parser.add_subparsers(dest="command", required=True)
    sub.add_parser("run", help="run the busy light service")
    sub.add_parser("status", help="print the current status without touching the panel")
    login = sub.add_parser("google-login", help="authorise one Google account")
    login.add_argument("account", help="account label from GOOGLE_CALENDARS")
    args = parser.parse_args(argv)

    load_dotenv(os.path.join(os.getcwd(), ".env"))
    try:
        cfg = load_config(os.environ)
    except ConfigError as exc:
        print("configuration errors:", file=sys.stderr)
        for problem in exc.problems:
            print(f"  - {problem}", file=sys.stderr)
        return 2
    configure_logging(cfg.log_level, cfg.log_file)

    if args.command == "status":
        return asyncio.run(_status(cfg))
    if args.command == "google-login":
        return _google_login(cfg, args.account)
    return asyncio.run(_run(cfg))


if __name__ == "__main__":
    sys.exit(main())
