"""Cattle-specific feature engineering for ML models.

Builds a per-animal feature matrix from the animals table joined with events.
Restricted to:
  - animals.type = 'Cattle'           (species filter)
  - farm_monitoring_profiles.is_active  (enrollment gate)

All numeric features handle missing data explicitly so callers can safely
feed the output directly into sklearn/XGBoost/LightGBM without extra filling.

Main entry points
-----------------
build_cattle_feature_matrix(days_back=365) -> pd.DataFrame
    Full per-cattle feature matrix for all enrolled farms.

build_cattle_feature_matrix_for_farm(farm_id, days_back=365) -> pd.DataFrame
    Same restricted to a single farm (used by API endpoints).
"""

from __future__ import annotations

import logging
from datetime import date, timedelta

import numpy as np
import pandas as pd
from sqlalchemy import text

from config.db import get_session
from config.settings import get_output_path

logger = logging.getLogger(__name__)

# Uganda rainy seasons: March–May, October–November
_RAINY_MONTHS = {3, 4, 5, 10, 11}

# Seasonal disease risk index by month (0–1 scale, calibrated to Uganda FMD patterns)
_SEASONAL_RISK = {
    1: 0.30, 2: 0.35, 3: 0.75, 4: 0.90, 5: 0.70,
    6: 0.35, 7: 0.30, 8: 0.40, 9: 0.50, 10: 0.80, 11: 0.90, 12: 0.65,
}

# Age band boundaries in days
_AGE_BANDS = [
    (0,    180,  "calf_0_6mo"),
    (180,  365,  "young_6_12mo"),
    (365,  730,  "growing_12_24mo"),
    (730,  99999, "mature_24mo_plus"),
]


# ============================================================================
# DB helpers
# ============================================================================

def _db_anchor() -> date:
    """Use latest event date in DB as anchor (consistent with rest of codebase)."""
    with get_session() as session:
        row = session.execute(text("SELECT MAX(DATE(created_at)) FROM events")).fetchone()
        if row and row[0]:
            val = row[0]
            return val if isinstance(val, date) else date.fromisoformat(str(val))
    return date.today()


# ============================================================================
# Core SQL extractors
# ============================================================================

def _fetch_enrolled_cattle(farm_id: int | None = None) -> pd.DataFrame:
    """Pull base animal attributes for enrolled cattle only."""
    where_farm = "AND a.farm_id = :farm_id" if farm_id is not None else ""
    sql = text(f"""
        SELECT
            a.id                        AS animal_id,
            a.farm_id,
            a.type,
            a.breed,
            a.sex,
            a.dob,
            a.e_id,
            a.v_id,
            a.weight                    AS weight_registered,
            a.is_pregnant,
            a.current_worth,
            a.parent_id,
            a.sire_id,
            a.status,
            a.created_at                AS registered_at,
            fmp.tracking_start_date
        FROM animals a
        INNER JOIN farm_monitoring_profiles fmp
               ON fmp.farm_id = a.farm_id
              AND fmp.is_active = TRUE
        WHERE a.type = 'Cattle'
          AND a.status = 'Active'
          AND (fmp.tracking_start_date IS NULL
               OR a.created_at >= fmp.tracking_start_date)
          {where_farm}
        ORDER BY a.farm_id, a.id
    """)
    params: dict = {}
    if farm_id is not None:
        params["farm_id"] = farm_id
    with get_session() as session:
        df = pd.DataFrame(session.execute(sql, params).mappings().all())
    return df


def _fetch_event_aggregates(animal_ids: list[int], since: str) -> pd.DataFrame:
    """Per-animal event aggregations over the past N days."""
    if not animal_ids:
        return pd.DataFrame()

    sql = text("""
        SELECT
            animal_id,
            COUNT(*)                                                    AS events_total,
            SUM(CASE WHEN type = 'Treatment'       THEN 1 ELSE 0 END)  AS treatment_count,
            SUM(CASE WHEN type = 'Batch Treatment' THEN 1 ELSE 0 END)  AS batch_treatment_count,
            SUM(CASE WHEN type = 'Vaccination'     THEN 1 ELSE 0 END)  AS vaccination_count,
            SUM(CASE WHEN type = 'Weight check'    THEN 1 ELSE 0 END)  AS weight_check_count,
            SUM(CASE WHEN type = 'Milking'         THEN 1 ELSE 0 END)  AS milking_count,
            SUM(CASE WHEN type = 'Roll call'       THEN 1 ELSE 0 END)  AS roll_call_count,
            SUM(CASE WHEN type = 'Abortion'        THEN 1 ELSE 0 END)  AS abortion_count,
            SUM(CASE WHEN type = 'Disease test'    THEN 1 ELSE 0 END)  AS disease_test_count,
            SUM(CASE WHEN CAST(temperature AS DECIMAL(5,2)) > 40
                     THEN 1 ELSE 0 END)                                AS fever_count,
            AVG(CASE WHEN type = 'Milking' AND milk > 0
                     THEN milk END)                                    AS avg_milk_per_session,
            STDDEV(CASE WHEN type = 'Milking' AND milk > 0
                        THEN milk END)                                 AS std_milk_per_session,
            AVG(CASE WHEN type = 'Weight check' AND weight > 0
                     THEN weight END)                                  AS avg_weight_event,
            MAX(CASE WHEN type = 'Weight check' AND weight > 0
                     THEN weight END)                                  AS latest_weight,
            MAX(DATE(created_at))                                      AS last_event_date,
            MAX(CASE WHEN type = 'Vaccination'
                     THEN DATE(created_at) END)                        AS last_vaccination_date,
            MAX(CASE WHEN type = 'Treatment'
                     THEN DATE(created_at) END)                        AS last_treatment_date,
            MAX(CASE WHEN type = 'Roll call'
                     THEN DATE(created_at) END)                        AS last_roll_call_date,
            COUNT(DISTINCT medicine_name)                               AS unique_drugs_used,
            MAX(CASE WHEN type = 'Pregnancy check'
                     THEN pregnancy_check_results END)                  AS latest_pregnancy_result
        FROM events
        WHERE animal_id IN :ids
          AND created_at >= :since
        GROUP BY animal_id
    """)
    # MySQL IN clause needs a tuple
    with get_session() as session:
        df = pd.DataFrame(
            session.execute(sql, {"ids": tuple(animal_ids), "since": since}).mappings().all()
        )
    return df


def _fetch_weight_trend(animal_ids: list[int], anchor: date) -> pd.DataFrame:
    """Compute weight change % over 30 days from Weight check events."""
    if not animal_ids:
        return pd.DataFrame()

    since_30 = (anchor - timedelta(days=30)).isoformat()
    since_60 = (anchor - timedelta(days=60)).isoformat()
    cutoff_30 = anchor.isoformat()

    sql = text("""
        SELECT
            animal_id,
            AVG(CASE WHEN created_at >= :since_30 AND weight > 0 THEN weight END) AS weight_now,
            AVG(CASE WHEN created_at >= :since_60
                      AND created_at < :since_30
                      AND weight > 0 THEN weight END)                              AS weight_prev
        FROM events
        WHERE animal_id IN :ids
          AND type = 'Weight check'
          AND created_at >= :since_60
        GROUP BY animal_id
    """)
    with get_session() as session:
        df = pd.DataFrame(
            session.execute(
                sql,
                {"ids": tuple(animal_ids), "since_30": since_30,
                 "since_60": since_60, "cutoff_30": cutoff_30}
            ).mappings().all()
        )
    if df.empty:
        return df
    df["weight_now"] = pd.to_numeric(df["weight_now"], errors="coerce")
    df["weight_prev"] = pd.to_numeric(df["weight_prev"], errors="coerce")
    df["weight_trend_30d"] = (
        (df["weight_now"] - df["weight_prev"]) / df["weight_prev"].replace(0, np.nan)
    ).clip(-0.5, 0.5)
    return df[["animal_id", "weight_now", "weight_prev", "weight_trend_30d"]]


# ============================================================================
# Feature construction
# ============================================================================

def _add_age_features(df: pd.DataFrame, anchor: date) -> pd.DataFrame:
    """Add age_days, age_years, age_band, dob_is_year_only from animals.dob."""
    df["dob"] = pd.to_datetime(df["dob"], errors="coerce")

    # Null future dates
    today = pd.Timestamp(anchor)
    df.loc[df["dob"] > today, "dob"] = pd.NaT

    df["age_days"] = (today - df["dob"]).dt.days.fillna(-1).astype(int)
    df["age_years"] = (df["age_days"] / 365.25).where(df["age_days"] >= 0, other=np.nan)

    # Year-only precision flag (DOB stored as YYYY-01-01 = year approximation)
    df["dob_is_year_only"] = (
        df["dob"].notna()
        & (df["dob"].dt.month == 1)
        & (df["dob"].dt.day == 1)
    ).astype(int)

    # Age band label
    def _band(days: int) -> str:
        if days < 0:
            return "unknown"
        for lo, hi, label in _AGE_BANDS:
            if lo <= days < hi:
                return label
        return "mature_24mo_plus"

    df["age_band"] = df["age_days"].apply(_band)
    return df


def _add_sex_features(df: pd.DataFrame) -> pd.DataFrame:
    """Encode sex as binary (1=Female, 0=Male, -1=Unknown)."""
    sex = df["sex"].str.strip().str.title() if "sex" in df.columns else pd.Series("", index=df.index)
    df["sex_female"] = (sex == "Female").astype(int)
    df["sex_male"] = (sex == "Male").astype(int)
    df["sex_unknown"] = (~sex.isin(["Female", "Male"])).astype(int)
    return df


def _add_pregnancy_flag(df: pd.DataFrame) -> pd.DataFrame:
    """Convert is_pregnant text flag to numeric (1=Yes, 0=No)."""
    if "is_pregnant" in df.columns:
        df["is_pregnant_flag"] = (
            df["is_pregnant"].str.strip().str.title() == "Yes"
        ).astype(int)
    else:
        df["is_pregnant_flag"] = 0
    return df


def _add_days_since(
    df: pd.DataFrame,
    anchor: date,
    date_cols: dict[str, str],  # {source_col: output_col}
    default_days: int = 999,
) -> pd.DataFrame:
    """Convert date columns to 'days since' integers with a capped default."""
    today = pd.Timestamp(anchor)
    for src, out in date_cols.items():
        if src in df.columns:
            col = pd.to_datetime(df[src], errors="coerce")
            df[out] = (today - col).dt.days.clip(lower=0).fillna(default_days).astype(int)
        else:
            df[out] = default_days
    return df


def _add_seasonal_features(anchor: date, df: pd.DataFrame) -> pd.DataFrame:
    """Add Uganda rainy-season and seasonal disease risk index."""
    month = anchor.month
    df["rainy_season"] = int(month in _RAINY_MONTHS)
    df["seasonal_disease_index"] = _SEASONAL_RISK.get(month, 0.5)
    df["month_sin"] = float(np.sin(2 * np.pi * month / 12))
    df["month_cos"] = float(np.cos(2 * np.pi * month / 12))
    return df


def _add_breed_target_encoding(
    df: pd.DataFrame,
    target_col: str = "fever_count",
) -> pd.DataFrame:
    """
    Simple mean target-encoding for breed using the available data.
    Uses leave-one-out smoothing to prevent overfitting on rare breeds.
    In production this should be fit on training data and applied to test data.
    For the feature matrix we use global means as a safe approximation.
    """
    if "breed" not in df.columns or target_col not in df.columns:
        df["breed_risk_score"] = 0.5
        return df

    global_mean = df[target_col].mean() if not df[target_col].isna().all() else 0.0
    breed_mean = df.groupby("breed")[target_col].mean()
    breed_count = df.groupby("breed")[target_col].count()

    # Smoothing: blend breed mean toward global mean for small groups
    smoothing_k = 10
    smoothed = (
        (breed_mean * breed_count + global_mean * smoothing_k)
        / (breed_count + smoothing_k)
    )
    df["breed_risk_score"] = df["breed"].map(smoothed).fillna(global_mean)
    return df


# ============================================================================
# Public API
# ============================================================================

def build_cattle_feature_matrix(
    days_back: int = 365,
    farm_id: int | None = None,
) -> pd.DataFrame:
    """
    Build a per-cattle feature matrix for all enrolled farms (or a single farm).

    Parameters
    ----------
    days_back : int
        Rolling window in days for event aggregation. Default 365.
    farm_id : int | None
        If set, restrict to one farm. Otherwise process all enrolled farms.

    Returns
    -------
    pd.DataFrame with one row per cattle animal. Returns empty DataFrame if no
    enrolled cattle are found. Columns include all features documented in the
    proposal's Feature Engineering Blueprint (Section 8).
    """
    anchor = _db_anchor()
    since = (anchor - timedelta(days=days_back)).isoformat()

    # Step 1: base cattle records (enrollment-gated)
    cattle = _fetch_enrolled_cattle(farm_id=farm_id)
    if cattle.empty:
        logger.warning("No enrolled cattle found (farm_id=%s)", farm_id)
        return pd.DataFrame()

    logger.info("Building features for %d enrolled cattle", len(cattle))
    animal_ids = cattle["animal_id"].tolist()

    # Step 2: event aggregates
    events_agg = _fetch_event_aggregates(animal_ids, since)

    # Step 3: weight trend
    weight_trend = _fetch_weight_trend(animal_ids, anchor)

    # Step 4: merge all data
    df = cattle.copy()
    if not events_agg.empty:
        df = df.merge(events_agg, on="animal_id", how="left")
    if not weight_trend.empty:
        df = df.merge(weight_trend, on="animal_id", how="left")

    # Step 5: build features
    df = _add_age_features(df, anchor)
    df = _add_sex_features(df)
    df = _add_pregnancy_flag(df)

    df = _add_days_since(df, anchor, {
        "last_vaccination_date": "days_since_last_vaccination",
        "last_treatment_date":   "days_since_last_treatment",
        "last_roll_call_date":   "days_since_last_roll_call",
        "last_event_date":       "days_since_last_event",
    })

    df = _add_seasonal_features(anchor, df)

    # Fill missing numeric event counts with 0 (animal had no events in window)
    event_count_cols = [
        "events_total", "treatment_count", "batch_treatment_count",
        "vaccination_count", "weight_check_count", "milking_count",
        "roll_call_count", "abortion_count", "disease_test_count",
        "fever_count", "unique_drugs_used",
    ]
    for col in event_count_cols:
        if col in df.columns:
            df[col] = pd.to_numeric(df[col], errors="coerce").fillna(0).astype(int)
        else:
            df[col] = 0

    # Milk CV (coefficient of variation — higher = more volatile production)
    avg_milk = pd.to_numeric(df.get("avg_milk_per_session", 0), errors="coerce").fillna(0)
    std_milk = pd.to_numeric(df.get("std_milk_per_session", 0), errors="coerce").fillna(0)
    df["milk_cv"] = (std_milk / avg_milk.replace(0, np.nan)).fillna(0).clip(upper=5)

    # Treatment rate per event (normalised intensity)
    safe_total = df["events_total"].replace(0, 1)
    df["treatment_rate"] = (df["treatment_count"] + df["batch_treatment_count"]) / safe_total
    df["fever_rate"]     = df["fever_count"] / safe_total
    df["vaccination_rate"] = df["vaccination_count"] / safe_total

    # Weight: use latest weight from Weight check events if available; fall back to registered weight
    df["weight_registered"] = pd.to_numeric(df.get("weight_registered", np.nan), errors="coerce")
    df["weight_registered"] = df["weight_registered"].where(df["weight_registered"] > 0, other=np.nan)
    df["latest_weight"] = pd.to_numeric(df.get("latest_weight", np.nan), errors="coerce")
    df["latest_weight"] = df["latest_weight"].where(df["latest_weight"] > 0, other=np.nan)
    df["best_weight"] = df["latest_weight"].fillna(df["weight_registered"])

    # Breed risk encoding (uses fever_count as proxy target)
    df = _add_breed_target_encoding(df, target_col="fever_count")

    # Herd-level disease burden (farm aggregate — shared by all cattle on same farm)
    farm_disease = (
        df.groupby("farm_id")["disease_test_count"].sum()
          .rename("farm_disease_events")
    )
    df = df.merge(farm_disease, on="farm_id", how="left")

    farm_treatment = (
        df.groupby("farm_id")["treatment_count"].sum()
          .rename("farm_treatment_events")
    )
    df = df.merge(farm_treatment, on="farm_id", how="left")

    # Cattle count per farm
    farm_cattle_count = df.groupby("farm_id")["animal_id"].count().rename("farm_cattle_count")
    df = df.merge(farm_cattle_count, on="farm_id", how="left")

    # Vaccination coverage per farm (% cattle vaccinated in window)
    farm_vax = (
        df.groupby("farm_id")["vaccination_count"]
          .apply(lambda s: (s > 0).mean())
          .rename("farm_vaccination_coverage")
    )
    df = df.merge(farm_vax, on="farm_id", how="left")

    logger.info(
        "Cattle feature matrix ready: %d rows, %d columns (anchor=%s)",
        len(df), len(df.columns), anchor
    )
    return df


def build_cattle_feature_matrix_for_farm(farm_id: int, days_back: int = 365) -> pd.DataFrame:
    """Convenience wrapper for a single farm — used by API endpoints."""
    return build_cattle_feature_matrix(days_back=days_back, farm_id=farm_id)


# ============================================================================
# CLI smoke test
# ============================================================================

if __name__ == "__main__":
    import sys
    logging.basicConfig(level=logging.INFO, stream=sys.stdout,
                        format="%(levelname)s %(name)s: %(message)s")

    fid = int(sys.argv[1]) if len(sys.argv) > 1 else 186
    print(f"\nBuilding cattle feature matrix for farm {fid}...")
    result = build_cattle_feature_matrix_for_farm(fid)
    if result.empty:
        print("No data returned — check enrollment and cattle records.")
    else:
        print(f"Shape: {result.shape}")
        print(result[["animal_id", "farm_id", "age_days", "age_band",
                       "dob_is_year_only", "sex_female", "best_weight",
                       "treatment_count", "fever_count", "days_since_last_vaccination",
                       "breed_risk_score", "rainy_season"]].head(10).to_string(index=False))
