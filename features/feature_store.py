"""Farm-level rolling feature store for ML models and dashboard."""

from __future__ import annotations

import logging
from dataclasses import dataclass, field
from datetime import date, timedelta
from pathlib import Path
import math
from typing import Literal

import pandas as pd
from sqlalchemy import text

from config.db import get_session
from config.settings import get_output_path

logger = logging.getLogger(__name__)

OUTPUT_DIR = get_output_path("features")

FeatureStatus = Literal["ok", "empty", "error", "insufficient_data"]

MILK_MIN_DAYS = 30  # minimum distinct milking days before forecast is meaningful


@dataclass
class FeatureStoreResult:
    """Wrapper for feature store output that distinguishes ok/empty/error/insufficient_data.

    Always check `.status` before using `.data`.  Treat anything other than
    ``'ok'`` as a signal to skip the downstream model for that feature set.
    """

    data: pd.DataFrame
    status: FeatureStatus
    reason: str
    n_rows: int = field(init=False)

    def __post_init__(self) -> None:
        self.n_rows = len(self.data)

    @property
    def ok(self) -> bool:
        return self.status == "ok"

    @classmethod
    def empty(cls, reason: str) -> "FeatureStoreResult":
        return cls(data=pd.DataFrame(), status="empty", reason=reason)

    @classmethod
    def insufficient(cls, reason: str) -> "FeatureStoreResult":
        return cls(data=pd.DataFrame(), status="insufficient_data", reason=reason)

    @classmethod
    def error(cls, reason: str) -> "FeatureStoreResult":
        return cls(data=pd.DataFrame(), status="error", reason=reason)


# ============================================================================
# DB anchor
# ============================================================================

def _get_db_latest_date() -> date:
    """Anchor all rolling windows to DB latest event date."""
    with get_session() as session:
        result = session.execute(text("SELECT MAX(DATE(created_at)) FROM events")).fetchone()
        if result and result[0]:
            val = result[0]
            return val if isinstance(val, date) else date.fromisoformat(str(val))
    return date.today()


# ============================================================================
# Raw series fetchers
# ============================================================================

def _fetch_daily_milk_series(days_back: int = 365) -> pd.DataFrame:
    """Full daily milk totals per farm over the past N days."""
    anchor = _get_db_latest_date()
    since = (anchor - timedelta(days=days_back)).isoformat()
    query = text("""
        SELECT farm_id,
               DATE(created_at) AS event_date,
               SUM(milk)        AS daily_milk
        FROM events
        WHERE type = 'Milking'
          AND milk IS NOT NULL AND milk > 0
          AND created_at >= :since
        GROUP BY farm_id, DATE(created_at)
        ORDER BY farm_id, event_date
    """)
    with get_session() as session:
        result = session.execute(query, {"since": since})
        df = pd.DataFrame(result.mappings().all())
    if not df.empty:
        df["event_date"] = pd.to_datetime(df["event_date"])
        df["daily_milk"] = pd.to_numeric(df["daily_milk"], errors="coerce")
    return df


def _fetch_daily_event_counts(days_back: int = 365) -> pd.DataFrame:
    """Daily event counts per farm."""
    anchor = _get_db_latest_date()
    since = (anchor - timedelta(days=days_back)).isoformat()
    query = text("""
        SELECT farm_id,
               DATE(created_at) AS event_date,
               COUNT(*)         AS event_count
        FROM events
        WHERE created_at >= :since
        GROUP BY farm_id, DATE(created_at)
        ORDER BY farm_id, event_date
    """)
    with get_session() as session:
        result = session.execute(query, {"since": since})
        df = pd.DataFrame(result.mappings().all())
    if not df.empty:
        df["event_date"] = pd.to_datetime(df["event_date"])
    return df


# ============================================================================
# Rolling Feature Builders
# ============================================================================

def build_milk_rolling_features(days_back: int = 365) -> FeatureStoreResult:
    """Build per-farm rolling milk features.

    Output columns (per farm_id + event_date):
      daily_milk, milk_7d_avg, milk_30d_avg, milk_7d_std, milk_30d_total, days_since_last_milking

    Returns FeatureStoreResult — check `.status` before using `.data`.
    Status is ``'insufficient_data'`` if fewer than MILK_MIN_DAYS distinct milking
    days exist across all farms (model would be meaningless).
    """
    try:
        df = _fetch_daily_milk_series(days_back)
    except Exception as exc:
        logger.error("feature_store.build_milk_rolling_features DB error: %s", exc)
        return FeatureStoreResult.error(f"DB fetch failed: {exc}")

    if df.empty:
        logger.warning(
            "build_milk_rolling_features: no milking events in last %d days", days_back
        )
        return FeatureStoreResult.empty(
            f"No milking events found in the last {days_back} days"
        )

    # Minimum data guard: require at least MILK_MIN_DAYS distinct milking days globally
    distinct_days = df["event_date"].nunique()
    if distinct_days < MILK_MIN_DAYS:
        logger.warning(
            "build_milk_rolling_features: only %d distinct milking days (need %d) — "
            "insufficient for reliable forecasting",
            distinct_days, MILK_MIN_DAYS,
        )
        return FeatureStoreResult.insufficient(
            f"Only {distinct_days} distinct milking days found; "
            f"need at least {MILK_MIN_DAYS} for reliable forecasting"
        )

    records = []
    for farm_id, group in df.groupby("farm_id"):
        g = group.sort_values("event_date").set_index("event_date")

        g["milk_7d_avg"] = g["daily_milk"].rolling(7, min_periods=1).mean().round(2)
        g["milk_30d_avg"] = g["daily_milk"].rolling(30, min_periods=1).mean().round(2)
        g["milk_7d_std"] = g["daily_milk"].rolling(7, min_periods=2).std().round(2)
        g["milk_30d_total"] = g["daily_milk"].rolling(30, min_periods=1).sum().round(2)

        # Reindex to fill date gaps
        all_dates = pd.date_range(g.index.min(), g.index.max(), freq="D")
        g = g.reindex(all_dates)
        g["farm_id"] = farm_id
        g.index.name = "event_date"

        # Days since last milking (cumulative count of non-milking days)
        g["days_since_last_milking"] = (
            g.groupby(g["daily_milk"].notna().cumsum()).cumcount()
        )

        records.append(g.reset_index())

    out = pd.concat(records, ignore_index=True)
    out["event_date"] = pd.to_datetime(out["event_date"]).dt.strftime("%Y-%m-%d")

    from features.validation import validate_features
    vr = validate_features("milk_rolling", out, log_to_db=True)
    if not vr.ok:
        logger.warning("build_milk_rolling_features: validation blocked — %s", "; ".join(vr.issues))
        return FeatureStoreResult(data=out, status="error", reason=f"validation_failed: {vr.issues}")

    return FeatureStoreResult(data=out, status="ok", reason="ok")


def build_herd_features() -> FeatureStoreResult:
    """Build static farm-level herd composition features.

    Columns: farm_id, total_animals, cattle_pct, goats_pct, sheep_pct,
             pigs_pct, dominant_species, herd_diversity_score
    """
    query = text("""
        SELECT id AS farm_id,
               COALESCE(animals_count, 0) AS total_animals,
               COALESCE(cattle_count, 0)  AS cattle,
               COALESCE(goats_count, 0)   AS goats,
               COALESCE(sheep_count, 0)   AS sheep,
               COALESCE(pigs_count, 0)    AS pigs
        FROM farms
        WHERE (cattle_count + goats_count + sheep_count + pigs_count) > 0
    """)
    try:
        with get_session() as session:
            result = session.execute(query)
            df = pd.DataFrame(result.mappings().all())
    except Exception as exc:
        logger.error("feature_store.build_herd_features DB error: %s", exc)
        return FeatureStoreResult.error(f"DB fetch failed: {exc}")

    if df.empty:
        logger.warning("build_herd_features: no farms with species counts found")
        return FeatureStoreResult.empty("No farms with species count data found")

    species_cols = ["cattle", "goats", "sheep", "pigs"]
    df["species_total"] = df[species_cols].sum(axis=1).replace(0, 1)

    for col in species_cols:
        df[f"{col}_pct"] = (df[col] / df["species_total"] * 100).round(1)

    df["dominant_species"] = df[species_cols].idxmax(axis=1)

    def _shannon(row) -> float:
        proportions = [row[f"{c}_pct"] / 100.0 for c in species_cols if row[f"{c}_pct"] > 0]
        return round(-sum(p * math.log(p) for p in proportions if p > 0), 3) if proportions else 0.0

    df["herd_diversity_score"] = df.apply(_shannon, axis=1)

    out = df[["farm_id", "total_animals", "cattle_pct", "goats_pct",
              "sheep_pct", "pigs_pct", "dominant_species", "herd_diversity_score"]]

    from features.validation import validate_features
    vr = validate_features("herd_composition", out, log_to_db=True)
    if not vr.ok:
        logger.warning("build_herd_features: validation blocked — %s", "; ".join(vr.issues))
        return FeatureStoreResult(data=out, status="error", reason=f"validation_failed: {vr.issues}")

    return FeatureStoreResult(data=out, status="ok", reason="ok")


def build_activity_features(days_back: int = 90) -> FeatureStoreResult:
    """Build farm-level activity consistency features.

    Columns: farm_id, active_days, avg_daily_events, max_daily_events,
             activity_consistency_score, last_active_date, inactivity_days
    """
    try:
        anchor = _get_db_latest_date()
        df = _fetch_daily_event_counts(days_back)
    except Exception as exc:
        logger.error("feature_store.build_activity_features DB error: %s", exc)
        return FeatureStoreResult.error(f"DB fetch failed: {exc}")

    if df.empty:
        logger.warning(
            "build_activity_features: no events found in last %d days", days_back
        )
        return FeatureStoreResult.empty(
            f"No farm events found in the last {days_back} days"
        )

    records = []
    for farm_id, group in df.groupby("farm_id"):
        g = group.sort_values("event_date")
        last_date = g["event_date"].max()
        inactivity = (pd.Timestamp(anchor) - last_date).days

        records.append({
            "farm_id": farm_id,
            "active_days": len(g),
            "avg_daily_events": round(float(g["event_count"].mean()), 2),
            "max_daily_events": int(g["event_count"].max()),
            "activity_consistency_score": round(100.0 * len(g) / max(days_back, 1), 1),
            "last_active_date": last_date.strftime("%Y-%m-%d"),
            "inactivity_days": inactivity,
        })

    out = pd.DataFrame(records).sort_values("activity_consistency_score", ascending=False).reset_index(drop=True)

    from features.validation import validate_features
    vr = validate_features("activity", out, log_to_db=True)
    if not vr.ok:
        logger.warning("build_activity_features: validation blocked — %s", "; ".join(vr.issues))
        return FeatureStoreResult(data=out, status="error", reason=f"validation_failed: {vr.issues}")

    return FeatureStoreResult(data=out, status="ok", reason="ok")


def build_risk_features(days_back: int = 90) -> FeatureStoreResult:
    """Build farm-level risk engineering features for disease/mortality models.

    New features (Task 3.3):
      treatment_acceleration     — rising 7d treatment rate delta (positive = worsening)
      milk_treatment_interaction — milk drop × treatment rate composite severity
      seasonal_disease_index     — proportion of events in same calendar month historically
      neighbor_herd_pressure     — district-level treatment rate excluding this farm
      drug_diversity_index       — distinct drugs used in last 30d (more = more serious)
      days_since_last_vaccination — days since most recent vaccination event
      age_risk_factor            — proportion of animals in high-risk age bands (<1yr or >8yr)
      body_condition_score_avg   — mean weight-per-animal ratio as BCS proxy (if weight events exist)

    Returns FeatureStoreResult — one row per farm_id.
    """
    anchor = _get_db_latest_date()
    since = (anchor - timedelta(days=days_back)).isoformat()
    long_since = (anchor - timedelta(days=730)).isoformat()   # 2yr window for seasonal index

    try:
        with get_session() as session:
            # -- Treatment acceleration: 7d delta in treatment rate --
            df_treat = pd.DataFrame(session.execute(text("""
                SELECT farm_id,
                       SUM(CASE WHEN created_at >= DATE_SUB(:anchor, INTERVAL 7 DAY) THEN 1 ELSE 0 END)  AS treat_last7,
                       SUM(CASE WHEN created_at >= DATE_SUB(:anchor, INTERVAL 14 DAY)
                                 AND created_at < DATE_SUB(:anchor, INTERVAL 7 DAY) THEN 1 ELSE 0 END)  AS treat_prev7,
                       COUNT(*) AS treat_total
                FROM events
                WHERE type IN ('Treatment','Vaccination','Health','Disease')
                  AND created_at >= :since
                GROUP BY farm_id
            """), {"since": since, "anchor": str(anchor)}).mappings().all())

            # -- Drug diversity: distinct drug names in last 30d --
            df_drug = pd.DataFrame(session.execute(text("""
                SELECT farm_id,
                       COUNT(DISTINCT COALESCE(drug, drug_name, product)) AS drug_diversity_index
                FROM events
                WHERE created_at >= DATE_SUB(:anchor, INTERVAL 30 DAY)
                  AND COALESCE(drug, drug_name, product) IS NOT NULL
                GROUP BY farm_id
            """), {"anchor": str(anchor)}).mappings().all())

            # -- Days since last vaccination per farm --
            df_vax = pd.DataFrame(session.execute(text("""
                SELECT farm_id,
                       DATEDIFF(:anchor, MAX(DATE(created_at))) AS days_since_last_vaccination
                FROM events
                WHERE type IN ('Vaccination')
                  AND created_at >= :long_since
                GROUP BY farm_id
            """), {"anchor": str(anchor), "long_since": long_since}).mappings().all())

            # -- Seasonal disease index: fraction of treatment events in same month historically --
            cur_month = anchor.month
            df_season = pd.DataFrame(session.execute(text("""
                SELECT farm_id,
                       SUM(CASE WHEN MONTH(created_at) = :month THEN 1 ELSE 0 END) /
                           NULLIF(COUNT(*), 0) AS seasonal_disease_index
                FROM events
                WHERE type IN ('Treatment','Disease','Health')
                  AND created_at >= :long_since
                GROUP BY farm_id
            """), {"month": cur_month, "long_since": long_since}).mappings().all())

            # -- Neighbor herd pressure: district avg treatment rate excl. self --
            df_neighbor = pd.DataFrame(session.execute(text("""
                SELECT e.farm_id,
                       AVG(district_treat.rate) AS neighbor_herd_pressure
                FROM events e
                JOIN farms f ON f.id = e.farm_id
                JOIN (
                    SELECT f2.district_id,
                           f2.id AS other_farm_id,
                           COUNT(e2.id) / GREATEST(DATEDIFF(:anchor, :since), 1) AS rate
                    FROM events e2
                    JOIN farms f2 ON f2.id = e2.farm_id
                    WHERE e2.type IN ('Treatment','Disease','Health')
                      AND e2.created_at >= :since
                    GROUP BY f2.district_id, f2.id
                ) district_treat
                    ON district_treat.district_id = f.district_id
                    AND district_treat.other_farm_id != e.farm_id
                WHERE e.created_at >= :since
                GROUP BY e.farm_id
            """), {"since": since, "anchor": str(anchor)}).mappings().all())

            # -- Age risk factor: % of animals in high-risk age bands --
            df_age = pd.DataFrame(session.execute(text("""
                SELECT farm_id,
                       SUM(CASE
                               WHEN birth_date IS NOT NULL AND
                                    (DATEDIFF(:anchor, birth_date) < 365 OR
                                     DATEDIFF(:anchor, birth_date) > 2920)
                               THEN 1 ELSE 0 END) /
                           NULLIF(COUNT(*), 0) AS age_risk_factor
                FROM animals
                WHERE status NOT IN ('dead','sold','transferred') OR status IS NULL
                GROUP BY farm_id
            """), {"anchor": str(anchor)}).mappings().all())

            # -- Body condition score proxy: avg weight / expected weight --
            df_bcs = pd.DataFrame(session.execute(text("""
                SELECT e.farm_id,
                       AVG(e.weight) AS body_condition_score_avg
                FROM events e
                WHERE e.type IN ('Weight','Weighing')
                  AND e.weight IS NOT NULL AND e.weight > 0
                  AND e.created_at >= :since
                GROUP BY e.farm_id
            """), {"since": since}).mappings().all())

            # -- Milk rolling (7d avg) for interaction feature --
            df_milk_avg = pd.DataFrame(session.execute(text("""
                SELECT farm_id,
                       AVG(CASE WHEN created_at >= DATE_SUB(:anchor, INTERVAL 7 DAY) THEN milk END) AS milk_7d_avg_recent,
                       AVG(CASE WHEN created_at >= DATE_SUB(:anchor, INTERVAL 30 DAY)
                                 AND created_at < DATE_SUB(:anchor, INTERVAL 7 DAY) THEN milk END) AS milk_7d_avg_prev
                FROM events
                WHERE type = 'Milking' AND milk IS NOT NULL AND milk > 0
                  AND created_at >= :since
                GROUP BY farm_id
            """), {"since": since, "anchor": str(anchor)}).mappings().all())

    except Exception as exc:
        logger.error("feature_store.build_risk_features DB error: %s", exc)
        return FeatureStoreResult.error(f"DB fetch failed: {exc}")

    # --- Assemble into one DataFrame per farm ---------------------------------
    def _to_df(rows, key="farm_id") -> pd.DataFrame:
        if not rows:
            return pd.DataFrame(columns=[key])
        df = pd.DataFrame(rows)
        df[key] = pd.to_numeric(df[key], errors="coerce").astype("Int64")
        return df

    df_treat = _to_df(df_treat)
    df_drug = _to_df(df_drug)
    df_vax = _to_df(df_vax)
    df_season = _to_df(df_season)
    df_neighbor = _to_df(df_neighbor)
    df_age = _to_df(df_age)
    df_bcs = _to_df(df_bcs)
    df_milk_avg = _to_df(df_milk_avg)

    # Base: all farms from treatment data (most complete)
    if df_treat.empty:
        logger.warning("build_risk_features: no treatment/health events in last %d days", days_back)
        return FeatureStoreResult.empty(f"No health/treatment events in last {days_back} days")

    out = df_treat.copy()

    # Treatment acceleration: treat_last7 - treat_prev7 (positive = rising)
    out["treatment_acceleration"] = (
        pd.to_numeric(out.get("treat_last7", pd.Series(0)), errors="coerce").fillna(0)
        - pd.to_numeric(out.get("treat_prev7", pd.Series(0)), errors="coerce").fillna(0)
    ).round(2)

    # Merge all auxiliary features
    for df_aux, cols in [
        (df_drug, ["drug_diversity_index"]),
        (df_vax, ["days_since_last_vaccination"]),
        (df_season, ["seasonal_disease_index"]),
        (df_neighbor, ["neighbor_herd_pressure"]),
        (df_age, ["age_risk_factor"]),
        (df_bcs, ["body_condition_score_avg"]),
        (df_milk_avg, ["milk_7d_avg_recent", "milk_7d_avg_prev"]),
    ]:
        if not df_aux.empty and "farm_id" in df_aux.columns:
            out = out.merge(df_aux[["farm_id"] + cols], on="farm_id", how="left")

    # Fill missing numeric columns
    for col in ["drug_diversity_index", "days_since_last_vaccination", "seasonal_disease_index",
                "neighbor_herd_pressure", "age_risk_factor", "body_condition_score_avg",
                "milk_7d_avg_recent", "milk_7d_avg_prev"]:
        if col not in out.columns:
            out[col] = None
        else:
            out[col] = pd.to_numeric(out[col], errors="coerce")

    # Milk-treatment interaction: milk drop % × treatment count
    milk_drop = (
        (out["milk_7d_avg_prev"].fillna(0) - out["milk_7d_avg_recent"].fillna(0))
        / out["milk_7d_avg_prev"].replace(0, float("nan"))
    ).clip(lower=0).fillna(0)
    treat_rate = pd.to_numeric(out.get("treat_last7", 0), errors="coerce").fillna(0)
    out["milk_treatment_interaction"] = (milk_drop * treat_rate).round(4)

    # Select final columns
    final_cols = [
        "farm_id", "treatment_acceleration", "milk_treatment_interaction",
        "seasonal_disease_index", "neighbor_herd_pressure", "drug_diversity_index",
        "days_since_last_vaccination", "age_risk_factor", "body_condition_score_avg",
    ]
    out = out[[c for c in final_cols if c in out.columns]].copy()

    # Round floats
    for col in out.select_dtypes(include="float").columns:
        out[col] = out[col].round(4)

    if out.empty:
        return FeatureStoreResult.empty("No risk features could be computed")

    from features.validation import validate_features
    vr = validate_features("risk_features", out, log_to_db=True)
    if not vr.ok:
        logger.warning("build_risk_features: validation blocked — %s", "; ".join(vr.issues))
        return FeatureStoreResult(data=out, status="error", reason=f"validation_failed: {vr.issues}")

    return FeatureStoreResult(data=out, status="ok", reason="ok")


def build_all_features(days_back: int = 365) -> dict[str, FeatureStoreResult]:
    """Build all feature sets and return as dict of FeatureStoreResult.

    Each value has `.status` ('ok' | 'empty' | 'error' | 'insufficient_data')
    and `.data` (DataFrame, empty when status != 'ok').
    """
    return {
        "milk_rolling": build_milk_rolling_features(days_back),
        "herd_composition": build_herd_features(),
        "activity": build_activity_features(min(days_back, 90)),
        "risk_features": build_risk_features(min(days_back, 90)),
    }


if __name__ == "__main__":
    print("Building feature store...")
    features = build_all_features(days_back=365)
    for name, result in features.items():
        print(f"  {name}: status={result.status}, rows={result.n_rows}, reason={result.reason}")
        if result.ok:
            print(result.data.head(2).to_string(index=False))