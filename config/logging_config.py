"""Structured logging configuration for U-LITS Python analytics platform.

Provides:
- JSON formatter for production, human-readable for development
- In-memory circular buffer for the /api/logs/recent admin endpoint
- RequestContextFilter that injects request_id from Flask's g into records
- configure_logging() — call once at app startup

Usage
-----
    from config.logging_config import configure_logging
    configure_logging(debug=True)   # development (colorized text)
    configure_logging(debug=False)  # production (JSON lines)
"""
from __future__ import annotations

import collections
import json
import logging
import threading
import time
from datetime import datetime, timezone
from typing import Any

_MEMORY_BUFFER_SIZE = 500
_memory_buffer: collections.deque[dict] = collections.deque(maxlen=_MEMORY_BUFFER_SIZE)
_buffer_lock = threading.Lock()


class _JsonFormatter(logging.Formatter):
    """Emit one JSON object per log record."""

    def format(self, record: logging.LogRecord) -> str:
        payload: dict[str, Any] = {
            "ts": datetime.fromtimestamp(record.created, tz=timezone.utc).isoformat(timespec="milliseconds"),
            "level": record.levelname,
            "logger": record.name,
            "message": record.getMessage(),
        }
        for key in ("request_id", "farm_id", "model_version"):
            val = getattr(record, key, None)
            if val is not None:
                payload[key] = val
        if record.exc_info:
            payload["exc"] = self.formatException(record.exc_info)
        return json.dumps(payload, default=str)


class _HumanFormatter(logging.Formatter):
    """Human-readable formatter with optional colour."""

    _LEVEL_COLOURS = {
        "DEBUG":    "\033[36m",
        "INFO":     "\033[32m",
        "WARNING":  "\033[33m",
        "ERROR":    "\033[31m",
        "CRITICAL": "\033[35m",
    }
    _RESET = "\033[0m"

    def format(self, record: logging.LogRecord) -> str:
        colour = self._LEVEL_COLOURS.get(record.levelname, "")
        ts = datetime.fromtimestamp(record.created, tz=timezone.utc).strftime("%H:%M:%S")
        rid = getattr(record, "request_id", None)
        prefix = f"[{rid[:8]}] " if rid else ""
        base = f"{colour}{ts} {record.levelname:<8}{self._RESET} {prefix}{record.name}: {record.getMessage()}"
        if record.exc_info:
            base += "\n" + self.formatException(record.exc_info)
        return base


class MemoryLogHandler(logging.Handler):
    """Stores recent log records in a thread-safe deque for the admin endpoint."""

    def emit(self, record: logging.LogRecord) -> None:
        entry = {
            "ts": datetime.fromtimestamp(record.created, tz=timezone.utc).isoformat(timespec="milliseconds"),
            "level": record.levelname,
            "logger": record.name,
            "message": record.getMessage(),
        }
        for key in ("request_id", "farm_id", "model_version"):
            val = getattr(record, key, None)
            if val is not None:
                entry[key] = val
        if record.exc_info:
            entry["exc"] = self.format(record)
        with _buffer_lock:
            _memory_buffer.append(entry)


class RequestContextFilter(logging.Filter):
    """Inject Flask request context fields (request_id, farm_id) into records.

    Works transparently outside of a Flask request context — fields are simply
    omitted when no active request exists.
    """

    def filter(self, record: logging.LogRecord) -> bool:
        try:
            from flask import g, has_request_context
            if has_request_context():
                if not hasattr(record, "request_id"):
                    record.request_id = getattr(g, "request_id", None)
                if not hasattr(record, "farm_id"):
                    record.farm_id = getattr(g, "farm_id", None)
        except Exception:
            pass
        return True


def configure_logging(debug: bool = True, level: int = logging.INFO) -> None:
    """Configure the root logger.

    debug=True  → human-readable colourised output (development)
    debug=False → JSON lines output (production)

    Call once at application startup before any logging occurs.
    """
    root = logging.getLogger()
    if root.handlers:
        return  # already configured

    root.setLevel(level)

    formatter: logging.Formatter = _HumanFormatter() if debug else _JsonFormatter()
    ctx_filter = RequestContextFilter()

    stream_handler = logging.StreamHandler()
    stream_handler.setFormatter(formatter)
    stream_handler.addFilter(ctx_filter)
    root.addHandler(stream_handler)

    mem_handler = MemoryLogHandler()
    mem_handler.setFormatter(_JsonFormatter())
    mem_handler.addFilter(ctx_filter)
    root.addHandler(mem_handler)

    # Silence noisy third-party loggers
    for noisy in ("urllib3", "sqlalchemy.engine", "werkzeug", "prophet"):
        logging.getLogger(noisy).setLevel(logging.WARNING)


def get_recent_logs(level: str | None = None, limit: int = 100) -> list[dict]:
    """Return the most recent in-memory log entries, newest first.

    Parameters
    ----------
    level : optional filter — e.g. "ERROR", "WARNING"
    limit : max entries to return (capped at buffer size)
    """
    with _buffer_lock:
        entries = list(_memory_buffer)

    entries.reverse()  # newest first

    if level:
        level_upper = level.upper()
        level_priority = {"DEBUG": 0, "INFO": 1, "WARNING": 2, "ERROR": 3, "CRITICAL": 4}
        min_priority = level_priority.get(level_upper, 0)
        entries = [e for e in entries if level_priority.get(e.get("level", ""), 0) >= min_priority]

    return entries[: max(1, min(limit, _MEMORY_BUFFER_SIZE))]
