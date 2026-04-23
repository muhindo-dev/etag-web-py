"""Field reliability scorecards for Batch 8-03.

Produces two scorecards:
  1. Operator reliability: per-user submission quality derived from
     `animal_offline_changes` (sync success/failure rates, most-failed
     change types).
  2. Workflow reliability: per-event-type error rates derived from
     `events.has_error` / `error_code` / `error_status`, linked to
     `administrator_id` for operator attribution.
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

_RELIABILITY_GRADE = [
    (95.0, "excellent"),
    (80.0, "good"),
    (60.0, "fair"),
    (0.0, "poor"),
]


def _grade(success_rate_pct: float) -> str:
    for threshold, label in _RELIABILITY_GRADE:
        if success_rate_pct >= threshold:
            return label
    return "poor"


def _get_anchor_date() -> date:
    query = text("""
        SELECT GREATEST(
            COALESCE((SELECT MAX(DATE(created_at)) FROM animal_offline_changes), '1970-01-01'),
            COALESCE((SELECT MAX(DATE(created_at)) FROM events), '1970-01-01')
        ) AS latest
    """)
    with get_session() as session:
        row = session.execute(query).fetchone()
        if row and row[0]:
            val = row[0]
            return val if isinstance(val, date) else date.fromisoformat(str(val))
    return date.today()


# ---------------------------------------------------------------------------
# Operator reliability (from animal_offline_changes)
# ---------------------------------------------------------------------------

def _operator_scorecards(session, start_date: date, end_date: date) -> list[dict]:
    """Per-user reliability from offline change submissions."""
    query = text("""
        SELECT
            changed_by_user_id            AS user_id,
            COUNT(*)                       AS total_submissions,
            SUM(status = 'synced')         AS synced,
            SUM(status = 'failed')         AS failed,
            SUM(status = 'pending')        AS pending,
            COUNT(DISTINCT change_type)    AS distinct_change_types
        FROM animal_offline_changes
        WHERE changed_by_user_id IS NOT NULL
          AND DATE(created_at) BETWEEN :start_date AND :end_date
        GROUP BY changed_by_user_id
        ORDER BY total_submissions DESC
    """)
    df = pd.DataFrame(
        session.execute(
            query,
            {"start_date": start_date.isoformat(), "end_date": end_date.isoformat()},
        ).mappings().all()
    )
    if df.empty:
        return []

    for col in ("synced", "failed", "pending"):
        df[col] = pd.to_numeric(df[col], errors="coerce").fillna(0.0)
    df["total_submissions"] = pd.to_numeric(df["total_submissions"], errors="coerce").fillna(0.0)

    # Per-user most-failed change_type
    fail_query = text("""
        SELECT
            changed_by_user_id AS user_id,
            change_type,
            COUNT(*) AS fail_count
        FROM animal_offline_changes
        WHERE changed_by_user_id IS NOT NULL
          AND status = 'failed'
          AND DATE(created_at) BETWEEN :start_date AND :end_date
        GROUP BY changed_by_user_id, change_type
        ORDER BY fail_count DESC
    """)
    fail_df = pd.DataFrame(
        session.execute(
            fail_query,
            {"start_date": start_date.isoformat(), "end_date": end_date.isoformat()},
        ).mappings().all()
    )

    # Build top-failed-change-type lookup
    top_fail_type: dict[int, str] = {}
    if not fail_df.empty:
        for user_id, group in fail_df.groupby("user_id"):
            top_fail_type[int(user_id)] = str(group.iloc[0]["change_type"])

    results = []
    for _, row in df.iterrows():
        user_id = int(row["user_id"])
        total = float(row["total_submissions"])
        synced = float(row["synced"])
        failed = float(row["failed"])
        pending = float(row["pending"])

        success_rate = round((synced / total) * 100, 2) if total > 0 else 0.0
        failure_rate = round((failed / total) * 100, 2) if total > 0 else 0.0

        results.append({
            "user_id": user_id,
            "total_submissions": int(total),
            "synced": int(synced),
            "failed": int(failed),
            "pending": int(pending),
            "success_rate_pct": success_rate,
            "failure_rate_pct": failure_rate,
            "distinct_change_types": int(row.get("distinct_change_types", 0) or 0),
            "top_failed_change_type": top_fail_type.get(user_id),
            "reliability_grade": _grade(success_rate),
        })

    return sorted(results, key=lambda r: r["success_rate_pct"])


# ---------------------------------------------------------------------------
# Workflow reliability (from events)
# ---------------------------------------------------------------------------

def _workflow_scorecards(session, start_date: date, end_date: date) -> list[dict]:
    """Per-event-type error rates from the events table."""
    query = text("""
        SELECT
            type                                  AS event_type,
            COUNT(*)                              AS total_events,
            SUM(has_error = 'Yes')                AS error_events,
            COUNT(DISTINCT farm_id)               AS farms_affected,
            COUNT(DISTINCT administrator_id)      AS operators_involved
        FROM events
        WHERE DATE(created_at) BETWEEN :start_date AND :end_date
        GROUP BY type
        ORDER BY total_events DESC
    """)
    df = pd.DataFrame(
        session.execute(
            query,
            {"start_date": start_date.isoformat(), "end_date": end_date.isoformat()},
        ).mappings().all()
    )
    if df.empty:
        return []

    for col in ("error_events",):
        df[col] = pd.to_numeric(df[col], errors="coerce").fillna(0.0)
    df["total_events"] = pd.to_numeric(df["total_events"], errors="coerce").fillna(0.0)

    results = []
    for _, row in df.iterrows():
        total = float(row["total_events"])
        errors = float(row["error_events"])
        error_rate = round((errors / total) * 100, 2) if total > 0 else 0.0
        success_rate = round(100.0 - error_rate, 2)
        results.append({
            "event_type": str(row["event_type"]),
            "total_events": int(total),
            "error_events": int(errors),
            "farms_affected": int(row.get("farms_affected", 0) or 0),
            "operators_involved": int(row.get("operators_involved", 0) or 0),
            "error_rate_pct": error_rate,
            "success_rate_pct": success_rate,
            "reliability_grade": _grade(success_rate),
        })

    return sorted(results, key=lambda r: r["error_rate_pct"], reverse=True)


# ---------------------------------------------------------------------------
# Per-operator event workflow errors (attribution layer)
# ---------------------------------------------------------------------------

def _operator_event_errors(session, start_date: date, end_date: date) -> list[dict]:
    """Per-operator (administrator_id) event error attribution."""
    query = text("""
        SELECT
            administrator_id              AS user_id,
            COUNT(*)                      AS total_events,
            SUM(has_error = 'Yes')        AS error_events,
            COUNT(DISTINCT type)          AS distinct_event_types,
            COUNT(DISTINCT farm_id)       AS farms_served
        FROM events
        WHERE administrator_id IS NOT NULL
          AND DATE(created_at) BETWEEN :start_date AND :end_date
        GROUP BY administrator_id
        ORDER BY total_events DESC
        LIMIT 200
    """)
    df = pd.DataFrame(
        session.execute(
            query,
            {"start_date": start_date.isoformat(), "end_date": end_date.isoformat()},
        ).mappings().all()
    )
    if df.empty:
        return []

    for col in ("error_events",):
        df[col] = pd.to_numeric(df[col], errors="coerce").fillna(0.0)
    df["total_events"] = pd.to_numeric(df["total_events"], errors="coerce").fillna(0.0)

    results = []
    for _, row in df.iterrows():
        total = float(row["total_events"])
        errors = float(row["error_events"])
        error_rate = round((errors / total) * 100, 2) if total > 0 else 0.0
        success_rate = round(100.0 - error_rate, 2)
        results.append({
            "user_id": int(row["user_id"]),
            "total_events": int(total),
            "error_events": int(errors),
            "distinct_event_types": int(row.get("distinct_event_types", 0) or 0),
            "farms_served": int(row.get("farms_served", 0) or 0),
            "error_rate_pct": error_rate,
            "success_rate_pct": success_rate,
            "event_reliability_grade": _grade(success_rate),
        })

    return sorted(results, key=lambda r: r["error_rate_pct"], reverse=True)


# ---------------------------------------------------------------------------
# Summary roll-up
# ---------------------------------------------------------------------------

def _build_summary(
    operator_cards: list[dict],
    workflow_cards: list[dict],
    operator_events: list[dict],
) -> dict:
    grades = {"excellent": 0, "good": 0, "fair": 0, "poor": 0}
    for card in operator_cards:
        grades[card["reliability_grade"]] = grades.get(card["reliability_grade"], 0) + 1

    total_subs = sum(c["total_submissions"] for c in operator_cards)
    total_failed = sum(c["failed"] for c in operator_cards)
    overall_sync_rate = round(
        ((total_subs - total_failed) / total_subs * 100) if total_subs > 0 else 0.0, 2
    )

    total_ev = sum(w["total_events"] for w in workflow_cards)
    total_ev_err = sum(w["error_events"] for w in workflow_cards)
    overall_event_error_rate = round((total_ev_err / total_ev * 100) if total_ev > 0 else 0.0, 2)

    riskiest_workflow = workflow_cards[0]["event_type"] if workflow_cards else None

    return {
        "operators_scored": len(operator_cards),
        "operator_grade_distribution": grades,
        "overall_sync_success_rate_pct": overall_sync_rate,
        "total_submissions_analyzed": total_subs,
        "total_sync_failures": total_failed,
        "workflow_types_scored": len(workflow_cards),
        "overall_event_error_rate_pct": overall_event_error_rate,
        "riskiest_workflow": riskiest_workflow,
        "operators_with_event_data": len(operator_events),
    }


# ---------------------------------------------------------------------------
# Public API
# ---------------------------------------------------------------------------

def generate_field_reliability_report(days: int = 180) -> dict:
    """Build and persist field reliability scorecard report."""
    logger.info("Generating field reliability scorecard (days=%s)", days)
    anchor = _get_anchor_date()
    start_date = anchor - timedelta(days=days)
    end_date = anchor

    with get_session() as session:
        operator_cards = _operator_scorecards(session, start_date, end_date)
        workflow_cards = _workflow_scorecards(session, start_date, end_date)
        operator_events = _operator_event_errors(session, start_date, end_date)

    summary = _build_summary(operator_cards, workflow_cards, operator_events)

    report = {
        "period": {
            "start_date": start_date.isoformat(),
            "end_date": end_date.isoformat(),
            "days": days,
        },
        "summary": summary,
        "operator_scorecards": operator_cards,
        "workflow_scorecards": workflow_cards,
        "operator_event_attribution": operator_events,
    }

    settings = get_settings()
    output_dir = Path(settings.output_dir) / "reliability"
    output_dir.mkdir(parents=True, exist_ok=True)

    ts = datetime.now().strftime("%Y%m%dT%H%M%SZ")
    out_file = output_dir / f"field_reliability_{ts}.json"
    out_file.write_text(json.dumps(report, indent=2, default=str))
    logger.info("Field reliability report saved: %s", out_file)
    return report
