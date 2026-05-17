"""Baseline mortality/culling risk scoring model.

There is no dedicated mortality table in the live schema, so this model uses
farm-level proxy signals including slaughter activity, abortion activity,
treatment pressure, inactivity, herd age pressure, and disease risk.
"""

from __future__ import annotations

from dataclasses import asdict, dataclass
from datetime import date, datetime, timedelta, timezone
from pathlib import Path
import json
import math

import numpy as np
import pandas as pd
from sqlalchemy import text

from config.db import get_session
from config.settings import get_output_path


OUTPUT_DIR = get_output_path("models")


@dataclass
class FarmMortalityRisk:
    farm_id: int
    risk_score: float
    risk_probability: float
    risk_level: str
    slaughter_rate: float
    abortion_rate: float
    treatment_rate: float
    avg_animal_age_years: float
    inactivity_days: int
    disease_risk_probability: float
    notes: str


@dataclass
class MortalityRiskReport:
    generated_at: str
    days_analyzed: int
    farms_scored: int
    high_risk_farms: int
    medium_risk_farms: int
    low_risk_farms: int
    anchor_date: str
    model_version: str
    assumptions: list[str]
    top_risks: list[FarmMortalityRisk]


def _get_db_latest_date() -> date:
    query = text("SELECT MAX(DATE(created_at)) AS latest FROM events")
    with get_session() as session:
        row = session.execute(query).fetchone()
        if row and row[0]:
            val = row[0]
            return val if isinstance(val, date) else date.fromisoformat(str(val))
    return date.today()


def _fetch_farms(anchor: date) -> pd.DataFrame:
    query = text(
        """
        SELECT
          f.id AS farm_id,
          COALESCE(f.animals_count, 0) AS animals_count,
          AVG(TIMESTAMPDIFF(DAY, a.dob, :anchor_ts) / 365.25) AS avg_animal_age_years
        FROM farms f
        LEFT JOIN animals a ON a.farm_id = f.id AND a.dob IS NOT NULL
        GROUP BY f.id, f.animals_count
        """
    )
    with get_session() as session:
        return pd.DataFrame(session.execute(query, {"anchor_ts": anchor.isoformat()}).mappings().all())


def _fetch_event_proxies(since: str) -> pd.DataFrame:
    # cause_of_slaughter added by migration 2026_05_15_100002.
    # When the column exists: only disease_culling/injury/natural_death count as
    # true mortality; intentional sales are excluded.
    # When the column is missing (pre-migration): fall back to raw slaughter count
    # with a disclaimer note.
    query = text(
        """
        SELECT
          farm_id,
          COUNT(*) AS events_total,
          SUM(CASE WHEN type = 'Treatment' THEN 1 ELSE 0 END) AS treatment_events,
          SUM(CASE WHEN type = 'Batch Treatment' THEN 1 ELSE 0 END) AS batch_treatment_events,
          SUM(CASE WHEN type = 'Abortion' THEN 1 ELSE 0 END) AS abortion_events,
          -- All slaughter events (raw, potentially contaminated by sales)
          SUM(CASE WHEN type = 'Slaughter' THEN 1 ELSE 0 END) AS slaughter_events,
          -- True mortality: excludes intentional commercial sales
          SUM(CASE
                WHEN type = 'Slaughter'
                 AND COALESCE(cause_of_slaughter, 'unknown')
                     IN ('disease_culling', 'injury', 'natural_death')
                THEN 1 ELSE 0
              END) AS true_mortality_events,
          -- Commercial sales (not mortality)
          SUM(CASE
                WHEN type = 'Slaughter'
                 AND cause_of_slaughter = 'sale'
                THEN 1 ELSE 0
              END) AS sale_events,
          MAX(DATE(created_at)) AS last_event_date
        FROM events
        WHERE created_at >= :since
        GROUP BY farm_id
        """
    )
    try:
        with get_session() as session:
            return pd.DataFrame(session.execute(query, {"since": since}).mappings().all())
    except Exception:
        # cause_of_slaughter column may not exist yet — fall back to query without it
        fallback = text(
            """
            SELECT
              farm_id,
              COUNT(*) AS events_total,
              SUM(CASE WHEN type = 'Treatment' THEN 1 ELSE 0 END) AS treatment_events,
              SUM(CASE WHEN type = 'Batch Treatment' THEN 1 ELSE 0 END) AS batch_treatment_events,
              SUM(CASE WHEN type = 'Abortion' THEN 1 ELSE 0 END) AS abortion_events,
              SUM(CASE WHEN type = 'Slaughter' THEN 1 ELSE 0 END) AS slaughter_events,
              0 AS true_mortality_events,
              0 AS sale_events,
              MAX(DATE(created_at)) AS last_event_date
            FROM events
            WHERE created_at >= :since
            GROUP BY farm_id
            """
        )
        with get_session() as session:
            return pd.DataFrame(session.execute(fallback, {"since": since}).mappings().all())


def _latest_disease_risk() -> pd.DataFrame:
    folder = OUTPUT_DIR
    files = sorted(folder.glob("disease_risk_*.json"), reverse=True)
    if not files:
        return pd.DataFrame(columns=["farm_id", "disease_risk_probability"])
    payload = json.loads(files[0].read_text())
    rows = payload.get("top_risks", [])
    df = pd.DataFrame(rows)
    if df.empty:
        return pd.DataFrame(columns=["farm_id", "disease_risk_probability"])
    return df[["farm_id", "risk_probability"]].rename(columns={"risk_probability": "disease_risk_probability"})


def _rank_norm(series: pd.Series) -> pd.Series:
    s = pd.to_numeric(series, errors="coerce").fillna(0.0)
    if len(s) <= 1:
        return pd.Series(np.zeros(len(s)), index=series.index)
    return s.rank(method="average", pct=True).clip(0.0, 1.0)


def _sigmoid(x: np.ndarray) -> np.ndarray:
    return 1.0 / (1.0 + np.exp(-x))


def run_mortality_risk_scoring(days_back: int = 180) -> MortalityRiskReport:
    anchor = _get_db_latest_date()
    since = (anchor - timedelta(days=days_back)).isoformat()

    farms = _fetch_farms(anchor)
    events = _fetch_event_proxies(since)
    disease = _latest_disease_risk()

    if farms.empty:
        return MortalityRiskReport(
            generated_at=datetime.now(timezone.utc).isoformat(),
            days_analyzed=days_back,
            farms_scored=0,
            high_risk_farms=0,
            medium_risk_farms=0,
            low_risk_farms=0,
            anchor_date=anchor.isoformat(),
            model_version="mortality-risk-v0.1",
            assumptions=[],
            top_risks=[],
        )

    df = farms.merge(events, on="farm_id", how="left")
    df = df.merge(disease, on="farm_id", how="left")

    for col in [
        "animals_count", "avg_animal_age_years", "events_total", "treatment_events",
        "batch_treatment_events", "abortion_events", "slaughter_events",
        "true_mortality_events", "sale_events", "disease_risk_probability",
    ]:
        if col in df.columns:
            df[col] = pd.to_numeric(df[col], errors="coerce").fillna(0.0)
        else:
            df[col] = 0.0

    df["events_total_safe"] = df["events_total"].replace(0, 1)
    herd_size = df["animals_count"].replace(0, 1)
    df["treatment_rate"] = (df["treatment_events"] + df["batch_treatment_events"]) / df["events_total_safe"]
    df["abortion_rate"] = df["abortion_events"] / df["events_total_safe"]

    # Corrected mortality signals — exclude commercial sales
    # unexpected_disposal_rate: only disease_culling, injury, natural_death / herd_size
    has_cause_data = df["true_mortality_events"].sum() > 0 or df["sale_events"].sum() > 0
    if has_cause_data:
        # Post-migration: accurate unexpected disposal rate
        df["unexpected_disposal_rate"] = df["true_mortality_events"] / herd_size
        df["slaughter_rate"] = df["true_mortality_events"] / herd_size   # alias for downstream
    else:
        # Pre-migration fallback: raw slaughter rate (contaminated — wider CI expected)
        df["slaughter_rate"] = df["slaughter_events"] / herd_size
        df["unexpected_disposal_rate"] = df["slaughter_rate"]

    df["age_pressure"] = np.log1p(df["avg_animal_age_years"].clip(lower=0.0))

    df["last_event_date"] = pd.to_datetime(df["last_event_date"], errors="coerce")
    df["inactivity_days"] = (pd.Timestamp(anchor) - df["last_event_date"]).dt.days.fillna(days_back).clip(lower=0, upper=days_back)
    df["activity_flag"] = (df["events_total"] > 0).astype(float)

    df["n_unexpected_disposal"] = _rank_norm(df["unexpected_disposal_rate"])
    df["n_slaughter"] = df["n_unexpected_disposal"]   # alias for notes/output compat
    df["n_abortion"] = _rank_norm(df["abortion_rate"])
    df["n_treatment"] = _rank_norm(df["treatment_rate"])
    df["n_age"] = _rank_norm(df["age_pressure"])
    df["n_inactivity"] = _rank_norm(df["inactivity_days"]) * df["activity_flag"]
    df["n_disease"] = _rank_norm(df["disease_risk_probability"])

    df["risk_score"] = (
        0.28 * df["n_unexpected_disposal"]   # true mortality signal (not contaminated by sales)
        + 0.22 * df["n_abortion"]
        + 0.18 * df["n_treatment"]
        + 0.14 * df["n_disease"]
        + 0.10 * df["n_age"]
        + 0.08 * df["n_inactivity"]
        - 0.05
    ).clip(lower=0.0, upper=1.0)

    logits = 6.0 * (df["risk_score"].to_numpy() - 0.5)
    df["risk_probability"] = _sigmoid(logits)

    def _level(prob: float) -> str:
        if prob >= 0.70:
            return "high"
        if prob >= 0.40:
            return "medium"
        return "low"

    df["risk_level"] = df["risk_probability"].apply(_level)

    def _notes(row: pd.Series) -> str:
        reasons = []
        if row["n_unexpected_disposal"] >= 0.85:
            reasons.append("elevated unexpected disposal (disease culling / injury / natural death)")
        if row["n_abortion"] >= 0.85:
            reasons.append("high abortion signal")
        if row["n_treatment"] >= 0.85:
            reasons.append("high treatment burden")
        if row["n_age"] >= 0.85:
            reasons.append("older herd profile")
        if row["n_disease"] >= 0.85:
            reasons.append("linked disease-risk pressure")
        if not reasons:
            reasons.append("baseline monitoring")
        return "; ".join(reasons)

    df["notes"] = df.apply(_notes, axis=1)
    ranked = df.sort_values(["risk_probability", "risk_score"], ascending=False).reset_index(drop=True)

    top = [
        FarmMortalityRisk(
            farm_id=int(row["farm_id"]),
            risk_score=round(float(row["risk_score"]), 4),
            risk_probability=round(float(row["risk_probability"]), 4),
            risk_level=str(row["risk_level"]),
            slaughter_rate=round(float(row["unexpected_disposal_rate"]), 4),
            abortion_rate=round(float(row["abortion_rate"]), 4),
            treatment_rate=round(float(row["treatment_rate"]), 4),
            avg_animal_age_years=round(float(row["avg_animal_age_years"]), 2),
            inactivity_days=int(row["inactivity_days"]),
            disease_risk_probability=round(float(row["disease_risk_probability"]), 4),
            notes=str(row["notes"]),
        )
        for _, row in ranked.head(100).iterrows()
    ]

    return MortalityRiskReport(
        generated_at=datetime.now(timezone.utc).isoformat(),
        days_analyzed=days_back,
        farms_scored=int(len(ranked)),
        high_risk_farms=int((ranked["risk_level"] == "high").sum()),
        medium_risk_farms=int((ranked["risk_level"] == "medium").sum()),
        low_risk_farms=int((ranked["risk_level"] == "low").sum()),
        anchor_date=anchor.isoformat(),
        model_version="mortality-risk-v0.2",
        assumptions=[
            "unexpected_disposal_rate uses only disease_culling/injury/natural_death slaughter causes.",
            "Intentional commercial sales (cause_of_slaughter='sale') are EXCLUDED from mortality signal.",
            "Pre-migration farms (cause_of_slaughter=NULL/'unknown') use raw slaughter as fallback.",
            "Abortion and treatment intensity are herd stress indicators, not confirmed mortality.",
            "For supervised mortality model, see label_pipeline.get_mortality_labels() after 90 days.",
        ],
        top_risks=top,
    )


def save_mortality_risk_report(report: MortalityRiskReport) -> Path:
    OUTPUT_DIR.mkdir(parents=True, exist_ok=True)
    run_ts = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ")
    path = OUTPUT_DIR / f"mortality_risk_{run_ts}.json"
    path.write_text(json.dumps(asdict(report), indent=2, default=str))
    return path


if __name__ == "__main__":
    print("Training baseline mortality risk model...")
    report = run_mortality_risk_scoring(days_back=180)
    out = save_mortality_risk_report(report)
    print(f"Farms scored: {report.farms_scored}")
    print(f"High/Medium/Low: {report.high_risk_farms}/{report.medium_risk_farms}/{report.low_risk_farms}")
    if report.top_risks:
        top = report.top_risks[0]
        print(f"Top farm: {top.farm_id} p={top.risk_probability} note={top.notes}")
    print(f"Saved: {out}")
