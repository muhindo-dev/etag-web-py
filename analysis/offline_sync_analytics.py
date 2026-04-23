"""Offline sync reliability analytics for Batch 7.

This module analyzes the operational health of the offline change queue backed
by `animal_offline_changes`, surfacing sync reliability, queue age, and failure
patterns.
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
    """Return the latest offline change date, falling back to events max date."""
    with get_session() as session:
        offline_date = session.execute(text("SELECT MAX(created_at) FROM animal_offline_changes")).scalar()
        if offline_date:
            return offline_date.date() if hasattr(offline_date, "date") else offline_date

        events_date = session.execute(text("SELECT MAX(created_at) FROM events")).scalar()
        if events_date:
            return events_date.date() if hasattr(events_date, "date") else events_date

        return datetime.now().date()


def get_offline_sync_data(status=None, change_type=None, start_date=None, end_date=None):
    """Fetch offline queue records with computed processing and age fields."""
    with get_session() as session:
        query = """
            SELECT
                id,
                created_at,
                updated_at,
                local_id,
                animal_ids,
                change_type,
                change_data,
                changed_by_user_id,
                processing_by_user_id,
                status,
                error_message,
                timestamp,
                processed_at
            FROM animal_offline_changes
            WHERE 1=1
        """
        params = {}
        if start_date:
            query += " AND DATE(created_at) >= :start_date"
            params["start_date"] = start_date
        if end_date:
            query += " AND DATE(created_at) <= :end_date"
            params["end_date"] = end_date
        if status:
            query += " AND status = :status"
            params["status"] = status
        if change_type:
            query += " AND change_type = :change_type"
            params["change_type"] = change_type

        query += " ORDER BY created_at DESC"
        rows = session.execute(text(query), params).mappings().all()
        df = pd.DataFrame([dict(row) for row in rows]) if rows else pd.DataFrame()

        if df.empty:
            return df

        df["created_at"] = pd.to_datetime(df["created_at"], errors="coerce")
        df["updated_at"] = pd.to_datetime(df["updated_at"], errors="coerce")
        df["timestamp"] = pd.to_numeric(df["timestamp"], errors="coerce")
        df["processed_at"] = pd.to_numeric(df["processed_at"], errors="coerce")
        df["record_date"] = df["created_at"].dt.strftime("%Y-%m-%d")
        df["animals_affected"] = df["animal_ids"].apply(_count_animal_ids)
        df["processing_seconds"] = df.apply(_compute_processing_seconds, axis=1)
        df["queue_age_hours"] = df.apply(_compute_queue_age_hours, axis=1)
        df["error_signature"] = df["error_message"].fillna("").apply(_normalize_error_signature)
        return df


def _count_animal_ids(raw_value):
    try:
        data = json.loads(raw_value) if raw_value else []
        return len(data) if isinstance(data, list) else 0
    except Exception:
        return 0


def _compute_processing_seconds(row):
    try:
        start = float(row["timestamp"]) if pd.notna(row["timestamp"]) else None
        end = float(row["processed_at"]) if pd.notna(row["processed_at"]) else None
        if start is None or end is None:
            return None
        return round(max(0, end - start), 2)
    except Exception:
        return None


def _compute_queue_age_hours(row):
    try:
        created = row["created_at"]
        if pd.isna(created):
            return None
        if row.get("status") == "synced" and pd.notna(row.get("processed_at")):
            processed = datetime.fromtimestamp(float(row["processed_at"]))
            return round(max(0, (processed - created.to_pydatetime()).total_seconds()) / 3600, 2)
        return round(max(0, (datetime.now() - created.to_pydatetime()).total_seconds()) / 3600, 2)
    except Exception:
        return None


def _normalize_error_signature(message):
    if not message:
        return None
    normalized = str(message).strip().split(":")[0]
    return normalized[:120] if normalized else None


def compute_summary(df: pd.DataFrame):
    """Return high-level sync reliability metrics."""
    if df.empty:
        return {
            "total_changes": 0,
            "synced_changes": 0,
            "failed_changes": 0,
            "pending_changes": 0,
            "success_rate_pct": 0,
            "avg_processing_seconds": 0,
            "stale_queue_count": 0,
        }

    total = len(df)
    synced = int((df["status"] == "synced").sum())
    failed = int((df["status"] == "failed").sum())
    pending = int((df["status"] == "pending").sum())
    processing = df["processing_seconds"].dropna()
    stale_queue = df[(df["status"] != "synced") & (df["queue_age_hours"].fillna(0) >= 24)]

    return {
        "total_changes": int(total),
        "synced_changes": synced,
        "failed_changes": failed,
        "pending_changes": pending,
        "success_rate_pct": round((synced / total * 100) if total > 0 else 0, 2),
        "avg_processing_seconds": round(float(processing.mean()), 2) if not processing.empty else 0,
        "stale_queue_count": int(len(stale_queue)),
        "animals_affected": int(df["animals_affected"].sum()),
    }


def compute_status_breakdown(df: pd.DataFrame):
    """Break down queue status counts."""
    if df.empty:
        return {}
    return {str(key): int(value) for key, value in df["status"].value_counts(dropna=False).to_dict().items()}


def compute_change_type_breakdown(df: pd.DataFrame):
    """Break down queue behavior by change type."""
    if df.empty:
        return []

    results = []
    for change_type, type_df in df.groupby("change_type"):
        total = len(type_df)
        synced = int((type_df["status"] == "synced").sum())
        failed = int((type_df["status"] == "failed").sum())
        pending = int((type_df["status"] == "pending").sum())
        results.append(
            {
                "change_type": change_type,
                "total": int(total),
                "synced": synced,
                "failed": failed,
                "pending": pending,
                "success_rate_pct": round((synced / total * 100) if total > 0 else 0, 2),
                "avg_processing_seconds": round(float(type_df["processing_seconds"].dropna().mean()), 2)
                if not type_df["processing_seconds"].dropna().empty else 0,
            }
        )
    return sorted(results, key=lambda item: item["total"], reverse=True)


def compute_trends(df: pd.DataFrame):
    """Aggregate sync activity by day."""
    if df.empty:
        return []

    results = []
    for record_date, date_df in df.groupby("record_date"):
        total = len(date_df)
        synced = int((date_df["status"] == "synced").sum())
        failed = int((date_df["status"] == "failed").sum())
        pending = int((date_df["status"] == "pending").sum())
        results.append(
            {
                "date": record_date,
                "total": int(total),
                "synced": synced,
                "failed": failed,
                "pending": pending,
            }
        )
    return sorted(results, key=lambda item: item["date"])


def compute_failure_breakdown(df: pd.DataFrame):
    """Return failed rows grouped by error signature and change type."""
    if df.empty:
        return {"error_signatures": [], "recent_failures": []}

    failed_df = df[df["status"] == "failed"].copy()
    if failed_df.empty:
        return {"error_signatures": [], "recent_failures": []}

    signatures = []
    for signature, sig_df in failed_df.groupby(failed_df["error_signature"].fillna("unknown")):
        signatures.append(
            {
                "error_signature": signature,
                "failures": int(len(sig_df)),
                "change_types": sorted(sig_df["change_type"].dropna().unique().tolist()),
            }
        )

    recent_failures = []
    for _, row in failed_df.head(15).iterrows():
        recent_failures.append(
            {
                "id": int(row["id"]),
                "created_at": row["created_at"].strftime("%Y-%m-%d %H:%M:%S") if pd.notna(row["created_at"]) else None,
                "change_type": row["change_type"],
                "error_message": row["error_message"],
                "animals_affected": int(row["animals_affected"]),
            }
        )

    return {
        "error_signatures": sorted(signatures, key=lambda item: item["failures"], reverse=True),
        "recent_failures": recent_failures,
    }


def generate_offline_sync_report(days=365, status=None, change_type=None):
    """Build and persist the complete offline sync reliability report."""
    logger.info("Generating offline sync report for %s days (status=%s change_type=%s)", days, status, change_type)
    latest_date = _get_anchor_date()
    start_date = latest_date - timedelta(days=days)

    df = get_offline_sync_data(
        status=status,
        change_type=change_type,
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
        "status_breakdown": compute_status_breakdown(df),
        "change_type_breakdown": compute_change_type_breakdown(df),
        "trends": compute_trends(df),
        "failures": compute_failure_breakdown(df),
    }

    settings = get_settings()
    output_dir = Path(settings.output_dir) / "offline_sync"
    output_dir.mkdir(parents=True, exist_ok=True)

    timestamp = datetime.now().strftime("%Y%m%dT%H%M%SZ")
    output_file = output_dir / f"offline_sync_report_{timestamp}.json"
    with output_file.open("w") as handle:
        json.dump(report, handle, indent=2, default=str)

    logger.info("Offline sync report saved to %s", output_file)
    return report