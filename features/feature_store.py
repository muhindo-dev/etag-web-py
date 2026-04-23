"""Farm-level rolling feature store for ML models and dashboard."""

from __future__ import annotations

from datetime import date, timedelta
from pathlib import Path
import math

import pandas as pd
from sqlalchemy import text

from config.db import get_session


OUTPUT_DIR = Path("outputs/features")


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

def build_milk_rolling_features(days_back: int = 365) -> pd.DataFrame:
    """
    Build per-farm rolling milk features.

    Output columns (per farm_id + event_date):
      daily_milk, milk_7d_avg, milk_30d_avg, milk_7d_std, milk_30d_total, days_since_last_milking
    """
    df = _fetch_daily_milk_series(days_back)
    if df.empty:
        return pd.DataFrame()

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

    result = pd.concat(records, ignore_index=True)
    result["event_date"] = pd.to_datetime(result["event_date"]).dt.strftime("%Y-%m-%d")
    return result


def build_herd_features() -> pd.DataFrame:
    """
    Build static farm-level herd composition features.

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
    with get_session() as session:
        result = session.execute(query)
        df = pd.DataFrame(result.mappings().all())

    if df.empty:
        return df

    species_cols = ["cattle", "goats", "sheep", "pigs"]
    df["species_total"] = df[species_cols].sum(axis=1).replace(0, 1)

    for col in species_cols:
        df[f"{col}_pct"] = (df[col] / df["species_total"] * 100).round(1)

    df["dominant_species"] = df[species_cols].idxmax(axis=1)

    def _shannon(row) -> float:
        proportions = [row[f"{c}_pct"] / 100.0 for c in species_cols if row[f"{c}_pct"] > 0]
        return round(-sum(p * math.log(p) for p in proportions if p > 0), 3) if proportions else 0.0

    df["herd_diversity_score"] = df.apply(_shannon, axis=1)

    return df[["farm_id", "total_animals", "cattle_pct", "goats_pct",
               "sheep_pct", "pigs_pct", "dominant_species", "herd_diversity_score"]]


def build_activity_features(days_back: int = 90) -> pd.DataFrame:
    """
    Build farm-level activity consistency features.

    Columns: farm_id, active_days, avg_daily_events, max_daily_events,
             activity_consistency_score, last_active_date, inactivity_days
    """
    anchor = _get_db_latest_date()
    df = _fetch_daily_event_counts(days_back)
    if df.empty:
        return pd.DataFrame()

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

    return pd.DataFrame(records).sort_values("activity_consistency_score", ascending=False).reset_index(drop=True)


def build_all_features(days_back: int = 365) -> dict[str, pd.DataFrame]:
    """Build all feature sets and return as dict of DataFrames."""
    return {
        "milk_rolling": build_milk_rolling_features(days_back),
        "herd_composition": build_herd_features(),
        "activity": build_activity_features(min(days_back, 90)),
    }


if __name__ == "__main__":
    print("Building feature store...")
    features = build_all_features(days_back=365)
    for name, df in features.items():
        print(f"  {name}: {len(df)} rows, columns: {list(df.columns)}")
        if not df.empty:
            print(df.head(2).to_string(index=False))