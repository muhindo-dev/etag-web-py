"""Daily-grain aggregated datasets from events table (milk, events, weight)."""

from __future__ import annotations

from datetime import date, timedelta
from typing import Any

import pandas as pd
from sqlalchemy import text

from config.db import get_session


def _get_db_latest_date() -> date:
    """Return the latest event date in the database (avoids future-date drift issues)."""
    query = text("SELECT MAX(DATE(created_at)) AS latest FROM events")
    with get_session() as session:
        result = session.execute(query).fetchone()
        if result and result[0]:
            val = result[0]
            if isinstance(val, date):
                return val
            return date.fromisoformat(str(val))
    return date.today()


def _fetch_events_range(days_back: int = 90) -> pd.DataFrame:
    """Fetch events from the last N days, anchored to DB latest date."""
    anchor = _get_db_latest_date()
    since = (anchor - timedelta(days=days_back)).isoformat()
    query = text("""
        SELECT id, farm_id, animal_id, type, milk, weight,
               DATE(created_at) AS event_date, created_at
        FROM events
        WHERE created_at >= :since
        ORDER BY created_at ASC
    """)
    with get_session() as session:
        result = session.execute(query, {"since": since})
        return pd.DataFrame(result.mappings().all())


def build_daily_milk_by_farm(days_back: int = 90) -> pd.DataFrame:
    """
    Daily milk production totals per farm.

    Columns: event_date, farm_id, total_milk_litres, milking_sessions, avg_milk_per_session
    """
    df = _fetch_events_range(days_back)
    if df.empty:
        return pd.DataFrame(columns=["event_date", "farm_id", "total_milk_litres", "milking_sessions", "avg_milk_per_session"])

    # Filter milking events with valid milk values
    milk_df = df[
        (df["type"].str.lower() == "milking") &
        (df["milk"].notna()) &
        (df["milk"] > 0)
    ].copy()

    if milk_df.empty:
        return pd.DataFrame(columns=["event_date", "farm_id", "total_milk_litres", "milking_sessions", "avg_milk_per_session"])

    agg = milk_df.groupby(["event_date", "farm_id"], as_index=False).agg(
        total_milk_litres=("milk", "sum"),
        milking_sessions=("milk", "count"),
    )
    agg["avg_milk_per_session"] = (agg["total_milk_litres"] / agg["milking_sessions"]).round(2)
    agg["event_date"] = agg["event_date"].astype(str)
    return agg.sort_values(["event_date", "farm_id"]).reset_index(drop=True)


def build_daily_event_counts(days_back: int = 90) -> pd.DataFrame:
    """
    Daily event counts per farm per event type.

    Columns: event_date, farm_id, event_type, count
    """
    df = _fetch_events_range(days_back)
    if df.empty:
        return pd.DataFrame(columns=["event_date", "farm_id", "event_type", "count"])

    agg = df.groupby(["event_date", "farm_id", "type"], as_index=False).agg(
        count=("id", "count")
    )
    agg.rename(columns={"type": "event_type"}, inplace=True)
    agg["event_date"] = agg["event_date"].astype(str)
    return agg.sort_values(["event_date", "farm_id"]).reset_index(drop=True)


def build_daily_weight_trend(days_back: int = 90) -> pd.DataFrame:
    """
    Daily average animal weight measurements per farm.

    Columns: event_date, farm_id, avg_weight_kg, min_weight_kg, max_weight_kg, readings
    """
    df = _fetch_events_range(days_back)
    if df.empty:
        return pd.DataFrame(columns=["event_date", "farm_id", "avg_weight_kg", "min_weight_kg", "max_weight_kg", "readings"])

    weight_df = df[
        (df["weight"].notna()) &
        (df["weight"] > 0)
    ].copy()

    if weight_df.empty:
        return pd.DataFrame(columns=["event_date", "farm_id", "avg_weight_kg", "min_weight_kg", "max_weight_kg", "readings"])

    agg = weight_df.groupby(["event_date", "farm_id"], as_index=False).agg(
        avg_weight_kg=("weight", "mean"),
        min_weight_kg=("weight", "min"),
        max_weight_kg=("weight", "max"),
        readings=("weight", "count"),
    )
    agg["avg_weight_kg"] = agg["avg_weight_kg"].round(2)
    agg["event_date"] = agg["event_date"].astype(str)
    return agg.sort_values(["event_date", "farm_id"]).reset_index(drop=True)


def build_all_daily_datasets(days_back: int = 90) -> dict[str, pd.DataFrame]:
    """Build all daily-grain datasets in one pass."""
    return {
        "daily_milk": build_daily_milk_by_farm(days_back),
        "daily_events": build_daily_event_counts(days_back),
        "daily_weight": build_daily_weight_trend(days_back),
    }


if __name__ == "__main__":
    datasets = build_all_daily_datasets(days_back=30)
    for name, df in datasets.items():
        print(f"\n{name}: {len(df)} rows, {list(df.columns)}")
        if not df.empty:
            print(df.head(3).to_string(index=False))
