"""Background task infrastructure for U-LITS Analytics API.

Current implementation uses daemon threads (stdlib ``threading``), which is
production-safe for a single-gunicorn-worker deployment.  The public interface
mirrors Huey's task API so that swapping to a real Huey consumer requires only
changing the backend here — callers stay unchanged.

Huey upgrade path (when needed)
--------------------------------
1. ``pip install huey[redis]``
2. Replace the ``_submit`` helper below with Huey task decorators.
3. Start a separate consumer:
       python -m huey.bin.huey_consumer api.tasks.huey
4. Set ``HUEY_RESULT_STORE = RedisResultStore`` in env / settings.

Until that upgrade, this module provides:
- ``submit_retrain(source)``            → background thread, returns job_id
- ``get_job(job_id)``                   → current status dict
- ``list_recent_jobs(limit)``           → history from DB
- Persistent job history in DB table ``retrain_job_history``

Why threads work here
---------------------
- Training is CPU-bound in numpy/sklearn.  GIL is released during most numpy
  ops, so other Flask threads (serving HTTP) continue normally.
- A single-worker gunicorn setup is the realistic deployment for this project.
- The DB lock (``python_retrain_lock``) is the authoritative mutex across any
  future multi-worker scenario.
"""
from __future__ import annotations

import json
import logging
import threading
import uuid
from datetime import datetime, timezone
from typing import Any, Callable, Optional

logger = logging.getLogger(__name__)


# ── Job history DB ────────────────────────────────────────────────────────────

_HISTORY_DDL = """
CREATE TABLE IF NOT EXISTS retrain_job_history (
    id          INTEGER PRIMARY KEY AUTOINCREMENT,
    job_id      VARCHAR(64) NOT NULL UNIQUE,
    source      VARCHAR(50) NOT NULL DEFAULT 'manual',
    status      VARCHAR(20) NOT NULL DEFAULT 'queued',
    started_at  TEXT NOT NULL,
    completed_at TEXT,
    duration_seconds REAL,
    result_json TEXT,
    error       TEXT
)
"""

_HISTORY_IDX = """
CREATE INDEX IF NOT EXISTS idx_retrain_history_started
    ON retrain_job_history (started_at DESC)
"""


def _get_conn():
    from config.db import get_connection
    return get_connection()


def _ensure_history_table() -> None:
    try:
        with _get_conn() as conn:
            conn.execute(_HISTORY_DDL)
            conn.execute(_HISTORY_IDX)
    except Exception as exc:
        logger.debug("retrain_job_history table ensure failed: %s", exc)


def _history_insert(job_id: str, source: str, started_at: str) -> None:
    try:
        _ensure_history_table()
        with _get_conn() as conn:
            conn.execute(
                "INSERT OR IGNORE INTO retrain_job_history "
                "(job_id, source, status, started_at) VALUES (?, ?, 'running', ?)",
                (job_id, source, started_at),
            )
    except Exception as exc:
        logger.debug("history insert failed: %s", exc)


def _history_complete(
    job_id: str,
    status: str,
    completed_at: str,
    duration: float,
    result: Optional[dict],
    error: Optional[str],
) -> None:
    try:
        with _get_conn() as conn:
            conn.execute(
                """UPDATE retrain_job_history SET
                    status = ?, completed_at = ?, duration_seconds = ?,
                    result_json = ?, error = ?
                WHERE job_id = ?""",
                (
                    status, completed_at, round(duration, 2),
                    json.dumps(result, default=str) if result else None,
                    error,
                    job_id,
                ),
            )
    except Exception as exc:
        logger.debug("history complete failed: %s", exc)


def list_recent_jobs(limit: int = 20) -> list[dict]:
    """Return the last `limit` retrain jobs from history, newest first."""
    try:
        _ensure_history_table()
        with _get_conn() as conn:
            rows = conn.execute(
                """SELECT job_id, source, status, started_at, completed_at,
                          duration_seconds, error, result_json
                   FROM retrain_job_history
                   ORDER BY started_at DESC LIMIT ?""",
                (limit,),
            ).fetchall()
        cols = ["job_id", "source", "status", "started_at", "completed_at",
                "duration_seconds", "error", "result_json"]
        result = []
        for row in rows:
            d = dict(zip(cols, row))
            rj = d.pop("result_json", None)
            d["result"] = json.loads(rj) if rj else None
            result.append(d)
        return result
    except Exception as exc:
        logger.warning("list_recent_jobs failed: %s", exc)
        return []


# ── In-process job registry ───────────────────────────────────────────────────
# Tracks jobs started in this process so get_job() works without a DB round-trip.

_JOBS: dict[str, dict] = {}
_JOBS_LOCK = threading.Lock()


def _register(job_id: str, source: str, started_at: str) -> None:
    with _JOBS_LOCK:
        _JOBS[job_id] = {
            "job_id": job_id,
            "source": source,
            "status": "running",
            "started_at": started_at,
            "completed_at": None,
            "duration_seconds": None,
            "result": None,
            "error": None,
        }


def _finish(job_id: str, status: str, completed_at: str, duration: float,
            result: Optional[dict], error: Optional[str]) -> None:
    with _JOBS_LOCK:
        if job_id in _JOBS:
            _JOBS[job_id].update(
                status=status, completed_at=completed_at,
                duration_seconds=round(duration, 2),
                result=result, error=error,
            )


def get_job(job_id: str) -> Optional[dict]:
    """Return job status from in-process registry (fast path) or DB."""
    with _JOBS_LOCK:
        if job_id in _JOBS:
            return dict(_JOBS[job_id])
    # Fallback: look up in DB history
    try:
        _ensure_history_table()
        with _get_conn() as conn:
            row = conn.execute(
                """SELECT job_id, source, status, started_at, completed_at,
                          duration_seconds, error, result_json
                   FROM retrain_job_history WHERE job_id = ?""",
                (job_id,),
            ).fetchone()
        if row is None:
            return None
        cols = ["job_id", "source", "status", "started_at", "completed_at",
                "duration_seconds", "error", "result_json"]
        d = dict(zip(cols, row))
        rj = d.pop("result_json", None)
        d["result"] = json.loads(rj) if rj else None
        return d
    except Exception:
        return None


# ── Thread runner ─────────────────────────────────────────────────────────────

def _thread_runner(
    job_id: str,
    source: str,
    started_at: str,
    fn: Callable[[], dict],
) -> None:
    """Wrapper executed in daemon thread. Handles timing, history, and error capture."""
    t0 = datetime.now(timezone.utc)
    try:
        result = fn()
        status = "completed"
        error = None
    except Exception as exc:
        logger.exception("retrain job %s failed", job_id)
        result = None
        status = "failed"
        error = str(exc)

    completed_at = datetime.now(timezone.utc).isoformat()
    duration = (datetime.now(timezone.utc) - t0).total_seconds()

    _finish(job_id, status, completed_at, duration, result, error)
    _history_complete(job_id, status, completed_at, duration, result, error)


# ── Public submit API ─────────────────────────────────────────────────────────

def submit_retrain(
    fn: Callable[[], dict],
    source: str = "manual",
) -> dict:
    """Enqueue a retrain task to run in a background daemon thread.

    Parameters
    ----------
    fn     : zero-argument callable that performs training and returns a result dict
    source : label for the trigger (e.g. "manual", "auto_feedback", "scheduled")

    Returns
    -------
    dict with ``job_id``, ``status="queued"``, ``started_at``
    """
    job_id = str(uuid.uuid4())[:12]
    started_at = datetime.now(timezone.utc).isoformat()

    _register(job_id, source, started_at)
    _history_insert(job_id, source, started_at)

    thread = threading.Thread(
        target=_thread_runner,
        args=(job_id, source, started_at, fn),
        daemon=True,
        name=f"retrain-{job_id}",
    )
    thread.start()

    logger.info("Retrain job %s submitted (source=%s)", job_id, source)
    return {
        "job_id": job_id,
        "status": "queued",
        "started_at": started_at,
        "source": source,
        "message": "Training job queued. Poll /api/animal-face/retrain/status for progress.",
    }
