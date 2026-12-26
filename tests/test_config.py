from __future__ import annotations

import sys
from datetime import timedelta
from pathlib import Path

import pytest

from ipixel_busy_light.config import ConfigError, GoogleCalendarRef, load_config

COMMON_VARS = [
    "CALENDAR_PROVIDER",
    "PANEL_BLE_ADDRESS",
    "PANEL_BRIGHTNESS",
    "PANEL_ROTATION",
    "TIMEZONE",
    "TIME_FORMAT",
    "POLL_INTERVAL_SECONDS",
    "BUSY_MERGE_GAP_MINUTES",
    "BUSY_TEXT",
    "FOCUS_TEXT",
    "FREE_TEXT",
    "BUSY_COLOR",
    "FOCUS_COLOR",
    "FREE_COLOR",
    "MESSAGE_COLOR",
    "LOG_LEVEL",
    "ACTIVE_HOURS",
    "ACTIVE_DAYS",
]


def linux_env() -> dict[str, str]:
    """A complete, valid environment for Linux (no LOG_FILE)."""
    return {
        "CALENDAR_PROVIDER": "reclaim",
        "PANEL_BLE_ADDRESS": "AA:BB:CC:DD:EE:FF",
        "PANEL_BRIGHTNESS": "60",
        "PANEL_ROTATION": "180",
        "TIMEZONE": "America/New_York",
        "TIME_FORMAT": "12h",
        "POLL_INTERVAL_SECONDS": "60",
        "BUSY_MERGE_GAP_MINUTES": "5",
        "BUSY_TEXT": "BUSY",
        "FOCUS_TEXT": "FOCUS",
        "FREE_TEXT": "FREE",
        "BUSY_COLOR": "#FF0000",
        "FOCUS_COLOR": "#8000FF",
        "FREE_COLOR": "#00C000",
        "MESSAGE_COLOR": "#FFFFFF",
        "LOG_LEVEL": "INFO",
        "ACTIVE_HOURS": "08:00-17:00",
        "ACTIVE_DAYS": "Mon-Fri",
        "RECLAIM_API_KEY": "test-key",
        "RECLAIM_CALENDAR_IDS": "111111,222222",
    }


def base_env() -> dict[str, str]:
    """A complete, valid environment for the platform the tests run on."""
    env = linux_env()
    if sys.platform == "win32":
        env["LOG_FILE"] = "busy-light-test.log"
    return env


def google_env(tmp_path: Path) -> dict[str, str]:
    client = tmp_path / "client_secret.json"
    client.write_text("{}")
    env = base_env()
    del env["RECLAIM_API_KEY"]
    del env["RECLAIM_CALENDAR_IDS"]
    env.update(
        {
            "CALENDAR_PROVIDER": "google",
            "GOOGLE_OAUTH_CLIENT_FILE": str(client),
            "GOOGLE_TOKEN_DIR": str(tmp_path / "tokens"),
            "GOOGLE_CALENDARS": "work:primary,other:primary",
            "GOOGLE_FOCUS_TITLE_PATTERN": "(?i)^focus time$",
        }
    )
    return env


def problems_of(env: dict[str, str]) -> list[str]:
    with pytest.raises(ConfigError) as exc:
        load_config(env)
    return exc.value.problems


def problems_of_platform(env: dict[str, str], platform: str) -> list[str]:
    with pytest.raises(ConfigError) as exc:
        load_config(env, platform=platform)
    return exc.value.problems


def test_valid_reclaim_env_loads() -> None:
    cfg = load_config(base_env())
    assert cfg.provider == "reclaim"
    assert cfg.reclaim is not None
    assert cfg.reclaim.calendar_ids == (111111, 222222)
    assert cfg.reclaim.api_key == "test-key"
    assert cfg.google is None
    assert cfg.display.busy_color == (255, 0, 0)
    assert cfg.display.focus_color == (128, 0, 255)
    assert cfg.busy_merge_gap == timedelta(minutes=5)
    assert cfg.panel_address == "AA:BB:CC:DD:EE:FF"
    assert cfg.panel_brightness == 60
    assert cfg.poll_interval_seconds == 60
    assert cfg.display.timezone.key == "America/New_York"


def test_valid_google_env_loads(tmp_path: Path) -> None:
    cfg = load_config(google_env(tmp_path))
    assert cfg.provider == "google"
    assert cfg.reclaim is None
    assert cfg.google is not None
    assert cfg.google.calendars == (
        GoogleCalendarRef("work", "primary"),
        GoogleCalendarRef("other", "primary"),
    )
    assert cfg.google.focus_title_pattern.search("Focus time")


def test_empty_env_lists_every_common_variable() -> None:
    problems = problems_of({})
    text = "\n".join(problems)
    for name in COMMON_VARS:
        assert name in text


def test_reclaim_vars_not_required_for_google(tmp_path: Path) -> None:
    cfg = load_config(google_env(tmp_path))
    assert cfg.provider == "google"


def test_google_vars_not_required_for_reclaim() -> None:
    cfg = load_config(base_env())
    assert cfg.provider == "reclaim"


def test_selected_provider_vars_are_required() -> None:
    env = base_env()
    del env["RECLAIM_API_KEY"]
    del env["RECLAIM_CALENDAR_IDS"]
    text = "\n".join(problems_of(env))
    assert "RECLAIM_API_KEY" in text
    assert "RECLAIM_CALENDAR_IDS" in text


def test_invalid_values_reported_together(tmp_path: Path) -> None:
    env = base_env()
    env.update(
        {
            "PANEL_BRIGHTNESS": "abc",
            "PANEL_ROTATION": "45",
            "PANEL_BLE_ADDRESS": "nope",
            "TIMEZONE": "Mars/Base",
            "BUSY_COLOR": "red",
            "TIME_FORMAT": "am",
            "POLL_INTERVAL_SECONDS": "0",
            "BUSY_MERGE_GAP_MINUTES": "-1",
            "LOG_LEVEL": "LOUD",
            "RECLAIM_CALENDAR_IDS": "1,x",
        }
    )
    text = "\n".join(problems_of(env))
    for name in [
        "PANEL_BRIGHTNESS",
        "PANEL_ROTATION",
        "PANEL_BLE_ADDRESS",
        "TIMEZONE",
        "BUSY_COLOR",
        "TIME_FORMAT",
        "POLL_INTERVAL_SECONDS",
        "BUSY_MERGE_GAP_MINUTES",
        "LOG_LEVEL",
        "RECLAIM_CALENDAR_IDS",
    ]:
        assert name in text


def test_brightness_above_100_rejected() -> None:
    env = base_env()
    env["PANEL_BRIGHTNESS"] = "101"
    assert any("PANEL_BRIGHTNESS" in p for p in problems_of(env))


def test_unknown_provider_rejected() -> None:
    env = base_env()
    env["CALENDAR_PROVIDER"] = "outlook"
    assert any("CALENDAR_PROVIDER" in p for p in problems_of(env))


def test_invalid_google_values_reported_together(tmp_path: Path) -> None:
    env = google_env(tmp_path)
    env.update(
        {
            "GOOGLE_CALENDARS": "noseparator",
            "GOOGLE_FOCUS_TITLE_PATTERN": "(",
            "GOOGLE_OAUTH_CLIENT_FILE": str(tmp_path / "missing.json"),
        }
    )
    text = "\n".join(problems_of(env))
    for name in ["GOOGLE_CALENDARS", "GOOGLE_FOCUS_TITLE_PATTERN", "GOOGLE_OAUTH_CLIENT_FILE"]:
        assert name in text


def test_google_account_label_must_be_simple(tmp_path: Path) -> None:
    env = google_env(tmp_path)
    env["GOOGLE_CALENDARS"] = "Work Account:primary"
    assert any("GOOGLE_CALENDARS" in p for p in problems_of(env))


def test_blank_value_counts_as_missing() -> None:
    env = base_env()
    env["BUSY_TEXT"] = "  "
    assert any("BUSY_TEXT" in p for p in problems_of(env))


def test_error_messages_never_echo_secret() -> None:
    env = base_env()
    env["RECLAIM_API_KEY"] = "sekrit"
    env["PANEL_BRIGHTNESS"] = "abc"
    with pytest.raises(ConfigError) as exc:
        load_config(env)
    assert "sekrit" not in str(exc.value)


def test_config_error_str_lists_one_problem_per_line() -> None:
    with pytest.raises(ConfigError) as exc:
        load_config({})
    assert str(exc.value).count("\n") == len(exc.value.problems) - 1


@pytest.mark.parametrize("text", ["Занят", "空き", "OK ✓"])
def test_text_outside_latin1_rejected(text: str) -> None:
    env = base_env()
    env["FREE_TEXT"] = text
    assert any("FREE_TEXT" in p for p in problems_of(env))


def test_active_hours_loaded() -> None:
    cfg = load_config(linux_env(), platform="linux")
    assert (cfg.active_hours.start_minute, cfg.active_hours.end_minute) == (480, 1020)
    assert cfg.active_hours.days == frozenset(range(5))


def test_invalid_hours_and_days_reported_together() -> None:
    env = base_env() | {"ACTIVE_HOURS": "17:00-08:00", "ACTIVE_DAYS": "Funday"}
    text = "\n".join(problems_of(env))
    assert "ACTIVE_HOURS" in text and "ACTIVE_DAYS" in text
    assert "17:00-08:00" not in text and "Funday" not in text


def test_log_file_required_on_windows() -> None:
    assert any("LOG_FILE" in p for p in problems_of_platform(linux_env(), "win32"))


def test_log_file_loaded_on_windows(tmp_path: Path) -> None:
    cfg = load_config(linux_env() | {"LOG_FILE": str(tmp_path / "x.log")}, platform="win32")
    assert cfg.log_file == tmp_path / "x.log"


def test_log_file_rejected_on_linux(tmp_path: Path) -> None:
    problems = problems_of_platform(linux_env() | {"LOG_FILE": str(tmp_path / "x.log")}, "linux")
    assert any("LOG_FILE" in p and "Windows" in p for p in problems)


def test_log_file_absent_on_linux_is_none() -> None:
    assert load_config(linux_env(), platform="linux").log_file is None


@pytest.mark.parametrize("value", ["0", "90", "180", "270"])
def test_rotation_accepted(value: str) -> None:
    env = base_env()
    env["PANEL_ROTATION"] = value
    assert load_config(env).display.rotation == int(value)


@pytest.mark.parametrize("value", ["45", "360", "-90", "+90", "090", "upside"])
def test_rotation_rejects_near_misses(value: str) -> None:
    env = base_env()
    env["PANEL_ROTATION"] = value
    assert any("PANEL_ROTATION" in p for p in problems_of(env))


def test_message_color_loaded() -> None:
    assert load_config(linux_env(), platform="linux").display.message_color == (255, 255, 255)
