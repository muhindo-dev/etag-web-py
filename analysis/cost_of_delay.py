"""Cost-of-delay analytics for Batch 8-04.

Estimates the financial and operational impact of unresolved high/medium
severity anomaly signals by combining:
  - Signal age and severity from `outputs/anomalies/preventive_ops_*.json`
    and `outputs/alerts/operational_alerts_*.json`
  - Farm-level daily income baseline from `transactions`

Cost estimation model (all amounts in UGX unless noted):
  - Offline sync stale queue:
      daily_risk = avg_daily_farm_income * SYNC_DELAY_DAILY_RISK_PCT
      cost = daily_risk * delay_days * severity_multiplier
  - Vaccination gap:
      cost = metric_value (animals under-vaccinated) *
             VACCINATION_GAP_TREATMENT_COST * severity_multiplier
  - Generic:
      cost = avg_daily_farm_income * GENERIC_DAILY_RISK_PCT *
             delay_days * severity_multiplier

These are conservative estimates documented explicitly as indicative
cost-at-risk values, not precise accounting figures.
"""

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

# ---------------------------------------------------------------------------
# Cost estimation constants (UGX)
# ---------------------------------------------------------------------------
DAILY_INCOME_FALLBACK = 500_000          # conservative per-farm baseline
SYNC_DELAY_DAILY_RISK_PCT = 0.005        # 0.5% of daily income per stale day
VACCINATION_GAP_TREATMENT_COST = 50_000  # per animal not yet vaccinated
GENERIC_DAILY_RISK_PCT = 0.002           # other anomaly types

SEVERITY_MULTIPLIERS = {
    "critical": 2.0,
    "high": 1.5,
    "medium": 1.0,
    "low": 0.3,
}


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
    with get_session() as session:
        row = session.execute(
            text("SELECT MAX(DATE(created_at)) FROM events")
        ).fetchone()
        if row and row[0]:
            val = row[0]
            return val if isinstance(val, date) else date.fromisoformat(str(val))
    return date.today()


# ---------------------------------------------------------------------------
# Farm daily income baseline
# ---------------------------------------------------------------------------

def _farm_income_baseline(session) -> dict[int, float]:
    """Return avg daily income (UGX) per farm from transactions."""
    query = text("""
        SELECT
            farm_id,
            SUM(amount) AS total_income,
            COUNT(DISTINCT DATE(transaction_date)) AS income_days
        FROM transactions
        WHERE is_income = 1
          AND farm_id IS NOT NULL
        GROUP BY farm_id
    """)
    rows = session.execute(query).mappings().all()
    result: dict[int, float] = {}
    for row in rows:
        days = int(row["income_days"] or 1)
        total = float(row["total_income"] or 0)
        result[int(row["farm_id"])] = round(total / days, 2) if days > 0 else DAILY_INCOME_FALLBACK
    return result


# ---------------------------------------------------------------------------
# Load anomaly + alert signals
# ---------------------------------------------------------------------------

def _load_preventive_ops_signals() -> list[dict]:
    path = _latest_file(Path("outputs") / "anomalies", "preventive_ops")
    data = _load_json(path)
    return data.get("signals", []) if isinstance(data, dict) else []


def _load_operational_alerts() -> list[dict]:
    path = _latest_file(Path("outputs") / "alerts", "operational_alerts")
    data = _load_json(path)
    return data.get("alerts", []) if isinstance(data, dict) else []


# ---------------------------------------------------------------------------
# Cost estimation
# ---------------------------------------------------------------------------

def _estimate_cost(
    anomaly_type: str,
    severity: str,
    metric_value: float,
    delay_days: float,
    daily_income: float,
) -> float:
    multiplier = SEVERITY_MULTIPLIERS.get(severity, 1.0)

    if anomaly_type == "offline_sync":
        daily_risk = daily_income * SYNC_DELAY_DAILY_RISK_PCT
        return round(daily_risk * max(delay_days, 1) * multiplier, 0)

    if anomaly_type == "preventive_health":
        animals_at_risk = max(metric_value, 1)
        return round(animals_at_risk * VACCINATION_GAP_TREATMENT_COST * multiplier, 0)

    # generic fallback
    daily_risk = daily_income * GENERIC_DAILY_RISK_PCT
    return round(daily_risk * max(delay_days, 1) * multiplier, 0)


def _urgency(severity: str, delay_days: float) -> str:
    if severity == "critical" or delay_days >= 14:
        return "immediate"
    if severity == "high" or delay_days >= 7:
        return "this_week"
    return "this_month"


# ---------------------------------------------------------------------------
# Main report builder
# ---------------------------------------------------------------------------

def generate_cost_of_delay_report(days: int = 90) -> dict:
    """Build and persist cost-of-delay analytics report."""
    logger.info("Generating cost-of-delay analytics (days=%s)", days)
    anchor = _get_anchor_date()

    with get_session() as session:
        farm_income = _farm_income_baseline(session)

    # Load all signals (preventive ops + operational alerts)
    po_signals = _load_preventive_ops_signals()
    op_alerts = _load_operational_alerts()

    signal_costs: list[dict] = []

    # Process preventive ops anomaly signals
    for sig in po_signals:
        severity = str(sig.get("severity", "low"))
        if severity not in ("critical", "high", "medium"):
            continue

        entity_type = str(sig.get("entity_type", ""))
        entity_id = int(sig.get("entity_id", 0) or 0)
        anomaly_type = str(sig.get("anomaly_type", "generic"))
        metric_value = float(sig.get("metric_value", 0) or 0)

        # Compute delay
        detected_on_raw = sig.get("detected_on")
        try:
            detected_on = date.fromisoformat(str(detected_on_raw)) if detected_on_raw else anchor
        except ValueError:
            detected_on = anchor
        delay_days = max(0.0, (anchor - detected_on).days)

        # Resolve daily income
        farm_id: int | None = entity_id if entity_type == "farm" else None
        daily_income = farm_income.get(farm_id, DAILY_INCOME_FALLBACK) if farm_id else DAILY_INCOME_FALLBACK

        cost = _estimate_cost(anomaly_type, severity, metric_value, delay_days, daily_income)

        signal_costs.append({
            "source": "preventive_ops_anomaly",
            "entity_type": entity_type,
            "entity_id": entity_id,
            "farm_id": farm_id,
            "anomaly_type": anomaly_type,
            "severity": severity,
            "metric_value": metric_value,
            "delay_days": round(delay_days, 1),
            "detected_on": detected_on.isoformat(),
            "estimated_cost_ugx": int(cost),
            "urgency": _urgency(severity, delay_days),
            "reason": sig.get("reason", ""),
            "recommended_action": sig.get("recommended_action", ""),
        })

    # Process operational alerts (offline sync type)
    for alert in op_alerts:
        severity = str(alert.get("severity", "low"))
        if severity not in ("critical", "high", "medium"):
            continue

        anomaly_type = str(alert.get("anomaly_type", "generic"))
        entity_id = int(alert.get("entity_id", 0) or 0)
        entity_type = str(alert.get("entity_type", ""))
        metric_value = float(alert.get("metric_value", 0) or 0)

        # For offline sync: metric_value is hours stale
        delay_days = metric_value / 24.0 if anomaly_type == "offline_sync" else 0.0

        daily_income = DAILY_INCOME_FALLBACK
        cost = _estimate_cost(anomaly_type, severity, metric_value, delay_days, daily_income)

        signal_costs.append({
            "source": "operational_alert",
            "entity_type": entity_type,
            "entity_id": entity_id,
            "farm_id": None,
            "anomaly_type": anomaly_type,
            "severity": severity,
            "metric_value": metric_value,
            "delay_days": round(delay_days, 1),
            "detected_on": None,
            "estimated_cost_ugx": int(cost),
            "urgency": _urgency(severity, delay_days),
            "reason": alert.get("reason", ""),
            "recommended_action": alert.get("recommended_action", ""),
        })

    # Sort by estimated cost descending
    signal_costs.sort(key=lambda x: x["estimated_cost_ugx"], reverse=True)

    # Per-farm rollup
    farm_delay_map: dict[int, dict] = {}
    for s in signal_costs:
        fid = s.get("farm_id")
        if fid is None:
            continue
        if fid not in farm_delay_map:
            farm_delay_map[fid] = {
                "farm_id": fid,
                "signal_count": 0,
                "total_estimated_cost_ugx": 0,
                "max_severity": "low",
                "urgency": "this_month",
            }
        entry = farm_delay_map[fid]
        entry["signal_count"] += 1
        entry["total_estimated_cost_ugx"] += s["estimated_cost_ugx"]
        # Escalate severity
        sev_rank = {"critical": 3, "high": 2, "medium": 1, "low": 0}
        if sev_rank.get(s["severity"], 0) > sev_rank.get(entry["max_severity"], 0):
            entry["max_severity"] = s["severity"]
        urg_rank = {"immediate": 2, "this_week": 1, "this_month": 0}
        if urg_rank.get(s["urgency"], 0) > urg_rank.get(entry["urgency"], 0):
            entry["urgency"] = s["urgency"]

    farm_delay_costs = sorted(
        list(farm_delay_map.values()),
        key=lambda x: x["total_estimated_cost_ugx"],
        reverse=True,
    )

    # Category breakdown
    category_costs: dict[str, int] = {}
    for s in signal_costs:
        atype = s["anomaly_type"]
        category_costs[atype] = category_costs.get(atype, 0) + s["estimated_cost_ugx"]

    total_estimated = sum(s["estimated_cost_ugx"] for s in signal_costs)
    immediate_count = sum(1 for s in signal_costs if s["urgency"] == "immediate")
    this_week_count = sum(1 for s in signal_costs if s["urgency"] == "this_week")

    summary = {
        "signals_analyzed": len(signal_costs),
        "farms_impacted": len(farm_delay_costs),
        "total_estimated_cost_ugx": total_estimated,
        "immediate_action_signals": immediate_count,
        "this_week_signals": this_week_count,
        "cost_by_category": category_costs,
        "anchor_date": anchor.isoformat(),
    }

    report = {
        "period": {
            "anchor_date": anchor.isoformat(),
            "lookback_days": days,
        },
        "summary": summary,
        "farm_delay_costs": farm_delay_costs[:100],
        "top_signal_costs": signal_costs[:100],
    }

    settings = get_settings()
    output_dir = Path(settings.output_dir) / "cost_of_delay"
    output_dir.mkdir(parents=True, exist_ok=True)

    ts = datetime.now().strftime("%Y%m%dT%H%M%SZ")
    out_file = output_dir / f"cost_of_delay_{ts}.json"
    out_file.write_text(json.dumps(report, indent=2, default=str))
    logger.info("Cost-of-delay report saved: %s", out_file)
    return report
