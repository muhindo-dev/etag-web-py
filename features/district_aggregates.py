"""District-level aggregated metrics for regional analytics view."""

from __future__ import annotations

from datetime import date, timedelta

import pandas as pd
from sqlalchemy import text

from config.db import get_session


def _get_db_latest_date() -> date:
    """Return the latest event date in the database."""
    query = text("SELECT MAX(DATE(created_at)) AS latest FROM events")
    with get_session() as session:
        result = session.execute(query).fetchone()
        if result and result[0]:
            val = result[0]
            if isinstance(val, date):
                return val
            return date.fromisoformat(str(val))
    return date.today()


def build_district_farm_summary() -> pd.DataFrame:
    """
    Per-district farm count, total animals, and herd composition.

    Columns: district_id, farm_count, total_animals, cattle_count,
             goats_count, sheep_count, pigs_count, avg_farm_size
    """
    query = text("""
        SELECT
            district_id,
            COUNT(*)                          AS farm_count,
            SUM(COALESCE(animals_count, 0))   AS total_animals,
            SUM(COALESCE(cattle_count, 0))    AS cattle_count,
            SUM(COALESCE(goats_count, 0))     AS goats_count,
            SUM(COALESCE(sheep_count, 0))     AS sheep_count,
            SUM(COALESCE(pigs_count, 0))      AS pigs_count,
            AVG(COALESCE(size, 0))            AS avg_farm_size
        FROM farms
        WHERE district_id IS NOT NULL
        GROUP BY district_id
        ORDER BY total_animals DESC
    """)
    with get_session() as session:
        result = session.execute(query)
        df = pd.DataFrame(result.mappings().all())

    if not df.empty:
        df["avg_farm_size"] = pd.to_numeric(df["avg_farm_size"], errors="coerce").round(2)

    return df


def build_district_event_activity(days_back: int = 30) -> pd.DataFrame:
    """
    Per-district event activity from the last N days.

    Joins events → farms to get district context.

    Columns: district_id, total_events, milking_events, active_farms, total_milk_litres
    """
    anchor = _get_db_latest_date()
    since = (anchor - timedelta(days=days_back)).isoformat()
    query = text("""
        SELECT
            f.district_id,
            COUNT(e.id)                               AS total_events,
            SUM(e.type = 'Milking')                   AS milking_events,
            COUNT(DISTINCT e.farm_id)                 AS active_farms,
            SUM(CASE WHEN e.milk > 0 THEN e.milk ELSE 0 END) AS total_milk_litres
        FROM events e
        INNER JOIN farms f ON f.id = e.farm_id
        WHERE e.created_at >= :since
          AND f.district_id IS NOT NULL
        GROUP BY f.district_id
        ORDER BY total_events DESC
    """)
    with get_session() as session:
        result = session.execute(query, {"since": since})
        df = pd.DataFrame(result.mappings().all())

    if not df.empty:
        df["total_milk_litres"] = pd.to_numeric(df["total_milk_litres"], errors="coerce").round(2)
        df["milking_events"] = pd.to_numeric(df["milking_events"], errors="coerce").fillna(0).astype(int)
        df["active_farms"] = pd.to_numeric(df["active_farms"], errors="coerce").fillna(0).astype(int)

    return df


def build_district_combined_summary(days_back: int = 30) -> pd.DataFrame:
    """
    Merge farm + event district data into one regional analytics dataset.
    """
    farms = build_district_farm_summary()
    activity = build_district_event_activity(days_back)

    merged = farms.merge(activity, on="district_id", how="left")
    merged["total_events"] = merged["total_events"].fillna(0)
    merged["total_milk_litres"] = merged["total_milk_litres"].fillna(0)

    return merged.sort_values("total_animals", ascending=False).reset_index(drop=True)


if __name__ == "__main__":
    print("District farm summary:")
    df = build_district_farm_summary()
    print(f"  {len(df)} districts")
    print(df.head(5).to_string(index=False))

    print("\nDistrict event activity (last 30 days):")
    df2 = build_district_event_activity()
    print(f"  {len(df2)} active districts")
    print(df2.head(5).to_string(index=False))
