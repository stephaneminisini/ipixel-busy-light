from __future__ import annotations

from typing import Any

import pytest

from ipixel_status_sign import sleep
from ipixel_status_sign.sleep import SleepUnavailable, SleepWatcher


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


async def test_suspend_signal_runs_callback_then_releases_lock() -> None:
    calls: list[str] = []

    async def on_suspend() -> None:
        calls.append("suspend")

    watcher = SleepWatcher(on_suspend, noop)
    released: list[bool] = []
    watcher._release = lambda: released.append(True)  # type: ignore[method-assign]
    await watcher._handle(True)
    assert calls == ["suspend"] and released == [True]
