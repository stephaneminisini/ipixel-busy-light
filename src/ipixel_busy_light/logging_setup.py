"""Structured JSON-lines logging to stderr (captured by the systemd journal) or,
when LOG_FILE is set (Windows, no console), to a rotating file.

Only allow-listed fields are emitted, so event content can never leak into logs.
"""

from __future__ import annotations

import json
import logging
import sys
from datetime import datetime, timezone
from logging.handlers import RotatingFileHandler
from pathlib import Path

ALLOWED_FIELDS = ("kind", "until", "error", "error_type", "provider", "reason")
LOG_FILE_MAX_BYTES = 1_000_000
LOG_FILE_BACKUPS = 3


class JsonFormatter(logging.Formatter):
    def format(self, record: logging.LogRecord) -> str:
        payload: dict[str, object] = {
            "ts": datetime.fromtimestamp(record.created, timezone.utc).isoformat(),
            "level": record.levelname,
            "logger": record.name,
            "event": record.getMessage(),
        }
        for field in ALLOWED_FIELDS:
            if hasattr(record, field):
                payload[field] = str(getattr(record, field))
        return json.dumps(payload)


def configure_logging(level: str, log_file: Path | None) -> None:
    """Send JSON-lines logs to `log_file` (rotated) or, if None, to stderr.

    Raises:
        OSError: If the log file's directory cannot be created or the file
            cannot be opened.
    """
    handler: logging.Handler
    if log_file is not None:
        log_file.parent.mkdir(parents=True, exist_ok=True)
        handler = RotatingFileHandler(
            log_file, maxBytes=LOG_FILE_MAX_BYTES, backupCount=LOG_FILE_BACKUPS, encoding="utf-8"
        )
    else:
        handler = logging.StreamHandler(sys.stderr)
    handler.setFormatter(JsonFormatter())
    root = logging.getLogger()
    root.handlers[:] = [handler]
    root.setLevel(level)
    # Third-party debug output (BLE packets, HTTP) is noisy and may carry payloads.
    for noisy in ("bleak", "pypixelcolor", "httpx", "httpcore", "googleapiclient"):
        logging.getLogger(noisy).setLevel(logging.WARNING)
