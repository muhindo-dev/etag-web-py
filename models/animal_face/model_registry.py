"""DB-backed model version registry with accuracy gate and rollback support.

Table: animal_face_model_versions
-----------------------------------
id             BIGINT AUTO_INCREMENT PRIMARY KEY
version_uuid   VARCHAR(64) NOT NULL UNIQUE
trained_at     DATETIME NOT NULL
top1_accuracy  FLOAT     DEFAULT NULL
top5_accuracy  FLOAT     DEFAULT NULL
n_animals      INT       DEFAULT NULL
n_images       INT       DEFAULT NULL
status         VARCHAR(16) NOT NULL DEFAULT 'active'  -- active|archived|failed
failure_reason VARCHAR(512) DEFAULT NULL
created_at     DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP

Accuracy gate
-------------
`register_version()` compares new model top-1 accuracy against the currently
active version.  If the new model is more than ACCURACY_REGRESSION_THRESHOLD
worse (absolute), it is marked 'failed' and the active version is unchanged.
"""
from __future__ import annotations

import logging
from datetime import datetime, timezone
from pathlib import Path
from typing import Optional

from sqlalchemy import text

from config.db import get_session

logger = logging.getLogger(__name__)

_TABLE = "animal_face_model_versions"
ACCURACY_REGRESSION_THRESHOLD = 0.02   # reject if new top-1 is > 2% worse than active
MAX_VERSIONS_ON_DISK = 5               # keep at most this many version dirs


# ── Schema ────────────────────────────────────────────────────────────────────

def ensure_table() -> bool:
    """Create the version registry table if it does not exist."""
    ddl = f"""
        CREATE TABLE IF NOT EXISTS `{_TABLE}` (
            id             BIGINT       NOT NULL AUTO_INCREMENT,
            version_uuid   VARCHAR(64)  NOT NULL,
            trained_at     DATETIME     NOT NULL,
            top1_accuracy  FLOAT        DEFAULT NULL,
            top5_accuracy  FLOAT        DEFAULT NULL,
            n_animals      INT          DEFAULT NULL,
            n_images       INT          DEFAULT NULL,
            status         VARCHAR(16)  NOT NULL DEFAULT 'active',
            failure_reason VARCHAR(512) DEFAULT NULL,
            created_at     DATETIME     NOT NULL DEFAULT CURRENT_TIMESTAMP,
            PRIMARY KEY (id),
            UNIQUE KEY uq_version (version_uuid),
            INDEX idx_status (status)
        ) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4
    """
    try:
        with get_session() as session:
            session.execute(text(ddl))
            session.commit()
        return True
    except Exception as exc:
        logger.error("model_registry.ensure_table failed: %s", exc)
        return False


# ── Registry operations ───────────────────────────────────────────────────────

def get_active_version() -> Optional[dict]:
    """Return the currently active version row, or None."""
    try:
        ensure_table()
        with get_session() as session:
            row = session.execute(
                text(f"SELECT * FROM `{_TABLE}` WHERE status='active' ORDER BY trained_at DESC LIMIT 1")
            ).mappings().first()
        return dict(row) if row else None
    except Exception as exc:
        logger.error("model_registry.get_active_version failed: %s", exc)
        return None


def register_version(
    version_uuid: str,
    trained_at: str,
    top1_accuracy: Optional[float],
    top5_accuracy: Optional[float],
    n_animals: int,
    n_images: int,
    model_dir: Optional[Path] = None,
) -> dict:
    """Register a newly trained model version.

    Applies the accuracy gate: if the new model's top-1 accuracy is
    ACCURACY_REGRESSION_THRESHOLD worse than the active version, the new version
    is marked 'failed' and the caller should NOT switch to it.

    Returns
    -------
    dict with keys: accepted (bool), status (str), failure_reason (str|None)
    """
    ensure_table()
    accepted = True
    failure_reason = None
    new_status = "active"

    # Accuracy gate: compare with current active version
    active = get_active_version()
    if active and active.get("top1_accuracy") is not None and top1_accuracy is not None:
        active_acc = float(active["top1_accuracy"])
        regression = active_acc - top1_accuracy
        if regression > ACCURACY_REGRESSION_THRESHOLD:
            accepted = False
            new_status = "failed"
            failure_reason = (
                f"Accuracy regression: new={top1_accuracy:.3f} < "
                f"active={active_acc:.3f} (regression={regression:.3f} > "
                f"threshold={ACCURACY_REGRESSION_THRESHOLD})"
            )
            logger.warning("model_registry: version %s rejected — %s", version_uuid, failure_reason)

    # If accepted, archive the previously active version
    if accepted:
        try:
            with get_session() as session:
                session.execute(
                    text(f"UPDATE `{_TABLE}` SET status='archived' WHERE status='active'")
                )
                session.commit()
        except Exception as exc:
            logger.error("model_registry: failed to archive old version: %s", exc)

    # Insert new version row
    try:
        trained_dt = trained_at.replace("T", " ").split("+")[0].split("Z")[0][:19]
        with get_session() as session:
            session.execute(
                text(
                    f"INSERT INTO `{_TABLE}` "
                    "(version_uuid, trained_at, top1_accuracy, top5_accuracy, n_animals, n_images, status, failure_reason)"
                    " VALUES (:uuid, :ts, :top1, :top5, :na, :ni, :st, :fr)"
                ),
                {
                    "uuid": str(version_uuid),
                    "ts": trained_dt,
                    "top1": float(top1_accuracy) if top1_accuracy is not None else None,
                    "top5": float(top5_accuracy) if top5_accuracy is not None else None,
                    "na": int(n_animals),
                    "ni": int(n_images),
                    "st": new_status,
                    "fr": failure_reason,
                },
            )
            session.commit()
    except Exception as exc:
        logger.error("model_registry.register_version insert failed: %s", exc)

    # Prune old version directories
    if accepted and model_dir is not None:
        _prune_old_versions(model_dir)

    return {
        "accepted": accepted,
        "status": new_status,
        "failure_reason": failure_reason,
    }


def activate_version(version_uuid: str, model_dir: Path, version_file: Path) -> dict:
    """Manually activate a specific version (rollback / upgrade).

    Updates the DB and rewrites current_version.txt.
    Returns dict with success bool and message.
    """
    ensure_table()
    try:
        # Check version exists and is on disk
        version_path = model_dir / version_uuid
        if not version_path.exists():
            return {"success": False, "message": f"Version directory not found: {version_path}"}

        with get_session() as session:
            row = session.execute(
                text(f"SELECT id FROM `{_TABLE}` WHERE version_uuid = :uuid"),
                {"uuid": str(version_uuid)},
            ).fetchone()
            if not row:
                return {"success": False, "message": f"Version {version_uuid} not in registry"}

            # Archive current active
            session.execute(
                text(f"UPDATE `{_TABLE}` SET status='archived' WHERE status='active'")
            )
            # Set requested version as active
            session.execute(
                text(f"UPDATE `{_TABLE}` SET status='active', failure_reason=NULL WHERE version_uuid=:uuid"),
                {"uuid": str(version_uuid)},
            )
            session.commit()

        # Rewrite pointer file
        version_file.write_text(version_uuid)
        return {"success": True, "message": f"Version {version_uuid} activated"}

    except Exception as exc:
        logger.error("model_registry.activate_version failed: %s", exc)
        return {"success": False, "message": str(exc)}


def list_versions(limit: int = 20) -> list[dict]:
    """Return recent version rows ordered newest first."""
    try:
        ensure_table()
        with get_session() as session:
            rows = session.execute(
                text(
                    f"SELECT version_uuid, trained_at, top1_accuracy, top5_accuracy, "
                    f"n_animals, n_images, status, failure_reason, created_at "
                    f"FROM `{_TABLE}` ORDER BY trained_at DESC LIMIT :lim"
                ),
                {"lim": int(limit)},
            ).mappings().all()
        return [dict(r) for r in rows]
    except Exception as exc:
        logger.error("model_registry.list_versions failed: %s", exc)
        return []


# ── Disk pruning ──────────────────────────────────────────────────────────────

def _prune_old_versions(model_dir: Path) -> None:
    """Remove old version directories beyond MAX_VERSIONS_ON_DISK, oldest first."""
    try:
        # Get all active/archived UUIDs from DB in training order
        ensure_table()
        with get_session() as session:
            rows = session.execute(
                text(
                    f"SELECT version_uuid FROM `{_TABLE}` "
                    "WHERE status IN ('active','archived') "
                    "ORDER BY trained_at DESC"
                )
            ).fetchall()
        uuids_to_keep = {str(r[0]) for r in rows[:MAX_VERSIONS_ON_DISK]}

        for child in model_dir.iterdir():
            if not child.is_dir():
                continue
            if child.name in uuids_to_keep:
                continue
            # Don't delete non-UUID directories (experiments/, etc.)
            if len(child.name) != 8 or not all(c in "0123456789abcdef-" for c in child.name):
                continue
            import shutil
            shutil.rmtree(child, ignore_errors=True)
            logger.info("model_registry: pruned old version dir %s", child.name)

    except Exception as exc:
        logger.warning("model_registry._prune_old_versions failed: %s", exc)
