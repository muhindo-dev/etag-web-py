"""Decision Queue — ranked next-best actions for Batch 8-05.

Fuses signals from all B8 artifacts to produce a unified, prioritized
action queue for field and district teams. Each action item carries:
  - scope (farm / district / system)
  - action_type (vaccination / sync_recovery / field_inspection / financial_review)
  - priority_score (0–100, higher = more urgent)
  - estimated_cost_ugx (from B8-04 cost-of-delay where available)
  - supporting evidence (anomaly_type, severity, source artifacts)
  - recommended_action text

Inputs (all from latest artifacts on disk):
  - B8-01  outputs/interventions/intervention_outcomes_*.json  (farms needing re-intervention)
  - B8-02  outputs/hotspots/geo_hotspots_*.json                (district / sub-county hotspots)
  - B8-03  outputs/reliability/field_reliability_*.json        (operator / workflow risks)
  - B8-04  outputs/cost_of_delay/cost_of_delay_*.json          (costed unresolved signals)
  - B7-06  outputs/alerts/operational_alerts_*.json            (campaign / sync alerts)
"""

from __future__ import annotations

import json
import logging
from datetime import datetime
from pathlib import Path

from config.settings import get_settings

logger = logging.getLogger(__name__)

_OUTPUTS = Path("outputs")


def _latest_file(directory: str, prefix: str) -> Path | None:
    folder = _OUTPUTS / directory
    if not folder.exists():
        return None
    files = sorted(folder.glob(f"{prefix}_*.json"), reverse=True)
    return files[0] if files else None


def _load(directory: str, prefix: str) -> dict | list:
    path = _latest_file(directory, prefix)
    if not path:
        return {}
    try:
        return json.loads(path.read_text())
    except Exception:
        return {}


def _priority(severity: str, cost_ugx: int, urgency: str | None) -> float:
    """Compute 0-100 priority score from severity, cost, and urgency."""
    sev_base = {"critical": 85, "high": 65, "medium": 40, "low": 15}.get(severity, 20)
    urg_bonus = {"immediate": 15, "this_week": 8, "this_month": 2}.get(urgency or "", 0)
    # Normalise cost contribution: cap at 10 extra points at 5M UGX
    cost_bonus = min(10.0, (cost_ugx / 5_000_000) * 10.0)
    return round(min(100.0, sev_base + urg_bonus + cost_bonus), 1)


# ---------------------------------------------------------------------------
# Action builders per source
# ---------------------------------------------------------------------------

def _actions_from_cost_of_delay(cod: dict) -> list[dict]:
    actions = []
    for sig in cod.get("top_signal_costs", []):
        if sig.get("urgency") == "this_month" and sig.get("severity") == "medium":
            continue  # skip lowest-urgency medium signals to keep queue focused
        farm_id = sig.get("farm_id")
        cost = int(sig.get("estimated_cost_ugx", 0))
        severity = sig.get("severity", "medium")
        urgency = sig.get("urgency", "this_month")
        anomaly_type = sig.get("anomaly_type", "generic")

        action_type_map = {
            "offline_sync": "sync_recovery",
            "preventive_health": "vaccination",
        }
        action_type = action_type_map.get(anomaly_type, "field_inspection")

        scope = "farm" if farm_id else "system"
        entity_id = farm_id if farm_id else sig.get("entity_id")

        actions.append({
            "scope": scope,
            "entity_id": entity_id,
            "action_type": action_type,
            "priority_score": _priority(severity, cost, urgency),
            "severity": severity,
            "urgency": urgency,
            "estimated_cost_ugx": cost,
            "source": "cost_of_delay",
            "anomaly_type": anomaly_type,
            "reason": sig.get("reason", ""),
            "recommended_action": sig.get("recommended_action", ""),
        })
    return actions


def _actions_from_hotspots(hotspots: dict) -> list[dict]:
    actions = []
    for d in hotspots.get("district_hotspots", []):
        level = d.get("hotspot_level", "low")
        if level in ("low",):
            continue
        severity_map = {"critical": "critical", "high": "high", "medium": "medium"}
        severity = severity_map.get(level, "medium")
        score = float(d.get("hotspot_score", 0))
        actions.append({
            "scope": "district",
            "entity_id": d.get("district_id"),
            "action_type": "vaccination",
            "priority_score": round(min(100.0, score * 0.9 + 5), 1),
            "severity": severity,
            "urgency": "this_week" if level in ("critical", "high") else "this_month",
            "estimated_cost_ugx": 0,
            "source": "geo_hotspot",
            "anomaly_type": "geo_risk",
            "reason": (
                f"District hotspot level={level}, score={score}. "
                f"Vaccination coverage={d.get('vaccination_coverage', 0):.1%}, "
                f"disease rate={d.get('disease_rate', 0):.1%}."
            ),
            "recommended_action": (
                "Dispatch vaccination campaign team to district. "
                "Cross-check farm-level vaccination records and confirm stock availability."
            ),
        })
    return actions


def _actions_from_interventions(interv: dict) -> list[dict]:
    actions = []
    for farm in interv.get("top_declines", []):
        farm_id = farm.get("farm_id")
        score = float(farm.get("outcome_score", 50))
        severity = "high" if score < 35 else "medium"
        actions.append({
            "scope": "farm",
            "entity_id": farm_id,
            "action_type": "field_inspection",
            "priority_score": _priority(severity, 0, "this_week"),
            "severity": severity,
            "urgency": "this_week",
            "estimated_cost_ugx": 0,
            "source": "intervention_outcomes",
            "anomaly_type": "intervention_regression",
            "reason": (
                f"Farm {farm_id} outcome declined post-intervention (score={score}). "
                f"Intervention alerts issued: {farm.get('intervention_alerts', 0)}."
            ),
            "recommended_action": (
                "Re-assess intervention plan for this farm. "
                "Verify vaccination follow-through and review financial transactions."
            ),
        })
    return actions


def _actions_from_reliability(reliability: dict) -> list[dict]:
    actions = []
    for op in reliability.get("operator_scorecards", []):
        grade = op.get("reliability_grade", "good")
        if grade not in ("fair", "poor"):
            continue
        actions.append({
            "scope": "system",
            "entity_id": op.get("user_id"),
            "action_type": "operator_review",
            "priority_score": _priority(
                "high" if grade == "poor" else "medium", 0, "this_week"
            ),
            "severity": "high" if grade == "poor" else "medium",
            "urgency": "this_week" if grade == "poor" else "this_month",
            "estimated_cost_ugx": 0,
            "source": "field_reliability",
            "anomaly_type": "operator_reliability",
            "reason": (
                f"Operator {op.get('user_id')} reliability grade={grade}. "
                f"Success rate={op.get('success_rate_pct', 0)}% "
                f"({op.get('failed', 0)} failures / {op.get('total_submissions', 0)} submissions)."
            ),
            "recommended_action": (
                "Review failed change types with operator. "
                "Provide targeted retraining on problematic workflows."
            ),
        })
    for wf in reliability.get("workflow_scorecards", []):
        grade = wf.get("reliability_grade", "good")
        if grade not in ("fair", "poor"):
            continue
        actions.append({
            "scope": "system",
            "entity_id": wf.get("event_type"),
            "action_type": "workflow_review",
            "priority_score": _priority(
                "high" if grade == "poor" else "medium", 0, "this_week"
            ),
            "severity": "high" if grade == "poor" else "medium",
            "urgency": "this_week" if grade == "poor" else "this_month",
            "estimated_cost_ugx": 0,
            "source": "field_reliability",
            "anomaly_type": "workflow_reliability",
            "reason": (
                f"Workflow '{wf.get('event_type')}' error rate={wf.get('error_rate_pct', 0)}% "
                f"(grade={grade}). {wf.get('error_events', 0)} errors across "
                f"{wf.get('farms_affected', 0)} farms."
            ),
            "recommended_action": (
                "Audit event entries for this workflow type. "
                "Check for systemic data entry issues or device/app version problems."
            ),
        })
    return actions


# ---------------------------------------------------------------------------
# Public API
# ---------------------------------------------------------------------------

def generate_decision_queue(min_priority: float = 30.0, limit: int = 200) -> dict:
    """Fuse B8 artifacts into a prioritised decision queue."""
    logger.info("Generating decision queue (min_priority=%.1f, limit=%d)", min_priority, limit)

    cod = _load("cost_of_delay", "cost_of_delay")
    hotspots = _load("hotspots", "geo_hotspots")
    interv = _load("interventions", "intervention_outcomes")
    reliability = _load("reliability", "field_reliability")

    all_actions: list[dict] = []
    all_actions.extend(_actions_from_cost_of_delay(cod if isinstance(cod, dict) else {}))
    all_actions.extend(_actions_from_hotspots(hotspots if isinstance(hotspots, dict) else {}))
    all_actions.extend(_actions_from_interventions(interv if isinstance(interv, dict) else {}))
    all_actions.extend(_actions_from_reliability(reliability if isinstance(reliability, dict) else {}))

    # Deduplicate: keep highest-priority action per (scope, entity_id, action_type)
    dedup: dict[tuple, dict] = {}
    for action in all_actions:
        key = (action["scope"], str(action.get("entity_id", "")), action["action_type"])
        existing = dedup.get(key)
        if not existing or action["priority_score"] > existing["priority_score"]:
            dedup[key] = action

    filtered = [a for a in dedup.values() if a["priority_score"] >= min_priority]
    ranked = sorted(filtered, key=lambda a: a["priority_score"], reverse=True)[:limit]

    # Add rank position
    for i, action in enumerate(ranked, start=1):
        action["rank"] = i

    summary = {
        "total_actions": len(ranked),
        "immediate_count": sum(1 for a in ranked if a["urgency"] == "immediate"),
        "this_week_count": sum(1 for a in ranked if a["urgency"] == "this_week"),
        "action_type_breakdown": {},
        "scope_breakdown": {},
    }
    for a in ranked:
        atype = a["action_type"]
        scope = a["scope"]
        summary["action_type_breakdown"][atype] = summary["action_type_breakdown"].get(atype, 0) + 1
        summary["scope_breakdown"][scope] = summary["scope_breakdown"].get(scope, 0) + 1

    report = {
        "generated_at": datetime.now().isoformat(),
        "summary": summary,
        "actions": ranked,
    }

    settings = get_settings()
    output_dir = Path(settings.output_dir) / "decision_queue"
    output_dir.mkdir(parents=True, exist_ok=True)

    ts = datetime.now().strftime("%Y%m%dT%H%M%SZ")
    out_file = output_dir / f"decision_queue_{ts}.json"
    out_file.write_text(json.dumps(report, indent=2, default=str))
    logger.info("Decision queue saved: %s", out_file)
    return report
