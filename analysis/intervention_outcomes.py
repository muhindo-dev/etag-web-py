"""Intervention outcome intelligence for Batch 8.

Computes before/after outcome signals for farms and platform operations using
live DB tables and generated operational alert artifacts.
"""

from __future__ import annotations

import json
import logging
from datetime import date, datetime, timedelta
from pathlib import Path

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
            COALESCE((SELECT MAX(DATE(created_at)) FROM farm_vaccination_records), '1970-01-01'),
            COALESCE((SELECT MAX(DATE(created_at)) FROM animal_offline_changes), '1970-01-01'),
            COALESCE((SELECT MAX(DATE(created_at)) FROM transactions), '1970-01-01'),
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


def _pct_delta(previous: float, current: float) -> float | None:
    if previous == 0:
        return None if current == 0 else 100.0
    return round(((current - previous) / abs(previous)) * 100, 2)


def _clamp(value: float, minimum: float, maximum: float) -> float:
    return max(minimum, min(maximum, value))


def _status_from_score(score: float) -> str:
    if score >= 65:
        return "improved"
    if score <= 40:
        return "declined"
    return "stable"


def _farm_alert_counts() -> dict[int, int]:
    outputs = Path("outputs")
    op_alerts_file = _latest_file(outputs / "alerts", "operational_alerts")
    payload = _load_json(op_alerts_file)
    counts: dict[int, int] = {}

    alerts = payload.get("alerts", []) if isinstance(payload, dict) else []
    for item in alerts:
        if str(item.get("entity_type", "")).lower() != "farm":
            continue
        farm_id = int(item.get("entity_id", 0) or 0)
        if farm_id <= 0:
            continue
        counts[farm_id] = counts.get(farm_id, 0) + 1
    return counts


def _candidate_farms(session, start_date: date, end_date: date) -> list[int]:
    # Prefer farms that had operational alerts, then backfill with active farms.
    alert_counts = _farm_alert_counts()
    if alert_counts:
        return sorted(alert_counts.keys())

    query = text(
        """
        SELECT DISTINCT farm_id
        FROM farm_vaccination_records
        WHERE DATE(created_at) BETWEEN :start_date AND :end_date
          AND farm_id IS NOT NULL
        ORDER BY farm_id
        LIMIT 200
        """
    )
    rows = session.execute(
        query,
        {"start_date": start_date.isoformat(), "end_date": end_date.isoformat()},
    ).fetchall()
    return [int(row[0]) for row in rows if row and row[0] is not None]


def _vaccination_metric(session, farm_id: int, start_date: date, end_date: date) -> dict[str, float]:
    query = text(
        """
        SELECT
            COALESCE(SUM(number_of_animals_vaccinated), 0) AS animals,
            COALESCE(SUM(number_of_doses), 0) AS doses
        FROM farm_vaccination_records
        WHERE farm_id = :farm_id
          AND DATE(created_at) BETWEEN :start_date AND :end_date
        """
    )
    row = session.execute(
        query,
        {
            "farm_id": farm_id,
            "start_date": start_date.isoformat(),
            "end_date": end_date.isoformat(),
        },
    ).mappings().first()

    animals = float((row or {}).get("animals", 0) or 0)
    doses = float((row or {}).get("doses", 0) or 0)
    ratio = round((doses / animals) if animals > 0 else 0, 4)
    return {"animals": animals, "doses": doses, "ratio": ratio}


def _disease_metric(session, farm_id: int, start_date: date, end_date: date) -> float:
    query = text(
        """
        SELECT COUNT(*) AS sick_cases
        FROM sick_animals s
        JOIN animals a ON a.id = s.animal_id
        WHERE a.farm_id = :farm_id
          AND DATE(s.created_at) BETWEEN :start_date AND :end_date
        """
    )
    row = session.execute(
        query,
        {
            "farm_id": farm_id,
            "start_date": start_date.isoformat(),
            "end_date": end_date.isoformat(),
        },
    ).mappings().first()
    return float((row or {}).get("sick_cases", 0) or 0)


def _financial_metric(session, farm_id: int, start_date: date, end_date: date) -> float:
    query = text(
        """
        SELECT
            COALESCE(SUM(CASE WHEN is_income = 1 THEN amount ELSE 0 END), 0) AS income,
            COALESCE(SUM(CASE WHEN is_income = 0 THEN amount ELSE 0 END), 0) AS expense
        FROM transactions
        WHERE farm_id = :farm_id
          AND DATE(COALESCE(transaction_date, created_at)) BETWEEN :start_date AND :end_date
        """
    )
    row = session.execute(
        query,
        {
            "farm_id": farm_id,
            "start_date": start_date.isoformat(),
            "end_date": end_date.isoformat(),
        },
    ).mappings().first()

    income = float((row or {}).get("income", 0) or 0)
    expense = float((row or {}).get("expense", 0) or 0)
    return round(income - expense, 2)


def _build_farm_outcome(session, farm_id: int, alert_count: int, pre_start: date, pre_end: date, post_start: date, post_end: date):
    pre_v = _vaccination_metric(session, farm_id, pre_start, pre_end)
    post_v = _vaccination_metric(session, farm_id, post_start, post_end)

    pre_sick = _disease_metric(session, farm_id, pre_start, pre_end)
    post_sick = _disease_metric(session, farm_id, post_start, post_end)

    pre_fin = _financial_metric(session, farm_id, pre_start, pre_end)
    post_fin = _financial_metric(session, farm_id, post_start, post_end)

    vacc_delta = _pct_delta(pre_v["animals"], post_v["animals"])
    sick_delta = _pct_delta(pre_sick, post_sick)
    fin_delta = _pct_delta(pre_fin, post_fin)

    vacc_component = _clamp(vacc_delta if vacc_delta is not None else 0.0, -100.0, 100.0)
    # Lower sick-case delta is better.
    disease_component = _clamp(-(sick_delta if sick_delta is not None else 0.0), -100.0, 100.0)
    financial_component = _clamp(fin_delta if fin_delta is not None else 0.0, -100.0, 100.0)

    score = round(
        50.0
        + 0.40 * vacc_component
        + 0.35 * disease_component
        + 0.25 * financial_component,
        2,
    )
    score = _clamp(score, 0.0, 100.0)

    return {
        "farm_id": farm_id,
        "intervention_alerts": alert_count,
        "pre_window": {
            "start_date": pre_start.isoformat(),
            "end_date": pre_end.isoformat(),
            "animals_vaccinated": pre_v["animals"],
            "sick_cases": pre_sick,
            "net_profit": pre_fin,
        },
        "post_window": {
            "start_date": post_start.isoformat(),
            "end_date": post_end.isoformat(),
            "animals_vaccinated": post_v["animals"],
            "sick_cases": post_sick,
            "net_profit": post_fin,
        },
        "deltas": {
            "vaccination_animals_pct": vacc_delta,
            "sick_cases_pct": sick_delta,
            "net_profit_pct": fin_delta,
        },
        "outcome_score": round(float(score), 2),
        "outcome_status": _status_from_score(float(score)),
    }


def _system_sync_outcomes(session, post_start: date, post_end: date, pre_start: date, pre_end: date):
    query = text(
        """
        SELECT status, COUNT(*) AS total
        FROM animal_offline_changes
        WHERE DATE(created_at) BETWEEN :start_date AND :end_date
        GROUP BY status
        """
    )

    pre_rows = session.execute(
        query,
        {"start_date": pre_start.isoformat(), "end_date": pre_end.isoformat()},
    ).mappings().all()
    post_rows = session.execute(
        query,
        {"start_date": post_start.isoformat(), "end_date": post_end.isoformat()},
    ).mappings().all()

    stale_query = text(
        """
        SELECT COUNT(*) AS stale_count
        FROM animal_offline_changes
        WHERE status != 'synced'
          AND created_at < DATE_SUB(NOW(), INTERVAL 24 HOUR)
        """
    )
    stale_count = int(session.execute(stale_query).scalar() or 0)

    pre = {str(r["status"]): int(r["total"]) for r in pre_rows}
    post = {str(r["status"]): int(r["total"]) for r in post_rows}

    pre_total = sum(pre.values())
    post_total = sum(post.values())
    pre_failed = int(pre.get("failed", 0))
    post_failed = int(post.get("failed", 0))

    pre_failure_rate = round((pre_failed / pre_total * 100) if pre_total > 0 else 0, 2)
    post_failure_rate = round((post_failed / post_total * 100) if post_total > 0 else 0, 2)
    delta = round(post_failure_rate - pre_failure_rate, 2)

    status = "improved" if delta <= -10 else "declined" if delta >= 10 else "stable"

    return {
        "pre_window": {
            "start_date": pre_start.isoformat(),
            "end_date": pre_end.isoformat(),
            "total": pre_total,
            "failed": pre_failed,
            "failure_rate_pct": pre_failure_rate,
        },
        "post_window": {
            "start_date": post_start.isoformat(),
            "end_date": post_end.isoformat(),
            "total": post_total,
            "failed": post_failed,
            "failure_rate_pct": post_failure_rate,
        },
        "failure_rate_delta_pct_points": delta,
        "stale_queue_count": stale_count,
        "outcome_status": status,
    }


def generate_intervention_outcomes_report(days: int = 60):
    """Build and persist intervention-outcome intelligence report."""
    logger.info("Generating intervention outcomes report (days=%s)", days)
    anchor = _get_anchor_date()

    post_end = anchor
    post_start = anchor - timedelta(days=max(1, days // 2))
    pre_end = post_start - timedelta(days=1)
    pre_start = pre_end - timedelta(days=max(1, days // 2))

    alert_counts = _farm_alert_counts()
    with get_session() as session:
        farms = _candidate_farms(session, pre_start, post_end)

        farm_outcomes = [
            _build_farm_outcome(
                session=session,
                farm_id=farm_id,
                alert_count=alert_counts.get(farm_id, 0),
                pre_start=pre_start,
                pre_end=pre_end,
                post_start=post_start,
                post_end=post_end,
            )
            for farm_id in farms
        ]
        system_sync_outcomes = _system_sync_outcomes(
            session=session,
            post_start=post_start,
            post_end=post_end,
            pre_start=pre_start,
            pre_end=pre_end,
        )

    farm_outcomes.sort(key=lambda x: x["outcome_score"], reverse=True)
    improved = [f for f in farm_outcomes if f["outcome_status"] == "improved"]
    declined = [f for f in farm_outcomes if f["outcome_status"] == "declined"]

    report = {
        "period": {
            "anchor_date": anchor.isoformat(),
            "days": days,
            "pre_window": {"start_date": pre_start.isoformat(), "end_date": pre_end.isoformat()},
            "post_window": {"start_date": post_start.isoformat(), "end_date": post_end.isoformat()},
        },
        "summary": {
            "farms_evaluated": len(farm_outcomes),
            "improved_farms": len(improved),
            "declined_farms": len(declined),
            "stable_farms": len(farm_outcomes) - len(improved) - len(declined),
            "avg_outcome_score": round(
                sum(float(item["outcome_score"]) for item in farm_outcomes) / len(farm_outcomes), 2
            ) if farm_outcomes else 0,
            "intervention_alerted_farms": sum(1 for item in farm_outcomes if int(item["intervention_alerts"]) > 0),
        },
        "farm_outcomes": farm_outcomes,
        "top_improvements": improved[:20],
        "top_declines": sorted(declined, key=lambda x: x["outcome_score"])[:20],
        "system_sync_outcomes": system_sync_outcomes,
    }

    settings = get_settings()
    output_dir = Path(settings.output_dir) / "interventions"
    output_dir.mkdir(parents=True, exist_ok=True)

    ts = datetime.now().strftime("%Y%m%dT%H%M%SZ")
    output_file = output_dir / f"intervention_outcomes_{ts}.json"
    output_file.write_text(json.dumps(report, indent=2, default=str))
    logger.info("Intervention outcomes report saved: %s", output_file)
    return report
