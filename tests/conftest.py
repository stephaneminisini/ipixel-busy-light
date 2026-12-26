from __future__ import annotations

from datetime import timedelta
from zoneinfo import ZoneInfo

import pytest

from ipixel_busy_light.config import Config, DisplayConfig, ReclaimConfig
from ipixel_busy_light.hours import ActiveHours


@pytest.fixture
def cfg() -> Config:
    display = DisplayConfig(
        busy_text="BUSY",
        focus_text="FOCUS",
        free_text="FREE",
        busy_color=(255, 0, 0),
        focus_color=(128, 0, 255),
        free_color=(0, 192, 0),
        message_color=(255, 255, 255),
        time_format="12h",
        timezone=ZoneInfo("America/New_York"),
        rotation=0,
    )
    return Config(
        provider="reclaim",
        panel_address="AA:BB:CC:DD:EE:FF",
        panel_brightness=60,
        poll_interval_seconds=15,
        busy_merge_gap=timedelta(minutes=5),
        log_level="INFO",
        active_hours=ActiveHours(0, 1440, frozenset(range(7))),
        log_file=None,
        display=display,
        reclaim=ReclaimConfig(api_key="test-key", calendar_ids=(111111,)),
        google=None,
    )
