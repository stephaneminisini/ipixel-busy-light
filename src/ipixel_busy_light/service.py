"""The polling loop: override or calendar status -> panel, sending only on change."""

from __future__ import annotations

import asyncio
import logging
from collections.abc import Callable
from datetime import datetime, timedelta
from pathlib import Path

from .config import Config
from .override import (
    BUSY,
    Override,
    OverrideFileError,
    clear_override,
    parse_override,
    write_panel_size,
)
from .panel import Panel, PanelError
from .providers import CalendarProvider, ProviderError
from .render import MessageTooLong, RenderedImage, render_message, render_status
from .status import Status, StatusKind, decide_status

FETCH_WINDOW = timedelta(days=1)
BLANK_TIMEOUT_SECONDS = 15
OVERRIDE_CHECK_SECONDS = 2

log = logging.getLogger(__name__)


class StatusService:
    def __init__(
        self,
        cfg: Config,
        provider: CalendarProvider,
        panel: Panel,
        clock: Callable[[], datetime],
        override_path: Path,
        panel_file: Path,
    ) -> None:
        self._cfg = cfg
        self._provider = provider
        self._panel = panel
        self._clock = clock
        self._override_path = override_path
        self._panel_file = panel_file
        self._last_sent: Status | Override | None = None
        self._override: Override | None = None
        self._override_raw: bytes | None = None  # file content self._override came from
        self._override_unreadable = False
        self._size_recorded = False
        self._lock = asyncio.Lock()
        self._suspended = False
        self._off_hours_blanked = False

    async def tick(self) -> None:
        """Poll once; send to the panel only if the status changed.

        Never raises: provider and panel errors are logged as warnings and any
        unexpected error is logged as an error, so the loop keeps running; the
        display keeps its last status and the next tick retries.
        """
        try:
            await self._tick()
        except Exception as exc:  # noqa: BLE001 - last resort after specific handlers in _tick
            log.error("tick_failed", extra={"error_type": type(exc).__name__})

    async def check_override(self) -> None:
        """Re-evaluate at once if the override was set, changed, cleared or ended.

        Never raises, like tick().
        """
        if self._load_override(self._clock()):
            await self.tick()

    def _load_override(self, now: datetime) -> bool:
        """Update self._override from the file; return True if it changed."""
        before = self._override
        try:
            raw = self._override_path.read_bytes()
        except FileNotFoundError:
            raw = None
        except OSError as exc:  # possibly mid-replace on Windows: keep what we have
            raw = self._override_raw
            if not self._override_unreadable:
                log.warning("override_invalid", extra={"error_type": type(exc).__name__})
            self._override_unreadable = True
        else:
            self._override_unreadable = False
        if raw != self._override_raw:
            self._override_raw = raw
            self._override = self._parse_override(raw)
            if raw is None and before is not None:
                log.info("override_ended", extra={"reason": "cleared"})
        if self._override is not None and self._override.is_expired(now):
            self._override = None
            log.info("override_ended", extra={"reason": "expired"})
            try:
                clear_override(self._override_path)
            except OSError as exc:
                log.warning("override_not_deleted", extra={"error_type": type(exc).__name__})
        return self._override != before

    @staticmethod
    def _parse_override(raw: bytes | None) -> Override | None:
        if raw is None:
            return None
        try:
            return parse_override(raw)
        except OverrideFileError as exc:
            log.warning("override_invalid", extra={"error_type": type(exc).__name__})
            return None

    async def _tick(self) -> None:
        now = self._clock()
        self._load_override(now)
        if self._override is not None and await self._show_override(self._override):
            return
        if not self._cfg.active_hours.is_active(now, self._cfg.display.timezone):
            await self._blank_off_hours()
            return
        self._off_hours_blanked = False
        try:
            events = await self._provider.fetch_events(now - FETCH_WINDOW, now + FETCH_WINDOW)
        except ProviderError as exc:
            log.warning(
                "calendar_unavailable", extra={"error": str(exc), "provider": self._cfg.provider}
            )
            await self._blank_if_stale(now)
            return
        status = decide_status(events, now, self._cfg.busy_merge_gap)
        async with self._lock:
            # An override may have been set while the calendar was being fetched.
            if self._suspended or self._override is not None or status == self._last_sent:
                return
            try:
                width, height = await self._panel.resolution()
                await self._panel.show(render_status(status, self._cfg.display, width, height))
            except PanelError as exc:
                log.warning("panel_unavailable", extra={"error": str(exc)})
                return
            self._last_sent = status
            log.info("status_sent", extra={"kind": status.kind.value, "until": status.until})
            await self._record_panel_size()

    async def _show_override(self, override: Override) -> bool:
        """Send override unless it is already shown. Return False if it cannot be
        drawn, so the calendar status should show instead."""
        self._off_hours_blanked = False
        async with self._lock:
            if self._suspended or override is not self._override or (override == self._last_sent):
                return True
            try:
                width, height = await self._panel.resolution()
                await self._panel.show(self._render_override(override, width, height))
            except MessageTooLong as exc:
                log.warning("override_invalid", extra={"error_type": type(exc).__name__})
                self._override = None
                return False
            except PanelError as exc:
                log.warning("panel_unavailable", extra={"error": str(exc)})
                return True
            self._last_sent = override
            log.info("override_shown", extra={"kind": override.kind, "until": override.expires})
            await self._record_panel_size()
            return True

    def _render_override(self, override: Override, width: int, height: int) -> RenderedImage:
        display = self._cfg.display
        if override.kind == BUSY:
            status = Status(StatusKind.BUSY, override.shown_until)
            return render_status(status, display, width, height)
        return render_message(override.text, override.color, display, width, height)

    async def _record_panel_size(self) -> None:
        """Save the panel size once, for the say command. Called after a successful
        update, when the panel object already knows it."""
        if self._size_recorded:
            return
        try:
            write_panel_size(self._panel_file, *await self._panel.resolution())
        except (PanelError, OSError) as exc:
            log.warning("panel_size_not_saved", extra={"error_type": type(exc).__name__})
            return
        self._size_recorded = True

    async def _blank_off_hours(self) -> None:
        """Outside active hours: blank once (retrying until it works), skip the calendar."""
        if self._off_hours_blanked or self._suspended:
            return
        self._off_hours_blanked = await self._blank("off_hours")

    async def _blank_if_stale(self, now: datetime) -> None:
        """While the calendar is unreachable, a BUSY whose end has passed can no
        longer be vouched for: blank the panel ("status unknown"). The same goes for
        an override that has ended."""
        if self._override is not None:
            return
        shown = self._last_sent
        if isinstance(shown, Override):
            await self._blank("stale")
        elif shown is not None and shown.until is not None and shown.until <= now:
            await self._blank("stale")

    async def run(self, stop: asyncio.Event) -> None:
        """Tick every poll interval, and check for an override in between, until
        stop is set; then blank the panel."""
        loop = asyncio.get_running_loop()
        next_tick = loop.time()
        while not stop.is_set():
            if loop.time() >= next_tick:
                await self.tick()
                next_tick = loop.time() + self._cfg.poll_interval_seconds
            else:
                await self.check_override()
            try:
                await asyncio.wait_for(stop.wait(), OVERRIDE_CHECK_SECONDS)
            except asyncio.TimeoutError:
                pass
        await self._blank("stopping")

    async def on_suspend(self) -> None:
        async with self._lock:
            self._suspended = True
        await self._blank("suspending")

    async def on_resume(self) -> None:
        async with self._lock:
            self._suspended = False
            self._last_sent = None
        await self.tick()

    async def _blank(self, reason: str) -> bool:
        """Turn the panel off; return True on success, False (logged) on failure."""
        async with self._lock:
            self._last_sent = None
            try:
                await asyncio.wait_for(self._panel.blank(), BLANK_TIMEOUT_SECONDS)
            except (PanelError, asyncio.TimeoutError) as exc:
                log.warning("panel_blank_failed", extra={"error_type": type(exc).__name__})
                return False
            log.info(f"panel_blanked_{reason}")
            await self._record_panel_size()
            return True
