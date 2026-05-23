"""Baseline farm-level disease risk scoring model.

This model is intentionally robust to sparse explicit disease labels by combining
multiple proxy signals from operations data into a calibrated risk probability.
"""

from __future__ import annotations

from dataclasses import asdict, dataclass
from datetime import date, datetime, timedelta, timezone
from pathlib import Path
import json
from typing import Any

import numpy as np
import pandas as pd
from sqlalchemy import text

from config.db import get_session
from config.settings import get_output_path


OUTPUT_DIR = get_output_path("models")


@dataclass
class FarmDiseaseRisk:
    farm_id: int
    district_id: int | None
    risk_score: float
    risk_probability: float
    risk_level: str
    sick_cases_history: int
    treatment_rate: float
    fever_rate: float
    abortion_rate: float
    milk_volatility: float
    inactivity_days: int
    notes: str


@dataclass
class DiseaseRiskReport:
    generated_at: str
    days_analyzed: int
    farms_scored: int
    high_risk_farms: int
    medium_risk_farms: int
    low_risk_farms: int
    anchor_date: str
    model_version: str
    signals_used: list[str]
    top_risks: list[FarmDiseaseRisk]


def _get_db_latest_date() -> date:
    """Anchor all windows to live DB latest date, not system date."""
    with get_session() as session:
        row = session.execute(text("SELECT MAX(DATE(created_at)) FROM events")).fetchone()
        if row and row[0]:
            value = row[0]
            return value if isinstance(value, date) else date.fromisoformat(str(value))
    return date.today()


def _fetch_farms() -> pd.DataFrame:
    query = text(
        """
        SELECT
            id AS farm_id,
            district_id,
            COALESCE(animals_count, 0) AS animals_count,
            (COALESCE(cattle_count, 0) + COALESCE(goats_count, 0) + COALESCE(sheep_count, 0) + COALESCE(pigs_count, 0)) AS species_sum
        FROM farms
        """
    )
    with get_session() as session:
        return pd.DataFrame(session.execute(query).mappings().all())


def _fetch_event_signals(since_date: str) -> pd.DataFrame:
    query = text(
        """
        SELECT
            farm_id,
            COUNT(*) AS events_total,
            SUM(CASE WHEN type = 'Treatment' THEN 1 ELSE 0 END) AS treatment_events,
            SUM(CASE WHEN type = 'Batch Treatment' THEN 1 ELSE 0 END) AS batch_treatment_events,
            SUM(CASE WHEN type = 'Vaccination' THEN 1 ELSE 0 END) AS vaccination_events,
            SUM(CASE WHEN type = 'Abortion' THEN 1 ELSE 0 END) AS abortion_events,
            SUM(CASE WHEN type = 'Weight check' THEN 1 ELSE 0 END) AS weight_check_events,
            SUM(CASE WHEN CAST(temperature AS DECIMAL(5,2)) > 40 THEN 1 ELSE 0 END) AS high_temp_events,
            MAX(DATE(created_at)) AS last_event_date
        FROM events
        WHERE created_at >= :since_date
        GROUP BY farm_id
        """
    )
    with get_session() as session:
        return pd.DataFrame(session.execute(query, {"since_date": since_date}).mappings().all())


def _fetch_milk_volatility(since_date: str) -> pd.DataFrame:
    daily_query = text(
        """
        SELECT
            farm_id,
            DATE(created_at) AS event_date,
            SUM(milk) AS daily_milk
        FROM events
        WHERE type = 'Milking'
          AND milk IS NOT NULL
          AND milk > 0
          AND created_at >= :since_date
        GROUP BY farm_id, DATE(created_at)
        """
    )
    with get_session() as session:
        daily = pd.DataFrame(session.execute(daily_query, {"since_date": since_date}).mappings().all())

    if daily.empty:
        return pd.DataFrame(columns=["farm_id", "milk_mean", "milk_std", "milk_cv"])

    daily["daily_milk"] = pd.to_numeric(daily["daily_milk"], errors="coerce").fillna(0.0)
    stats = (
        daily.groupby("farm_id", as_index=False)
        .agg(milk_mean=("daily_milk", "mean"), milk_std=("daily_milk", "std"))
        .fillna(0.0)
    )
    stats["milk_cv"] = stats.apply(
        lambda r: float(r["milk_std"] / r["milk_mean"]) if r["milk_mean"] > 0 else 0.0,
        axis=1,
    )
    return stats


def _fetch_sick_history() -> pd.DataFrame:
    query = text(
        """
        SELECT
            a.farm_id,
            COUNT(sa.id) AS sick_cases,
            COUNT(DISTINCT sa.animal_id) AS sick_animals
        FROM sick_animals sa
        JOIN animals a ON a.id = sa.animal_id
        GROUP BY a.farm_id
        """
    )
    with get_session() as session:
        return pd.DataFrame(session.execute(query).mappings().all())


def _rank_norm(series: pd.Series) -> pd.Series:
    """Convert feature to stable 0..1 range via percentile rank."""
    s = pd.to_numeric(series, errors="coerce").fillna(0.0)
    if len(s) <= 1:
        return pd.Series(np.zeros(len(s)), index=series.index)
    return s.rank(method="average", pct=True).clip(0.0, 1.0)


def _sigmoid(x: np.ndarray) -> np.ndarray:
    return 1.0 / (1.0 + np.exp(-x))


def run_disease_risk_scoring(days_back: int = 180) -> DiseaseRiskReport:
    anchor = _get_db_latest_date()
    since = (anchor - timedelta(days=days_back)).isoformat()

    farms = _fetch_farms()
    events = _fetch_event_signals(since)
    milk = _fetch_milk_volatility(since)
    sick = _fetch_sick_history()

    if farms.empty:
        return DiseaseRiskReport(
            generated_at=datetime.now(timezone.utc).isoformat(),
            days_analyzed=days_back,
            farms_scored=0,
            high_risk_farms=0,
            medium_risk_farms=0,
            low_risk_farms=0,
            anchor_date=anchor.isoformat(),
            model_version="disease-risk-v0.1",
            signals_used=[],
            top_risks=[],
        )

    df = farms.merge(events, on="farm_id", how="left")
    df = df.merge(milk[["farm_id", "milk_cv"]], on="farm_id", how="left")
    if not sick.empty:
        df = df.merge(sick[["farm_id", "sick_cases"]], on="farm_id", how="left")
    else:
        df["sick_cases"] = 0

    numeric_fill = {
        "events_total": 0,
        "treatment_events": 0,
        "batch_treatment_events": 0,
        "vaccination_events": 0,
        "abortion_events": 0,
        "weight_check_events": 0,
        "high_temp_events": 0,
        "milk_cv": 0.0,
        "sick_cases": 0,
        "animals_count": 0,
        "species_sum": 0,
    }
    for col, fill in numeric_fill.items():
        if col in df.columns:
            df[col] = pd.to_numeric(df[col], errors="coerce").fillna(fill)

    df["events_total_safe"] = df["events_total"].replace(0, 1)
    df["treatment_rate"] = (df["treatment_events"] + df["batch_treatment_events"]) / df["events_total_safe"]
    df["vaccination_rate"] = df["vaccination_events"] / df["events_total_safe"]
    df["abortion_rate"] = df["abortion_events"] / df["events_total_safe"]
    df["fever_rate"] = df["high_temp_events"] / df["events_total_safe"]
    df["milk_volatility"] = pd.to_numeric(df["milk_cv"], errors="coerce").fillna(0.0).clip(lower=0.0)

    herd_size = np.maximum(df["animals_count"], df["species_sum"])
    df["herd_pressure"] = np.log1p(herd_size)

    df["last_event_date"] = pd.to_datetime(df["last_event_date"], errors="coerce")
    anchor_ts = pd.Timestamp(anchor)
    df["inactivity_days"] = (
        (anchor_ts - df["last_event_date"]).dt.days.fillna(days_back).clip(lower=0, upper=days_back)
    )

    # Risk-oriented normalized features (0..1)
    df["n_treatment"] = _rank_norm(df["treatment_rate"])
    df["n_fever"] = _rank_norm(df["fever_rate"])
    df["n_abortion"] = _rank_norm(df["abortion_rate"])
    df["n_milk_vol"] = _rank_norm(df["milk_volatility"])
    df["n_inactivity"] = _rank_norm(df["inactivity_days"])
    df["n_sick_history"] = _rank_norm(df["sick_cases"])
    df["n_herd_pressure"] = _rank_norm(df["herd_pressure"])
    df["n_vaccination"] = _rank_norm(df["vaccination_rate"])
    df["activity_flag"] = (df["events_total"] > 0).astype(float)
    df["n_inactivity_effect"] = df["n_inactivity"] * df["activity_flag"]

    # Weighted baseline (vaccination is protective, so subtract)
    df["risk_score"] = (
        0.24 * df["n_treatment"]
        + 0.22 * df["n_fever"]
        + 0.15 * df["n_abortion"]
        + 0.15 * df["n_milk_vol"]
        + 0.06 * df["n_inactivity_effect"]
        + 0.10 * df["n_sick_history"]
        + 0.10 * df["n_herd_pressure"]
        - 0.12 * df["n_vaccination"]
        - 0.08
    ).clip(lower=0.0, upper=1.0)

    # Convert score to calibrated probability-like signal
    logits = 6.0 * (df["risk_score"].to_numpy() - 0.5)
    df["risk_probability"] = _sigmoid(logits)

    def _risk_level(prob: float) -> str:
        if prob >= 0.70:
            return "high"
        if prob >= 0.40:
            return "medium"
        return "low"

    df["risk_level"] = df["risk_probability"].apply(_risk_level)

    def _notes(row: pd.Series) -> str:
        reasons: list[str] = []
        if row["n_treatment"] >= 0.85:
            reasons.append("high treatment intensity")
        if row["n_fever"] >= 0.85:
            reasons.append("elevated fever-temperature events")
        if row["n_abortion"] >= 0.85:
            reasons.append("abortion events detected")
        if row["n_inactivity"] >= 0.85:
            reasons.append("long inactivity window")
        if row["n_vaccination"] <= 0.20:
            reasons.append("weak vaccination coverage")
        if not reasons:
            reasons.append("baseline monitoring")
        return "; ".join(reasons)

    df["notes"] = df.apply(_notes, axis=1)

    ranked = df.sort_values(["risk_probability", "risk_score"], ascending=False).reset_index(drop=True)

    top_records: list[FarmDiseaseRisk] = []
    for _, row in ranked.head(100).iterrows():
        top_records.append(
            FarmDiseaseRisk(
                farm_id=int(row["farm_id"]),
                district_id=int(row["district_id"]) if pd.notna(row.get("district_id")) else None,
                risk_score=round(float(row["risk_score"]), 4),
                risk_probability=round(float(row["risk_probability"]), 4),
                risk_level=str(row["risk_level"]),
                sick_cases_history=int(row["sick_cases"]),
                treatment_rate=round(float(row["treatment_rate"]), 4),
                fever_rate=round(float(row["fever_rate"]), 4),
                abortion_rate=round(float(row["abortion_rate"]), 4),
                milk_volatility=round(float(row["milk_volatility"]), 4),
                inactivity_days=int(row["inactivity_days"]),
                notes=str(row["notes"]),
            )
        )

    report = DiseaseRiskReport(
        generated_at=datetime.now(timezone.utc).isoformat(),
        days_analyzed=days_back,
        farms_scored=int(len(ranked)),
        high_risk_farms=int((ranked["risk_level"] == "high").sum()),
        medium_risk_farms=int((ranked["risk_level"] == "medium").sum()),
        low_risk_farms=int((ranked["risk_level"] == "low").sum()),
        anchor_date=anchor.isoformat(),
        model_version="disease-risk-v0.1",
        signals_used=[
            "treatment_rate",
            "fever_rate",
            "abortion_rate",
            "milk_volatility",
            "inactivity_days",
            "sick_cases_history",
            "herd_pressure",
            "vaccination_rate(protective)",
        ],
        top_risks=top_records,
    )
    return report


def save_disease_risk_report(report: DiseaseRiskReport) -> Path:
    OUTPUT_DIR.mkdir(parents=True, exist_ok=True)
    run_ts = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ")
    path = OUTPUT_DIR / f"disease_risk_{run_ts}.json"
    path.write_text(json.dumps(asdict(report), indent=2, default=str))
    return path


if __name__ == "__main__":
    print("Training baseline disease risk model...")
    report = run_disease_risk_scoring(days_back=180)
    out = save_disease_risk_report(report)
    print("\nDisease Risk Report")
    print(f"  Anchor date     : {report.anchor_date}")
    print(f"  Farms scored    : {report.farms_scored}")
    print(f"  High risk farms : {report.high_risk_farms}")
    print(f"  Medium risk     : {report.medium_risk_farms}")
    print(f"  Low risk        : {report.low_risk_farms}")
    if report.top_risks:
        first = report.top_risks[0]
        print(
            f"  Top risk farm   : {first.farm_id} "
            f"(p={first.risk_probability}, score={first.risk_score}, note={first.notes})"
        )
    print(f"\nSaved: {out}")
