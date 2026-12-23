"""Blank the panel before the host suspends, via a logind delay inhibitor."""

from __future__ import annotations

import asyncio
import logging
import os
from collections.abc import Awaitable
from typing import Any, Callable

from dbus_fast import BusType
from dbus_fast.aio import MessageBus
from dbus_fast.errors import DBusError

LOGIN1 = "org.freedesktop.login1"
LOGIN1_PATH = "/org/freedesktop/login1"
MANAGER = "org.freedesktop.login1.Manager"

log = logging.getLogger(__name__)


class SleepUnavailable(Exception):
    """Raised when logind cannot be reached, so suspend blanking is unavailable."""


class SleepWatcher:
    """Calls on_suspend before sleep (holding sleep until it returns) and on_resume after."""

    def __init__(
        self,
        on_suspend: Callable[[], Awaitable[None]],
        on_resume: Callable[[], Awaitable[None]],
    ) -> None:
        self._on_suspend = on_suspend
        self._on_resume = on_resume
        self._bus: MessageBus | None = None
        self._manager: Any = None
        self._fd: int | None = None
        self._tasks: set[asyncio.Task[None]] = set()

    async def start(self) -> None:
        """Connect to logind and take the inhibitor lock.

        Raises:
            SleepUnavailable: If the system bus or logind is unavailable.
        """
        try:
            bus = MessageBus(bus_type=BusType.SYSTEM, negotiate_unix_fd=True)
            self._bus = await bus.connect()
            introspection = await self._bus.introspect(LOGIN1, LOGIN1_PATH)
            proxy = self._bus.get_proxy_object(LOGIN1, LOGIN1_PATH, introspection)
            self._manager = proxy.get_interface(MANAGER)
            self._manager.on_prepare_for_sleep(self._signal)
            await self._inhibit()
        except (DBusError, OSError, EOFError) as exc:
            raise SleepUnavailable(type(exc).__name__) from exc

    async def stop(self) -> None:
        self._release()
        if self._bus is not None:
            self._bus.disconnect()
            self._bus = None

    async def _inhibit(self) -> None:
        if self._fd is not None:
            return
        self._fd = await self._manager.call_inhibit(
            "sleep", "ipixel-status-sign", "Blank the status panel before sleep", "delay"
        )

    def _release(self) -> None:
        if self._fd is not None:
            os.close(self._fd)
            self._fd = None

    def _signal(self, going_to_sleep: bool) -> None:
        task = asyncio.get_running_loop().create_task(self._handle(going_to_sleep))
        self._tasks.add(task)
        task.add_done_callback(self._tasks.discard)

    async def _handle(self, going_to_sleep: bool) -> None:
        if going_to_sleep:
            # Release only the lock held now; resume may take a new one meanwhile.
            fd, self._fd = self._fd, None
            try:
                await self._on_suspend()
            finally:
                if fd is not None:
                    os.close(fd)
            return
        try:
            await self._inhibit()
        except (DBusError, OSError) as exc:
            log.warning("sleep_inhibit_failed", extra={"error_type": type(exc).__name__})
        await self._on_resume()
