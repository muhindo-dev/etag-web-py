"""Baseline anomaly detection engine using z-score and IQR methods."""

from __future__ import annotations

import logging
from dataclasses import dataclass, field
from datetime import date, timedelta
from typing import Any

import pandas as pd
from sqlalchemy import text

from config.db import get_session
from analysis.statistics import detect_outliers_iqr, detect_outliers_zscore

logger = logging.getLogger(__name__)


# ============================================================================
# Data Classes
# ============================================================================

@dataclass
class AnomalySignal:
    """A single detected anomaly for a farm or animal."""
    entity_id: int
    entity_type: str            # 'farm' | 'animal'
    anomaly_type: str           # 'milk' | 'weight' | 'data_entry' | 'activity'
    severity: str               # 'low' | 'medium' | 'high'
    metric_value: float | None
    expected_range: tuple[float, float] | None
    detection_method: str       # 'zscore' | 'iqr'
    reason: str
    recommended_action: str
    detected_on: str = field(default_factory=lambda: date.today().isoformat())


@dataclass
class AnomalyReport:
    """Full anomaly detection run output."""
    generated_at: str
    days_analyzed: int
    total_signals: int
    high_severity: int
    medium_severity: int
    low_severity: int
    signals: list[AnomalySignal]
    farm_risk_ranking: list[dict[str, Any]]


# ============================================================================
# Data Fetchers
# ============================================================================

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


def _fetch_farm_daily_milk(days_back: int = 30) -> pd.DataFrame:
    """Fetch daily milk totals per farm."""
    anchor = _get_db_latest_date()
    since = (anchor - timedelta(days=days_back)).isoformat()
    query = text("""
        SELECT farm_id, DATE(created_at) AS event_date, SUM(milk) AS daily_milk
        FROM events
        WHERE type = 'Milking'
          AND milk IS NOT NULL AND milk > 0
          AND created_at >= :since
        GROUP BY farm_id, DATE(created_at)
        ORDER BY farm_id, event_date
    """)
    with get_session() as session:
        result = session.execute(query, {"since": since})
        return pd.DataFrame(result.mappings().all())


def _fetch_farm_daily_activity(days_back: int = 30) -> pd.DataFrame:
    """Fetch daily event count per farm (activity anomaly baseline)."""
    anchor = _get_db_latest_date()
    since = (anchor - timedelta(days=days_back)).isoformat()
    query = text("""
        SELECT farm_id, DATE(created_at) AS event_date, COUNT(*) AS event_count
        FROM events
        WHERE created_at >= :since
        GROUP BY farm_id, DATE(created_at)
        ORDER BY farm_id, event_date
    """)
    with get_session() as session:
        result = session.execute(query, {"since": since})
        return pd.DataFrame(result.mappings().all())


def _fetch_animal_weights(days_back: int = 60) -> pd.DataFrame:
    """Fetch animal weight readings for weight anomaly detection."""
    anchor = _get_db_latest_date()
    since = (anchor - timedelta(days=days_back)).isoformat()
    query = text("""
        SELECT farm_id, animal_id, weight, DATE(created_at) AS event_date
        FROM events
        WHERE weight IS NOT NULL AND weight > 0
          AND created_at >= :since
        ORDER BY farm_id, animal_id, event_date
    """)
    with get_session() as session:
        result = session.execute(query, {"since": since})
        return pd.DataFrame(result.mappings().all())


def _fetch_data_entry_issues() -> pd.DataFrame:
    """Detect data-entry anomalies: future dates, impossible values, missing key IDs."""
    query = text("""
        SELECT
            farm_id,
            COUNT(*) AS total,
            SUM(CASE WHEN created_at > NOW() THEN 1 ELSE 0 END)      AS future_dates,
            SUM(CASE WHEN milk < 0 THEN 1 ELSE 0 END)                AS negative_milk,
            SUM(CASE WHEN weight < 0 THEN 1 ELSE 0 END)              AS negative_weight,
            SUM(CASE WHEN animal_id IS NULL THEN 1 ELSE 0 END)       AS missing_animal_id,
            SUM(CASE WHEN type IS NULL OR type = '' THEN 1 ELSE 0 END) AS missing_type
        FROM events
        WHERE created_at >= DATE_SUB((SELECT MAX(created_at) FROM events), INTERVAL 30 DAY)
        GROUP BY farm_id
        HAVING (
            SUM(CASE WHEN created_at > NOW() THEN 1 ELSE 0 END) +
            SUM(CASE WHEN milk < 0 THEN 1 ELSE 0 END) +
            SUM(CASE WHEN weight < 0 THEN 1 ELSE 0 END) +
            SUM(CASE WHEN animal_id IS NULL THEN 1 ELSE 0 END) +
            SUM(CASE WHEN type IS NULL OR type = '' THEN 1 ELSE 0 END)
        ) > 0
        ORDER BY (
            SUM(CASE WHEN created_at > NOW() THEN 1 ELSE 0 END) +
            SUM(CASE WHEN milk < 0 THEN 1 ELSE 0 END) +
            SUM(CASE WHEN weight < 0 THEN 1 ELSE 0 END)
        ) DESC
    """)
    with get_session() as session:
        result = session.execute(query)
        return pd.DataFrame(result.mappings().all())


# ============================================================================
# Anomaly Detectors
# ============================================================================

def _severity_from_zscore(z: float) -> str:
    if abs(z) >= 4.0:
        return "high"
    elif abs(z) >= 3.0:
        return "medium"
    return "low"


def detect_milk_anomalies(days_back: int = 30, zscore_threshold: float = 2.5) -> list[AnomalySignal]:
    """
    Detect farms with anomalous daily milk production (z-score method).

    Flags farms where recent daily milk deviates significantly from their own baseline.
    """
    df = _fetch_farm_daily_milk(days_back)
    if df.empty:
        return []

    df["daily_milk"] = pd.to_numeric(df["daily_milk"], errors="coerce")
    signals: list[AnomalySignal] = []

    for farm_id, group in df.groupby("farm_id"):
        series = group["daily_milk"].dropna()
        if len(series) < 5:
            continue  # Not enough data for meaningful z-score

        outliers = detect_outliers_zscore(series, threshold=zscore_threshold)
        outlier_values = series[outliers]

        if outlier_values.empty:
            continue

        mean_val = float(series.mean())
        std_val = float(series.std())
        q25, q75 = float(series.quantile(0.25)), float(series.quantile(0.75))

        for val in outlier_values:
            z = abs((val - mean_val) / std_val) if std_val > 0 else 0
            direction = "spike" if val > mean_val else "drop"
            signals.append(AnomalySignal(
                entity_id=int(farm_id),
                entity_type="farm",
                anomaly_type="milk",
                severity=_severity_from_zscore(z),
                metric_value=round(float(val), 2),
                expected_range=(round(q25, 2), round(q75, 2)),
                detection_method="zscore",
                reason=f"Daily milk {direction}: {val:.1f}L vs farm avg {mean_val:.1f}L (z={z:.2f})",
                recommended_action=(
                    "Investigate equipment/animal health" if direction == "drop"
                    else "Verify data entry accuracy"
                ),
            ))

    return signals


def detect_activity_anomalies(days_back: int = 30) -> list[AnomalySignal]:
    """
    Detect farms with sudden surge or drop in daily event activity (IQR method).
    """
    df = _fetch_farm_daily_activity(days_back)
    if df.empty:
        return []

    df["event_count"] = pd.to_numeric(df["event_count"], errors="coerce")
    signals: list[AnomalySignal] = []

    for farm_id, group in df.groupby("farm_id"):
        series = group["event_count"].dropna()
        if len(series) < 5:
            continue

        outliers = detect_outliers_iqr(series, multiplier=2.0)
        outlier_vals = series[outliers]

        if outlier_vals.empty:
            continue

        q25, q75 = float(series.quantile(0.25)), float(series.quantile(0.75))
        mean_val = float(series.mean())

        for val in outlier_vals:
            direction = "surge" if val > mean_val else "drop"
            severity = "high" if abs(val - mean_val) > 2 * mean_val else "medium"
            signals.append(AnomalySignal(
                entity_id=int(farm_id),
                entity_type="farm",
                anomaly_type="activity",
                severity=severity,
                metric_value=round(float(val), 0),
                expected_range=(round(q25, 0), round(q75, 0)),
                detection_method="iqr",
                reason=f"Activity {direction}: {val:.0f} events vs normal {q25:.0f}–{q75:.0f}",
                recommended_action=(
                    "Check for bulk data imports or system error" if direction == "surge"
                    else "Check farm connectivity or data collection gap"
                ),
            ))

    return signals


def detect_weight_anomalies(days_back: int = 60, zscore_threshold: float = 3.0) -> list[AnomalySignal]:
    """
    Detect individual animal weight readings that are extreme outliers (z-score per farm).
    """
    df = _fetch_animal_weights(days_back)
    if df.empty:
        return []

    df["weight"] = pd.to_numeric(df["weight"], errors="coerce")
    signals: list[AnomalySignal] = []

    for farm_id, group in df.groupby("farm_id"):
        series = group["weight"].dropna()
        if len(series) < 5:
            continue

        outliers = detect_outliers_zscore(series, threshold=zscore_threshold)
        if not outliers.any():
            continue

        mean_val = float(series.mean())
        std_val = float(series.std())
        q25, q75 = float(series.quantile(0.25)), float(series.quantile(0.75))
        outlier_rows = group[outliers]

        for _, row in outlier_rows.iterrows():
            val = float(row["weight"])
            z = abs((val - mean_val) / std_val) if std_val > 0 else 0
            signals.append(AnomalySignal(
                entity_id=int(farm_id),
                entity_type="farm",
                anomaly_type="weight",
                severity=_severity_from_zscore(z),
                metric_value=round(val, 1),
                expected_range=(round(q25, 1), round(q75, 1)),
                detection_method="zscore",
                reason=f"Extreme weight reading: {val:.1f}kg vs farm norm {mean_val:.1f}kg (z={z:.2f})",
                recommended_action="Verify scale calibration and confirm animal ID is correct",
            ))

    return signals


def detect_data_entry_anomalies() -> list[AnomalySignal]:
    """
    Detect data-entry quality issues: future timestamps, negative values, missing IDs.
    """
    df = _fetch_data_entry_issues()
    if df.empty:
        return []

    signals: list[AnomalySignal] = []
    for _, row in df.iterrows():
        farm_id = int(row["farm_id"])
        issues = []
        if int(row.get("future_dates", 0)) > 0:
            issues.append(f"{row['future_dates']} future-dated records")
        if int(row.get("negative_milk", 0)) > 0:
            issues.append(f"{row['negative_milk']} negative milk values")
        if int(row.get("negative_weight", 0)) > 0:
            issues.append(f"{row['negative_weight']} negative weight values")
        if int(row.get("missing_animal_id", 0)) > 0:
            issues.append(f"{row['missing_animal_id']} events missing animal_id")

        total_issues = sum([
            int(row.get("future_dates", 0)),
            int(row.get("negative_milk", 0)),
            int(row.get("negative_weight", 0)),
            int(row.get("missing_animal_id", 0)),
            int(row.get("missing_type", 0)),
        ])

        severity = "high" if total_issues > 10 else ("medium" if total_issues > 3 else "low")

        signals.append(AnomalySignal(
            entity_id=farm_id,
            entity_type="farm",
            anomaly_type="data_entry",
            severity=severity,
            metric_value=float(total_issues),
            expected_range=(0.0, 0.0),
            detection_method="rule_based",
            reason="; ".join(issues),
            recommended_action="Review recent data entries for this farm and correct invalid records",
        ))

    return signals


# ============================================================================
# Main Orchestrator
# ============================================================================

def run_anomaly_detection(days_back: int = 30) -> AnomalyReport:
    """
    Run all anomaly detectors and return consolidated report.
    """
    from datetime import datetime, timezone

    logger.info("Detecting milk anomalies...")
    milk_signals = detect_milk_anomalies(days_back)

    logger.info("Detecting activity anomalies...")
    activity_signals = detect_activity_anomalies(days_back)

    logger.info("Detecting weight anomalies...")
    weight_signals = detect_weight_anomalies(days_back)

    logger.info("Detecting data-entry anomalies...")
    entry_signals = detect_data_entry_anomalies()

    all_signals = milk_signals + activity_signals + weight_signals + entry_signals

    # Build farm risk ranking (sum of signals per farm, weighted by severity)
    severity_weight = {"high": 3, "medium": 2, "low": 1}
    farm_risk: dict[int, dict] = {}
    for signal in all_signals:
        fid = signal.entity_id
        if fid not in farm_risk:
            farm_risk[fid] = {"farm_id": fid, "risk_score": 0, "signal_count": 0, "top_severity": "low"}
        farm_risk[fid]["risk_score"] += severity_weight.get(signal.severity, 1)
        farm_risk[fid]["signal_count"] += 1
        if severity_weight.get(signal.severity, 1) > severity_weight.get(farm_risk[fid]["top_severity"], 1):
            farm_risk[fid]["top_severity"] = signal.severity

    risk_ranking = sorted(farm_risk.values(), key=lambda x: x["risk_score"], reverse=True)

    return AnomalyReport(
        generated_at=datetime.now(timezone.utc).isoformat(),
        days_analyzed=days_back,
        total_signals=len(all_signals),
        high_severity=sum(1 for s in all_signals if s.severity == "high"),
        medium_severity=sum(1 for s in all_signals if s.severity == "medium"),
        low_severity=sum(1 for s in all_signals if s.severity == "low"),
        signals=all_signals,
        farm_risk_ranking=risk_ranking,
    )


if __name__ == "__main__":
    report = run_anomaly_detection(days_back=30)
    print(f"\nAnomaly Report Summary")
    print(f"  Total signals: {report.total_signals}")
    print(f"  High: {report.high_severity}  Medium: {report.medium_severity}  Low: {report.low_severity}")
    print(f"  Top 5 at-risk farms:")
    for r in report.farm_risk_ranking[:5]:
        print(f"    Farm {r['farm_id']}: score={r['risk_score']} ({r['signal_count']} signals, top={r['top_severity']})")
