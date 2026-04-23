"""Vaccination and preventive-health analytics for Batch 7.

This module analyzes farm vaccination activity using the live
`farm_vaccination_records` table and produces chart-ready summaries for API
consumption and dashboard rendering.
"""

from __future__ import annotations

import json
import logging
from datetime import datetime, timedelta
from pathlib import Path

import pandas as pd
from sqlalchemy import text

from config.db import get_session
from config.settings import get_settings

logger = logging.getLogger(__name__)


def _get_anchor_date():
    """Return the latest vaccination record date, falling back to events max date."""
    with get_session() as session:
        vaccination_date = session.execute(
            text("SELECT MAX(created_at) FROM farm_vaccination_records")
        ).scalar()
        if vaccination_date:
            return vaccination_date.date() if hasattr(vaccination_date, "date") else vaccination_date

        events_date = session.execute(text("SELECT MAX(created_at) FROM events")).scalar()
        if events_date:
            return events_date.date() if hasattr(events_date, "date") else events_date

        return datetime.now().date()


def get_vaccination_data(farm_id=None, district_id=None, start_date=None, end_date=None):
    """Fetch vaccination records with lightweight farm/operator context."""
    with get_session() as session:
        query = """
            SELECT
                id,
                created_at,
                farm_id,
                district_id,
                created_by_id,
                vaccine_main_stock_id,
                district_vaccine_stock_id,
                number_of_doses,
                number_of_animals_vaccinated,
                vaccination_batch_number,
                lhc,
                farmer_name,
                farmer_phone_number,
                duplicate_checked,
                remarks
            FROM farm_vaccination_records
            WHERE 1=1
        """
        params = {}

        if start_date:
            query += " AND DATE(created_at) >= :start_date"
            params["start_date"] = start_date
        if end_date:
            query += " AND DATE(created_at) <= :end_date"
            params["end_date"] = end_date
        if farm_id:
            query += " AND farm_id = :farm_id"
            params["farm_id"] = farm_id
        if district_id:
            query += " AND district_id = :district_id"
            params["district_id"] = district_id

        query += " ORDER BY created_at DESC"
        rows = session.execute(text(query), params).mappings().all()
        df = pd.DataFrame([dict(row) for row in rows]) if rows else pd.DataFrame()

        if df.empty:
            return df

        df["created_at"] = pd.to_datetime(df["created_at"], errors="coerce")
        df["number_of_doses"] = pd.to_numeric(df["number_of_doses"], errors="coerce").fillna(0).astype(float)
        df["number_of_animals_vaccinated"] = (
            pd.to_numeric(df["number_of_animals_vaccinated"], errors="coerce").fillna(0).astype(float)
        )
        df["dose_to_animal_ratio"] = df.apply(
            lambda row: round(row["number_of_doses"] / row["number_of_animals_vaccinated"], 4)
            if row["number_of_animals_vaccinated"] > 0
            else 0,
            axis=1,
        )
        df["record_date"] = df["created_at"].dt.strftime("%Y-%m-%d")
        return df


def compute_summary(df: pd.DataFrame):
    """Return top-level preventive-health metrics."""
    if df.empty:
        return {
            "total_records": 0,
            "total_doses": 0,
            "total_animals_vaccinated": 0,
            "dose_to_animal_ratio": 0,
            "active_farms": 0,
            "active_districts": 0,
            "campaign_batches": 0,
        }

    total_doses = float(df["number_of_doses"].sum())
    total_animals = float(df["number_of_animals_vaccinated"].sum())
    return {
        "total_records": int(len(df)),
        "total_doses": round(total_doses, 2),
        "total_animals_vaccinated": round(total_animals, 2),
        "dose_to_animal_ratio": round((total_doses / total_animals) if total_animals > 0 else 0, 4),
        "active_farms": int(df["farm_id"].nunique()),
        "active_districts": int(df["district_id"].nunique()),
        "campaign_batches": int(df["vaccination_batch_number"].fillna("unknown").nunique()),
    }


def compute_trends(df: pd.DataFrame, granularity="weekly"):
    """Aggregate vaccination throughput over time."""
    if df.empty:
        return []

    working = df.copy().set_index("created_at")
    freq = {"daily": "D", "weekly": "W", "monthly": "M"}.get(granularity, "W")
    grouped = working.resample(freq).agg(
        doses=("number_of_doses", "sum"),
        animals_vaccinated=("number_of_animals_vaccinated", "sum"),
        records=("id", "count"),
        farms=("farm_id", "nunique"),
    )

    results = []
    for idx, row in grouped.iterrows():
        animals = float(row["animals_vaccinated"] or 0)
        doses = float(row["doses"] or 0)
        results.append(
            {
                "date": idx.strftime("%Y-%m-%d"),
                "doses": round(doses, 2),
                "animals_vaccinated": round(animals, 2),
                "records": int(row["records"] or 0),
                "farms": int(row["farms"] or 0),
                "dose_to_animal_ratio": round((doses / animals) if animals > 0 else 0, 4),
            }
        )

    return results


def compute_farm_metrics(df: pd.DataFrame):
    """Aggregate vaccination coverage at the farm level."""
    if df.empty:
        return {"farm_metrics": {}, "top_farms": [], "watchlist": []}

    metrics = {}
    for farm_id, farm_df in df.groupby("farm_id"):
        doses = float(farm_df["number_of_doses"].sum())
        animals = float(farm_df["number_of_animals_vaccinated"].sum())
        record_count = int(len(farm_df))
        ratio = round((doses / animals) if animals > 0 else 0, 4)
        district_id = farm_df["district_id"].iloc[0]
        farmer_name = farm_df["farmer_name"].dropna().iloc[0] if farm_df["farmer_name"].notna().any() else None

        metrics[str(farm_id)] = {
            "farm_id": int(farm_id),
            "district_id": int(district_id) if pd.notna(district_id) else None,
            "farmer_name": farmer_name,
            "records": record_count,
            "total_doses": round(doses, 2),
            "total_animals_vaccinated": round(animals, 2),
            "dose_to_animal_ratio": ratio,
            "campaign_batches": int(farm_df["vaccination_batch_number"].fillna("unknown").nunique()),
        }

    ranked = sorted(metrics.values(), key=lambda item: item["total_animals_vaccinated"], reverse=True)
    watchlist = [
        item for item in ranked
        if item["total_animals_vaccinated"] < 10 or item["dose_to_animal_ratio"] > 1.15 or item["dose_to_animal_ratio"] < 0.85
    ][:15]

    return {
        "farm_metrics": metrics,
        "top_farms": ranked[:10],
        "watchlist": watchlist,
    }


def compute_district_metrics(df: pd.DataFrame):
    """Aggregate vaccination performance at the district level."""
    if df.empty:
        return {}

    metrics = {}
    for district_id, district_df in df.groupby("district_id"):
        doses = float(district_df["number_of_doses"].sum())
        animals = float(district_df["number_of_animals_vaccinated"].sum())
        metrics[str(district_id)] = {
            "district_id": int(district_id) if pd.notna(district_id) else None,
            "total_doses": round(doses, 2),
            "total_animals_vaccinated": round(animals, 2),
            "active_farms": int(district_df["farm_id"].nunique()),
            "records": int(len(district_df)),
            "dose_to_animal_ratio": round((doses / animals) if animals > 0 else 0, 4),
        }
    return metrics


def compute_campaign_breakdown(df: pd.DataFrame):
    """Summarize vaccination campaigns by batch number."""
    if df.empty:
        return []

    results = []
    for batch, batch_df in df.groupby(df["vaccination_batch_number"].fillna("unknown")):
        results.append(
            {
                "vaccination_batch_number": batch,
                "records": int(len(batch_df)),
                "active_farms": int(batch_df["farm_id"].nunique()),
                "active_districts": int(batch_df["district_id"].nunique()),
                "total_doses": round(float(batch_df["number_of_doses"].sum()), 2),
                "total_animals_vaccinated": round(float(batch_df["number_of_animals_vaccinated"].sum()), 2),
            }
        )

    return sorted(results, key=lambda item: item["total_animals_vaccinated"], reverse=True)


def generate_vaccination_report(days=365, farm_id=None, district_id=None):
    """Build and persist the complete vaccination analytics report."""
    logger.info("Generating vaccination report for %s days (farm_id=%s district_id=%s)", days, farm_id, district_id)
    latest_date = _get_anchor_date()
    start_date = latest_date - timedelta(days=days)

    df = get_vaccination_data(
        farm_id=farm_id,
        district_id=district_id,
        start_date=start_date,
        end_date=latest_date,
    )

    if df.empty:
        return None

    report = {
        "period": {
            "start_date": start_date.strftime("%Y-%m-%d"),
            "end_date": latest_date.strftime("%Y-%m-%d"),
            "days": days,
        },
        "summary": compute_summary(df),
        "trends": {
            "weekly": compute_trends(df, "weekly"),
            "daily": compute_trends(df, "daily"),
        },
        "farm_analysis": compute_farm_metrics(df),
        "district_metrics": compute_district_metrics(df),
        "campaign_breakdown": compute_campaign_breakdown(df),
    }

    settings = get_settings()
    output_dir = Path(settings.output_dir) / "vaccination"
    output_dir.mkdir(parents=True, exist_ok=True)

    timestamp = datetime.now().strftime("%Y%m%dT%H%M%SZ")
    output_file = output_dir / f"vaccination_report_{timestamp}.json"
    with output_file.open("w") as handle:
        json.dump(report, handle, indent=2, default=str)

    logger.info("Vaccination report saved to %s", output_file)
    return report