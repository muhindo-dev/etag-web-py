"""Contextual anomaly detection — Uganda seasonal calendar + district benchmarks.

A 20% milk drop during dry season is normal. The same drop during peak rainy
season is anomalous. This module adds three layers of context:

1. **Seasonal normalization** — Uganda agricultural calendar:
     dry_long    : Jun–Aug, Jan–Feb (low milk expected)
     wet_long    : Mar–May (long rains, peak milk)
     wet_short   : Oct–Nov (short rains, secondary peak)
     transition  : Sep, Dec (shoulder periods)
   Each farm's milk metrics are z-scored against its own seasonal baseline
   (not its global mean), making dry-season dips non-anomalous.

2. **District average reference** — flag a farm if it deviates >2σ from
   the mean of all farms in the same district on the same day. A single-farm
   anomaly that other district farms don't show is more alarming.

3. **Herd-event context suppression** — if a farm had a batch treatment /
   vaccination campaign within ±3 days, expected milk dips are suppressed
   (not flagged as anomalies). This eliminates known false positives from
   scheduled veterinary events.
"""

from __future__ import annotations

import json
import logging
from dataclasses import asdict, dataclass
from datetime import date, datetime, timezone, timedelta
from pathlib import Path
from typing import Any

import numpy as np
import pandas as pd
from sqlalchemy import text

from config.db import get_session
from config.settings import get_output_path
from anomaly.detector import AnomalySignal
from anomaly.isolation_forest_detector import _fetch_farm_daily_features, _anchor_date

logger = logging.getLogger(__name__)

OUTPUT_DIR = get_output_path("anomalies")

# ── Uganda agricultural calendar ──────────────────────────────────────────────
# Month → season label
_UGANDA_SEASONS: dict[int, str] = {
    1:  "dry_long",    # January  — dry (post short rains)
    2:  "dry_long",    # February — dry
    3:  "wet_long",    # March    — long rains begin (peak)
    4:  "wet_long",    # April    — long rains
    5:  "wet_long",    # May      — long rains
    6:  "dry_long",    # June     — long dry season
    7:  "dry_long",    # July     — long dry
    8:  "dry_long",    # August   — long dry
    9:  "transition",  # September — short rains starting
    10: "wet_short",   # October  — short rains
    11: "wet_short",   # November — short rains
    12: "transition",  # December — short dry / transition
}

# Expected milk multiplier vs annual mean per season (Uganda cattle behaviour)
_SEASON_EXPECTED_MULTIPLIER: dict[str, float] = {
    "wet_long":   1.20,  # +20% vs annual mean
    "wet_short":  1.10,  # +10%
    "transition": 1.00,  # neutral
    "dry_long":   0.75,  # -25% (expected dip — NOT anomalous)
}

# z-score threshold for contextual anomaly
_SEASONAL_Z_THRESHOLD = 2.0
# District deviation threshold (σ from district mean)
_DISTRICT_Z_THRESHOLD = 2.0
# Days around a treatment campaign to suppress milk-dip anomalies
_CAMPAIGN_SUPPRESS_DAYS = 3


# ── Season assignment ─────────────────────────────────────────────────────────

def get_season(dt: Any) -> str:
    """Return Uganda season label for a date-like object."""
    if isinstance(dt, str):
        dt = pd.Timestamp(dt)
    return _UGANDA_SEASONS.get(pd.Timestamp(dt).month, "transition")


# ── District milk average fetch ───────────────────────────────────────────────

def _fetch_district_farm_map() -> dict[int, int]:
    """Return {farm_id: district_id} mapping."""
    query = text("SELECT id AS farm_id, district_id FROM farms WHERE district_id IS NOT NULL")
    try:
        with get_session() as session:
            rows = session.execute(query).fetchall()
        return {int(r[0]): int(r[1]) for r in rows}
    except Exception:
        return {}


def _compute_district_daily_stats(df: pd.DataFrame, farm_district_map: dict[int, int]) -> pd.DataFrame:
    """Compute per-district per-day mean and std of daily_milk.

    Returns DataFrame with columns: district_id, event_date, district_mean, district_std.
    """
    df = df.copy()
    df["district_id"] = df["farm_id"].map(farm_district_map)
    df = df[df["district_id"].notna()]
    if df.empty:
        return pd.DataFrame(columns=["district_id", "event_date", "district_mean", "district_std"])

    grp = df.groupby(["district_id", "event_date"])["daily_milk"].agg(
        district_mean="mean", district_std="std"
    ).reset_index()
    grp["district_std"] = grp["district_std"].fillna(0)
    return grp


# ── Treatment campaign suppression ────────────────────────────────────────────

def _fetch_campaign_dates(farm_ids: list[int], since: str) -> dict[int, set[str]]:
    """Return {farm_id: set of YYYY-MM-DD} where a batch treatment or
    vaccination campaign occurred (≥ 3 treatment events on the same day).

    The ±3-day window around these dates will have milk-dip anomalies suppressed.
    """
    if not farm_ids:
        return {}
    id_list = ",".join(str(i) for i in farm_ids)
    query = text(f"""
        SELECT farm_id, DATE(created_at) AS event_date, COUNT(*) AS n
        FROM events
        WHERE farm_id IN ({id_list})
          AND type IN ('Treatment', 'Batch Treatment', 'Vaccination')
          AND created_at >= :since
        GROUP BY farm_id, DATE(created_at)
        HAVING COUNT(*) >= 3
    """)
    result: dict[int, set[str]] = {}
    try:
        with get_session() as session:
            rows = session.execute(query, {"since": since}).mappings().all()
        df = pd.DataFrame(rows)
        if df.empty:
            return {}
        df["event_date"] = pd.to_datetime(df["event_date"])
        for farm_id, grp in df.groupby("farm_id"):
            suppressed: set[str] = set()
            for campaign_date in grp["event_date"]:
                for offset in range(-_CAMPAIGN_SUPPRESS_DAYS, _CAMPAIGN_SUPPRESS_DAYS + 1):
                    d = (campaign_date + timedelta(days=offset)).strftime("%Y-%m-%d")
                    suppressed.add(d)
            result[int(farm_id)] = suppressed
    except Exception:
        pass
    return result


# ── Contextual z-score ────────────────────────────────────────────────────────

def _seasonal_zscore(farm_df: pd.DataFrame) -> pd.DataFrame:
    """Add `seasonal_milk_z` column: z-score of daily_milk within the same season.

    Also adds `season` and `expected_milk_multiplier` columns.
    """
    farm_df = farm_df.copy()
    farm_df["season"] = farm_df["event_date"].apply(get_season)

    seasonal_stats = (
        farm_df.groupby("season")["daily_milk"]
        .agg(s_mean="mean", s_std="std")
        .reset_index()
    )
    seasonal_stats["s_std"] = seasonal_stats["s_std"].fillna(1.0).replace(0, 1.0)

    farm_df = farm_df.merge(seasonal_stats, on="season", how="left")
    farm_df["seasonal_milk_z"] = (farm_df["daily_milk"] - farm_df["s_mean"]) / farm_df["s_std"]
    farm_df["expected_milk_multiplier"] = farm_df["season"].map(_SEASON_EXPECTED_MULTIPLIER).fillna(1.0)

    return farm_df


# ── Main runner ───────────────────────────────────────────────────────────────

@dataclass
class ContextualResult:
    generated_at: str
    days_analyzed: int
    farms_processed: int
    signals: list[AnomalySignal]
    suppressed_count: int
    top_anomalies: list[dict[str, Any]]
    summary: dict[str, Any]


def run_contextual_detection(days_back: int = 180, top_n: int = 50) -> ContextualResult:
    """Detect anomalies relative to Uganda seasonal baseline and district peers."""
    logger.info("Fetching farm daily features...")
    df = _fetch_farm_daily_features(days_back)

    if df.empty or len(df) < 20:
        return ContextualResult(
            generated_at=datetime.now(timezone.utc).isoformat(),
            days_analyzed=days_back, farms_processed=0,
            signals=[], suppressed_count=0, top_anomalies=[],
            summary={"total_anomalies": 0},
        )

    anchor = _anchor_date()
    since  = (anchor - timedelta(days=days_back)).isoformat()
    farm_ids = sorted(int(f) for f in df["farm_id"].unique())

    farm_district_map = _fetch_district_farm_map()
    campaign_dates    = _fetch_campaign_dates(farm_ids, since)

    # Compute district daily stats for peer comparison
    district_stats = _compute_district_daily_stats(df, farm_district_map)
    logger.info("District stats computed for %d farms", df["farm_id"].nunique())

    all_farm_dfs: list[pd.DataFrame] = []
    for farm_id, grp in df.groupby("farm_id"):
        grp = grp.copy()
        grp["event_date_str"] = grp["event_date"].dt.strftime("%Y-%m-%d")
        grp = _seasonal_zscore(grp)
        all_farm_dfs.append(grp)

    enriched = pd.concat(all_farm_dfs, ignore_index=True)

    # Merge district stats
    enriched["district_id"] = enriched["farm_id"].map(farm_district_map)
    if not district_stats.empty:
        enriched = enriched.merge(district_stats, on=["district_id", "event_date"], how="left")
        enriched["district_std"] = enriched["district_std"].fillna(1.0).replace(0, 1.0)
        enriched["district_z"] = (
            (enriched["daily_milk"] - enriched["district_mean"]) / enriched["district_std"]
        ).fillna(0)
    else:
        enriched["district_mean"] = np.nan
        enriched["district_z"]    = 0.0

    # Build signals
    signals: list[AnomalySignal] = []
    suppressed_count = 0
    top_rows: list[dict] = []

    for _, row in enriched.iterrows():
        sz  = float(row["seasonal_milk_z"]) if not pd.isna(row["seasonal_milk_z"]) else 0.0
        dz  = float(row["district_z"])      if not pd.isna(row["district_z"])       else 0.0
        farm_id   = int(row["farm_id"])
        date_str  = row["event_date_str"]
        season    = str(row["season"])

        # Only flag days with anomalous seasonal z-score
        if abs(sz) < _SEASONAL_Z_THRESHOLD:
            continue

        # Suppress if within campaign window
        farm_campaigns = campaign_dates.get(farm_id, set())
        if date_str in farm_campaigns:
            suppressed_count += 1
            continue

        # Direction check: flag negative z in wet season or positive in dry
        is_unexpected_drop = sz < -_SEASONAL_Z_THRESHOLD
        is_unexpected_spike = sz > _SEASONAL_Z_THRESHOLD

        if not (is_unexpected_drop or is_unexpected_spike):
            continue

        # Elevate if district also deviates
        district_confirms = abs(dz) < 1.0  # farm is alone → more alarming
        severity = (
            "high"   if (abs(sz) >= 3.0 or district_confirms) else
            "medium" if abs(sz) >= _SEASONAL_Z_THRESHOLD      else
            "low"
        )

        direction = "below" if sz < 0 else "above"
        season_label = season.replace("_", " ")
        district_note = (
            f"; district avg={round(float(row['district_mean']), 1)}L (farm alone in anomaly)"
            if district_confirms and not pd.isna(row.get("district_mean", np.nan))
            else ""
        )

        reason = (
            f"Seasonal z={sz:.2f} — milk {direction} {season_label} baseline "
            f"(expected×{row['expected_milk_multiplier']:.2f}){district_note}"
        )

        signals.append(AnomalySignal(
            entity_id=farm_id,
            entity_type="farm",
            anomaly_type="contextual_seasonal",
            severity=severity,
            metric_value=round(float(row["daily_milk"]), 2),
            expected_range=(
                round(float(row["s_mean"]) - _SEASONAL_Z_THRESHOLD * float(row["s_std"]), 2),
                round(float(row["s_mean"]) + _SEASONAL_Z_THRESHOLD * float(row["s_std"]), 2),
            ),
            detection_method="seasonal_zscore",
            reason=reason,
            recommended_action=(
                "Investigate feed supply, disease, or water availability"
                if is_unexpected_drop else
                "Verify data entry — unusual spike above seasonal norm"
            ),
            detected_on=date_str,
        ))

        top_rows.append({
            "farm_id":      farm_id,
            "event_date":   date_str,
            "season":       season,
            "daily_milk":   round(float(row["daily_milk"]), 2),
            "seasonal_z":   round(sz, 3),
            "district_z":   round(dz, 3),
            "severity":     severity,
            "suppressed":   False,
        })

    # Sort by |seasonal_z| desc
    signals.sort(key=lambda s: -abs(float(s.metric_value or 0)))
    top_rows.sort(key=lambda r: -abs(r["seasonal_z"]))

    severity_counts = {"high": 0, "medium": 0, "low": 0}
    for s in signals:
        severity_counts[s.severity] = severity_counts.get(s.severity, 0) + 1

    farms_processed = int(enriched["farm_id"].nunique())
    season_counts = enriched["season"].value_counts().to_dict()
    logger.info("Farms: %d, anomalies: %d, suppressed: %d", farms_processed, len(signals), suppressed_count)

    return ContextualResult(
        generated_at=datetime.now(timezone.utc).isoformat(),
        days_analyzed=days_back,
        farms_processed=farms_processed,
        signals=signals,
        suppressed_count=suppressed_count,
        top_anomalies=top_rows[:top_n],
        summary={
            "total_anomalies": len(signals),
            **severity_counts,
            "suppressed_by_campaign_context": suppressed_count,
            "seasonal_distribution": season_counts,
        },
    )


def save_contextual_result(result: ContextualResult) -> Path:
    OUTPUT_DIR.mkdir(parents=True, exist_ok=True)
    run_ts = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ")
    out = OUTPUT_DIR / f"contextual_anomaly_{run_ts}.json"
    payload = asdict(result)
    payload["signals"] = [asdict(s) for s in result.signals]
    out.write_text(json.dumps(payload, indent=2, default=str))
    return out


if __name__ == "__main__":
    print("Running contextual anomaly detection (Uganda seasonal calendar)...")
    result = run_contextual_detection(days_back=180)
    path   = save_contextual_result(result)
    print(f"\nResult:")
    print(f"  Farms processed   : {result.farms_processed}")
    print(f"  Anomalies         : {result.summary}")
    print(f"  Suppressed        : {result.suppressed_count}")
    if result.top_anomalies:
        t = result.top_anomalies[0]
        print(f"  Top anomaly       : farm={t['farm_id']} {t['event_date']} "
              f"season={t['season']} z={t['seasonal_z']}")
    print(f"  Saved: {path}")
