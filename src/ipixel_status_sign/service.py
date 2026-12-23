"""The polling loop: calendar -> status -> panel, sending only on change."""

from __future__ import annotations

import asyncio
import logging
from datetime import datetime, timedelta
from typing import Callable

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

    async def tick(self) -> None:
        """Poll once; send to the panel only if the status changed.

        Provider and panel errors are logged, never raised: the display keeps
        its last status and the next tick retries.
        """
        now = self._clock()
        try:
            events = await self._provider.fetch_events(now - FETCH_WINDOW, now + FETCH_WINDOW)
        except ProviderError as exc:
            log.warning(
                "calendar_unavailable", extra={"error": str(exc), "provider": self._cfg.provider}
            )
            return
        status = decide_status(events, now, self._cfg.busy_merge_gap)
        async with self._lock:
            if status == self._last_sent:
                return
            try:
                width, height = await self._panel.resolution()
                await self._panel.show(render_status(status, self._cfg.display, width, height))
            except PanelError as exc:
                log.warning("panel_unavailable", extra={"error": str(exc)})
                return
            self._last_sent = status
            log.info("status_sent", extra={"kind": status.kind.value, "until": status.until})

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
        await self._blank("suspending")

    async def on_resume(self) -> None:
        async with self._lock:
            self._last_sent = None
        await self.tick()

    async def _blank(self, reason: str) -> None:
        async with self._lock:
            self._last_sent = None
            try:
                await asyncio.wait_for(self._panel.blank(), BLANK_TIMEOUT_SECONDS)
                log.info(f"panel_blanked_{reason}")
            except (PanelError, asyncio.TimeoutError) as exc:
                log.warning("panel_blank_failed", extra={"error_type": type(exc).__name__})
