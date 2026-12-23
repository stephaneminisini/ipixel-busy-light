from __future__ import annotations

import asyncio
import json
import logging
from datetime import datetime, timedelta, timezone
from typing import Any

import pytest

from ipixel_status_sign.config import Config
from ipixel_status_sign.logging_setup import JsonFormatter
from ipixel_status_sign.panel import PanelError
from ipixel_status_sign.providers import ProviderError
from ipixel_status_sign.render import RenderedImage
from ipixel_status_sign.service import StatusService
from ipixel_status_sign.status import CalendarEvent

NOW = datetime(2026, 12, 23, 15, 0, tzinfo=timezone.utc)


def meeting(start: int, end: int) -> CalendarEvent:
    return CalendarEvent(
        start=NOW + timedelta(minutes=start),
        end=NOW + timedelta(minutes=end),
        all_day=False,
        marked_free=False,
        has_other_attendees=True,
        self_declined=False,
        is_focus=False,
    )


class FakeProvider:
    def __init__(self, *results: Any) -> None:
        self.results = list(results)
        self.windows: list[tuple[datetime, datetime]] = []

    async def fetch_events(self, start: datetime, end: datetime) -> list[CalendarEvent]:
        self.windows.append((start, end))
        result = self.results.pop(0) if len(self.results) > 1 else self.results[0]
        if isinstance(result, Exception):
            raise result
        return result


class FakePanel:
    def __init__(self, fail_times: int = 0) -> None:
        self.calls: list[str] = []
        self.fail_times = fail_times

    async def resolution(self) -> tuple[int, int]:
        return (64, 16)

    async def show(self, image: RenderedImage) -> None:
        self.calls.append("show")
        if self.fail_times:
            self.fail_times -= 1
            raise PanelError("out of range")

    async def blank(self) -> None:
        self.calls.append("blank")


class Clock:
    def __init__(self) -> None:
        self.now = NOW

    def __call__(self) -> datetime:
        return self.now


def service(cfg: Config, provider: FakeProvider, panel: FakePanel, clock: Clock | None = None):
    return StatusService(cfg, provider, panel, clock or Clock())


async def test_first_tick_sends_status(cfg: Config) -> None:
    panel = FakePanel()
    await service(cfg, FakeProvider([]), panel).tick()
    assert panel.calls == ["show"]


async def test_unchanged_status_is_not_resent(cfg: Config) -> None:
    panel = FakePanel()
    svc = service(cfg, FakeProvider([]), panel)
    await svc.tick()
    await svc.tick()
    assert panel.calls == ["show"]


async def test_status_change_is_sent(cfg: Config) -> None:
    panel = FakePanel()
    svc = service(cfg, FakeProvider([], [meeting(-5, 30)]), panel)
    await svc.tick()
    await svc.tick()
    assert panel.calls == ["show", "show"]


async def test_busy_until_change_is_resent(cfg: Config) -> None:
    panel = FakePanel()
    svc = service(cfg, FakeProvider([meeting(-5, 30)], [meeting(-5, 30), meeting(30, 60)]), panel)
    await svc.tick()
    await svc.tick()
    assert panel.calls == ["show", "show"]


async def test_provider_error_keeps_display_and_logs_warning(
    cfg: Config, caplog: pytest.LogCaptureFixture
) -> None:
    panel = FakePanel()
    svc = service(cfg, FakeProvider([], ProviderError("HTTP 500"), [meeting(-5, 30)]), panel)
    await svc.tick()
    with caplog.at_level(logging.WARNING):
        await svc.tick()
    assert panel.calls == ["show"]
    assert any(r.levelno == logging.WARNING for r in caplog.records)
    await svc.tick()
    assert panel.calls == ["show", "show"]


async def test_panel_error_retries_next_tick(cfg: Config) -> None:
    panel = FakePanel(fail_times=1)
    svc = service(cfg, FakeProvider([]), panel)
    await svc.tick()
    await svc.tick()
    assert panel.calls == ["show", "show"]


async def test_stop_blanks_panel(cfg: Config) -> None:
    panel = FakePanel()
    svc = service(cfg, FakeProvider([]), panel)
    stop = asyncio.Event()
    task = asyncio.create_task(svc.run(stop))
    await asyncio.sleep(0.05)
    stop.set()
    await asyncio.wait_for(task, 2)
    assert panel.calls == ["show", "blank"]


async def test_suspend_blanks_and_resume_resends(cfg: Config) -> None:
    panel = FakePanel()
    svc = service(cfg, FakeProvider([]), panel)
    await svc.tick()
    await svc.on_suspend()
    await svc.on_resume()
    assert panel.calls == ["show", "blank", "show"]


async def test_fetch_window_covers_merge_lookahead(cfg: Config) -> None:
    provider = FakeProvider([])
    await service(cfg, provider, FakePanel()).tick()
    start, end = provider.windows[0]
    assert start <= NOW - timedelta(days=1)
    assert end >= NOW + timedelta(days=1)


def test_json_formatter_keeps_only_allowed_fields() -> None:
    record = logging.LogRecord("x", logging.INFO, __file__, 1, "status_sent", None, None)
    record.kind = "busy"
    record.title = "Secret meeting"
    record.attendees = ["a@example.com"]
    payload = json.loads(JsonFormatter().format(record))
    assert payload["event"] == "status_sent"
    assert payload["kind"] == "busy"
    assert "title" not in payload and "attendees" not in payload
    assert set(payload) <= {
        "ts",
        "level",
        "logger",
        "event",
        "kind",
        "until",
        "error",
        "error_type",
        "provider",
    }


async def test_unexpected_error_in_tick_is_logged_not_raised(
    cfg: Config, caplog: pytest.LogCaptureFixture
) -> None:
    panel = FakePanel()
    svc = service(cfg, FakeProvider(RuntimeError("bug"), []), panel)
    with caplog.at_level(logging.ERROR):
        await svc.tick()
    assert any(r.levelno == logging.ERROR for r in caplog.records)
    await svc.tick()
    assert panel.calls == ["show"]


class GatedProvider:
    def __init__(self) -> None:
        self.gate = asyncio.Event()
        self.calls = 0

    async def fetch_events(self, start: datetime, end: datetime) -> list[CalendarEvent]:
        self.calls += 1
        if self.calls > 1:
            await self.gate.wait()
            return [meeting(-5, 30)]
        return []


async def test_tick_in_flight_during_suspend_does_not_relight(cfg: Config) -> None:
    panel = FakePanel()
    provider = GatedProvider()
    svc = StatusService(cfg, provider, panel, Clock())
    await svc.tick()
    in_flight = asyncio.create_task(svc.tick())
    await asyncio.sleep(0)
    await svc.on_suspend()
    provider.gate.set()
    await in_flight
    assert panel.calls == ["show", "blank"]
    await svc.on_resume()
    assert panel.calls == ["show", "blank", "show"]


async def test_outage_after_busy_ended_blanks_panel(cfg: Config) -> None:
    panel = FakePanel()
    clock = Clock()
    svc = StatusService(cfg, FakeProvider([meeting(-5, 30)], ProviderError("down")), panel, clock)
    await svc.tick()
    clock.now = NOW + timedelta(minutes=31)
    await svc.tick()
    await svc.tick()
    assert panel.calls == ["show", "blank"]


async def test_outage_before_busy_ends_keeps_display(cfg: Config) -> None:
    panel = FakePanel()
    clock = Clock()
    svc = StatusService(cfg, FakeProvider([meeting(-5, 30)], ProviderError("down")), panel, clock)
    await svc.tick()
    clock.now = NOW + timedelta(minutes=10)
    await svc.tick()
    assert panel.calls == ["show"]


async def test_outage_while_free_keeps_display(cfg: Config) -> None:
    panel = FakePanel()
    svc = service(cfg, FakeProvider([], ProviderError("down")), panel)
    await svc.tick()
    await svc.tick()
    assert panel.calls == ["show"]


async def test_recovery_after_outage_blank_resends(cfg: Config) -> None:
    panel = FakePanel()
    clock = Clock()
    provider = FakeProvider([meeting(-5, 30)], ProviderError("down"), [])
    svc = StatusService(cfg, provider, panel, clock)
    await svc.tick()
    clock.now = NOW + timedelta(minutes=31)
    await svc.tick()
    await svc.tick()
    assert panel.calls == ["show", "blank", "show"]
