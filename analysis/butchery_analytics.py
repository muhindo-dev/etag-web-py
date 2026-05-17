"""Butchery and packaging analytics builders.

Builds chart-ready datasets from slaughter, distribution, packaging,
and label-printing tables.
"""

from __future__ import annotations

from datetime import date, timedelta
from pathlib import Path
import json

import pandas as pd
from sqlalchemy import text

from config.db import get_session
from config.settings import get_output_path


OUTPUT_DIR = get_output_path("butchery")


def _get_db_latest_date() -> date:
    """Anchor butchery windows to the latest butchery operational date."""
    query = text(
        """
        SELECT GREATEST(
          COALESCE(MAX(DATE(created_at)), '1970-01-01'),
          COALESCE((SELECT MAX(packaging_date) FROM packaging_records), '1970-01-01')
        ) AS latest_date
        FROM slaughter_records
        """
    )
    with get_session() as session:
        row = session.execute(query).fetchone()
        if row and row[0]:
            val = row[0]
            return val if isinstance(val, date) else date.fromisoformat(str(val))
    return date.today()


def _fetch_df(query: str, params: dict | None = None) -> pd.DataFrame:
    with get_session() as session:
        result = session.execute(text(query), params or {})
        return pd.DataFrame(result.mappings().all())


def build_slaughter_overview(days_back: int = 180) -> pd.DataFrame:
    anchor = _get_db_latest_date()
    since = (anchor - timedelta(days=days_back)).isoformat()
    query = """
        SELECT
          COUNT(*) AS slaughter_records,
          SUM(CASE WHEN is_complete = 'Yes' THEN 1 ELSE 0 END) AS complete_records,
          SUM(CASE WHEN is_complete = 'No' THEN 1 ELSE 0 END) AS incomplete_records,
          SUM(CASE WHEN created_at >= :since THEN 1 ELSE 0 END) AS records_last_window
        FROM slaughter_records
    """
    df = _fetch_df(query, {"since": since})
    if df.empty:
        return df

    total = float(df.at[0, "slaughter_records"] or 0)
    completed = float(df.at[0, "complete_records"] or 0)
    df["completion_rate_pct"] = round((completed / total) * 100.0, 2) if total else 0.0
    df["anchor_date"] = anchor.isoformat()
    df["window_days"] = days_back
    return df


def build_distribution_cut_mix(days_back: int = 180) -> pd.DataFrame:
    anchor = _get_db_latest_date()
    since = (anchor - timedelta(days=days_back)).isoformat()
    query = """
        SELECT
          COALESCE(cut_type, 'Unknown') AS cut_type,
          COUNT(*) AS rows_count,
          SUM(COALESCE(CAST(current_weight AS DECIMAL(10,2)), 0)) AS total_current_weight,
          SUM(COALESCE(CAST(original_weight AS DECIMAL(10,2)), 0)) AS total_original_weight
        FROM slaughter_distribution_records
        WHERE slaughter_date >= :since
        GROUP BY COALESCE(cut_type, 'Unknown')
        ORDER BY rows_count DESC
    """
    df = _fetch_df(query, {"since": since})
    if df.empty:
        return df

    total_rows = max(float(df["rows_count"].sum()), 1.0)
    df["mix_pct"] = (df["rows_count"] / total_rows * 100.0).round(2)
    return df


def build_packaging_throughput(days_back: int = 180) -> pd.DataFrame:
    anchor = _get_db_latest_date()
    since = (anchor - timedelta(days=days_back)).isoformat()
    query = """
        SELECT
          packaging_date,
          COUNT(*) AS packages_count,
          SUM(COALESCE(total_weight, 0)) AS total_weight
        FROM packaging_records
        WHERE packaging_date >= :since
        GROUP BY packaging_date
        ORDER BY packaging_date
    """
    df = _fetch_df(query, {"since": since})
    if not df.empty:
        df["packaging_date"] = pd.to_datetime(df["packaging_date"], errors="coerce").dt.strftime("%Y-%m-%d")
        df["total_weight"] = pd.to_numeric(df["total_weight"], errors="coerce").fillna(0.0).round(2)
    return df


def build_label_task_summary() -> pd.DataFrame:
    query = """
        SELECT
          COALESCE(status, 'Unknown') AS status,
          COUNT(*) AS task_count,
          SUM(COALESCE(total_labels, 0)) AS total_labels,
          SUM(COALESCE(generated_labels, 0)) AS generated_labels
        FROM label_printing_tasks
        GROUP BY COALESCE(status, 'Unknown')
        ORDER BY task_count DESC
    """
    df = _fetch_df(query)
    if df.empty:
        return df

    df["completion_ratio"] = df.apply(
        lambda r: round(float(r["generated_labels"] or 0) / float(r["total_labels"] or 1), 4),
        axis=1,
    )
    return df


def build_butchery_summary(days_back: int = 180) -> dict[str, pd.DataFrame]:
    return {
        "slaughter_overview": build_slaughter_overview(days_back),
        "distribution_cut_mix": build_distribution_cut_mix(days_back),
        "packaging_throughput": build_packaging_throughput(days_back),
        "label_tasks": build_label_task_summary(),
    }


def save_butchery_artifacts(datasets: dict[str, pd.DataFrame], run_ts: str, days_back: int) -> dict[str, str]:
    OUTPUT_DIR.mkdir(parents=True, exist_ok=True)
    saved: dict[str, str] = {}

    for name, df in datasets.items():
        path = OUTPUT_DIR / f"{name}_{run_ts}.json"
        path.write_text(df.to_json(orient="records", date_format="iso", default_handler=str))
        saved[name] = str(path)

    summary_path = OUTPUT_DIR / f"butchery_summary_{run_ts}.json"
    summary_payload = {
        "run_ts": run_ts,
        "days_back": days_back,
        "files": saved,
        "row_counts": {k: int(len(v)) for k, v in datasets.items()},
    }
    summary_path.write_text(json.dumps(summary_payload, indent=2, default=str))
    saved["summary"] = str(summary_path)
    return saved
