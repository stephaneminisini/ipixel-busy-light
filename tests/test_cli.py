from __future__ import annotations

import asyncio
import signal
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any

import pytest
from bleak.exc import BleakError

from ipixel_busy_light import cli
from ipixel_busy_light.config import Config
from ipixel_busy_light.override import (
    COLOR_NAMES,
    OVERRIDE_FILE,
    PANEL_FILE,
    Override,
    read_override,
    write_override,
    write_panel_size,
)
from ipixel_busy_light.status import CalendarEvent

from .test_config import base_env


def always_env() -> dict[str, str]:
    """base_env, but active around the clock so results never depend on the wall clock."""
    return base_env() | {"ACTIVE_HOURS": "00:00-24:00", "ACTIVE_DAYS": "Mon-Sun"}


@pytest.fixture(autouse=True)
def isolated_env(monkeypatch: pytest.MonkeyPatch, tmp_path: Any) -> None:
    monkeypatch.chdir(tmp_path)  # no .env in cwd
    for name in list(base_env()) + ["GOOGLE_CALENDARS", "GOOGLE_OAUTH_CLIENT_FILE"]:
        monkeypatch.delenv(name, raising=False)


def test_cli_config_error_exits_2_and_lists_problems(capsys: pytest.CaptureFixture[str]) -> None:
    assert cli.main(["status"]) == 2
    err = capsys.readouterr().err
    assert "CALENDAR_PROVIDER" in err and "PANEL_BLE_ADDRESS" in err


def test_cli_reads_dotenv_from_working_directory(
    tmp_path: Any, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    (tmp_path / ".env").write_text("\n".join(f"{k}={v}" for k, v in always_env().items()))

    class Empty:
        async def fetch_events(self, start: datetime, end: datetime) -> list[CalendarEvent]:
            return []

    monkeypatch.setattr(cli, "make_provider", lambda cfg: Empty())
    assert cli.main(["status"]) == 0
    assert capsys.readouterr().out.strip() == "free"


def test_cli_status_prints_kind(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    for key, value in always_env().items():
        monkeypatch.setenv(key, value)

    class Empty:
        async def fetch_events(self, start: datetime, end: datetime) -> list[CalendarEvent]:
            return []

    seen: list[Config] = []

    def fake_make_provider(cfg: Config) -> Empty:
        seen.append(cfg)
        return Empty()

    monkeypatch.setattr(cli, "make_provider", fake_make_provider)
    assert cli.main(["status"]) == 0
    assert capsys.readouterr().out.strip() == "free"
    assert seen[0].provider == "reclaim"


def test_google_login_rejects_unknown_account(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Any, capsys: pytest.CaptureFixture[str]
) -> None:
    from .test_config import google_env

    for key, value in google_env(tmp_path).items():
        monkeypatch.setenv(key, value)
    assert cli.main(["google-login", "nope"]) == 2
    assert "nope" in capsys.readouterr().err


def test_google_login_requires_google_provider(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    for key, value in base_env().items():
        monkeypatch.setenv(key, value)
    assert cli.main(["google-login", "work"]) == 2
    assert "google" in capsys.readouterr().err


def test_cli_status_prints_off_outside_hours(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    for key, value in (base_env() | {"ACTIVE_HOURS": "00:00-00:01", "ACTIVE_DAYS": "Mon"}).items():
        monkeypatch.setenv(key, value)
    monkeypatch.setattr(cli, "_now", lambda: datetime(2026, 12, 23, 15, 0, tzinfo=timezone.utc))
    monkeypatch.setattr(cli, "make_provider", lambda cfg: pytest.fail("calendar called"))
    assert cli.main(["status"]) == 0
    assert capsys.readouterr().out.strip() == "off"


def test_scan_prints_panels_without_env(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    async def fake() -> list[tuple[str, str]]:
        return [("LED_BLE_1", "AA:BB:CC:DD:EE:FF")]

    monkeypatch.setattr(cli, "find_panels", fake)
    assert cli.main(["scan"]) == 0  # no .env, no config errors
    out = capsys.readouterr().out
    assert "LED_BLE_1" in out and "AA:BB:CC:DD:EE:FF" in out


def test_scan_with_no_panels_exits_1_with_hint(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    async def fake() -> list[tuple[str, str]]:
        return []

    monkeypatch.setattr(cli, "find_panels", fake)
    assert cli.main(["scan"]) == 1
    assert "No panel found" in capsys.readouterr().err


def test_scan_bluetooth_error_exits_1(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    async def fake() -> list[tuple[str, str]]:
        raise BleakError("adapter off")

    monkeypatch.setattr(cli, "find_panels", fake)
    assert cli.main(["scan"]) == 1
    assert "Bluetooth" in capsys.readouterr().err


def test_stop_handlers_fall_back_to_signal_module_on_windows() -> None:
    class NoSignals:
        def add_signal_handler(self, *args: Any) -> None:
            raise NotImplementedError

        def call_soon_threadsafe(self, fn: Any) -> None:
            fn()

    registered: dict[Any, Any] = {}
    stop = asyncio.Event()
    cli._install_stop_handlers(
        NoSignals(),  # type: ignore[arg-type]
        stop,
        register=lambda sig, handler: registered.setdefault(sig, handler),
    )
    assert signal.SIGINT in registered
    registered[signal.SIGINT](signal.SIGINT, None)
    assert stop.is_set()


def test_stop_handlers_use_loop_when_supported() -> None:
    calls: list[Any] = []

    class Loop:
        def add_signal_handler(self, sig: Any, callback: Any) -> None:
            calls.append(sig)

    cli._install_stop_handlers(
        Loop(),  # type: ignore[arg-type]
        asyncio.Event(),
        register=lambda *args: pytest.fail("fallback used"),
    )
    assert set(calls) == {signal.SIGTERM, signal.SIGINT}


def test_unusable_log_file_exits_2_with_clean_error(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    for key, value in always_env().items():
        monkeypatch.setenv(key, value)

    def broken(level: str, log_file: Any) -> None:
        raise PermissionError("access denied")

    monkeypatch.setattr(cli, "configure_logging", broken)
    assert cli.main(["status"]) == 2
    err = capsys.readouterr().err
    assert "LOG_FILE" in err and "Traceback" not in err


NOW = datetime(2026, 12, 23, 15, 0, tzinfo=timezone.utc)  # Wednesday 10:00 in New York
OFFICE = {"ACTIVE_HOURS": "08:00-17:00", "ACTIVE_DAYS": "Mon-Fri"}


def set_env(monkeypatch: pytest.MonkeyPatch, **overrides: str) -> None:
    for key, value in (always_env() | overrides).items():
        monkeypatch.setenv(key, value)


@pytest.fixture
def ready(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> Path:
    """Valid settings, a fixed clock and a known panel size. Returns the override file."""
    set_env(monkeypatch)
    monkeypatch.setattr(cli, "_now", lambda: NOW)
    write_panel_size(tmp_path / PANEL_FILE, 64, 16)
    return tmp_path / OVERRIDE_FILE


def test_say_writes_override_and_confirms(ready: Path, capsys: pytest.CaptureFixture[str]) -> None:
    assert cli.main(["say", "Back at 2", "--for", "30m"]) == 0
    end = NOW + timedelta(minutes=30)
    assert read_override(ready) == Override("message", "Back at 2", (255, 255, 255), end, end, NOW)
    assert capsys.readouterr().out.strip() == 'showing "Back at 2" until 10:30'


def test_say_until(ready: Path, capsys: pytest.CaptureFixture[str]) -> None:
    assert cli.main(["say", "Back at 2", "--until", "14:00"]) == 0
    override = read_override(ready)
    assert override is not None
    assert override.shown_until == override.expires == NOW + timedelta(hours=4)
    assert "until 2:00" in capsys.readouterr().out


@pytest.mark.parametrize(
    "value,rgb", [("orange", COLOR_NAMES["orange"]), ("#010203", (1, 2, 3)), ("010203", (1, 2, 3))]
)
def test_say_color_option(ready: Path, value: str, rgb: tuple[int, int, int]) -> None:
    assert cli.main(["say", "Hi", "--color", value]) == 0
    override = read_override(ready)
    assert override is not None and override.color == rgb


def test_say_without_end_on_always_on_hours_lasts_until_cleared(
    ready: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    assert cli.main(["say", "Hi"]) == 0
    override = read_override(ready)
    assert override is not None and override.expires is None and override.shown_until is None
    assert capsys.readouterr().out.strip() == 'showing "Hi" until you run clear'


def test_say_without_panel_size_exits_2(
    ready: Path, tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    (tmp_path / PANEL_FILE).unlink()
    assert cli.main(["say", "Hi"]) == 2
    assert "start the service once" in capsys.readouterr().err
    assert not ready.exists()


@pytest.mark.parametrize(
    "text,hint",
    [
        ("Back at 2 - in the garden, knock loudly", "too long"),
        ("Back \u2615", "Latin-1"),
        ("two\nlines", "Latin-1"),
        ("", "empty"),
        ("   ", "empty"),
    ],
)
def test_say_rejects_bad_text(
    ready: Path, capsys: pytest.CaptureFixture[str], text: str, hint: str
) -> None:
    assert cli.main(["say", text]) == 2
    assert hint in capsys.readouterr().err
    assert not ready.exists()


def test_say_rejects_bad_color(ready: Path, capsys: pytest.CaptureFixture[str]) -> None:
    assert cli.main(["say", "Hi", "--color", "mauve"]) == 2
    err = capsys.readouterr().err
    assert "--color" in err and "orange" in err
    assert not ready.exists()


@pytest.mark.parametrize("command", [["say", "Hi"], ["busy"]])
@pytest.mark.parametrize(
    "args,hint",
    [
        (["--until", "25:00"], "--until"),
        (["--until", "2pm"], "--until"),
        (["--until", "09:00"], "--until"),
        (["--for", "0m"], "--for"),
        (["--for", "5x"], "--for"),
    ],
)
def test_bad_times_exit_2_and_write_nothing(
    ready: Path, capsys: pytest.CaptureFixture[str], command: list[str], args: list[str], hint: str
) -> None:
    assert cli.main(command + args) == 2
    assert hint in capsys.readouterr().err
    assert not ready.exists()


def test_for_and_until_are_mutually_exclusive(ready: Path) -> None:
    with pytest.raises(SystemExit) as exit_info:
        cli.main(["busy", "--for", "1h", "--until", "14:00"])
    assert exit_info.value.code == 2
    assert not ready.exists()


def test_bad_input_keeps_the_current_override(ready: Path) -> None:
    assert cli.main(["say", "Hi"]) == 0
    before = ready.read_bytes()
    assert cli.main(["say", "Hi", "--for", "5x"]) == 2
    assert ready.read_bytes() == before


def test_busy_needs_no_panel_size(ready: Path, tmp_path: Path) -> None:
    (tmp_path / PANEL_FILE).unlink()
    assert cli.main(["busy"]) == 0
    override = read_override(ready)
    assert override == Override("busy", "", (255, 0, 0), None, None, NOW)


@pytest.mark.parametrize(
    "now,args,expected",
    [
        (NOW, [], "until the end of active hours (5:00)"),
        (NOW, ["--for", "1h"], "until 11:00"),
        (
            NOW,
            ["--until", "19:00"],
            "until the end of active hours (5:00), which comes before 7:00",
        ),
        (NOW + timedelta(hours=8), [], "until the start of active hours (Thu 8:00)"),
        (NOW + timedelta(days=2, hours=8), [], "until the start of active hours (Mon 8:00)"),
    ],
)
def test_busy_names_the_end_that_applies(
    ready: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
    now: datetime,
    args: list[str],
    expected: str,
) -> None:
    set_env(monkeypatch, **OFFICE)
    monkeypatch.setattr(cli, "_now", lambda: now)
    assert cli.main(["busy", *args]) == 0
    assert capsys.readouterr().out.strip() == f"showing BUSY {expected}"


def test_clear_removes_override(ready: Path, capsys: pytest.CaptureFixture[str]) -> None:
    assert cli.main(["busy"]) == 0
    capsys.readouterr()
    assert cli.main(["clear"]) == 0
    assert "back to the calendar" in capsys.readouterr().out
    assert not ready.exists()
    assert cli.main(["clear"]) == 0
    assert "no override" in capsys.readouterr().out


def test_unwritable_override_exits_1_with_clean_error(
    ready: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    def locked(*args: Any) -> None:
        raise PermissionError("in use")

    monkeypatch.setattr(cli, "write_override", locked)
    monkeypatch.setattr(cli, "clear_override", locked)
    assert cli.main(["busy"]) == 1
    assert cli.main(["clear"]) == 1
    assert OVERRIDE_FILE in capsys.readouterr().err


@pytest.mark.parametrize(
    "command,expected",
    [
        (["say", "Back at 2", "--until", "14:00"], 'message "Back at 2" until 2:00'),
        (["say", "Hi"], 'message "Hi"'),
        (["busy", "--until", "14:00"], "busy (override) until 2:00"),
        (["busy"], "busy (override)"),
    ],
)
def test_status_shows_override(
    ready: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
    command: list[str],
    expected: str,
) -> None:
    monkeypatch.setattr(cli, "make_provider", lambda cfg: pytest.fail("calendar called"))
    assert cli.main(command) == 0
    capsys.readouterr()
    assert cli.main(["status"]) == 0
    assert capsys.readouterr().out.strip() == expected


@pytest.mark.parametrize("state", ["expired", "malformed"])
def test_status_ignores_expired_or_malformed_override(
    ready: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str], state: str
) -> None:
    if state == "expired":
        write_override(ready, Override("busy", "", (255, 0, 0), NOW, NOW, NOW))
    else:
        ready.write_text("{")

    class Empty:
        async def fetch_events(self, start: datetime, end: datetime) -> list[CalendarEvent]:
            return []

    monkeypatch.setattr(cli, "make_provider", lambda cfg: Empty())
    assert cli.main(["status"]) == 0
    assert capsys.readouterr().out.strip() == "free"
