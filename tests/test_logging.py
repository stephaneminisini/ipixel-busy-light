from __future__ import annotations

import json
import logging
from collections.abc import Iterator
from logging.handlers import RotatingFileHandler
from pathlib import Path

import pytest

from ipixel_busy_light.logging_setup import configure_logging


@pytest.fixture(autouse=True)
def restore_root_logger() -> Iterator[None]:
    root = logging.getLogger()
    handlers, level = root.handlers[:], root.level
    yield
    for handler in root.handlers:
        if handler not in handlers:
            handler.close()
    root.handlers[:] = handlers
    root.setLevel(level)


def test_log_file_receives_json_lines(tmp_path: Path) -> None:
    path = tmp_path / "logs" / "busy.log"  # parent does not exist yet
    configure_logging("INFO", path)
    logging.getLogger("x").info("status_sent", extra={"kind": "free"})
    for handler in logging.getLogger().handlers:
        handler.flush()
    line = json.loads(path.read_text().splitlines()[-1])
    assert line["event"] == "status_sent" and line["kind"] == "free"


def test_log_file_is_rotating(tmp_path: Path) -> None:
    configure_logging("INFO", tmp_path / "busy.log")
    (handler,) = logging.getLogger().handlers
    assert isinstance(handler, RotatingFileHandler)
    assert (handler.maxBytes, handler.backupCount) == (1_000_000, 3)


def test_no_log_file_logs_to_stderr() -> None:
    configure_logging("INFO", None)
    (handler,) = logging.getLogger().handlers
    assert isinstance(handler, logging.StreamHandler)
    assert not isinstance(handler, logging.FileHandler)
