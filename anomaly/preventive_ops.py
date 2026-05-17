"""Preventive-health and offline-operations anomaly signals for Batch 7."""

from __future__ import annotations

from dataclasses import asdict
from datetime import date, datetime, timedelta, timezone
from pathlib import Path
import json

import pandas as pd
from sqlalchemy import text

from anomaly.detector import AnomalyReport, AnomalySignal
from config.db import get_session
from config.settings import get_output_path


OUTPUT_DIR = get_output_path("anomalies")


def _get_anchor_date() -> date:
    """Return the latest operational date across vaccination/offline/events."""
    query = text(
        """
        SELECT GREATEST(
            COALESCE((SELECT MAX(DATE(created_at)) FROM farm_vaccination_records), '1970-01-01'),
            COALESCE((SELECT MAX(DATE(created_at)) FROM animal_offline_changes), '1970-01-01'),
            COALESCE((SELECT MAX(DATE(created_at)) FROM events), '1970-01-01')
        ) AS latest
        """
    )
    with get_session() as session:
        row = session.execute(query).fetchone()
        if row and row[0]:
            val = row[0]
            return val if isinstance(val, date) else date.fromisoformat(str(val))
    return date.today()


def _fetch_vaccination_rollup(days_back: int = 365) -> pd.DataFrame:
    anchor = _get_anchor_date()
    since = (anchor - timedelta(days=days_back)).isoformat()
    query = text(
        """
        SELECT
            farm_id,
            district_id,
            COUNT(*) AS records,
            SUM(COALESCE(number_of_doses, 0)) AS total_doses,
            SUM(COALESCE(number_of_animals_vaccinated, 0)) AS total_animals_vaccinated
        FROM farm_vaccination_records
        WHERE DATE(created_at) >= :since
        GROUP BY farm_id, district_id
        """
    )
    with get_session() as session:
        return pd.DataFrame(session.execute(query, {"since": since}).mappings().all())


def _fetch_offline_changes(days_back: int = 365) -> pd.DataFrame:
    anchor = _get_anchor_date()
    since = (anchor - timedelta(days=days_back)).isoformat()
    query = text(
        """
        SELECT
            id,
            created_at,
            local_id,
            change_type,
            changed_by_user_id,
            status,
            error_message,
            timestamp,
            processed_at
        FROM animal_offline_changes
        WHERE DATE(created_at) >= :since
        ORDER BY created_at DESC
        """
    )
    with get_session() as session:
        return pd.DataFrame(session.execute(query, {"since": since}).mappings().all())


def _compute_queue_age_hours(row: pd.Series) -> float | None:
    try:
        created_at = pd.to_datetime(row.get("created_at"), errors="coerce")
        if pd.isna(created_at):
            return None
        status = str(row.get("status", "")).lower()
        if status == "synced" and pd.notna(row.get("processed_at")):
            processed = datetime.fromtimestamp(float(row["processed_at"]))
            return round(max(0, (processed - created_at.to_pydatetime()).total_seconds()) / 3600, 2)
        return round(max(0, (datetime.now() - created_at.to_pydatetime()).total_seconds()) / 3600, 2)
    except Exception:
        return None


def detect_vaccination_gap_signals(days_back: int = 365) -> list[AnomalySignal]:
    df = _fetch_vaccination_rollup(days_back)
    if df.empty:
        return []

    df["total_doses"] = pd.to_numeric(df["total_doses"], errors="coerce").fillna(0.0)
    df["total_animals_vaccinated"] = pd.to_numeric(df["total_animals_vaccinated"], errors="coerce").fillna(0.0)
    df["records"] = pd.to_numeric(df["records"], errors="coerce").fillna(0)
    df["dose_ratio"] = df.apply(
        lambda row: float(row["total_doses"]) / float(row["total_animals_vaccinated"])
        if float(row["total_animals_vaccinated"]) > 0
        else 0.0,
        axis=1,
    )

    anchor = _get_anchor_date().isoformat()
    signals: list[AnomalySignal] = []

    non_zero = df[df["total_animals_vaccinated"] > 0]["total_animals_vaccinated"]
    baseline = float(non_zero.median()) if not non_zero.empty else 0.0
    low_threshold = max(10.0, baseline * 0.25)

    for _, row in df.iterrows():
        farm_id = int(row["farm_id"])
        vaccinated = float(row["total_animals_vaccinated"])
        doses = float(row["total_doses"])
        ratio = float(row["dose_ratio"])
        records = int(row["records"])

        if vaccinated > 0 and vaccinated < low_threshold:
            severity = "high" if vaccinated < max(5.0, baseline * 0.10) else "medium"
            signals.append(
                AnomalySignal(
                    entity_id=farm_id,
                    entity_type="farm",
                    anomaly_type="preventive_health",
                    severity=severity,
                    metric_value=round(vaccinated, 2),
                    expected_range=(round(low_threshold, 2), None),
                    detection_method="peer_baseline",
                    reason=f"Low vaccination activity: {vaccinated:.0f} animals vs peer threshold {low_threshold:.0f}",
                    recommended_action="Schedule targeted vaccination follow-up and confirm stock availability",
                    detected_on=anchor,
                )
            )

        if vaccinated >= 20 and (ratio < 0.85 or ratio > 1.15):
            severity = "high" if ratio < 0.70 or ratio > 1.30 else "medium"
            signals.append(
                AnomalySignal(
                    entity_id=farm_id,
                    entity_type="farm",
                    anomaly_type="preventive_health",
                    severity=severity,
                    metric_value=round(ratio, 4),
                    expected_range=(0.85, 1.15),
                    detection_method="rule_based",
                    reason=f"Dose-to-animal mismatch: {doses:.0f} doses for {vaccinated:.0f} animals (ratio {ratio:.2f})",
                    recommended_action="Audit campaign records for duplicate doses or missing vaccinated-animal entries",
                    detected_on=anchor,
                )
            )

        if records <= 1 and vaccinated > 0:
            signals.append(
                AnomalySignal(
                    entity_id=farm_id,
                    entity_type="farm",
                    anomaly_type="preventive_health",
                    severity="low",
                    metric_value=float(records),
                    expected_range=(2.0, None),
                    detection_method="rule_based",
                    reason="Sparse vaccination reporting in lookback window",
                    recommended_action="Verify whether additional campaign records are pending sync",
                    detected_on=anchor,
                )
            )

    return signals


def detect_offline_sync_risk_signals(days_back: int = 365) -> list[AnomalySignal]:
    df = _fetch_offline_changes(days_back)
    if df.empty:
        return []

    df["status"] = df["status"].astype(str)
    df["queue_age_hours"] = df.apply(_compute_queue_age_hours, axis=1)
    anchor = _get_anchor_date().isoformat()
    signals: list[AnomalySignal] = []

    failed_df = df[df["status"].str.lower() == "failed"]
    if not failed_df.empty:
        by_type = failed_df.groupby("change_type").size().reset_index(name="failure_count")
        for _, row in by_type.iterrows():
            count = int(row["failure_count"])
            if count < 2:
                continue
            severity = "high" if count >= 4 else "medium"
            signals.append(
                AnomalySignal(
                    entity_id=0,
                    entity_type="workflow",
                    anomaly_type="offline_sync",
                    severity=severity,
                    metric_value=float(count),
                    expected_range=(0.0, 1.0),
                    detection_method="rule_based",
                    reason=f"Repeated sync failures for change_type '{row['change_type']}': {count} failures",
                    recommended_action="Prioritize retry diagnostics for this workflow and patch client/server validation drift",
                    detected_on=anchor,
                )
            )

    stale = df[(df["status"].str.lower() != "synced") & (df["queue_age_hours"].fillna(0.0) >= 24.0)]
    for _, row in stale.iterrows():
        age = float(row["queue_age_hours"] or 0.0)
        severity = "high" if age >= 72 else "medium"
        signals.append(
            AnomalySignal(
                entity_id=int(row["id"]),
                entity_type="operation",
                anomaly_type="offline_sync",
                severity=severity,
                metric_value=round(age, 2),
                expected_range=(0.0, 24.0),
                detection_method="rule_based",
                reason=f"Stale unsynced queue item older than 24h (age={age:.2f}h)",
                recommended_action="Investigate queue backlog and retry blocked changes immediately",
                detected_on=anchor,
            )
        )

    return signals


def run_preventive_ops_anomaly_detection(days_back: int = 365) -> AnomalyReport:
    preventive = detect_vaccination_gap_signals(days_back=days_back)
    sync_risks = detect_offline_sync_risk_signals(days_back=days_back)
    all_signals = preventive + sync_risks

    severity_weight = {"high": 3, "medium": 2, "low": 1}
    risk_ranking: dict[int, dict] = {}
    for signal in all_signals:
        if signal.entity_type != "farm":
            continue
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


def save_preventive_ops_report(report: AnomalyReport) -> Path:
    OUTPUT_DIR.mkdir(parents=True, exist_ok=True)
    run_ts = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ")
    path = OUTPUT_DIR / f"preventive_ops_{run_ts}.json"
    path.write_text(json.dumps(asdict(report), indent=2, default=str))
    return path
