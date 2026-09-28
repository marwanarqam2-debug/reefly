"""Structured operational logging, off unless asked for.

The audit table is the record of what changed; this is the
record of the process doing it. Logging is stdlib ``logging``
with a JSON-lines formatter, configured from ``REEFLY_LOG``
(``debug``, ``info``, ``warning``, ``error``; unset or ``off``
means silent, so normal CLI output is never polluted). Records
go to stderr, keeping stdout for answers and ``--json`` payloads.

What is logged: every committed mutation (actor, action, entity)
at info, every refused mutation (typed error code) at warning,
and CLI failures with their exit code. Secrets never appear:
PINs are not arguments, not logged, and audit details already
exclude credential material.
"""

from __future__ import annotations

import json
import logging
import os
import sys
from datetime import datetime, timezone

LOGGER_NAME = "reefly"
_LEVELS = {
    "debug": logging.DEBUG,
    "info": logging.INFO,
    "warning": logging.WARNING,
    "error": logging.ERROR,
}
_configured = False


class JsonFormatter(logging.Formatter):
    """One JSON object per record, stable keys for log tooling."""

    def format(self, record: logging.LogRecord) -> str:
        payload: dict[str, object] = {
            "time": datetime.fromtimestamp(record.created, tz=timezone.utc).isoformat(),
            "level": record.levelname.lower(),
            "logger": record.name,
            "message": record.getMessage(),
        }
        fields = getattr(record, "fields", None)
        if isinstance(fields, dict):
            payload.update(fields)
        return json.dumps(payload, sort_keys=True)


def configure_logging(level_name: str | None = None) -> logging.Logger:
    """Configure the reefly logger from ``REEFLY_LOG`` once."""
    global _configured
    logger = logging.getLogger(LOGGER_NAME)
    if _configured:
        return logger
    _configured = True
    name = (level_name or os.environ.get("REEFLY_LOG") or "").strip().lower()
    level = _LEVELS.get(name)
    if level is None:
        logger.addHandler(logging.NullHandler())
        logger.setLevel(logging.CRITICAL + 1)
        return logger
    handler = logging.StreamHandler(sys.stderr)
    handler.setFormatter(JsonFormatter())
    logger.addHandler(handler)
    logger.setLevel(level)
    logger.propagate = False
    return logger


def get_logger() -> logging.Logger:
    return configure_logging()


def log_event(level: int, message: str, **fields: object) -> None:
    """Emit one structured event if logging is enabled."""
    logger = get_logger()
    if logger.isEnabledFor(level):
        logger.log(level, message, extra={"fields": fields})
