from __future__ import annotations

from datetime import datetime
from typing import Any

import pytest

from ipixel_status_sign import cli
from ipixel_status_sign.config import Config
from ipixel_status_sign.status import CalendarEvent

from .test_config import base_env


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
    (tmp_path / ".env").write_text("\n".join(f"{k}={v}" for k, v in base_env().items()))

    class Empty:
        async def fetch_events(self, start: datetime, end: datetime) -> list[CalendarEvent]:
            return []

    monkeypatch.setattr(cli, "make_provider", lambda cfg: Empty())
    assert cli.main(["status"]) == 0
    assert capsys.readouterr().out.strip() == "free"


def test_cli_status_prints_kind(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    for key, value in base_env().items():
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
