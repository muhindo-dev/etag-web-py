"""DB-backed distributed retrain lock.

Uses a single-row MySQL table (`python_retrain_lock`) as the authoritative
lock state so multiple gunicorn workers share consistent status.  Falls back
gracefully if the DB is unavailable — the in-memory lock in the controller
still guards within a single process.

Lock lifecycle
--------------
  idle → (try_acquire) → running → (release) → completed | failed
  running → (auto-expire after LOCK_TIMEOUT_SECONDS) → idle  [any worker]

The singleton row has id=1 and is always present after ensure_table().
"""

from __future__ import annotations

import json
import logging
import os
from datetime import datetime, timezone
from typing import Any

from sqlalchemy import text

from config.db import get_session

logger = logging.getLogger(__name__)

LOCK_TIMEOUT_SECONDS = 1800  # 30 minutes — stale lock auto-released

_DDL_CREATE = """
CREATE TABLE IF NOT EXISTS `python_retrain_lock` (
    `id`           INT          NOT NULL DEFAULT 1,
    `job_id`       VARCHAR(64)  NULL,
    `status`       VARCHAR(20)  NOT NULL DEFAULT 'idle',
    `stage`        VARCHAR(50)  NOT NULL DEFAULT 'idle',
    `progress`     INT          NOT NULL DEFAULT 0,
    `message`      TEXT         NULL,
    `source`       VARCHAR(50)  NULL,
    `worker_pid`   INT          NULL,
    `started_at`   DATETIME     NULL,
    `updated_at`   DATETIME     NULL,
    `completed_at` DATETIME     NULL,
    `error`        TEXT         NULL,
    `result_json`  TEXT         NULL,
    PRIMARY KEY (`id`)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4;
"""

_DDL_SEED = "INSERT IGNORE INTO `python_retrain_lock` (`id`, `status`) VALUES (1, 'idle');"


def _now() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M:%S")


def ensure_table() -> bool:
    """Create the lock table and seed the singleton row if needed. Returns True on success."""
    try:
        with get_session() as session:
            session.execute(text(_DDL_CREATE))
            session.execute(text(_DDL_SEED))
            session.commit()
        return True
    except Exception as exc:
        logger.warning("retrain_lock_db: could not ensure table: %s", exc)
        return False


def try_acquire(job_id: str, source: str, message: str = "") -> bool:
    """Atomically claim the lock if idle (or stale). Returns True if acquired.

    Uses SELECT FOR UPDATE to prevent concurrent acquisition across workers.
    Auto-releases stale locks older than LOCK_TIMEOUT_SECONDS.
    """
    try:
        with get_session() as session:
            # Lock the row exclusively before reading
            row = session.execute(
                text("SELECT status, started_at FROM python_retrain_lock WHERE id = 1 FOR UPDATE")
            ).mappings().first()

            if row is None:
                # Table exists but row missing — seed it
                session.execute(text(_DDL_SEED))
                row = {"status": "idle", "started_at": None}

            status = str(row.get("status") or "idle")
            started_at = row.get("started_at")

            # Allow acquisition if: idle, failed, completed, OR running but stale
            if status == "running" and started_at is not None:
                age_seconds = (datetime.now() - started_at).total_seconds() if hasattr(started_at, "total_seconds") else 0
                if hasattr(started_at, "__sub__"):
                    age_seconds = (datetime.now() - started_at).total_seconds()
                if age_seconds < LOCK_TIMEOUT_SECONDS:
                    session.rollback()
                    return False

            now = _now()
            session.execute(
                text("""
                    UPDATE python_retrain_lock SET
                        job_id = :job_id,
                        status = 'running',
                        stage = 'queued',
                        progress = 2,
                        message = :message,
                        source = :source,
                        worker_pid = :pid,
                        started_at = :now,
                        updated_at = :now,
                        completed_at = NULL,
                        error = NULL,
                        result_json = NULL
                    WHERE id = 1
                """),
                {
                    "job_id": job_id,
                    "message": message or "Job queued.",
                    "source": source,
                    "pid": os.getpid(),
                    "now": now,
                },
            )
            session.commit()
            return True
    except Exception as exc:
        logger.warning("retrain_lock_db.try_acquire failed: %s", exc)
        return False


def update_progress(
    job_id: str,
    *,
    stage: str,
    progress: int,
    message: str,
) -> None:
    """Write incremental progress to the lock row (best-effort, non-fatal)."""
    try:
        with get_session() as session:
            session.execute(
                text("""
                    UPDATE python_retrain_lock SET
                        stage = :stage,
                        progress = :progress,
                        message = :message,
                        updated_at = :now
                    WHERE id = 1 AND job_id = :job_id
                """),
                {
                    "stage": stage,
                    "progress": progress,
                    "message": message,
                    "now": _now(),
                    "job_id": job_id,
                },
            )
            session.commit()
    except Exception as exc:
        logger.debug("retrain_lock_db.update_progress non-fatal: %s", exc)


def release(
    job_id: str,
    *,
    status: str,
    result: dict[str, Any] | None = None,
    error: str | None = None,
    message: str = "",
) -> None:
    """Mark the job done (completed or failed) and release the lock row."""
    try:
        with get_session() as session:
            session.execute(
                text("""
                    UPDATE python_retrain_lock SET
                        status = :status,
                        stage = :status,
                        progress = 100,
                        message = :message,
                        completed_at = :now,
                        updated_at = :now,
                        error = :error,
                        result_json = :result_json
                    WHERE id = 1 AND job_id = :job_id
                """),
                {
                    "status": status,
                    "message": message,
                    "now": _now(),
                    "error": error,
                    "result_json": json.dumps(result, default=str) if result else None,
                    "job_id": job_id,
                },
            )
            session.commit()
    except Exception as exc:
        logger.warning("retrain_lock_db.release non-fatal: %s", exc)


def get_status() -> dict[str, Any]:
    """Return the current lock row as a dict. Returns idle sentinel if unavailable."""
    _idle: dict[str, Any] = {
        "job_id": None,
        "status": "idle",
        "stage": "idle",
        "progress": 0,
        "message": "No retrain job has run yet.",
        "source": None,
        "worker_pid": None,
        "started_at": None,
        "updated_at": None,
        "completed_at": None,
        "error": None,
        "result": None,
        "lock_source": "db",
    }
    try:
        with get_session() as session:
            row = session.execute(
                text("SELECT * FROM python_retrain_lock WHERE id = 1")
            ).mappings().first()
        if row is None:
            return _idle
        data = dict(row)
        result_json = data.pop("result_json", None)
        data["result"] = json.loads(result_json) if result_json else None
        data["id"] = None  # don't expose internal id
        data["lock_source"] = "db"
        # Stringify datetimes for JSON serialisability
        for key in ("started_at", "updated_at", "completed_at"):
            if data.get(key) and hasattr(data[key], "isoformat"):
                data[key] = data[key].isoformat()
        return data
    except Exception as exc:
        logger.warning("retrain_lock_db.get_status failed, using idle sentinel: %s", exc)
        return _idle
