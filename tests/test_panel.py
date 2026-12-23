from __future__ import annotations

import asyncio
import os
from types import SimpleNamespace
from typing import Any

import pytest
from bleak.exc import BleakError

from ipixel_status_sign.panel import IPixelPanel, PanelError
from ipixel_status_sign.render import RenderedImage


class FakeClient:
    def __init__(self, fail_on: str | None = None, error: Exception | None = None) -> None:
        self.calls: list[tuple[Any, ...]] = []
        self.fail_on = fail_on
        self.error = error or BleakError("boom")
        self.sent_paths: list[str] = []

    def _record(self, *call: Any) -> None:
        self.calls.append(call)
        if call[0] == self.fail_on:
            raise self.error

    async def connect(self) -> None:
        self._record("connect")

    async def disconnect(self) -> None:
        self._record("disconnect")

    def get_device_info(self) -> Any:
        self._record("get_device_info")
        return SimpleNamespace(width=64, height=16)

    async def set_power(self, on: bool = True) -> None:
        self._record("set_power", on)

    async def set_brightness(self, level: int) -> None:
        self._record("set_brightness", level)

    async def send_image(self, path: str, save_slot: int = 0) -> None:
        assert os.path.exists(path)
        self.sent_paths.append(path)
        self._record("send_image", os.path.splitext(path)[1], save_slot)


def make_panel(client: FakeClient) -> IPixelPanel:
    return IPixelPanel("AA:BB:CC:DD:EE:FF", 60, client_factory=lambda address: client)


IMAGE = RenderedImage(b"GIF89a-fake", ".gif")


async def test_resolution_reads_device_info_once_and_caches() -> None:
    client = FakeClient()
    panel = make_panel(client)
    assert await panel.resolution() == (64, 16)
    assert await panel.resolution() == (64, 16)
    assert [c[0] for c in client.calls].count("get_device_info") == 1
    assert client.calls[-1] == ("disconnect",)


async def test_show_powers_on_sets_brightness_sends_and_disconnects() -> None:
    client = FakeClient()
    await make_panel(client).show(IMAGE)
    names = [c for c in client.calls if c[0] != "get_device_info"]
    assert names == [
        ("connect",),
        ("set_power", True),
        ("set_brightness", 60),
        ("send_image", ".gif", 0),
        ("disconnect",),
    ]
    assert not os.path.exists(client.sent_paths[0])


async def test_blank_powers_off_and_disconnects() -> None:
    client = FakeClient()
    await make_panel(client).blank()
    calls = [c for c in client.calls if c[0] != "get_device_info"]
    assert calls == [("connect",), ("set_power", False), ("disconnect",)]


async def test_disconnect_happens_even_when_send_fails() -> None:
    client = FakeClient(fail_on="send_image")
    with pytest.raises(PanelError):
        await make_panel(client).show(IMAGE)
    assert client.calls[-1] == ("disconnect",)
    assert not os.path.exists(client.sent_paths[0])


@pytest.mark.parametrize("error", [BleakError("x"), asyncio.TimeoutError(), OSError("x")])
async def test_ble_errors_are_wrapped_in_panel_error(error: Exception) -> None:
    client = FakeClient(fail_on="connect", error=error)
    with pytest.raises(PanelError):
        await make_panel(client).blank()


async def test_disconnect_failure_does_not_mask_success() -> None:
    client = FakeClient(fail_on="disconnect")
    await make_panel(client).blank()


@pytest.mark.parametrize(
    "error",
    [RuntimeError("cur12k_no_answer: no ack from device"), ValueError("Response too short")],
)
async def test_pypixelcolor_errors_are_wrapped_in_panel_error(error: Exception) -> None:
    client = FakeClient(fail_on="send_image", error=error)
    with pytest.raises(PanelError):
        await make_panel(client).show(IMAGE)


class FakeSession:
    def __init__(self) -> None:
        self.disconnected = False

    async def disconnect(self) -> None:
        self.disconnected = True


async def test_half_open_connection_is_torn_down() -> None:
    client = FakeClient(fail_on="connect", error=RuntimeError("Failed to retrieve device info"))
    client._connected = False  # type: ignore[attr-defined]
    client._session = FakeSession()  # type: ignore[attr-defined]
    with pytest.raises(PanelError):
        await make_panel(client).blank()
    assert client._session.disconnected  # type: ignore[attr-defined]
    assert ("disconnect",) not in client.calls
