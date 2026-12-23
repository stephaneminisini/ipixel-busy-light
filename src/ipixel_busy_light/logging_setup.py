"""Structured JSON-lines logging to stderr (captured by the systemd journal).

Only allow-listed fields are emitted, so event content can never leak into logs.
"""

from __future__ import annotations

import json
import logging
import sys
from datetime import datetime, timezone

ALLOWED_FIELDS = ("kind", "until", "error", "error_type", "provider")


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


def configure_logging(level: str) -> None:
    handler = logging.StreamHandler(sys.stderr)
    handler.setFormatter(JsonFormatter())
    root = logging.getLogger()
    root.handlers[:] = [handler]
    root.setLevel(level)
    # Third-party debug output (BLE packets, HTTP) is noisy and may carry payloads.
    for noisy in ("bleak", "pypixelcolor", "httpx", "httpcore", "googleapiclient"):
        logging.getLogger(noisy).setLevel(logging.WARNING)
