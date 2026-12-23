"""Send images to an iPixel Color panel over BLE, one short connection per update."""

from __future__ import annotations

import asyncio
import logging
import os
import tempfile
from collections.abc import Awaitable, Callable
from typing import Any, Protocol, TypeVar

from bleak.exc import BleakError
from pypixelcolor.client import AsyncClient

from .render import RenderedImage

T = TypeVar("T")
OPERATION_TIMEOUT_SECONDS = 60
# pypixelcolor raises RuntimeError (no ack, link lost) and ValueError (short reply).
_BLE_ERRORS = (BleakError, asyncio.TimeoutError, OSError, RuntimeError, ValueError)

log = logging.getLogger(__name__)


class PanelError(Exception):
    """Raised when the panel cannot be reached or rejects an update."""


class Panel(Protocol):
    async def resolution(self) -> tuple[int, int]: ...

    async def show(self, image: RenderedImage) -> None: ...

    async def blank(self) -> None: ...


class IPixelPanel:
    """Panel backed by pypixelcolor. Connects only for the duration of a call."""

    def __init__(
        self,
        address: str,
        brightness: int,
        client_factory: Callable[[str], Any] = AsyncClient,
    ) -> None:
        self._address = address
        self._brightness = brightness
        self._client_factory = client_factory
        self._resolution: tuple[int, int] | None = None

    async def resolution(self) -> tuple[int, int]:
        """Return (width, height), reading it from the device on first use.

        Raises:
            PanelError: If the panel cannot be reached.
        """
        if self._resolution is None:
            await self._session(lambda client: _noop())
        assert self._resolution is not None
        return self._resolution

    async def show(self, image: RenderedImage) -> None:
        """Power the display on and show image.

        Raises:
            PanelError: If the panel cannot be reached or the send fails.
        """
        fd, path = tempfile.mkstemp(suffix=image.extension)
        try:
            with os.fdopen(fd, "wb") as handle:
                handle.write(image.data)

            async def send(client: Any) -> None:
                await client.set_power(True)
                await client.set_brightness(self._brightness)
                await client.send_image(path, save_slot=0)

            await self._session(send)
        finally:
            os.unlink(path)

    async def blank(self) -> None:
        """Turn the display off.

        Raises:
            PanelError: If the panel cannot be reached.
        """
        await self._session(lambda client: client.set_power(False))

    async def _session(self, action: Callable[[Any], Awaitable[None]]) -> None:
        client = self._client_factory(self._address)
        try:
            await self._timed(client.connect())
            if self._resolution is None:
                info = client.get_device_info()
                self._resolution = (int(info.width), int(info.height))
            await self._timed(action(client))
        except _BLE_ERRORS as exc:
            raise PanelError(f"panel update failed: {type(exc).__name__}") from exc
        finally:
            try:
                await self._timed(self._close(client))
            except _BLE_ERRORS as exc:
                log.warning("panel_disconnect_failed", extra={"error_type": type(exc).__name__})

    @staticmethod
    async def _close(client: Any) -> None:
        """Disconnect, including a link left half-open by a failed connect().

        pypixelcolor's AsyncClient.disconnect() is a no-op unless connect()
        fully succeeded, but the BLE link may already be up; close it through
        the session so the phone app can still connect.
        """
        if getattr(client, "_connected", True):
            await client.disconnect()
            return
        session = getattr(client, "_session", None)
        if session is not None:
            await session.disconnect()

    @staticmethod
    async def _timed(awaitable: Awaitable[T]) -> T:
        return await asyncio.wait_for(awaitable, OPERATION_TIMEOUT_SECONDS)


async def _noop() -> None:
    return None
