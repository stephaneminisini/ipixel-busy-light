from __future__ import annotations

from typing import Any

from ipixel_busy_light.scan import find_panels


class Dev:
    def __init__(self, name: str | None, address: str) -> None:
        self.name, self.address = name, address


async def test_find_panels_filters_and_sorts() -> None:
    async def discover(timeout: float) -> list[Any]:
        return [Dev("LED_BLE_2", "B"), Dev(None, "N"), Dev("Phone", "P"), Dev("LED_BLE_1", "A")]

    assert await find_panels(discover) == [("LED_BLE_1", "A"), ("LED_BLE_2", "B")]


async def test_find_panels_passes_timeout() -> None:
    seen: list[float] = []

    async def discover(timeout: float) -> list[Any]:
        seen.append(timeout)
        return []

    await find_panels(discover, timeout=3.0)
    assert seen == [3.0]
