"""Drug demand feature engineering for the Drug Request Recommendation Engine.

Builds a monthly time series of drug consumption per farm × drug pair with
lag, rolling, and velocity features suitable for LightGBM forecasting.

Data source:
    DrugEventExtractor (treatment events) — full history from 2022
    DrugRestockExtractor (formal requests) — available from May 2026

Only farms enrolled in farm_monitoring_profiles (is_active=TRUE) are processed.

Main entry point
----------------
build_drug_demand_features(farm_id=None, months_back=24) -> pd.DataFrame
    Returns one row per farm × drug_canonical × year_month with all features.
"""

from __future__ import annotations

import logging
from datetime import date, timedelta

import numpy as np
import pandas as pd
from sqlalchemy import text

from config.db import get_session
from data_access.extract_drug_events import DrugEventExtractor, normalise_drug_name

logger = logging.getLogger(__name__)

# Uganda rainy season months
_RAINY_MONTHS = {3, 4, 5, 10, 11}

# Minimum treatment events for a farm × drug pair to be included in the feature matrix.
# Pairs with fewer events don't have enough history to forecast reliably.
MIN_EVENTS_FOR_FEATURE = 3


# ============================================================================
# Farm context helpers
# ============================================================================

def _fetch_enrolled_farm_cattle_counts() -> pd.DataFrame:
    """Return cattle count per enrolled farm (from animals table, active cattle)."""
    sql = text("""
        SELECT
            a.farm_id,
            COUNT(*) AS cattle_count
        FROM animals a
        INNER JOIN farm_monitoring_profiles fmp
               ON fmp.farm_id = a.farm_id
              AND fmp.is_active = TRUE
        WHERE a.type = 'Cattle'
          AND a.status = 'Active'
        GROUP BY a.farm_id
    """)
    with get_session() as session:
        df = pd.DataFrame(session.execute(sql).mappings().all())
    return df if not df.empty else pd.DataFrame(columns=["farm_id", "cattle_count"])


def _fetch_farm_disease_events_monthly() -> pd.DataFrame:
    """Monthly count of disease/treatment events per enrolled farm (context feature)."""
    # Note: 'year_month' is a MySQL reserved keyword (YEAR_MONTH interval unit).
    # Use the alias 'evt_month' in SQL and rename to 'year_month' in Python.
    sql = text("""
        SELECT
            e.farm_id,
            DATE_FORMAT(e.created_at, '%Y-%m') AS evt_month,
            COUNT(*) AS disease_events
        FROM events e
        INNER JOIN farm_monitoring_profiles fmp
               ON fmp.farm_id = e.farm_id
              AND fmp.is_active = TRUE
        WHERE e.type IN ('Treatment', 'Batch Treatment', 'Disease test', 'Vaccination')
        GROUP BY e.farm_id, DATE_FORMAT(e.created_at, '%Y-%m')
        ORDER BY e.farm_id, evt_month
    """)
    with get_session() as session:
        df = pd.DataFrame(session.execute(sql).mappings().all())
    if not df.empty and "evt_month" in df.columns:
        df = df.rename(columns={"evt_month": "year_month"})
    return df


# ============================================================================
# Time-series feature builder
# ============================================================================

def _add_lag_and_rolling_features(
    df: pd.DataFrame,
    target_col: str = "treatment_count",
    lags: list[int] | None = None,
    windows: list[int] | None = None,
) -> pd.DataFrame:
    """
    Add lag and rolling features for a monthly time series grouped by
    (farm_id, drug_canonical). Call this AFTER sorting by year_month.

    Parameters
    ----------
    lags : list[int]
        Month lags to create (e.g. [1, 2, 3, 6, 12]).
    windows : list[int]
        Rolling window sizes in months (e.g. [3, 6, 12]).
    """
    if lags is None:
        lags = [1, 2, 3, 6, 12]
    if windows is None:
        windows = [3, 6, 12]

    grp = df.groupby(["farm_id", "drug_canonical"])[target_col]

    for lag in lags:
        df[f"{target_col}_lag_{lag}m"] = grp.shift(lag)

    for w in windows:
        rolled = grp.shift(1).rolling(w, min_periods=max(1, w // 2))
        df[f"{target_col}_roll_mean_{w}m"] = rolled.mean().values
        df[f"{target_col}_roll_std_{w}m"] = rolled.std().values
        df[f"{target_col}_roll_max_{w}m"] = rolled.max().values

    return df


def _add_velocity_features(df: pd.DataFrame, target_col: str = "treatment_count") -> pd.DataFrame:
    """
    Add velocity features: is demand accelerating or decelerating?
    velocity_ratio > 1 means recent months are busier than the longer average.
    """
    mean_3m = df.get(f"{target_col}_roll_mean_3m", pd.Series(np.nan, index=df.index))
    mean_12m = df.get(f"{target_col}_roll_mean_12m", pd.Series(np.nan, index=df.index))

    df[f"{target_col}_velocity"] = (
        mean_3m / mean_12m.replace(0, np.nan)
    ).clip(0, 10).fillna(1.0)

    df[f"{target_col}_accelerating"] = (df[f"{target_col}_velocity"] > 1.2).astype(int)
    df[f"{target_col}_decelerating"] = (df[f"{target_col}_velocity"] < 0.8).astype(int)
    return df


def _add_time_features(df: pd.DataFrame) -> pd.DataFrame:
    """Add calendar-based features from year_month string (YYYY-MM)."""
    period = pd.PeriodIndex(df["year_month"], freq="M")
    df["month"] = period.month
    df["year"] = period.year
    df["month_sin"] = np.sin(2 * np.pi * df["month"] / 12)
    df["month_cos"] = np.cos(2 * np.pi * df["month"] / 12)
    df["rainy_season"] = df["month"].isin(_RAINY_MONTHS).astype(int)
    # Quarter (1–4) — captures broader seasonal patterns
    df["quarter"] = period.quarter
    # Months since first observation in dataset (trend feature)
    min_period = period.min()
    df["months_since_start"] = period.asi8 - min_period.ordinal
    return df


def _add_days_since_last_use(df: pd.DataFrame) -> pd.DataFrame:
    """
    For each farm × drug, compute months since the drug was last used
    (relative to each row's period). Useful as a 'gap after stockout' feature.
    """
    def _gap(series: pd.Series) -> pd.Series:
        gaps = []
        last_nonzero = None
        for i, (idx, val) in enumerate(series.items()):
            if last_nonzero is None:
                gaps.append(i)
            else:
                gaps.append(i - last_nonzero)
            if val > 0:
                last_nonzero = i
        return pd.Series(gaps, index=series.index)

    df = df.sort_values(["farm_id", "drug_canonical", "year_month"])
    df["months_since_last_use"] = (
        df.groupby(["farm_id", "drug_canonical"])["treatment_count"]
          .transform(_gap)
    )
    return df


# ============================================================================
# Main builder
# ============================================================================

def build_drug_demand_features(
    farm_id: int | None = None,
    months_back: int = 24,
) -> pd.DataFrame:
    """
    Build the full drug demand feature matrix for LightGBM training/scoring.

    Parameters
    ----------
    farm_id : int | None
        Restrict to one farm, or None for all enrolled farms.
    months_back : int
        How many months of history to include.

    Returns
    -------
    pd.DataFrame — one row per (farm_id, drug_canonical, year_month), sorted
    chronologically.  Returns empty DataFrame if no eligible data found.

    Columns
    -------
    farm_id, drug_canonical, year_month, treatment_count, animals_treated,
    total_qty, avg_qty, cattle_count, disease_events, rainy_season, month,
    month_sin, month_cos, quarter, months_since_start, months_since_last_use,
    treatment_count_lag_1m … treatment_count_lag_12m,
    treatment_count_roll_mean_3m … treatment_count_roll_max_12m,
    treatment_count_velocity, treatment_count_accelerating,
    treatment_count_decelerating
    """
    days_back = months_back * 31  # approximate

    # Step 1: raw monthly consumption
    ext = DrugEventExtractor()
    monthly = ext.monthly_consumption(days_back=days_back, farm_id=farm_id)

    if monthly.empty:
        logger.warning("No drug consumption data found (farm_id=%s, months_back=%s)", farm_id, months_back)
        return pd.DataFrame()

    # Step 2: filter pairs with insufficient history
    pair_counts = monthly.groupby(["farm_id", "drug_canonical"])["treatment_count"].sum()
    eligible_pairs = pair_counts[pair_counts >= MIN_EVENTS_FOR_FEATURE].index
    monthly = monthly.set_index(["farm_id", "drug_canonical"]).loc[
        monthly.set_index(["farm_id", "drug_canonical"]).index.intersection(eligible_pairs)
    ].reset_index()

    if monthly.empty:
        logger.warning("All drug pairs filtered out (min_events=%d). Lower MIN_EVENTS_FOR_FEATURE.", MIN_EVENTS_FOR_FEATURE)
        return pd.DataFrame()

    # Step 3: fill gaps in monthly time series (months with zero usage)
    # Critical: a month with no treatment events should be 0, not missing
    pairs = monthly[["farm_id", "drug_canonical"]].drop_duplicates()
    all_months = sorted(monthly["year_month"].unique())
    full_index = pairs.assign(key=1).merge(
        pd.DataFrame({"year_month": all_months, "key": 1}), on="key"
    ).drop("key", axis=1)

    monthly = full_index.merge(
        monthly, on=["farm_id", "drug_canonical", "year_month"], how="left"
    )
    for col in ["treatment_count", "animals_treated", "total_qty", "avg_qty"]:
        if col in monthly.columns:
            monthly[col] = monthly[col].fillna(0)

    # Step 4: merge farm context
    cattle_counts = _fetch_enrolled_farm_cattle_counts()
    if not cattle_counts.empty:
        monthly = monthly.merge(cattle_counts, on="farm_id", how="left")
        monthly["cattle_count"] = monthly["cattle_count"].fillna(0).astype(int)
    else:
        monthly["cattle_count"] = 0

    disease_monthly = _fetch_farm_disease_events_monthly()
    if not disease_monthly.empty:
        monthly = monthly.merge(disease_monthly, on=["farm_id", "year_month"], how="left")
        monthly["disease_events"] = monthly["disease_events"].fillna(0).astype(int)
    else:
        monthly["disease_events"] = 0

    # Step 5: sort and add time features
    monthly = monthly.sort_values(["farm_id", "drug_canonical", "year_month"]).reset_index(drop=True)
    monthly = _add_time_features(monthly)

    # Step 6: lag and rolling features
    monthly = _add_lag_and_rolling_features(monthly, target_col="treatment_count")
    monthly = _add_lag_and_rolling_features(monthly, target_col="total_qty")

    # Step 7: velocity
    monthly = _add_velocity_features(monthly, target_col="treatment_count")

    # Step 8: days since last use
    monthly = _add_days_since_last_use(monthly)

    # Step 9: drug category flags (useful as features)
    monthly["is_antiparasitic"] = monthly["drug_canonical"].str.contains(
        "ivermectin|norotraz|milbitraz|levafas|albend|anthelm", na=False
    ).astype(int)
    monthly["is_antibiotic"] = monthly["drug_canonical"].str.contains(
        "oxytet|tetranor|penicillin|butachem|enroflox|sulpha", na=False
    ).astype(int)
    monthly["is_ecf"] = monthly["drug_canonical"].str.contains(
        "bupanor|ecf", na=False
    ).astype(int)
    monthly["is_vaccine"] = monthly["drug_canonical"].str.contains(
        "vaccine", na=False
    ).astype(int)

    logger.info(
        "Drug demand feature matrix: %d rows, %d farm×drug pairs, %d columns",
        len(monthly),
        monthly.groupby(["farm_id", "drug_canonical"]).ngroups,
        len(monthly.columns),
    )
    return monthly


def get_feature_cols() -> list[str]:
    """Return the feature column names expected by the LightGBM model."""
    return [
        "cattle_count",
        "disease_events",
        "rainy_season",
        "month_sin",
        "month_cos",
        "quarter",
        "months_since_start",
        "months_since_last_use",
        "is_antiparasitic",
        "is_antibiotic",
        "is_ecf",
        "is_vaccine",
        "treatment_count_lag_1m",
        "treatment_count_lag_2m",
        "treatment_count_lag_3m",
        "treatment_count_lag_6m",
        "treatment_count_lag_12m",
        "treatment_count_roll_mean_3m",
        "treatment_count_roll_mean_6m",
        "treatment_count_roll_mean_12m",
        "treatment_count_roll_std_3m",
        "treatment_count_roll_max_3m",
        "treatment_count_velocity",
        "total_qty_lag_1m",
        "total_qty_lag_3m",
        "total_qty_roll_mean_3m",
        "total_qty_roll_mean_6m",
    ]


# ============================================================================
# CLI smoke test
# ============================================================================

if __name__ == "__main__":
    import sys
    logging.basicConfig(level=logging.INFO, stream=sys.stdout,
                        format="%(levelname)s %(name)s: %(message)s")

    farm = int(sys.argv[1]) if len(sys.argv) > 1 else 186
    print(f"\n=== Drug Demand Features — Farm {farm} ===")
    df = build_drug_demand_features(farm_id=farm, months_back=36)
    if df.empty:
        print("No features generated.")
    else:
        print(f"Shape: {df.shape}")
        print(f"Drug pairs: {df.groupby('drug_canonical').ngroups}")
        print(f"Date range: {df['year_month'].min()} → {df['year_month'].max()}")
        print("\nSample (last 5 rows per drug):")
        sample = df.groupby("drug_canonical").tail(3)
        display_cols = ["farm_id", "drug_canonical", "year_month", "treatment_count",
                        "total_qty", "cattle_count", "rainy_season",
                        "treatment_count_lag_1m", "treatment_count_roll_mean_3m",
                        "treatment_count_velocity"]
        print(sample[[c for c in display_cols if c in sample.columns]].to_string(index=False))
