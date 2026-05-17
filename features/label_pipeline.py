"""Ground-truth label pipeline for disease and mortality risk models.

Reads vet-confirmed outcomes from the Laravel DB tables:
  disease_outcomes   — confirmed disease diagnoses logged by vets
  mortality_outcomes — confirmed death/culling events with cause

These labels are the training targets for the supervised upgrade path in
train_disease_risk_v2.py and train_mortality_risk_v2.py.  Until enough
labels accumulate (≥90 days, ≥50 labeled animals recommended), the proxy-
signal models in train_disease_risk.py remain active.

Usage
-----
    from features.label_pipeline import (
        get_disease_labels,
        get_mortality_labels,
        check_label_readiness,
    )

    readiness = check_label_readiness()
    if readiness["disease"]["ready"]:
        df = get_disease_labels(days_back=365)
        # df has columns: animal_id, farm_id, label (0/1), disease_name, confirmed_date
"""
from __future__ import annotations

import logging
from datetime import datetime, timedelta, timezone
from typing import Optional

import pandas as pd
from sqlalchemy import text

from config.db import get_session

logger = logging.getLogger(__name__)

_MIN_LABELS_TO_TRAIN = 50     # minimum labeled animals before supervised training
_MIN_POSITIVE_RATE = 0.03     # at least 3% positive labels needed (class imbalance guard)
_MIN_DAYS_COLLECTION = 90     # require at least 90 days of label history


# ── Disease labels ────────────────────────────────────────────────────────────

def get_disease_labels(days_back: int = 365) -> pd.DataFrame:
    """Return farm-level disease labels from vet-confirmed outcomes.

    Label = 1 if the animal had at least one confirmed disease event in the
    window.  Label = 0 for animals with no disease events (negative examples
    must come from the overall animal population — see note below).

    Note: we only know *positive* cases from disease_outcomes.  Negative
    labels are inferred for animals with ≥1 event in the window who had NO
    disease outcome logged.  This is standard in medical surveillance datasets
    (open-world negatives assumption).

    Returns
    -------
    DataFrame with columns:
        animal_id, farm_id, label (0 or 1),
        disease_name (most recent if multiple), confirmed_date (most recent),
        n_disease_events (int)
    """
    cutoff = (datetime.now(timezone.utc) - timedelta(days=days_back)).strftime("%Y-%m-%d")

    positives_sql = text("""
        SELECT
            do.animal_id,
            a.farm_id,
            1                           AS label,
            do.confirmed_disease        AS disease_name,
            MAX(do.confirmed_date)      AS confirmed_date,
            COUNT(do.id)                AS n_disease_events
        FROM disease_outcomes do
        JOIN animals a ON a.id = do.animal_id
        WHERE do.confirmed_date >= :cutoff
        GROUP BY do.animal_id, a.farm_id, do.confirmed_disease
    """)

    negatives_sql = text("""
        SELECT
            a.id                        AS animal_id,
            a.farm_id,
            0                           AS label,
            NULL                        AS disease_name,
            NULL                        AS confirmed_date,
            0                           AS n_disease_events
        FROM animals a
        WHERE a.id NOT IN (
            SELECT animal_id FROM disease_outcomes
            WHERE confirmed_date >= :cutoff
        )
        AND a.created_at >= :cutoff
        AND a.status NOT IN ('disposed', 'slaughtered')
        LIMIT 2000
    """)

    try:
        with get_session() as session:
            pos = pd.DataFrame(
                session.execute(positives_sql, {"cutoff": cutoff}).fetchall(),
                columns=["animal_id", "farm_id", "label", "disease_name",
                         "confirmed_date", "n_disease_events"],
            )
            neg = pd.DataFrame(
                session.execute(negatives_sql, {"cutoff": cutoff}).fetchall(),
                columns=["animal_id", "farm_id", "label", "disease_name",
                         "confirmed_date", "n_disease_events"],
            )

        df = pd.concat([pos, neg], ignore_index=True)
        df["label"] = df["label"].astype(int)
        df["animal_id"] = df["animal_id"].astype(int)
        df["farm_id"] = df["farm_id"].astype(int)
        logger.info(
            "Disease labels: %d positive, %d negative (cutoff=%s)",
            len(pos), len(neg), cutoff,
        )
        return df

    except Exception as exc:
        logger.warning("get_disease_labels failed: %s", exc)
        return pd.DataFrame(columns=["animal_id", "farm_id", "label",
                                     "disease_name", "confirmed_date", "n_disease_events"])


# ── Mortality labels ──────────────────────────────────────────────────────────

def get_mortality_labels(days_back: int = 365) -> pd.DataFrame:
    """Return animal-level true mortality labels (sale excluded).

    Label = 1 for: natural_death, disease_culling, injury.
    Label = 0 for animals alive in the window (negatives from active herd).
    Intentional sales are NOT counted as mortality events.

    Returns
    -------
    DataFrame with columns:
        animal_id, farm_id, label (0 or 1),
        cause (most severe if multiple), death_date, is_true_mortality
    """
    cutoff = (datetime.now(timezone.utc) - timedelta(days=days_back)).strftime("%Y-%m-%d")

    positives_sql = text("""
        SELECT
            mo.animal_id,
            a.farm_id,
            1                           AS label,
            mo.cause,
            MAX(mo.death_date)          AS death_date,
            1                           AS is_true_mortality
        FROM mortality_outcomes mo
        JOIN animals a ON a.id = mo.animal_id
        WHERE mo.death_date >= :cutoff
          AND mo.cause IN ('natural_death', 'disease_culling', 'injury')
        GROUP BY mo.animal_id, a.farm_id, mo.cause
    """)

    negatives_sql = text("""
        SELECT
            a.id                        AS animal_id,
            a.farm_id,
            0                           AS label,
            NULL                        AS cause,
            NULL                        AS death_date,
            0                           AS is_true_mortality
        FROM animals a
        WHERE a.status NOT IN ('disposed', 'slaughtered', 'sold')
          AND a.created_at >= :cutoff
          AND a.id NOT IN (
              SELECT animal_id FROM mortality_outcomes
              WHERE death_date >= :cutoff
                AND cause IN ('natural_death', 'disease_culling', 'injury')
          )
        LIMIT 2000
    """)

    try:
        with get_session() as session:
            pos = pd.DataFrame(
                session.execute(positives_sql, {"cutoff": cutoff}).fetchall(),
                columns=["animal_id", "farm_id", "label", "cause",
                         "death_date", "is_true_mortality"],
            )
            neg = pd.DataFrame(
                session.execute(negatives_sql, {"cutoff": cutoff}).fetchall(),
                columns=["animal_id", "farm_id", "label", "cause",
                         "death_date", "is_true_mortality"],
            )

        df = pd.concat([pos, neg], ignore_index=True)
        df["label"] = df["label"].astype(int)
        df["animal_id"] = df["animal_id"].astype(int)
        df["farm_id"] = df["farm_id"].astype(int)
        logger.info(
            "Mortality labels: %d true mortality, %d alive (cutoff=%s)",
            len(pos), len(neg), cutoff,
        )
        return df

    except Exception as exc:
        logger.warning("get_mortality_labels failed: %s", exc)
        return pd.DataFrame(columns=["animal_id", "farm_id", "label",
                                     "cause", "death_date", "is_true_mortality"])


# ── Readiness check ───────────────────────────────────────────────────────────

def check_label_readiness() -> dict:
    """Check whether enough labels have been collected to train supervised models.

    Returns a readiness dict for disease and mortality, each with:
      ready              : bool — can start supervised training
      n_labeled          : int — total labeled animals
      n_positive         : int — positive-class count
      positive_rate      : float — fraction positive
      collection_days    : int — days since first label was logged
      missing_days       : int — days until minimum collection window met
      missing_labels     : int — additional positive labels needed
      recommendations    : list[str] — human-readable guidance
    """
    result: dict = {}

    for task, table, date_col in [
        ("disease",   "disease_outcomes",   "confirmed_date"),
        ("mortality", "mortality_outcomes", "death_date"),
    ]:
        try:
            with get_session() as session:
                row = session.execute(text(f"""
                    SELECT
                        COUNT(*) AS n_positive,
                        MIN({date_col}) AS first_label,
                        MAX({date_col}) AS last_label
                    FROM {table}
                """)).fetchone()

            if row is None or row[0] == 0:
                result[task] = {
                    "ready": False,
                    "n_labeled": 0,
                    "n_positive": 0,
                    "positive_rate": 0.0,
                    "collection_days": 0,
                    "missing_days": _MIN_DAYS_COLLECTION,
                    "missing_labels": _MIN_LABELS_TO_TRAIN,
                    "recommendations": [
                        f"No {task} labels yet. Vets should start logging outcomes via admin UI.",
                        f"Target: ≥{_MIN_LABELS_TO_TRAIN} labeled animals over {_MIN_DAYS_COLLECTION}+ days.",
                    ],
                }
                continue

            n_positive = int(row[0])
            first_label = row[1]
            collection_days = 0
            if first_label:
                try:
                    first_dt = (
                        datetime.strptime(str(first_label), "%Y-%m-%d")
                        if isinstance(first_label, str)
                        else first_label
                    )
                    collection_days = (datetime.now() - first_dt).days
                except Exception:
                    collection_days = 0

            # Estimate total from a proxy (labeled animals vs active herd)
            try:
                with get_session() as session:
                    total_active = session.execute(
                        text("SELECT COUNT(*) FROM animals WHERE status NOT IN ('disposed','slaughtered','sold')")
                    ).scalar() or 1
            except Exception:
                total_active = max(n_positive * 10, 100)

            n_labeled = min(n_positive + max(total_active - n_positive, 0), total_active)
            positive_rate = n_positive / max(n_labeled, 1)
            missing_days = max(0, _MIN_DAYS_COLLECTION - collection_days)
            missing_labels = max(0, _MIN_LABELS_TO_TRAIN - n_positive)

            ready = (
                n_positive >= _MIN_LABELS_TO_TRAIN
                and positive_rate >= _MIN_POSITIVE_RATE
                and collection_days >= _MIN_DAYS_COLLECTION
            )

            recs: list[str] = []
            if missing_labels > 0:
                recs.append(f"Need {missing_labels} more positive {task} labels (have {n_positive}).")
            if missing_days > 0:
                recs.append(f"Need {missing_days} more days of label collection (have {collection_days}).")
            if positive_rate < _MIN_POSITIVE_RATE:
                recs.append(
                    f"Positive rate {positive_rate:.1%} too low (need ≥{_MIN_POSITIVE_RATE:.0%}). "
                    "Ensure vets are logging ALL confirmed cases, not just severe ones."
                )
            if ready:
                recs.append(
                    f"✓ Ready. Run python -m orchestration.train_{task}_risk_v2 to train supervised model."
                )

            result[task] = {
                "ready": ready,
                "n_positive": n_positive,
                "n_labeled": n_labeled,
                "positive_rate": round(positive_rate, 4),
                "collection_days": collection_days,
                "missing_days": missing_days,
                "missing_labels": missing_labels,
                "recommendations": recs,
            }

        except Exception as exc:
            result[task] = {
                "ready": False,
                "error": str(exc),
                "recommendations": [
                    f"Could not query {table}. Run Laravel migrations first: "
                    "php artisan migrate"
                ],
            }

    return result


def mark_labels_used(
    table: str,
    animal_ids: list[int],
) -> int:
    """Mark a batch of labels as used_for_training=True. Returns count updated."""
    if not animal_ids:
        return 0
    placeholders = ",".join("?" * len(animal_ids))
    try:
        from config.db import get_connection
        with get_connection() as conn:
            cur = conn.execute(
                f"UPDATE {table} SET used_for_training = 1 "
                f"WHERE animal_id IN ({placeholders})",
                animal_ids,
            )
            return cur.rowcount
    except Exception as exc:
        logger.warning("mark_labels_used failed for %s: %s", table, exc)
        return 0
