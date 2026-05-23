"""Disease outbreak early warning model for enrolled farms.

Detects elevated disease incidence at the district and farm level using
a multi-signal ensemble:

  1. District-level surge detector  — z-score on monthly disease event counts
     per district × disease pair; flags when current month is ≥ 2.5σ above
     the district's own rolling baseline.

  2. Farm-level proximity risk  — integrates spatial features to assign each
     enrolled farm a threat level based on nearby farms with active disease.

  3. Velocity detector  — rate of change in district event counts week-over-week;
     catches fast-moving outbreaks before they cross the σ threshold.

  4. High-risk disease early alert  — hardcoded priority list (FMD, ECF, CBPP,
     anthrax, blackquarter); a single confirmed case anywhere triggers a district
     alert regardless of statistical threshold.

Output: OutbreakReport with per-district and per-farm alerts, saved to
        outputs/models/outbreak_<ts>.json and served via /api/ai/outbreak-risk.

Data sources
-----------
- events + diseases + farms + districts  — all farms (not enrollment-gated for
  case detection; enrolled farms only for model-driven inference)
- features.spatial_features — proximity data

Usage
-----
    python -m models.train_outbreak_detector
    python -m models.train_outbreak_detector --district 14  # Lyantonde
    python -m models.train_outbreak_detector --farm 186
"""

from __future__ import annotations

import json
import logging
import warnings
from dataclasses import asdict, dataclass, field
from datetime import date, datetime, timezone, timedelta
from pathlib import Path
from typing import Any

import numpy as np
import pandas as pd
from sqlalchemy import text

from config.db import get_session
from config.settings import get_output_path

logger = logging.getLogger(__name__)
warnings.filterwarnings("ignore")

OUTPUT_DIR = get_output_path("models")

# Σ threshold for district surge
_SURGE_ZSCORE = 2.5
# Week-over-week velocity threshold for fast outbreak flag
_VELOCITY_RATIO = 2.0

# High-priority diseases that trigger immediate alert on first case
_PRIORITY_DISEASES = {
    "east coast fever", "ecf",
    "foot and mouth disease", "fmd", "aftosa",
    "contagious bovine pleuropneumonia", "cbpp",
    "anthrax",
    "blackquarter", "black quarter", "blackleg",
    "lumpy skin disease", "lsd",
    "rift valley fever",
    "brucellosis",
}

# Alert levels
_LEVEL_WATCH    = "watch"    # moderate elevation, monitor closely
_LEVEL_WARNING  = "warning"  # statistically significant surge
_LEVEL_ALERT    = "alert"    # velocity or priority disease confirmed
_LEVEL_CRITICAL = "critical" # multiple signals converging


# ============================================================================
# Data fetchers
# ============================================================================

def _fetch_district_monthly_disease_events(months_back: int = 24) -> pd.DataFrame:
    """Monthly disease event counts per district × disease over last N months."""
    since = (date.today() - timedelta(days=months_back * 31)).isoformat()
    sql = text("""
        SELECT
            f.district_id,
            COALESCE(d.name, 'other')       AS disease_name,
            DATE_FORMAT(e.created_at, '%Y-%m') AS evt_month,
            COUNT(DISTINCT e.farm_id)        AS affected_farms,
            COUNT(*)                         AS event_count
        FROM events e
        JOIN farms f ON f.id = e.farm_id
        LEFT JOIN diseases d ON d.id = e.disease_id
        WHERE e.type IN ('Disease test', 'Treatment', 'Batch Treatment')
          AND e.created_at >= :since
          AND f.district_id IS NOT NULL
          AND f.district_id > 0
        GROUP BY f.district_id, COALESCE(d.name, 'other'),
                 DATE_FORMAT(e.created_at, '%Y-%m')
        ORDER BY f.district_id, evt_month
    """)
    with get_session() as session:
        df = pd.DataFrame(session.execute(sql, {"since": since}).mappings().all())

    if df.empty:
        return pd.DataFrame(columns=[
            "district_id", "disease_name", "evt_month",
            "affected_farms", "event_count"
        ])
    df = df.rename(columns={"evt_month": "year_month"})
    df["disease_name"] = df["disease_name"].str.lower().str.strip()
    df["event_count"]   = pd.to_numeric(df["event_count"],   errors="coerce").fillna(0)
    df["affected_farms"] = pd.to_numeric(df["affected_farms"], errors="coerce").fillna(0)
    return df


def _fetch_district_weekly_disease_events(weeks_back: int = 8) -> pd.DataFrame:
    """Weekly disease event counts per district for velocity detection."""
    since = (date.today() - timedelta(weeks=weeks_back)).isoformat()
    sql = text("""
        SELECT
            f.district_id,
            YEARWEEK(e.created_at, 1)       AS iso_week,
            COUNT(*)                         AS event_count
        FROM events e
        JOIN farms f ON f.id = e.farm_id
        WHERE e.type IN ('Disease test', 'Treatment', 'Batch Treatment')
          AND e.disease_id IS NOT NULL
          AND e.created_at >= :since
          AND f.district_id IS NOT NULL
          AND f.district_id > 0
        GROUP BY f.district_id, YEARWEEK(e.created_at, 1)
        ORDER BY f.district_id, iso_week
    """)
    with get_session() as session:
        df = pd.DataFrame(session.execute(sql, {"since": since}).mappings().all())
    if df.empty:
        return pd.DataFrame(columns=["district_id", "iso_week", "event_count"])
    df["event_count"] = pd.to_numeric(df["event_count"], errors="coerce").fillna(0)
    return df


def _fetch_enrolled_farm_districts() -> pd.DataFrame:
    """Return (farm_id, district_id) for all enrolled farms."""
    sql = text("""
        SELECT f.id AS farm_id, f.district_id
        FROM farms f
        INNER JOIN farm_monitoring_profiles fmp
               ON fmp.farm_id = f.id
              AND fmp.is_active = TRUE
        WHERE f.district_id IS NOT NULL
    """)
    with get_session() as session:
        df = pd.DataFrame(session.execute(sql).mappings().all())
    return df if not df.empty else pd.DataFrame(columns=["farm_id", "district_id"])


def _fetch_district_names() -> dict[int, str]:
    """Return {district_id: name} lookup."""
    sql = text("SELECT id, name FROM districts")
    try:
        with get_session() as session:
            rows = session.execute(sql).fetchall()
        return {int(r[0]): r[1] for r in rows if r[1]}
    except Exception:
        return {}


# ============================================================================
# Signal detectors
# ============================================================================

def _detect_district_surge(monthly: pd.DataFrame) -> list[dict[str, Any]]:
    """Z-score surge detector: flag district × disease pairs with current month
    significantly above their own baseline (rolling 12-month history)."""
    alerts = []
    if monthly.empty:
        return alerts

    # Current month label
    current_month = date.today().strftime("%Y-%m")
    prev_month    = (date.today().replace(day=1) - timedelta(days=1)).strftime("%Y-%m")

    for (district_id, disease), grp in monthly.groupby(["district_id", "disease_name"]):
        grp = grp.sort_values("year_month")
        if len(grp) < 4:
            continue

        # Baseline: all months EXCEPT current
        baseline = grp[grp["year_month"] < current_month]["event_count"]
        if len(baseline) < 3:
            continue

        mu    = float(baseline.mean())
        sigma = float(baseline.std())
        if sigma < 0.5:
            continue

        # Score current month (or previous if current not yet complete)
        for target_month in [current_month, prev_month]:
            current_rows = grp[grp["year_month"] == target_month]
            if current_rows.empty:
                continue
            current_count = float(current_rows["event_count"].iloc[0])
            z = (current_count - mu) / sigma
            if z >= _SURGE_ZSCORE:
                level = _LEVEL_CRITICAL if z >= 4.0 else _LEVEL_WARNING
                alerts.append({
                    "signal_type":   "district_surge",
                    "district_id":   int(district_id),
                    "disease_name":  disease,
                    "alert_level":   level,
                    "month":         target_month,
                    "event_count":   int(current_count),
                    "baseline_mean": round(mu, 2),
                    "baseline_std":  round(sigma, 2),
                    "z_score":       round(z, 3),
                    "message": (
                        f"District {district_id}: '{disease}' — {current_count:.0f} events "
                        f"in {target_month} vs baseline {mu:.1f}±{sigma:.1f} (z={z:.2f})"
                    ),
                })
            break  # score only the most recent available month

    return alerts


def _detect_priority_disease_cases(monthly: pd.DataFrame) -> list[dict[str, Any]]:
    """Flag any confirmed case of a priority disease in last 60 days."""
    alerts = []
    if monthly.empty:
        return alerts

    cutoff = (date.today() - timedelta(days=60)).strftime("%Y-%m")
    recent = monthly[monthly["year_month"] >= cutoff]

    for _, row in recent.iterrows():
        disease = str(row["disease_name"]).lower().strip()
        if any(p in disease for p in _PRIORITY_DISEASES) and row["event_count"] > 0:
            alerts.append({
                "signal_type":  "priority_disease",
                "district_id":  int(row["district_id"]),
                "disease_name": row["disease_name"],
                "alert_level":  _LEVEL_ALERT,
                "month":        row["year_month"],
                "event_count":  int(row["event_count"]),
                "message": (
                    f"District {row['district_id']}: PRIORITY disease '{row['disease_name']}' "
                    f"confirmed — {row['event_count']:.0f} events in {row['year_month']}"
                ),
            })
    return alerts


def _detect_velocity_spike(weekly: pd.DataFrame) -> list[dict[str, Any]]:
    """Flag districts where last week's count is ≥ 2× the prior-week average."""
    alerts = []
    if weekly.empty or len(weekly["iso_week"].unique()) < 3:
        return alerts

    all_weeks = sorted(weekly["iso_week"].unique())
    last_week = all_weeks[-1]
    prior_weeks = all_weeks[:-1]

    for district_id, grp in weekly.groupby("district_id"):
        last_count = float(grp[grp["iso_week"] == last_week]["event_count"].sum())
        prior_counts = grp[grp["iso_week"].isin(prior_weeks)]["event_count"]
        if prior_counts.empty or prior_counts.mean() == 0:
            continue
        ratio = last_count / float(prior_counts.mean())
        if ratio >= _VELOCITY_RATIO and last_count >= 3:
            alerts.append({
                "signal_type":   "velocity_spike",
                "district_id":   int(district_id),
                "disease_name":  "all_diseases",
                "alert_level":   _LEVEL_ALERT,
                "iso_week":      int(last_week),
                "event_count":   int(last_count),
                "prior_avg":     round(float(prior_counts.mean()), 2),
                "velocity_ratio": round(ratio, 2),
                "message": (
                    f"District {district_id}: disease events accelerating — "
                    f"{last_count:.0f} this week vs avg {prior_counts.mean():.1f} (ratio={ratio:.1f}×)"
                ),
            })
    return alerts


def _detect_spatial_proximity_risk(
    enrolled_farms: pd.DataFrame,
    spatial_df: pd.DataFrame,
) -> list[dict[str, Any]]:
    """Flag enrolled farms with high disease pressure score from spatial features."""
    alerts = []
    if spatial_df.empty or enrolled_farms.empty:
        return alerts

    high_pressure = spatial_df[spatial_df["disease_pressure_score"] >= 0.4]
    for _, row in high_pressure.iterrows():
        fid = int(row["farm_id"])
        score = float(row["disease_pressure_score"])
        nd25  = int(row.get("n_disease_farms_25km", 0))
        nhr25 = int(row.get("n_high_risk_disease_farms_25km", 0))
        level = _LEVEL_CRITICAL if score >= 0.7 else _LEVEL_WARNING

        alerts.append({
            "signal_type":         "spatial_proximity_risk",
            "farm_id":             fid,
            "district_id":         int(row.get("district_id") or 0),
            "alert_level":         level,
            "disease_pressure_score": round(score, 4),
            "disease_farms_25km":  nd25,
            "high_risk_farms_25km": nhr25,
            "message": (
                f"Farm {fid}: disease pressure score {score:.2f} — "
                f"{nd25} disease farms within 25 km ({nhr25} high-risk)"
            ),
        })
    return alerts


# ============================================================================
# Result assembly
# ============================================================================

@dataclass
class DistrictOutbreakAlert:
    district_id:  int
    district_name: str
    alert_level:  str            # watch | warning | alert | critical
    active_signals: int
    diseases_flagged: list[str]
    top_message:  str
    signals:      list[dict[str, Any]] = field(default_factory=list)


@dataclass
class FarmOutbreakAlert:
    farm_id:       int
    district_id:   int
    alert_level:   str
    disease_pressure_score: float
    message:       str


@dataclass
class OutbreakReport:
    generated_at:        str
    months_analyzed:     int
    district_alerts:     list[DistrictOutbreakAlert]
    farm_alerts:         list[FarmOutbreakAlert]
    total_district_alerts: int
    total_farm_alerts:   int
    critical_count:      int
    warning_count:       int
    alert_count:         int
    watch_count:         int
    notes:               list[str] = field(default_factory=list)


# ============================================================================
# Main entry point
# ============================================================================

def run_outbreak_detection(
    district_id: int | None = None,
    farm_id: int | None = None,
    months_back: int = 18,
) -> OutbreakReport:
    """Run full outbreak detection pipeline.

    Parameters
    ----------
    district_id : int | None
        Restrict district-level analysis to one district.
    farm_id : int | None
        Restrict spatial risk to one enrolled farm.
    months_back : int
        Training window for district baseline.

    Returns
    -------
    OutbreakReport with all district and farm-level alerts.
    """
    started = datetime.now(timezone.utc).isoformat()
    notes: list[str] = []
    all_signals: list[dict[str, Any]] = []

    # --- district monthly data ---
    logger.info("Fetching district monthly disease events (months_back=%d)", months_back)
    monthly = _fetch_district_monthly_disease_events(months_back=months_back)
    if district_id is not None and not monthly.empty:
        monthly = monthly[monthly["district_id"] == district_id]

    # --- weekly velocity data ---
    logger.info("Fetching district weekly disease events")
    weekly = _fetch_district_weekly_disease_events(weeks_back=8)
    if district_id is not None and not weekly.empty:
        weekly = weekly[weekly["district_id"] == district_id]

    # --- enrolled farms for spatial signals ---
    enrolled_farms = _fetch_enrolled_farm_districts()
    if farm_id is not None and not enrolled_farms.empty:
        enrolled_farms = enrolled_farms[enrolled_farms["farm_id"] == farm_id]

    # --- spatial features ---
    spatial_df = pd.DataFrame()
    try:
        from features.spatial_features import build_spatial_features
        spatial_df = build_spatial_features(farm_id=farm_id, days_back=90)
    except Exception as exc:
        notes.append(f"Spatial features unavailable: {exc}")

    # --- run detectors ---
    all_signals.extend(_detect_district_surge(monthly))
    all_signals.extend(_detect_priority_disease_cases(monthly))
    all_signals.extend(_detect_velocity_spike(weekly))
    all_signals.extend(_detect_spatial_proximity_risk(enrolled_farms, spatial_df))

    district_names = _fetch_district_names()

    # --- aggregate district alerts ---
    district_signal_map: dict[int, list[dict]] = {}
    farm_signal_map:     dict[int, list[dict]] = {}
    for sig in all_signals:
        if sig["signal_type"] == "spatial_proximity_risk":
            fid = sig.get("farm_id", 0)
            farm_signal_map.setdefault(fid, []).append(sig)
        else:
            did = sig.get("district_id", 0)
            district_signal_map.setdefault(did, []).append(sig)

    _level_rank = {_LEVEL_WATCH: 1, _LEVEL_WARNING: 2, _LEVEL_ALERT: 3, _LEVEL_CRITICAL: 4}

    district_alerts: list[DistrictOutbreakAlert] = []
    for did, sigs in district_signal_map.items():
        top_level = max(sigs, key=lambda s: _level_rank.get(s["alert_level"], 0))["alert_level"]
        diseases  = sorted(set(s.get("disease_name", "") for s in sigs if s.get("disease_name")))
        top_msg   = next(
            (s["message"] for s in sigs if s["alert_level"] == _LEVEL_CRITICAL),
            sigs[0]["message"],
        )
        district_alerts.append(DistrictOutbreakAlert(
            district_id=did,
            district_name=district_names.get(did, f"District {did}"),
            alert_level=top_level,
            active_signals=len(sigs),
            diseases_flagged=diseases,
            top_message=top_msg,
            signals=sigs,
        ))
    district_alerts.sort(key=lambda a: _level_rank.get(a.alert_level, 0), reverse=True)

    farm_alerts: list[FarmOutbreakAlert] = []
    for fid, sigs in farm_signal_map.items():
        top_sig = max(sigs, key=lambda s: _level_rank.get(s["alert_level"], 0))
        farm_alerts.append(FarmOutbreakAlert(
            farm_id=fid,
            district_id=int(top_sig.get("district_id", 0)),
            alert_level=top_sig["alert_level"],
            disease_pressure_score=float(top_sig.get("disease_pressure_score", 0)),
            message=top_sig["message"],
        ))
    farm_alerts.sort(key=lambda a: a.disease_pressure_score, reverse=True)

    # summary counts across all alert types
    def _count_level(lvl: str) -> int:
        d = sum(1 for a in district_alerts if a.alert_level == lvl)
        f = sum(1 for a in farm_alerts    if a.alert_level == lvl)
        return d + f

    logger.info(
        "Outbreak detection complete: %d district alerts, %d farm alerts",
        len(district_alerts), len(farm_alerts)
    )

    return OutbreakReport(
        generated_at=started,
        months_analyzed=months_back,
        district_alerts=district_alerts,
        farm_alerts=farm_alerts,
        total_district_alerts=len(district_alerts),
        total_farm_alerts=len(farm_alerts),
        critical_count=_count_level(_LEVEL_CRITICAL),
        warning_count=_count_level(_LEVEL_WARNING),
        alert_count=_count_level(_LEVEL_ALERT),
        watch_count=_count_level(_LEVEL_WATCH),
        notes=notes,
    )


def save_outbreak_report(report: OutbreakReport) -> Path:
    OUTPUT_DIR.mkdir(parents=True, exist_ok=True)
    ts = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ")
    out = OUTPUT_DIR / f"outbreak_{ts}.json"

    payload = asdict(report)
    out.write_text(json.dumps(payload, indent=2, default=str))
    logger.info("Outbreak report saved: %s", out)
    return out


def load_latest_outbreak_report() -> dict | None:
    files = sorted(OUTPUT_DIR.glob("outbreak_*.json"))
    if not files:
        return None
    try:
        return json.loads(files[-1].read_text())
    except Exception:
        return None


# ============================================================================
# CLI
# ============================================================================

if __name__ == "__main__":
    import argparse
    import sys
    logging.basicConfig(
        level=logging.INFO,
        stream=sys.stdout,
        format="%(asctime)s %(levelname)s %(name)s: %(message)s",
    )
    parser = argparse.ArgumentParser(description="Outbreak early warning detector")
    parser.add_argument("--district", type=int, default=None)
    parser.add_argument("--farm",     type=int, default=None)
    parser.add_argument("--months",   type=int, default=18)
    args = parser.parse_args()

    print(f"\n=== Outbreak Detector (district={args.district}, farm={args.farm}) ===")
    report = run_outbreak_detection(
        district_id=args.district,
        farm_id=args.farm,
        months_back=args.months,
    )
    path = save_outbreak_report(report)

    print(f"\nSummary:")
    print(f"  District alerts : {report.total_district_alerts}")
    print(f"  Farm alerts     : {report.total_farm_alerts}")
    print(f"  Critical        : {report.critical_count}")
    print(f"  Warning         : {report.warning_count}")
    print(f"  Alert           : {report.alert_count}")

    if report.district_alerts:
        print(f"\nTop district alerts:")
        for a in report.district_alerts[:5]:
            print(f"  [{a.alert_level.upper():8}] {a.district_name:25} | {a.top_message[:80]}")

    if report.farm_alerts:
        print(f"\nTop farm alerts:")
        for a in report.farm_alerts[:5]:
            print(f"  [{a.alert_level.upper():8}] farm={a.farm_id:6} pressure={a.disease_pressure_score:.3f}")

    print(f"\nSaved: {path}")
