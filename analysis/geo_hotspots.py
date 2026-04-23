"""Geo hotspot analytics for preventive-health and operational risk surfaces."""

from __future__ import annotations

import json
import logging
from datetime import date, datetime, timedelta
from pathlib import Path

import pandas as pd
from sqlalchemy import text

from config.db import get_session
from config.settings import get_settings

logger = logging.getLogger(__name__)


def _latest_file(directory: Path, prefix: str) -> Path | None:
    if not directory.exists():
        return None
    files = sorted(directory.glob(f"{prefix}_*.json"), reverse=True)
    return files[0] if files else None


def _load_json(path: Path | None) -> dict | list:
    if not path:
        return {}
    try:
        return json.loads(path.read_text())
    except Exception:
        return {}


def _get_anchor_date() -> date:
    query = text(
        """
        SELECT GREATEST(
            COALESCE((SELECT MAX(DATE(created_at)) FROM events), '1970-01-01'),
            COALESCE((SELECT MAX(DATE(created_at)) FROM farm_vaccination_records), '1970-01-01'),
            COALESCE((SELECT MAX(DATE(created_at)) FROM sick_animals), '1970-01-01')
        ) AS latest
        """
    )
    with get_session() as session:
        row = session.execute(query).fetchone()
        if row and row[0]:
            val = row[0]
            return val if isinstance(val, date) else date.fromisoformat(str(val))
    return date.today()


def _hotspot_level(score: float) -> str:
    if score >= 75:
        return "critical"
    if score >= 55:
        return "high"
    if score >= 35:
        return "medium"
    return "low"


def _district_base(session) -> pd.DataFrame:
    query = text(
        """
        SELECT
            district_id,
            COUNT(*) AS farm_count,
            COALESCE(SUM(animals_count), 0) AS total_animals
        FROM farms
        WHERE district_id IS NOT NULL
        GROUP BY district_id
        """
    )
    return pd.DataFrame(session.execute(query).mappings().all())


def _as_numeric_column(df: pd.DataFrame, column: str) -> pd.Series:
    if column not in df.columns:
        return pd.Series([0.0] * len(df), index=df.index)
    return pd.to_numeric(df[column], errors="coerce").fillna(0.0)


def _district_vaccination(session, start_date: date, end_date: date) -> pd.DataFrame:
    query = text(
        """
        SELECT
            district_id,
            COUNT(*) AS vaccination_records,
            COALESCE(SUM(number_of_doses), 0) AS total_doses,
            COALESCE(SUM(number_of_animals_vaccinated), 0) AS vaccinated_animals,
            COUNT(DISTINCT farm_id) AS active_vaccination_farms
        FROM farm_vaccination_records
        WHERE district_id IS NOT NULL
          AND DATE(created_at) BETWEEN :start_date AND :end_date
        GROUP BY district_id
        """
    )
    return pd.DataFrame(
        session.execute(
            query,
            {"start_date": start_date.isoformat(), "end_date": end_date.isoformat()},
        ).mappings().all()
    )


def _district_disease(session, start_date: date, end_date: date) -> pd.DataFrame:
    query = text(
        """
        SELECT
            a.district_id,
            COUNT(*) AS sick_cases
        FROM sick_animals s
        JOIN animals a ON a.id = s.animal_id
        WHERE a.district_id IS NOT NULL
          AND DATE(s.created_at) BETWEEN :start_date AND :end_date
        GROUP BY a.district_id
        """
    )
    return pd.DataFrame(
        session.execute(
            query,
            {"start_date": start_date.isoformat(), "end_date": end_date.isoformat()},
        ).mappings().all()
    )


def _district_events(session, start_date: date, end_date: date) -> pd.DataFrame:
    query = text(
        """
        SELECT
            district_id,
            COUNT(*) AS events_count,
            SUM(CASE WHEN type = 'Milking' THEN 1 ELSE 0 END) AS milking_events,
            SUM(CASE WHEN type = 'Vaccination' THEN 1 ELSE 0 END) AS explicit_vaccination_events
        FROM events
        WHERE district_id IS NOT NULL
          AND DATE(created_at) BETWEEN :start_date AND :end_date
        GROUP BY district_id
        """
    )
    return pd.DataFrame(
        session.execute(
            query,
            {"start_date": start_date.isoformat(), "end_date": end_date.isoformat()},
        ).mappings().all()
    )


def _sub_county_hotspots(session, start_date: date, end_date: date) -> list[dict]:
    query = text(
        """
        SELECT
            e.sub_county_id,
            e.district_id,
            COUNT(*) AS events_count,
            SUM(CASE WHEN e.type = 'Milking' THEN 1 ELSE 0 END) AS milking_events,
            SUM(CASE WHEN e.type = 'Vaccination' THEN 1 ELSE 0 END) AS explicit_vaccination_events,
            SUM(CASE WHEN e.has_error = 'Yes' THEN 1 ELSE 0 END) AS error_events
        FROM events e
        WHERE e.sub_county_id IS NOT NULL
          AND DATE(e.created_at) BETWEEN :start_date AND :end_date
        GROUP BY e.sub_county_id, e.district_id
        ORDER BY events_count DESC
        LIMIT 250
        """
    )
    df = pd.DataFrame(
        session.execute(
            query,
            {"start_date": start_date.isoformat(), "end_date": end_date.isoformat()},
        ).mappings().all()
    )

    if df.empty:
        return []

    rows = []
    for _, row in df.iterrows():
        events = float(row.get("events_count", 0) or 0)
        errors = float(row.get("error_events", 0) or 0)
        vacc = float(row.get("explicit_vaccination_events", 0) or 0)

        error_rate = (errors / events) if events > 0 else 0
        vaccination_signal = (vacc / events) if events > 0 else 0
        score = (error_rate * 70.0) + ((1 - min(1.0, vaccination_signal * 5.0)) * 30.0)
        score = round(max(0.0, min(100.0, score)), 2)

        rows.append(
            {
                "sub_county_id": int(row["sub_county_id"]),
                "district_id": int(row["district_id"]) if pd.notna(row.get("district_id")) else None,
                "events_count": int(events),
                "error_events": int(errors),
                "explicit_vaccination_events": int(vacc),
                "error_rate": round(error_rate, 4),
                "hotspot_score": score,
                "hotspot_level": _hotspot_level(score),
            }
        )

    return sorted(rows, key=lambda item: item["hotspot_score"], reverse=True)


def _district_anomaly_pressure() -> dict[int, int]:
    path = _latest_file(Path("outputs") / "anomalies", "preventive_ops")
    data = _load_json(path)
    signals = data.get("signals", []) if isinstance(data, dict) else []
    if not signals:
        return {}

    farm_ids = sorted(
        {
            int(sig.get("entity_id", 0) or 0)
            for sig in signals
            if str(sig.get("entity_type", "")).lower() == "farm" and int(sig.get("entity_id", 0) or 0) > 0
        }
    )
    if not farm_ids:
        return {}

    placeholders = ",".join(f":fid{i}" for i in range(len(farm_ids)))
    query = text(
        f"""
        SELECT id AS farm_id, district_id
        FROM farms
        WHERE id IN ({placeholders})
        """
    )
    params = {f"fid{i}": farm_id for i, farm_id in enumerate(farm_ids)}
    mapping = {}
    with get_session() as session_local:
        rows = session_local.execute(query, params).mappings().all()
        for row in rows:
            mapping[int(row["farm_id"])] = int(row["district_id"]) if row["district_id"] is not None else None

    counts: dict[int, int] = {}
    for sig in signals:
        if str(sig.get("entity_type", "")).lower() != "farm":
            continue
        farm_id = int(sig.get("entity_id", 0) or 0)
        district_id = mapping.get(farm_id)
        if district_id is None:
            continue
        counts[district_id] = counts.get(district_id, 0) + 1
    return counts


def generate_geo_hotspot_report(days: int = 90):
    """Build and persist district + sub-county hotspot report."""
    logger.info("Generating geo hotspot report (days=%s)", days)
    anchor = _get_anchor_date()
    start_date = anchor - timedelta(days=days)
    end_date = anchor

    anomaly_pressure = _district_anomaly_pressure()

    with get_session() as session:
        base = _district_base(session)
        vacc = _district_vaccination(session, start_date, end_date)
        disease = _district_disease(session, start_date, end_date)
        events = _district_events(session, start_date, end_date)
        sub_county_hotspots = _sub_county_hotspots(session, start_date, end_date)

    df = base.copy()
    if df.empty:
        return None

    for extra in [vacc, disease, events]:
        if not extra.empty:
            df = df.merge(extra, on="district_id", how="left")

    df = df.fillna(0)
    df["vaccinated_animals"] = _as_numeric_column(df, "vaccinated_animals")
    df["total_animals"] = _as_numeric_column(df, "total_animals")
    df["sick_cases"] = _as_numeric_column(df, "sick_cases")
    df["events_count"] = _as_numeric_column(df, "events_count")

    district_hotspots: list[dict] = []
    for _, row in df.iterrows():
        district_id = int(row["district_id"])
        total_animals = float(row.get("total_animals", 0) or 0)
        vaccinated = float(row.get("vaccinated_animals", 0) or 0)
        sick_cases = float(row.get("sick_cases", 0) or 0)
        events_count = float(row.get("events_count", 0) or 0)

        vaccination_coverage = (vaccinated / total_animals) if total_animals > 0 else 0.0
        disease_rate = (sick_cases / total_animals) if total_animals > 0 else 0.0
        events_per_farm = (events_count / float(row.get("farm_count", 1) or 1))
        anomaly_count = int(anomaly_pressure.get(district_id, 0))

        score = (
            (1.0 - min(1.0, vaccination_coverage)) * 45.0
            + min(1.0, disease_rate * 20.0) * 30.0
            + min(1.0, anomaly_count / 20.0) * 20.0
            + (0.0 if events_per_farm >= 5 else 5.0)
        )
        score = round(max(0.0, min(100.0, score)), 2)

        district_hotspots.append(
            {
                "district_id": district_id,
                "farm_count": int(row.get("farm_count", 0) or 0),
                "total_animals": int(total_animals),
                "vaccinated_animals": int(vaccinated),
                "sick_cases": int(sick_cases),
                "events_count": int(events_count),
                "vaccination_coverage": round(vaccination_coverage, 4),
                "disease_rate": round(disease_rate, 4),
                "anomaly_signals": anomaly_count,
                "hotspot_score": score,
                "hotspot_level": _hotspot_level(score),
            }
        )

    district_hotspots = sorted(district_hotspots, key=lambda item: item["hotspot_score"], reverse=True)

    summary = {
        "districts_scored": len(district_hotspots),
        "critical_hotspots": sum(1 for item in district_hotspots if item["hotspot_level"] == "critical"),
        "high_hotspots": sum(1 for item in district_hotspots if item["hotspot_level"] == "high"),
        "medium_hotspots": sum(1 for item in district_hotspots if item["hotspot_level"] == "medium"),
        "low_hotspots": sum(1 for item in district_hotspots if item["hotspot_level"] == "low"),
        "avg_hotspot_score": round(
            sum(float(item["hotspot_score"]) for item in district_hotspots) / len(district_hotspots), 2
        ) if district_hotspots else 0,
    }

    report = {
        "period": {
            "start_date": start_date.isoformat(),
            "end_date": end_date.isoformat(),
            "days": days,
        },
        "summary": summary,
        "district_hotspots": district_hotspots,
        "sub_county_hotspots": sub_county_hotspots,
    }

    settings = get_settings()
    output_dir = Path(settings.output_dir) / "hotspots"
    output_dir.mkdir(parents=True, exist_ok=True)

    ts = datetime.now().strftime("%Y%m%dT%H%M%SZ")
    out_file = output_dir / f"geo_hotspots_{ts}.json"
    out_file.write_text(json.dumps(report, indent=2, default=str))
    logger.info("Geo hotspot report saved: %s", out_file)
    return report
