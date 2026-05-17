"""Per-animal prediction confidence log — tracks recognition accuracy over time.

Table: animal_face_confidence_log
----------------------------------
id              BIGINT AUTO_INCREMENT PRIMARY KEY
animal_id       INT NOT NULL           -- predicted / correct animal
prediction_id   VARCHAR(64)           -- opaque ID from caller (nullable)
confidence      FLOAT NOT NULL         -- calibrated probability 0–1
is_correct      TINYINT(1)             -- 1=confirmed correct, 0=incorrect, NULL=unknown
created_at      DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP

Alerts
------
`get_confidence_trend()` flags a low-confidence alert when the rolling
7-day average confidence drops below LOW_CONFIDENCE_THRESHOLD (0.50).
"""
from __future__ import annotations

import logging
from datetime import datetime, timezone
from typing import Optional

from sqlalchemy import text

from config.db import get_session

logger = logging.getLogger(__name__)

LOW_CONFIDENCE_THRESHOLD = 0.50   # alert when 7-day avg drops below this
_TABLE = "animal_face_confidence_log"


# ── Schema ────────────────────────────────────────────────────────────────────

def ensure_table() -> bool:
    """Create the confidence log table if it does not exist. Returns True on success."""
    ddl = f"""
        CREATE TABLE IF NOT EXISTS `{_TABLE}` (
            id            BIGINT       NOT NULL AUTO_INCREMENT,
            animal_id     INT          NOT NULL,
            prediction_id VARCHAR(64)  DEFAULT NULL,
            confidence    FLOAT        NOT NULL,
            is_correct    TINYINT(1)   DEFAULT NULL,
            created_at    DATETIME     NOT NULL DEFAULT CURRENT_TIMESTAMP,
            PRIMARY KEY (id),
            INDEX idx_animal_date (animal_id, created_at)
        ) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4
    """
    try:
        with get_session() as session:
            session.execute(text(ddl))
            session.commit()
        return True
    except Exception as exc:
        logger.error("confidence_log.ensure_table failed: %s", exc)
        return False


# ── Write ─────────────────────────────────────────────────────────────────────

def log_prediction(
    animal_id: int,
    confidence: float,
    prediction_id: Optional[str] = None,
    is_correct: Optional[bool] = None,
) -> bool:
    """Insert one confidence log row. Best-effort — never raises."""
    try:
        correct_val = None if is_correct is None else (1 if is_correct else 0)
        with get_session() as session:
            session.execute(
                text(
                    f"INSERT INTO `{_TABLE}` (animal_id, prediction_id, confidence, is_correct)"
                    " VALUES (:aid, :pid, :conf, :correct)"
                ),
                {
                    "aid": int(animal_id),
                    "pid": str(prediction_id) if prediction_id else None,
                    "conf": float(confidence),
                    "correct": correct_val,
                },
            )
            session.commit()
        return True
    except Exception as exc:
        logger.warning("confidence_log.log_prediction failed: %s", exc)
        return False


def update_correctness(prediction_id: str, is_correct: bool) -> bool:
    """Update is_correct for rows matching prediction_id (called on feedback). Best-effort."""
    try:
        with get_session() as session:
            session.execute(
                text(
                    f"UPDATE `{_TABLE}` SET is_correct = :c WHERE prediction_id = :pid"
                ),
                {"c": 1 if is_correct else 0, "pid": str(prediction_id)},
            )
            session.commit()
        return True
    except Exception as exc:
        logger.warning("confidence_log.update_correctness failed: %s", exc)
        return False


# ── Read ──────────────────────────────────────────────────────────────────────

def get_confidence_trend(animal_id: int, days: int = 30) -> dict:
    """Return confidence trend for one animal over the last `days` days.

    Returns a dict with:
      animal_id          : int
      days               : int (window)
      total_predictions  : int
      avg_confidence     : float | None
      rolling_7d_avg     : float | None   — latest 7-day window
      accuracy           : float | None   — fraction of is_correct==1 where known
      low_confidence_alert : bool         — True when rolling_7d_avg < LOW_CONFIDENCE_THRESHOLD
      daily              : list of {date, count, avg_confidence, accuracy}
      recent_predictions : list of latest 10 rows
    """
    try:
        ensure_table()

        with get_session() as session:
            # Daily aggregates
            daily_rows = session.execute(
                text(f"""
                    SELECT
                        DATE(created_at)            AS day,
                        COUNT(*)                    AS cnt,
                        AVG(confidence)             AS avg_conf,
                        SUM(CASE WHEN is_correct=1 THEN 1 ELSE 0 END) / NULLIF(SUM(CASE WHEN is_correct IS NOT NULL THEN 1 ELSE 0 END),0) AS accuracy
                    FROM `{_TABLE}`
                    WHERE animal_id = :aid
                      AND created_at >= DATE_SUB(NOW(), INTERVAL :days DAY)
                    GROUP BY DATE(created_at)
                    ORDER BY day ASC
                """),
                {"aid": int(animal_id), "days": int(days)},
            ).mappings().all()

            # 7-day rolling
            last7_row = session.execute(
                text(f"""
                    SELECT AVG(confidence) AS avg_conf
                    FROM `{_TABLE}`
                    WHERE animal_id = :aid
                      AND created_at >= DATE_SUB(NOW(), INTERVAL 7 DAY)
                """),
                {"aid": int(animal_id)},
            ).fetchone()

            # Summary
            summary_row = session.execute(
                text(f"""
                    SELECT
                        COUNT(*)  AS total,
                        AVG(confidence) AS avg_conf,
                        SUM(CASE WHEN is_correct=1 THEN 1 ELSE 0 END) / NULLIF(SUM(CASE WHEN is_correct IS NOT NULL THEN 1 ELSE 0 END),0) AS accuracy
                    FROM `{_TABLE}`
                    WHERE animal_id = :aid
                      AND created_at >= DATE_SUB(NOW(), INTERVAL :days DAY)
                """),
                {"aid": int(animal_id), "days": int(days)},
            ).fetchone()

            # Recent rows
            recent = session.execute(
                text(f"""
                    SELECT prediction_id, confidence, is_correct, created_at
                    FROM `{_TABLE}`
                    WHERE animal_id = :aid
                    ORDER BY created_at DESC
                    LIMIT 10
                """),
                {"aid": int(animal_id)},
            ).mappings().all()

        rolling_7d = float(last7_row[0]) if last7_row and last7_row[0] is not None else None
        avg_conf = float(summary_row[1]) if summary_row and summary_row[1] is not None else None
        accuracy = float(summary_row[2]) if summary_row and summary_row[2] is not None else None
        total = int(summary_row[0]) if summary_row else 0

        alert = rolling_7d is not None and rolling_7d < LOW_CONFIDENCE_THRESHOLD

        return {
            "animal_id": int(animal_id),
            "days": int(days),
            "total_predictions": total,
            "avg_confidence": round(avg_conf, 4) if avg_conf is not None else None,
            "rolling_7d_avg": round(rolling_7d, 4) if rolling_7d is not None else None,
            "accuracy": round(accuracy, 4) if accuracy is not None else None,
            "low_confidence_alert": alert,
            "low_confidence_threshold": LOW_CONFIDENCE_THRESHOLD,
            "daily": [
                {
                    "date": str(r["day"]),
                    "count": int(r["cnt"]),
                    "avg_confidence": round(float(r["avg_conf"]), 4) if r["avg_conf"] is not None else None,
                    "accuracy": round(float(r["accuracy"]), 4) if r["accuracy"] is not None else None,
                }
                for r in daily_rows
            ],
            "recent_predictions": [
                {
                    "prediction_id": r["prediction_id"],
                    "confidence": round(float(r["confidence"]), 4),
                    "is_correct": bool(r["is_correct"]) if r["is_correct"] is not None else None,
                    "created_at": str(r["created_at"]),
                }
                for r in recent
            ],
        }

    except Exception as exc:
        logger.error("confidence_log.get_confidence_trend failed for animal %s: %s", animal_id, exc)
        return {
            "animal_id": int(animal_id),
            "days": int(days),
            "total_predictions": 0,
            "avg_confidence": None,
            "rolling_7d_avg": None,
            "accuracy": None,
            "low_confidence_alert": False,
            "low_confidence_threshold": LOW_CONFIDENCE_THRESHOLD,
            "daily": [],
            "recent_predictions": [],
            "error": str(exc),
        }
