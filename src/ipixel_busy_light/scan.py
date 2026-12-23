"""Find iPixel panels nearby so users can copy the address into .env."""

from __future__ import annotations

from collections.abc import Awaitable
from typing import Any, Callable

from bleak import BleakScanner

SCAN_SECONDS = 10.0
PANEL_PREFIX = "LED_BLE_"


async def find_panels(
    discover: Callable[..., Awaitable[list[Any]]] = BleakScanner.discover,
    timeout: float = SCAN_SECONDS,
) -> list[tuple[str, str]]:
    """Scan for Bluetooth LE devices and return (name, address) of iPixel panels.

    Devices without a name are skipped. Results are sorted by name.

    Raises:
        BleakError: If the Bluetooth adapter is missing, off or unusable.
    """
    devices = await discover(timeout=timeout)
    panels = [
        (device.name, device.address)
        for device in devices
        if device.name and device.name.startswith(PANEL_PREFIX)
    ]
    return sorted(panels)
