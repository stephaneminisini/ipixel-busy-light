from __future__ import annotations

from typing import Any

import pytest

pytest.importorskip("dbus_fast")  # Linux only

from ipixel_busy_light import sleep  # noqa: E402
from ipixel_busy_light.sleep import SleepUnavailable, SleepWatcher  # noqa: E402


async def noop() -> None:
    return None


async def test_start_wraps_bus_errors(monkeypatch: pytest.MonkeyPatch) -> None:
    class BrokenBus:
        def __init__(self, **kwargs: Any) -> None:
            pass

        async def connect(self) -> Any:
            raise OSError("no system bus")

    monkeypatch.setattr(sleep, "MessageBus", BrokenBus)
    with pytest.raises(SleepUnavailable):
        await SleepWatcher(noop, noop).start()


async def test_suspend_signal_runs_callback_then_releases_lock(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    calls: list[str] = []
    monkeypatch.setattr(sleep.os, "close", lambda fd: calls.append(f"close {fd}"))

    async def on_suspend() -> None:
        calls.append("suspend")

    watcher = SleepWatcher(on_suspend, noop)
    watcher._fd = 7
    await watcher._handle(True)
    assert calls == ["suspend", "close 7"]
    assert watcher._fd is None


async def test_late_suspend_does_not_release_the_inhibitor_taken_on_resume(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    import asyncio

    closed: list[int] = []
    monkeypatch.setattr(sleep.os, "close", closed.append)
    gate = asyncio.Event()

    async def slow_suspend() -> None:
        await gate.wait()

    watcher = SleepWatcher(slow_suspend, noop)
    watcher._fd = 5

    async def fake_inhibit() -> None:
        if watcher._fd is None:
            watcher._fd = 6

    watcher._inhibit = fake_inhibit  # type: ignore[method-assign]
    suspend = asyncio.create_task(watcher._handle(True))
    await asyncio.sleep(0)
    await watcher._handle(False)
    gate.set()
    await suspend
    assert closed == [5]
    assert watcher._fd == 6
