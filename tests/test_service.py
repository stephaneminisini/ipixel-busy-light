from __future__ import annotations

import asyncio
import dataclasses
import json
import logging
from collections.abc import Callable
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any

import pytest

from ipixel_busy_light import service as service_module
from ipixel_busy_light.config import Config
from ipixel_busy_light.hours import ActiveHours
from ipixel_busy_light.logging_setup import JsonFormatter
from ipixel_busy_light.override import (
    OVERRIDE_FILE,
    PANEL_FILE,
    Override,
    clear_override,
    read_panel_size,
    write_override,
)
from ipixel_busy_light.panel import PanelError
from ipixel_busy_light.providers import ProviderError
from ipixel_busy_light.render import RenderedImage
from ipixel_busy_light.service import StatusService
from ipixel_busy_light.status import CalendarEvent, Status, StatusKind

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
    def __init__(self, fail_times: int = 0, blank_fail_times: int = 0) -> None:
        self.calls: list[str] = []
        self.shown: list[RenderedImage] = []
        self.fail_times = fail_times
        self.blank_fail_times = blank_fail_times

    async def resolution(self) -> tuple[int, int]:
        return (64, 16)

    async def show(self, image: RenderedImage) -> None:
        self.calls.append("show")
        self.shown.append(image)
        if self.fail_times:
            self.fail_times -= 1
            raise PanelError("out of range")

    async def blank(self) -> None:
        self.calls.append("blank")
        if self.blank_fail_times:
            self.blank_fail_times -= 1
            raise PanelError("out of range")


class Clock:
    def __init__(self) -> None:
        self.now = NOW

    def __call__(self) -> datetime:
        return self.now


@pytest.fixture(autouse=True)
def in_tmp_dir(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    """The override and panel files are relative to the working directory."""
    monkeypatch.chdir(tmp_path)


OVERRIDE = Path(OVERRIDE_FILE)


def service(
    cfg: Config, provider: Any, panel: FakePanel, clock: Clock | None = None
) -> StatusService:
    return StatusService(cfg, provider, panel, clock or Clock(), OVERRIDE, Path(PANEL_FILE))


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
        "reason",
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
    svc = service(cfg, provider, panel)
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
    svc = service(cfg, FakeProvider([meeting(-5, 30)], ProviderError("down")), panel, clock)
    await svc.tick()
    clock.now = NOW + timedelta(minutes=31)
    await svc.tick()
    await svc.tick()
    assert panel.calls == ["show", "blank"]


async def test_outage_before_busy_ends_keeps_display(cfg: Config) -> None:
    panel = FakePanel()
    clock = Clock()
    svc = service(cfg, FakeProvider([meeting(-5, 30)], ProviderError("down")), panel, clock)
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
    svc = service(cfg, provider, panel, clock)
    await svc.tick()
    clock.now = NOW + timedelta(minutes=31)
    await svc.tick()
    await svc.tick()
    assert panel.calls == ["show", "blank", "show"]


def office(cfg: Config) -> Config:
    """08:00-17:00 Mon-Fri in New York; NOW is Wednesday 10:00 local."""
    return dataclasses.replace(cfg, active_hours=ActiveHours(480, 1020, frozenset(range(5))))


EVENING = NOW + timedelta(hours=8)  # 18:00 local


async def test_off_hours_blanks_once_and_skips_calendar(cfg: Config) -> None:
    panel, provider, clock = FakePanel(), FakeProvider([]), Clock()
    clock.now = EVENING
    svc = service(office(cfg), provider, panel, clock)
    await svc.tick()
    await svc.tick()
    assert panel.calls == ["blank"]
    assert provider.windows == []


async def test_entering_hours_sends_status(cfg: Config) -> None:
    panel, clock = FakePanel(), Clock()
    clock.now = EVENING
    svc = service(office(cfg), FakeProvider([]), panel, clock)
    await svc.tick()
    clock.now = NOW + timedelta(days=1)  # Thursday 10:00 local
    await svc.tick()
    assert panel.calls == ["blank", "show"]


async def test_leaving_hours_blanks(cfg: Config) -> None:
    panel, clock = FakePanel(), Clock()
    svc = service(office(cfg), FakeProvider([]), panel, clock)
    await svc.tick()
    clock.now = NOW + timedelta(hours=7)  # 17:00 local, end is exclusive
    await svc.tick()
    assert panel.calls == ["show", "blank"]


async def test_off_hours_blank_retried_until_it_succeeds(cfg: Config) -> None:
    panel, clock = FakePanel(blank_fail_times=1), Clock()
    clock.now = EVENING
    svc = service(office(cfg), FakeProvider([]), panel, clock)
    await svc.tick()
    await svc.tick()
    await svc.tick()
    assert panel.calls == ["blank", "blank"]


async def test_resume_during_off_hours_stays_blank(cfg: Config) -> None:
    panel, clock = FakePanel(), Clock()
    svc = service(office(cfg), FakeProvider([]), panel, clock)
    await svc.tick()
    await svc.on_suspend()
    clock.now = EVENING
    await svc.on_resume()
    assert panel.calls[0] == "show"
    assert "show" not in panel.calls[1:]


def message(
    text: str = "Back at 2", expires: datetime | None = None, color: Any = (255, 136, 0)
) -> Override:
    return Override("message", text, color, expires, None, NOW)


def events_logged(caplog: pytest.LogCaptureFixture, event: str) -> list[logging.LogRecord]:
    return [r for r in caplog.records if r.getMessage() == event]


async def test_override_wins_over_calendar(cfg: Config) -> None:
    write_override(OVERRIDE, message("Hello there friend"))
    panel = FakePanel()
    await service(cfg, FakeProvider([meeting(-5, 30)]), panel).tick()
    assert [image.extension for image in panel.shown] == [".gif"]


async def test_same_override_not_resent(cfg: Config) -> None:
    write_override(OVERRIDE, message())
    panel = FakePanel()
    svc = service(cfg, FakeProvider([]), panel)
    await svc.tick()
    await svc.check_override()
    await svc.tick()
    assert panel.calls == ["show"]


async def test_check_override_does_nothing_without_a_change(cfg: Config) -> None:
    panel, provider = FakePanel(), FakeProvider([])
    svc = service(cfg, provider, panel)
    await svc.check_override()
    assert panel.calls == [] and provider.windows == []


async def test_check_override_shows_new_override_without_waiting(cfg: Config) -> None:
    panel = FakePanel()
    svc = service(cfg, FakeProvider([]), panel)
    await svc.tick()
    write_override(OVERRIDE, message())
    await svc.check_override()
    assert panel.calls == ["show", "show"]
    assert panel.shown[0] != panel.shown[1]


async def test_replaced_override_is_sent(cfg: Config) -> None:
    write_override(OVERRIDE, message("One"))
    panel = FakePanel()
    svc = service(cfg, FakeProvider([]), panel)
    await svc.tick()
    write_override(OVERRIDE, message("Two"))
    await svc.check_override()
    assert panel.calls == ["show", "show"]


async def test_failed_override_send_is_retried(cfg: Config) -> None:
    write_override(OVERRIDE, message())
    panel = FakePanel(fail_times=1)
    svc = service(cfg, FakeProvider([]), panel)
    await svc.tick()
    await svc.tick()
    await svc.tick()
    assert panel.calls == ["show", "show"]


async def test_expired_override_resends_calendar_and_deletes_file(
    cfg: Config, caplog: pytest.LogCaptureFixture
) -> None:
    write_override(OVERRIDE, message(expires=NOW + timedelta(minutes=5)))
    panel, clock = FakePanel(), Clock()
    svc = service(cfg, FakeProvider([]), panel, clock)
    with caplog.at_level(logging.INFO):
        await svc.tick()
        clock.now = NOW + timedelta(minutes=5)
        await svc.check_override()
    assert panel.calls == ["show", "show"]
    assert not OVERRIDE.exists()
    assert [r.reason for r in events_logged(caplog, "override_ended")] == ["expired"]


async def test_cleared_override_resends_calendar(
    cfg: Config, caplog: pytest.LogCaptureFixture
) -> None:
    write_override(OVERRIDE, message())
    panel = FakePanel()
    svc = service(cfg, FakeProvider([]), panel)
    with caplog.at_level(logging.INFO):
        await svc.tick()
        clear_override(OVERRIDE)
        await svc.check_override()
    assert panel.calls == ["show", "show"]
    assert [r.reason for r in events_logged(caplog, "override_ended")] == ["cleared"]


async def test_override_outside_hours_shown_then_blank_on_expiry(cfg: Config) -> None:
    panel, clock = FakePanel(), Clock()
    clock.now = EVENING
    svc = service(office(cfg), FakeProvider([]), panel, clock)
    await svc.tick()
    write_override(OVERRIDE, message(expires=EVENING + timedelta(minutes=5)))
    await svc.check_override()
    await svc.tick()
    clock.now = EVENING + timedelta(minutes=5)
    await svc.check_override()
    await svc.tick()
    assert panel.calls == ["blank", "show", "blank"]


async def test_override_ending_during_calendar_outage_blanks_panel(cfg: Config) -> None:
    write_override(OVERRIDE, message())
    panel = FakePanel()
    svc = service(cfg, FakeProvider(ProviderError("down")), panel)
    await svc.tick()
    clear_override(OVERRIDE)
    await svc.check_override()
    assert panel.calls == ["show", "blank"]


async def test_malformed_override_ignored_and_logged_once(
    cfg: Config, caplog: pytest.LogCaptureFixture
) -> None:
    OVERRIDE.write_text("{")
    panel = FakePanel()
    svc = service(cfg, FakeProvider([]), panel)
    with caplog.at_level(logging.WARNING):
        await svc.tick()
        await svc.check_override()
        await svc.check_override()
        assert panel.calls == ["show"]
        assert len(events_logged(caplog, "override_invalid")) == 1
        write_override(OVERRIDE, message())
        await svc.check_override()
    assert panel.calls == ["show", "show"]


async def test_unreadable_override_does_not_stop_the_service(
    cfg: Config, caplog: pytest.LogCaptureFixture
) -> None:
    OVERRIDE.mkdir()  # reading a directory fails on every platform
    panel = FakePanel()
    svc = service(cfg, FakeProvider([]), panel)
    with caplog.at_level(logging.WARNING):
        await svc.tick()
        await svc.check_override()
    assert panel.calls == ["show"]
    assert len(events_logged(caplog, "override_invalid")) == 1


async def test_undeletable_expired_override_still_ends(
    cfg: Config, monkeypatch: pytest.MonkeyPatch
) -> None:
    def locked(path: Path) -> bool:
        raise PermissionError("in use")

    monkeypatch.setattr(service_module, "clear_override", locked)
    write_override(OVERRIDE, message(expires=NOW + timedelta(minutes=5)))
    panel, clock = FakePanel(), Clock()
    svc = service(cfg, FakeProvider([]), panel, clock)
    await svc.tick()
    clock.now = NOW + timedelta(minutes=5)
    await svc.check_override()
    await svc.check_override()
    assert panel.calls == ["show", "show"]


async def test_too_long_message_falls_back_to_calendar(
    cfg: Config, caplog: pytest.LogCaptureFixture
) -> None:
    write_override(OVERRIDE, message("x" * 80))
    panel = FakePanel()
    svc = service(cfg, FakeProvider([]), panel)
    with caplog.at_level(logging.WARNING):
        await svc.tick()
        await svc.tick()
    assert [image.extension for image in panel.shown] == [".png"]
    assert len(events_logged(caplog, "override_invalid")) == 1


async def test_override_survives_restart(cfg: Config) -> None:
    write_override(OVERRIDE, message("Hello there friend"))
    await service(cfg, FakeProvider([]), FakePanel()).tick()
    panel = FakePanel()
    await service(cfg, FakeProvider([]), panel).tick()
    assert [image.extension for image in panel.shown] == [".gif"]


async def test_override_expired_before_start_is_deleted_not_shown(cfg: Config) -> None:
    write_override(OVERRIDE, message("Hello there friend", expires=NOW - timedelta(hours=1)))
    panel = FakePanel()
    await service(cfg, FakeProvider([]), panel).tick()
    assert [image.extension for image in panel.shown] == [".png"]
    assert not OVERRIDE.exists()


async def test_resume_shows_valid_override_again(cfg: Config) -> None:
    write_override(OVERRIDE, message("Hello there friend"))
    panel = FakePanel()
    svc = service(cfg, FakeProvider([]), panel)
    await svc.tick()
    await svc.on_suspend()
    await svc.on_resume()
    assert panel.calls == ["show", "blank", "show"]
    assert panel.shown[-1].extension == ".gif"


async def test_resume_after_expiry_shows_calendar(cfg: Config) -> None:
    write_override(OVERRIDE, message("Hello there friend", expires=NOW + timedelta(minutes=5)))
    panel, clock = FakePanel(), Clock()
    svc = service(cfg, FakeProvider([]), panel, clock)
    await svc.tick()
    await svc.on_suspend()
    clock.now = NOW + timedelta(hours=1)
    await svc.on_resume()
    assert panel.calls == ["show", "blank", "show"]
    assert panel.shown[-1].extension == ".png"
    assert not OVERRIDE.exists()


async def test_override_set_while_suspended_does_not_light_the_panel(cfg: Config) -> None:
    panel = FakePanel()
    svc = service(cfg, FakeProvider([]), panel)
    await svc.tick()
    await svc.on_suspend()
    write_override(OVERRIDE, message())
    await svc.check_override()
    assert panel.calls == ["show", "blank"]


async def test_calendar_fetch_in_flight_does_not_cover_a_new_override(cfg: Config) -> None:
    panel, provider = FakePanel(), GatedProvider()
    svc = service(cfg, provider, panel)
    await svc.tick()
    in_flight = asyncio.create_task(svc.tick())
    await asyncio.sleep(0)
    write_override(OVERRIDE, message("Hello there friend"))
    await svc.check_override()
    provider.gate.set()
    await in_flight
    assert [image.extension for image in panel.shown] == [".png", ".gif"]


@pytest.mark.parametrize("shown_until", [None, NOW + timedelta(hours=1)])
async def test_forced_busy_shows_typed_end_only(
    cfg: Config, monkeypatch: pytest.MonkeyPatch, shown_until: datetime | None
) -> None:
    rendered: list[Status] = []

    def spy(status: Status, *args: Any) -> RenderedImage:
        rendered.append(status)
        return RenderedImage(b"", ".png")

    monkeypatch.setattr(service_module, "render_status", spy)
    expires = NOW + timedelta(hours=7)
    write_override(OVERRIDE, Override("busy", "", (255, 0, 0), expires, shown_until, NOW))
    await service(cfg, FakeProvider([]), FakePanel()).tick()
    assert rendered == [Status(StatusKind.BUSY, shown_until)]


async def test_override_text_is_never_logged(cfg: Config, caplog: pytest.LogCaptureFixture) -> None:
    write_override(OVERRIDE, message("Zebra", expires=NOW + timedelta(minutes=5)))
    clock = Clock()
    svc = service(cfg, FakeProvider([]), FakePanel(), clock)
    with caplog.at_level(logging.DEBUG):
        await svc.tick()
        clock.now = NOW + timedelta(minutes=5)
        await svc.check_override()
    shown = events_logged(caplog, "override_shown")
    assert [r.kind for r in shown] == ["message"]
    assert not any("Zebra" in str(vars(r)) for r in caplog.records)


@pytest.mark.parametrize("off_hours", [False, True])
async def test_panel_size_recorded_after_first_update(cfg: Config, off_hours: bool) -> None:
    clock = Clock()
    if off_hours:
        clock.now = EVENING
    await service(office(cfg), FakeProvider([]), FakePanel(), clock).tick()
    assert read_panel_size(Path(PANEL_FILE)) == (64, 16)


async def test_unwritable_panel_size_does_not_stop_the_status(
    cfg: Config, monkeypatch: pytest.MonkeyPatch
) -> None:
    def read_only(*args: Any) -> None:
        raise PermissionError("read-only")

    monkeypatch.setattr(service_module, "write_panel_size", read_only)
    panel = FakePanel()
    svc = service(cfg, FakeProvider([]), panel)
    await svc.tick()
    await svc.tick()
    assert panel.calls == ["show"]


async def wait_until(condition: Callable[[], bool]) -> None:
    async def poll() -> None:
        while not condition():
            await asyncio.sleep(0.005)

    await asyncio.wait_for(poll(), 2)


async def test_run_notices_override_between_calendar_polls(
    cfg: Config, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(service_module, "OVERRIDE_CHECK_SECONDS", 0.01)
    panel, provider = FakePanel(), FakeProvider([])
    stop = asyncio.Event()
    task = asyncio.create_task(service(cfg, provider, panel).run(stop))
    await wait_until(lambda: panel.calls == ["show"])
    write_override(OVERRIDE, message("Hello there friend"))
    await wait_until(lambda: len(panel.shown) == 2)
    assert len(provider.windows) == 1  # the 15 s calendar poll is not sped up
    stop.set()
    await asyncio.wait_for(task, 2)
    assert panel.shown[-1].extension == ".gif"
    assert panel.calls[-1] == "blank"


async def test_run_still_polls_the_calendar(cfg: Config, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(service_module, "OVERRIDE_CHECK_SECONDS", 0.01)
    fast = dataclasses.replace(cfg, poll_interval_seconds=0.05)  # type: ignore[arg-type]
    provider, stop = FakeProvider([]), asyncio.Event()
    task = asyncio.create_task(service(fast, provider, FakePanel()).run(stop))
    await wait_until(lambda: len(provider.windows) >= 3)
    stop.set()
    await asyncio.wait_for(task, 2)


@pytest.mark.parametrize(
    "change",
    [
        {"text": "Caf\u00e9 5 \u20ac"},
        {"text": "two\nlines"},
        {"kind": "busy", "text": "", "shown_until": "0001-01-01T00:00:00+00:00"},
    ],
)
async def test_undrawable_override_falls_back_to_calendar(
    cfg: Config, caplog: pytest.LogCaptureFixture, change: dict[str, str]
) -> None:
    write_override(OVERRIDE, message())
    OVERRIDE.write_text(json.dumps(json.loads(OVERRIDE.read_text()) | change))
    panel = FakePanel()
    svc = service(cfg, FakeProvider([]), panel)
    with caplog.at_level(logging.WARNING):
        await svc.tick()
        await svc.tick()
        await svc.check_override()
    assert panel.calls == ["show"]
    assert [r.getMessage() for r in caplog.records] == ["override_invalid"]


async def test_check_override_never_raises(
    cfg: Config, monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
) -> None:
    def broken(raw: bytes) -> Override:
        raise RuntimeError("bug")

    monkeypatch.setattr(service_module, "parse_override", broken)
    write_override(OVERRIDE, message())
    with caplog.at_level(logging.ERROR):
        await service(cfg, FakeProvider([]), FakePanel()).check_override()
    assert len(events_logged(caplog, "override_check_failed")) == 1


async def test_calendar_is_still_polled_during_an_override(cfg: Config) -> None:
    write_override(OVERRIDE, message())
    panel, provider = FakePanel(), FakeProvider([])
    svc = service(cfg, provider, panel)
    await svc.tick()
    await svc.tick()
    assert len(provider.windows) == 2
    assert panel.calls == ["show"]


async def test_calendar_outage_does_not_blank_an_active_override(cfg: Config) -> None:
    write_override(OVERRIDE, message())
    panel = FakePanel()
    svc = service(cfg, FakeProvider(ProviderError("down")), panel)
    await svc.tick()
    await svc.tick()
    assert panel.calls == ["show"]


async def test_override_and_clear_do_not_wait_for_a_slow_calendar(
    cfg: Config, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(service_module, "OVERRIDE_CHECK_SECONDS", 0.01)
    fast = dataclasses.replace(cfg, poll_interval_seconds=0.01)  # type: ignore[arg-type]
    panel, provider, stop = FakePanel(), GatedProvider(), asyncio.Event()
    task = asyncio.create_task(service(fast, provider, panel).run(stop))
    await wait_until(lambda: provider.calls == 2)  # the second fetch hangs
    write_override(OVERRIDE, message("Hello there friend"))
    await wait_until(lambda: len(panel.shown) == 2)
    assert panel.shown[-1].extension == ".gif"
    clear_override(OVERRIDE)
    await wait_until(lambda: len(panel.shown) == 3)
    assert panel.shown[-1] == panel.shown[0]
    assert provider.calls == 2
    stop.set()
    provider.gate.set()
    await asyncio.wait_for(task, 2)


class SlowPanel(FakePanel):
    """A panel whose blank() waits, to overlap it with an override check."""

    def __init__(self) -> None:
        super().__init__()
        self.gate = asyncio.Event()

    async def blank(self) -> None:
        await self.gate.wait()
        await super().blank()


async def test_override_set_during_off_hours_blanking_is_blanked_when_it_ends(
    cfg: Config,
) -> None:
    panel, clock = SlowPanel(), Clock()
    clock.now = EVENING
    svc = service(office(cfg), FakeProvider([]), panel, clock)
    blanking = asyncio.create_task(svc.tick())
    await asyncio.sleep(0)
    write_override(OVERRIDE, message(expires=EVENING + timedelta(minutes=5)))
    showing = asyncio.create_task(svc.check_override())
    await asyncio.sleep(0)
    panel.gate.set()
    await asyncio.gather(blanking, showing)
    clock.now = EVENING + timedelta(minutes=5)
    await svc.check_override()
    assert panel.calls == ["blank", "show", "blank"]
