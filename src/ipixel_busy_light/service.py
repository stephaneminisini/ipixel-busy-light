"""The polling loop: calendar -> status -> panel, sending only on change."""

from __future__ import annotations

import asyncio
import logging
from collections.abc import Callable
from datetime import datetime, timedelta

from .config import Config
from .panel import Panel, PanelError
from .providers import CalendarProvider, ProviderError
from .render import render_status
from .status import Status, decide_status

FETCH_WINDOW = timedelta(days=1)
BLANK_TIMEOUT_SECONDS = 15

log = logging.getLogger(__name__)


class StatusService:
    def __init__(
        self,
        cfg: Config,
        provider: CalendarProvider,
        panel: Panel,
        clock: Callable[[], datetime],
    ) -> None:
        self._cfg = cfg
        self._provider = provider
        self._panel = panel
        self._clock = clock
        self._last_sent: Status | None = None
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

    async def _tick(self) -> None:
        now = self._clock()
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
            if self._suspended or status == self._last_sent:
                return
            try:
                width, height = await self._panel.resolution()
                await self._panel.show(render_status(status, self._cfg.display, width, height))
            except PanelError as exc:
                log.warning("panel_unavailable", extra={"error": str(exc)})
                return
            self._last_sent = status
            log.info("status_sent", extra={"kind": status.kind.value, "until": status.until})

    async def _blank_off_hours(self) -> None:
        """Outside active hours: blank once (retrying until it works), skip the calendar."""
        if self._off_hours_blanked or self._suspended:
            return
        self._off_hours_blanked = await self._blank("off_hours")

    async def _blank_if_stale(self, now: datetime) -> None:
        """While the calendar is unreachable, a BUSY whose end has passed can no
        longer be vouched for: blank the panel ("status unknown")."""
        shown = self._last_sent
        if shown is not None and shown.until is not None and shown.until <= now:
            await self._blank("stale")

    async def run(self, stop: asyncio.Event) -> None:
        """Tick every poll interval until stop is set, then blank the panel."""
        while not stop.is_set():
            await self.tick()
            try:
                await asyncio.wait_for(stop.wait(), self._cfg.poll_interval_seconds)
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
            return True
