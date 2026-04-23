"""
Reproduction & Pregnancy Analytics Module (B6-02) - Corrected for Actual Schema

Tracks and analyzes reproduction cycles, pregnancy outcomes, and breeding efficiency.
Uses: pregnant_animals table, events table (Service, Calving, Pregnancy check types)

Usage:
    python -m orchestration.analyze_reproduction_metrics --days 365
"""

import json
import logging
from datetime import datetime, timedelta
from pathlib import Path

import pandas as pd
from sqlalchemy import text

from config.db import get_session
from config.settings import get_settings

logger = logging.getLogger(__name__)


def _get_db_latest_date():
    """Get the latest date from events table for anchoring analyses."""
    with get_session() as session:
        result = session.execute(text("SELECT MAX(created_at) FROM events")).scalar()
        if result:
            return result.date() if hasattr(result, 'date') else result
        return datetime.now().date()


def get_pregnancy_data(farm_id=None, start_date=None, end_date=None):
    """Extract pregnancy records from pregnant_animals table."""
    with get_session() as session:
        query = """
            SELECT 
                id as pregnancy_id,
                animal_id,
                farm_id,
                conception_date,
                expected_calving_date,
                born_date as actual_calving_date,
                pregnancy_outcome as status,
                did_animal_abort,
                did_animal_conceive,
                total_pregnancies,
                CASE 
                    WHEN pregnancy_outcome = 'Successful' THEN 'successful'
                    WHEN did_animal_abort = 1 THEN 'aborted'
                    WHEN pregnancy_outcome IS NULL THEN 'active'
                    ELSE 'unknown'
                END as outcome
            FROM pregnant_animals
            WHERE 1=1
        """
        params = {}

        if start_date:
            query += " AND DATE(COALESCE(conception_date, created_at)) >= :start_date"
            params["start_date"] = start_date

        if end_date:
            query += " AND DATE(COALESCE(conception_date, created_at)) <= :end_date"
            params["end_date"] = end_date

        if farm_id:
            query += " AND farm_id = :farm_id"
            params["farm_id"] = farm_id

        query += " ORDER BY COALESCE(conception_date, created_at) DESC"

        rows = session.execute(text(query), params).mappings().all()
        df = pd.DataFrame([dict(r) for r in rows]) if rows else pd.DataFrame()

        # Convert dates
        for col in ["conception_date", "expected_calving_date", "actual_calving_date"]:
            if col in df.columns:
                df[col] = pd.to_datetime(df[col], errors="coerce")

        return df


def compute_pregnancy_status_distribution(farm_id=None):
    """Count animals by reproductive status."""
    with get_session() as session:
        query = """
            SELECT 
                farm_id,
                status,
                COUNT(*) as count
            FROM animals
            WHERE is_pregnant = 1 OR status LIKE '%pregnant%' OR status LIKE '%lactating%'
        """
        params = {}

        if farm_id:
            query += " AND farm_id = :farm_id"
            params["farm_id"] = farm_id

        query += " GROUP BY farm_id, status"

        rows = session.execute(text(query), params).mappings().all()

        status_dist = {"pregnant": 0, "lactating": 0, "open": 0, "culled": 0}
        total = 0

        for row in rows:
            status_lower = row["status"].lower() if row["status"] else "open"

            if "pregnant" in status_lower:
                status_dist["pregnant"] += row["count"]
            elif "lactating" in status_lower or "milking" in status_lower:
                status_dist["lactating"] += row["count"]
            elif "culled" in status_lower or "dead" in status_lower:
                status_dist["culled"] += row["count"]
            else:
                status_dist["open"] += row["count"]

            total += row["count"]

        status_pct = {key: round((value / total * 100) if total > 0 else 0, 2) 
                      for key, value in status_dist.items()}

        return {"counts": status_dist, "percentages": status_pct, "total": total}


def compute_pregnancy_analytics(df):
    """Compute success rate, abort rate, avg gestation time, etc."""
    if df.empty:
        return {
            "total_pregnancies": 0,
            "successful": 0,
            "aborted": 0,
            "active": 0,
            "success_rate_pct": 0,
            "abort_rate_pct": 0,
            "avg_gestation_days": 0,
        }

    total = len(df)
    successful = len(df[df["outcome"] == "successful"])
    aborted = len(df[df["outcome"] == "aborted"])
    active = len(df[df["outcome"] == "active"])

    # Compute average gestation time
    successful_df = df[df["outcome"] == "successful"].copy()
    if not successful_df.empty:
        successful_df["gestation_days"] = (
            successful_df["actual_calving_date"] - successful_df["conception_date"]
        ).dt.days
        avg_gestation = round(successful_df["gestation_days"].mean(), 1)
    else:
        avg_gestation = 0

    return {
        "total_pregnancies": total,
        "successful": successful,
        "aborted": aborted,
        "active": active,
        "success_rate_pct": round((successful / total * 100) if total > 0 else 0, 2),
        "abort_rate_pct": round((aborted / total * 100) if total > 0 else 0, 2),
        "avg_gestation_days": avg_gestation,
    }


def compute_calving_interval(farm_id=None):
    """Compute average days between successive calvings per animal/farm/herd."""
    with get_session() as session:
        # MySQL 5.7 compatible: get all calvings, then process in Python
        query = """
            SELECT 
                p.farm_id,
                p.animal_id,
                p.born_date
            FROM pregnant_animals p
            WHERE p.pregnancy_outcome = 'Successful' AND p.born_date IS NOT NULL
        """
        params = {}

        if farm_id:
            query += " AND p.farm_id = :farm_id"
            params["farm_id"] = farm_id

        query += " ORDER BY p.farm_id, p.animal_id, p.born_date"

        rows = session.execute(text(query), params).mappings().all()

        if not rows:
            return {
                "herd_avg_days": 0,
                "farm_distribution": {},
                "animal_count": 0,
            }

        df = pd.DataFrame([dict(r) for r in rows])
        df["born_date"] = pd.to_datetime(df["born_date"])
        
        # Calculate intervals by grouping and sorting
        intervals = []
        for animal_id, animal_data in df.groupby("animal_id"):
            sorted_dates = sorted(animal_data["born_date"].values)
            for i in range(len(sorted_dates) - 1):
                interval_days = (pd.Timestamp(sorted_dates[i+1]) - pd.Timestamp(sorted_dates[i])).days
                farm_id_val = animal_data.iloc[0]["farm_id"]
                intervals.append({
                    "farm_id": farm_id_val,
                    "animal_id": animal_id,
                    "days_between": interval_days
                })

        if not intervals:
            return {
                "herd_avg_days": 0,
                "farm_distribution": {},
                "animal_count": 0,
            }

        intervals_df = pd.DataFrame(intervals)
        herd_avg = intervals_df["days_between"].mean()

        farm_dist = {}
        for farm_id_row, farm_data in intervals_df.groupby("farm_id"):
            farm_dist[str(farm_id_row)] = {
                "avg_calving_interval": round(farm_data["days_between"].mean(), 1),
                "animal_count": farm_data["animal_id"].nunique(),
                "min": int(farm_data["days_between"].min()),
                "max": int(farm_data["days_between"].max()),
            }

        return {
            "herd_avg_days": round(herd_avg, 1),
            "farm_distribution": farm_dist,
            "animal_count": intervals_df["animal_id"].nunique(),
        }


def compute_fertility_score(df):
    """Score herd fertility: conception attempts per successful calving."""
    if df.empty:
        return {"herd_fertility_score": 0, "farm_breakdown": {}}

    farm_breakdown = {}

    for farm_id, farm_data in df.groupby("farm_id"):
        total_pregnancies = len(farm_data)
        successful = len(farm_data[farm_data["outcome"] == "successful"])

        if successful > 0:
            fertility_score = round(total_pregnancies / successful, 2)
        else:
            fertility_score = 0 if total_pregnancies == 0 else 999

        farm_breakdown[str(farm_id)] = {
            "fertility_score": fertility_score,
            "total_pregnancies": total_pregnancies,
            "successful_conceptions": successful,
            "attempts_per_success": fertility_score,
        }

    total_preg_herd = len(df)
    successful_herd = len(df[df["outcome"] == "successful"])
    herd_fertility_score = round(total_preg_herd / successful_herd, 2) if successful_herd > 0 else 0

    return {
        "herd_fertility_score": herd_fertility_score,
        "farm_breakdown": farm_breakdown,
    }


def get_active_pregnancies(farm_id=None):
    """List current active pregnancies with stage and due date."""
    with get_session() as session:
        query = """
            SELECT 
                id as pregnancy_id,
                animal_id,
                farm_id,
                parent_v_id as animal_visual_id,
                conception_date,
                expected_calving_date,
                DATEDIFF(expected_calving_date, CURDATE()) as days_until_calving,
                CASE 
                    WHEN DATEDIFF(expected_calving_date, CURDATE()) > 180 THEN 'early_pregnancy'
                    WHEN DATEDIFF(expected_calving_date, CURDATE()) > 90 THEN 'mid_pregnancy'
                    WHEN DATEDIFF(expected_calving_date, CURDATE()) > 0 THEN 'late_pregnancy'
                    ELSE 'overdue'
                END as pregnancy_stage
            FROM pregnant_animals
            WHERE pregnancy_outcome IS NULL AND expected_calving_date IS NOT NULL
        """
        params = {}

        if farm_id:
            query += " AND farm_id = :farm_id"
            params["farm_id"] = farm_id

        query += " ORDER BY expected_calving_date ASC"

        rows = session.execute(text(query), params).mappings().all()

        pregnancies = []
        stage_dist = {"early_pregnancy": 0, "mid_pregnancy": 0, "late_pregnancy": 0, "overdue": 0}

        for row in rows:
            conception_date_str = None
            if row["conception_date"]:
                if hasattr(row["conception_date"], 'strftime'):
                    conception_date_str = row["conception_date"].strftime("%Y-%m-%d")
                else:
                    conception_date_str = str(row["conception_date"])
            
            expected_calving_str = None
            if row["expected_calving_date"]:
                if hasattr(row["expected_calving_date"], 'strftime'):
                    expected_calving_str = row["expected_calving_date"].strftime("%Y-%m-%d")
                else:
                    expected_calving_str = str(row["expected_calving_date"])
            
            pregnancies.append(
                {
                    "pregnancy_id": row["pregnancy_id"],
                    "animal_id": row["animal_id"],
                    "farm_id": row["farm_id"],
                    "animal_visual_id": row["animal_visual_id"],
                    "conception_date": conception_date_str,
                    "expected_calving_date": expected_calving_str,
                    "days_until_calving": row["days_until_calving"],
                    "pregnancy_stage": row["pregnancy_stage"],
                }
            )
            stage_dist[row["pregnancy_stage"]] += 1

        return {
            "pregnancy_count": len(pregnancies),
            "pregnancies": pregnancies,
            "stage_distribution": stage_dist,
        }


def generate_reproduction_report(days=365, farm_id=None):
    """Orchestrator: assemble complete reproduction report."""
    logger.info(f"Generating reproduction report for {days} days (farm_id={farm_id})")

    latest_date = _get_db_latest_date()
    start_date = latest_date - timedelta(days=days)

    pregnancy_df = get_pregnancy_data(farm_id=farm_id, start_date=start_date, end_date=latest_date)
    status_dist = compute_pregnancy_status_distribution(farm_id=farm_id)
    pregnancy_analytics = compute_pregnancy_analytics(pregnancy_df)
    calving_interval = compute_calving_interval(farm_id=farm_id)
    fertility_score = compute_fertility_score(pregnancy_df)
    active_pregnancies = get_active_pregnancies(farm_id=farm_id)

    report = {
        "period": {
            "start_date": start_date.strftime("%Y-%m-%d"),
            "end_date": latest_date.strftime("%Y-%m-%d"),
            "days": days,
        },
        "summary": {
            "active_pregnancies": active_pregnancies["pregnancy_count"],
            "avg_calving_interval_days": calving_interval["herd_avg_days"],
            "herd_fertility_score": fertility_score["herd_fertility_score"],
            "breeding_efficiency_pct": pregnancy_analytics["success_rate_pct"],
        },
        "pregnancy_status_distribution": {
            "counts": status_dist["counts"],
            "percentages": status_dist["percentages"],
            "total_females": status_dist["total"],
        },
        "pregnancy_analytics": pregnancy_analytics,
        "calving_interval": calving_interval,
        "fertility_score": fertility_score,
        "active_pregnancies": active_pregnancies,
    }

    settings = get_settings()
    output_dir = Path(settings.output_dir) / "reproduction"
    output_dir.mkdir(parents=True, exist_ok=True)

    timestamp = datetime.now().strftime("%Y%m%dT%H%M%SZ")
    output_file = output_dir / f"reproduction_report_{timestamp}.json"

    with open(output_file, "w") as f:
        json.dump(report, f, indent=2, default=str)

    logger.info(f"Reproduction report saved to {output_file}")

    return report
