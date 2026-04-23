"""Farm-level aggregated summary datasets for dashboard widgets."""

from __future__ import annotations

from datetime import date, timedelta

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


def build_farm_herd_summary() -> pd.DataFrame:
    """
    Per-farm herd composition from the farms table.

    Columns: farm_id, farm_name, district_id, farm_type,
             cattle_count, goats_count, sheep_count, pigs_count, total_animals
    """
    query = text("""
        SELECT id AS farm_id,
               name AS farm_name,
               district_id,
               farm_type,
               COALESCE(cattle_count, 0) AS cattle_count,
               COALESCE(goats_count, 0)  AS goats_count,
               COALESCE(sheep_count, 0)  AS sheep_count,
               COALESCE(pigs_count, 0)   AS pigs_count,
               COALESCE(animals_count, 0) AS total_animals,
               updated_at
        FROM farms
        ORDER BY total_animals DESC
    """)
    with get_session() as session:
        result = session.execute(query)
        return pd.DataFrame(result.mappings().all())


def build_farm_event_summary(days_back: int = 30) -> pd.DataFrame:
    """
    Per-farm event activity summary for the last N days.

    Columns: farm_id, total_events, milking_events, roll_call_events,
             treatment_events, weight_events, last_event_date, active_days
    """
    anchor = _get_db_latest_date()
    since = (anchor - timedelta(days=days_back)).isoformat()
    query = text("""
        SELECT
            farm_id,
            COUNT(*)                                            AS total_events,
            SUM(type = 'Milking')                              AS milking_events,
            SUM(type = 'Roll call')                            AS roll_call_events,
            SUM(type LIKE '%Treatment%' OR type LIKE '%Batch Treatment%') AS treatment_events,
            SUM(type LIKE '%Weight%' OR type LIKE '%weight%')  AS weight_events,
            MAX(DATE(created_at))                              AS last_event_date,
            COUNT(DISTINCT DATE(created_at))                   AS active_days
        FROM events
        WHERE created_at >= :since
        GROUP BY farm_id
        ORDER BY total_events DESC
    """)
    with get_session() as session:
        result = session.execute(query, {"since": since})
        df = pd.DataFrame(result.mappings().all())

    # Ensure integer types for counts
    count_cols = ["total_events", "milking_events", "roll_call_events", "treatment_events", "weight_events", "active_days"]
    for col in count_cols:
        if col in df.columns:
            df[col] = pd.to_numeric(df[col], errors="coerce").fillna(0).astype(int)

    return df


def build_farm_milk_performance(days_back: int = 30) -> pd.DataFrame:
    """
    Per-farm milk production performance metrics for the last N days.

    Columns: farm_id, total_milk_litres, avg_daily_milk, peak_daily_milk,
             milking_days, trend_direction
    """
    anchor = _get_db_latest_date()
    since = (anchor - timedelta(days=days_back)).isoformat()
    query = text("""
        SELECT
            farm_id,
            SUM(milk)                              AS total_milk_litres,
            AVG(milk)                              AS avg_per_session,
            MAX(milk)                              AS peak_session_milk,
            COUNT(*)                               AS total_sessions,
            COUNT(DISTINCT DATE(created_at))       AS milking_days
        FROM events
        WHERE type = 'Milking'
          AND milk IS NOT NULL
          AND milk > 0
          AND created_at >= :since
        GROUP BY farm_id
        ORDER BY total_milk_litres DESC
    """)
    with get_session() as session:
        result = session.execute(query, {"since": since})
        df = pd.DataFrame(result.mappings().all())

    if df.empty:
        return df

    # Compute avg daily milk
    df["total_milk_litres"] = pd.to_numeric(df["total_milk_litres"], errors="coerce").round(2)
    df["avg_per_session"] = pd.to_numeric(df["avg_per_session"], errors="coerce").round(2)
    df["peak_session_milk"] = pd.to_numeric(df["peak_session_milk"], errors="coerce").round(2)
    df["milking_days"] = pd.to_numeric(df["milking_days"], errors="coerce").fillna(1).astype(int)
    df["avg_daily_milk"] = (df["total_milk_litres"] / df["milking_days"]).round(2)

    return df


def build_farm_combined_summary(days_back: int = 30) -> pd.DataFrame:
    """
    Merge herd + event + milk into one farm summary card dataset.

    Output columns ready for FarmSummaryCard API contract.
    """
    herd = build_farm_herd_summary()
    events = build_farm_event_summary(days_back)
    milk = build_farm_milk_performance(days_back)

    # Left join on farm_id so all farms are included; guard empty DataFrames
    if not events.empty and "farm_id" in events.columns:
        summary = herd.merge(events, on="farm_id", how="left")
    else:
        summary = herd.copy()

    if not milk.empty and "farm_id" in milk.columns:
        summary = summary.merge(
            milk[["farm_id", "total_milk_litres", "avg_daily_milk", "milking_days"]],
            on="farm_id", how="left",
        )
    

    # Fill missing activity with 0
    fill_zero = ["total_events", "milking_events", "total_milk_litres", "avg_daily_milk"]
    for col in fill_zero:
        if col in summary.columns:
            summary[col] = summary[col].fillna(0)

    return summary.sort_values("total_animals", ascending=False).reset_index(drop=True)


if __name__ == "__main__":
    print("Farm herd summary:")
    herd = build_farm_herd_summary()
    print(f"  {len(herd)} farms loaded")
    print(herd.head(3).to_string(index=False))

    print("\nFarm event summary (last 30 days):")
    events = build_farm_event_summary()
    print(f"  {len(events)} active farms")
    print(events.head(3).to_string(index=False))

    print("\nFarm milk performance (last 30 days):")
    milk = build_farm_milk_performance()
    print(f"  {len(milk)} farms with milk data")
    print(milk.head(3).to_string(index=False))
