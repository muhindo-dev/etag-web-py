"""Advanced anomaly detectors for finance, reproduction, and butchery operations."""

from __future__ import annotations

from dataclasses import asdict
from datetime import date, datetime, timedelta, timezone
from pathlib import Path
import json

import pandas as pd
from sqlalchemy import text

from analysis.statistics import detect_outliers_iqr
from config.db import get_session
from anomaly.detector import AnomalyReport, AnomalySignal
from config.settings import get_output_path


OUTPUT_DIR = get_output_path("anomalies")


def _get_anchor_date() -> date:
    query = text(
        """
        SELECT GREATEST(
            COALESCE((SELECT MAX(DATE(created_at)) FROM events), '1970-01-01'),
            COALESCE((SELECT MAX(DATE(created_at)) FROM transactions), '1970-01-01'),
            COALESCE((SELECT MAX(DATE(created_at)) FROM slaughter_records), '1970-01-01'),
            COALESCE((SELECT MAX(packaging_date) FROM packaging_records), '1970-01-01')
        ) AS latest
        """
    )
    with get_session() as session:
        row = session.execute(query).fetchone()
        if row and row[0]:
            val = row[0]
            return val if isinstance(val, date) else date.fromisoformat(str(val))
    return date.today()


def detect_finance_anomalies(days_back: int = 180) -> list[AnomalySignal]:
    anchor = _get_anchor_date()
    since = (anchor - timedelta(days=days_back)).isoformat()
    query = text(
        """
        SELECT farm_id, amount, is_income, transaction_date, description
        FROM transactions
        WHERE transaction_date >= :since
        ORDER BY farm_id, transaction_date
        """
    )
    with get_session() as session:
        df = pd.DataFrame(session.execute(query, {"since": since}).mappings().all())

    if df.empty:
        return []

    df["amount"] = pd.to_numeric(df["amount"], errors="coerce").fillna(0.0)
    df["abs_amount"] = df["amount"].abs()
    signals: list[AnomalySignal] = []

    for farm_id, group in df.groupby("farm_id"):
        if len(group) < 4:
            continue
        outliers = detect_outliers_iqr(group["abs_amount"], multiplier=1.8)
        for _, row in group[outliers].iterrows():
            severity = "high" if row["abs_amount"] > group["abs_amount"].median() * 3 else "medium"
            direction_issue = (row["is_income"] == 1 and row["amount"] < 0) or (row["is_income"] == 0 and row["amount"] > 0)
            reason = f"Unusual transaction size: {float(row['amount']):.2f}"
            if direction_issue:
                reason += "; income/expense sign mismatch"
                severity = "high"
            signals.append(AnomalySignal(
                entity_id=int(farm_id),
                entity_type="farm",
                anomaly_type="finance",
                severity=severity,
                metric_value=round(float(row["amount"]), 2),
                expected_range=(round(float(group["abs_amount"].quantile(0.25)), 2), round(float(group["abs_amount"].quantile(0.75)), 2)),
                detection_method="iqr",
                reason=reason,
                recommended_action="Review transaction category, sign convention, and approval trail",
                detected_on=anchor.isoformat(),
            ))
    return signals


def detect_reproduction_anomalies() -> list[AnomalySignal]:
    query = text(
        """
        SELECT
            a.farm_id,
            COUNT(*) AS pregnancies,
            SUM(CASE WHEN p.did_animal_abort = 'Yes' OR p.current_status = 'Aborted' THEN 1 ELSE 0 END) AS abortions,
            SUM(CASE WHEN p.expected_calving_date IS NULL THEN 1 ELSE 0 END) AS missing_expected_dates
        FROM pregnant_animals p
        LEFT JOIN animals a ON a.id = p.animal_id
        GROUP BY a.farm_id
        """
    )
    with get_session() as session:
        df = pd.DataFrame(session.execute(query).mappings().all())

    if df.empty:
        return []

    signals: list[AnomalySignal] = []
    for _, row in df.iterrows():
        farm_id = row.get("farm_id")
        if pd.isna(farm_id):
            continue
        pregnancies = float(row.get("pregnancies", 0) or 0)
        if pregnancies <= 0:
            continue
        abortions = float(row.get("abortions", 0) or 0)
        missing_dates = float(row.get("missing_expected_dates", 0) or 0)
        abortion_ratio = abortions / pregnancies
        if abortion_ratio >= 0.40 or missing_dates >= 5:
            severity = "high" if abortion_ratio >= 0.50 else "medium"
            reason = f"High abortion ratio: {abortions:.0f}/{pregnancies:.0f} pregnancies"
            if missing_dates >= 5:
                reason += f"; {missing_dates:.0f} records missing expected calving date"
            signals.append(AnomalySignal(
                entity_id=int(farm_id),
                entity_type="farm",
                anomaly_type="reproduction",
                severity=severity,
                metric_value=round(abortion_ratio, 4),
                expected_range=(0.0, 0.25),
                detection_method="rule_based",
                reason=reason,
                recommended_action="Review breeding practices, pregnancy follow-up, and abortion causes",
                detected_on=_get_anchor_date().isoformat(),
            ))
    return signals


def detect_butchery_anomalies(days_back: int = 365) -> list[AnomalySignal]:
    anchor = _get_anchor_date()
    since = (anchor - timedelta(days=days_back)).isoformat()
    signals: list[AnomalySignal] = []

    slaughter_query = text(
        """
        SELECT id, available_weight, is_complete, post_grade, created_at
        FROM slaughter_records
        WHERE created_at >= :since
        """
    )
    packaging_query = text(
        """
        SELECT id, total_weight, status, packaging_date
        FROM packaging_records
        WHERE packaging_date >= :since
        """
    )

    with get_session() as session:
        slaughter = pd.DataFrame(session.execute(slaughter_query, {"since": since}).mappings().all())
        packaging = pd.DataFrame(session.execute(packaging_query, {"since": since}).mappings().all())

    if not slaughter.empty:
        slaughter["available_weight"] = pd.to_numeric(slaughter["available_weight"], errors="coerce")
        bad_weight = slaughter[slaughter["available_weight"] < 0]
        for _, row in bad_weight.iterrows():
            signals.append(AnomalySignal(
                entity_id=int(row["id"]),
                entity_type="operation",
                anomaly_type="butchery",
                severity="high",
                metric_value=round(float(row["available_weight"]), 2),
                expected_range=(0.0, None),
                detection_method="rule_based",
                reason="Negative available carcass weight detected",
                recommended_action="Reconcile carcass allocation and downstream distribution weights",
                detected_on=anchor.isoformat(),
            ))
        incomplete_with_grade = slaughter[(slaughter["is_complete"] == "No") & slaughter["post_grade"].notna()]
        for _, row in incomplete_with_grade.iterrows():
            signals.append(AnomalySignal(
                entity_id=int(row["id"]),
                entity_type="operation",
                anomaly_type="butchery",
                severity="medium",
                metric_value=None,
                expected_range=None,
                detection_method="rule_based",
                reason="Incomplete slaughter record contains post-grade fields",
                recommended_action="Check workflow completion flags and post-slaughter data entry",
                detected_on=anchor.isoformat(),
            ))

    if not packaging.empty:
        packaging["total_weight"] = pd.to_numeric(packaging["total_weight"], errors="coerce").fillna(0.0)
        outliers = detect_outliers_iqr(packaging["total_weight"], multiplier=1.8) if len(packaging) >= 4 else pd.Series([False] * len(packaging), index=packaging.index)
        for _, row in packaging[outliers].iterrows():
            severity = "high" if float(row["total_weight"]) <= 0 else "medium"
            signals.append(AnomalySignal(
                entity_id=int(row["id"]),
                entity_type="operation",
                anomaly_type="butchery",
                severity=severity,
                metric_value=round(float(row["total_weight"]), 2),
                expected_range=(round(float(packaging["total_weight"].quantile(0.25)), 2), round(float(packaging["total_weight"].quantile(0.75)), 2)),
                detection_method="iqr",
                reason="Packaging total weight outlier",
                recommended_action="Verify package composition totals and barcode batch integrity",
                detected_on=anchor.isoformat(),
            ))
    return signals


def run_advanced_anomaly_detection(days_back: int = 180) -> AnomalyReport:
    finance = detect_finance_anomalies(days_back)
    reproduction = detect_reproduction_anomalies()
    butchery = detect_butchery_anomalies(max(days_back, 365))
    all_signals = finance + reproduction + butchery

    severity_weight = {"high": 3, "medium": 2, "low": 1}
    risk_ranking: dict[int, dict] = {}
    for signal in all_signals:
        key = signal.entity_id
        if key not in risk_ranking:
            risk_ranking[key] = {"farm_id": key, "risk_score": 0, "signal_count": 0, "top_severity": "low"}
        risk_ranking[key]["risk_score"] += severity_weight.get(signal.severity, 1)
        risk_ranking[key]["signal_count"] += 1
        if severity_weight.get(signal.severity, 1) > severity_weight.get(risk_ranking[key]["top_severity"], 1):
            risk_ranking[key]["top_severity"] = signal.severity

    return AnomalyReport(
        generated_at=datetime.now(timezone.utc).isoformat(),
        days_analyzed=days_back,
        total_signals=len(all_signals),
        high_severity=sum(1 for s in all_signals if s.severity == "high"),
        medium_severity=sum(1 for s in all_signals if s.severity == "medium"),
        low_severity=sum(1 for s in all_signals if s.severity == "low"),
        signals=all_signals,
        farm_risk_ranking=sorted(risk_ranking.values(), key=lambda x: x["risk_score"], reverse=True),
    )


def save_advanced_anomaly_report(report: AnomalyReport) -> Path:
    OUTPUT_DIR.mkdir(parents=True, exist_ok=True)
    run_ts = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ")
    path = OUTPUT_DIR / f"advanced_anomaly_report_{run_ts}.json"
    path.write_text(json.dumps(asdict(report), indent=2, default=str))
    return path


if __name__ == "__main__":
    report = run_advanced_anomaly_detection(days_back=180)
    path = save_advanced_anomaly_report(report)
    print(f"Signals: {report.total_signals} | High={report.high_severity} Medium={report.medium_severity} Low={report.low_severity}")
    print(f"Saved: {path}")
