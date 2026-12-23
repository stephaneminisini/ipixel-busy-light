from __future__ import annotations

import asyncio
import signal
from datetime import datetime, timezone
from typing import Any

import pytest
from bleak.exc import BleakError

from ipixel_busy_light import cli
from ipixel_busy_light.config import Config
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
