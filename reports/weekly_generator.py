"""Weekly analytics insight report generator."""

from __future__ import annotations

import json
from dataclasses import asdict
from datetime import date, timedelta, datetime, timezone
from pathlib import Path
from typing import Any

from features.farm_aggregates import build_farm_combined_summary, _get_db_latest_date
from features.daily_aggregates import build_daily_milk_by_farm
from anomaly.detector import run_anomaly_detection
from api.contracts import (
    WeeklyInsight, WeeklyInsightKPI, AnomalyAlert,
    QualityScorecardWidget, build_farm_summary_cards,
)
from config.settings import get_output_path


OUTPUT_DIR = get_output_path("reports")


# ============================================================================
# KPI Builders
# ============================================================================

def _trend_emoji(direction: str) -> str:
    return {"up": "↑", "down": "↓", "flat": "→"}.get(direction, "→")


def _compute_milk_kpi(days_back: int = 7) -> WeeklyInsightKPI:
    """Total milk produced in the last 7 days vs the 7 days before."""
    milk_df = build_daily_milk_by_farm(days_back=days_back * 2)  # fetch double window
    if milk_df.empty:
        return WeeklyInsightKPI(label="Total Milk (7d)", value=0.0, unit="L", trend="flat", trend_emoji="→")

    anchor = _get_db_latest_date()
    week_start = (anchor - timedelta(days=days_back)).isoformat()
    prev_start = (anchor - timedelta(days=days_back * 2)).isoformat()

    this_week = milk_df[milk_df["event_date"] >= week_start]["total_milk_litres"].sum()
    prev_week = milk_df[
        (milk_df["event_date"] >= prev_start) & (milk_df["event_date"] < week_start)
    ]["total_milk_litres"].sum()

    trend = "up" if this_week > prev_week * 1.02 else ("down" if this_week < prev_week * 0.98 else "flat")
    return WeeklyInsightKPI(
        label="Total Milk (7d)",
        value=round(float(this_week), 1),
        unit="L",
        trend=trend,
        trend_emoji=_trend_emoji(trend),
    )


def _compute_event_kpi(farm_df) -> WeeklyInsightKPI:
    """Total event count from farm summary."""
    total = int(farm_df["total_events"].sum()) if "total_events" in farm_df.columns else 0
    return WeeklyInsightKPI(label="Total Events (30d)", value=total, unit="events", trend="flat", trend_emoji="→")


def _compute_active_farms_kpi(farm_df) -> WeeklyInsightKPI:
    """Number of farms that had at least one event in 30 days."""
    active = int((farm_df["total_events"] > 0).sum()) if "total_events" in farm_df.columns else 0
    total = len(farm_df)
    return WeeklyInsightKPI(
        label="Active Farms",
        value=f"{active}/{total}",
        unit="farms",
        trend="flat",
        trend_emoji="→",
    )


# ============================================================================
# Quality Snapshot Builder
# ============================================================================

def _load_latest_quality_snapshot() -> list[QualityScorecardWidget]:
    """Load most recent quality scorecard from outputs/quality_scores/."""
    quality_dir = get_output_path("quality_scores")
    json_files = sorted(quality_dir.glob("quality_scorecard_*.json"), reverse=True)
    if not json_files:
        return []

    data = json.loads(json_files[0].read_text())
    table_scores = data.get("table_scores", [])
    widgets = []
    for score_data in table_scores:
        table_name = score_data.get("table_name", "unknown")
        overall = float(score_data.get("overall_score", 0))
        if overall >= 95:
            level = "Excellent"
        elif overall >= 85:
            level = "Good"
        elif overall >= 70:
            level = "Fair"
        else:
            level = "Poor"

        widgets.append(QualityScorecardWidget(
            table_name=table_name,
            completeness_score=float(score_data.get("completeness_score", 0)),
            validity_score=float(score_data.get("validity_score", 0)),
            uniqueness_score=float(score_data.get("uniqueness_score", 0)),
            consistency_score=float(score_data.get("consistency_score", 0)),
            overall_score=overall,
            quality_level=level,
            top_recommendation=score_data.get("top_recommendation"),
        ))

    return widgets


# ============================================================================
# Narrative Summary Builder
# ============================================================================

def _build_narrative(
    kpis: list[WeeklyInsightKPI],
    high_alerts: int,
    quality_widgets: list[QualityScorecardWidget],
) -> tuple[str, str]:
    """Generate narrative summary text and status level."""
    parts = []

    # Status level logic
    if high_alerts >= 5:
        status = "critical"
    elif high_alerts >= 2:
        status = "attention"
    else:
        status = "healthy"

    # Milk KPI
    milk_kpi = next((k for k in kpis if "Milk" in k.label), None)
    if milk_kpi:
        parts.append(f"Milk production this week: {milk_kpi.value}{milk_kpi.unit} ({milk_kpi.trend_emoji} {milk_kpi.trend}).")

    # Active farms
    farms_kpi = next((k for k in kpis if "Farm" in k.label), None)
    if farms_kpi:
        parts.append(f"Active farms: {farms_kpi.value}.")

    # Quality snapshot
    if quality_widgets:
        poor = [w.table_name for w in quality_widgets if w.quality_level == "Poor"]
        if poor:
            parts.append(f"Data quality alert: {', '.join(poor)} table(s) rated Poor — cleanup recommended.")

    # Anomaly summary
    if high_alerts > 0:
        parts.append(f"{high_alerts} high-severity anomaly signal(s) detected — review farm risk ranking.")
    else:
        parts.append("No high-severity anomalies detected this period.")

    return " ".join(parts), status


# ============================================================================
# Main Weekly Report Generator
# ============================================================================

def generate_weekly_report(days_back: int = 7) -> WeeklyInsight:
    """
    Generate full weekly analytics insight report.

    Args:
        days_back: Number of days to analyze (default: 7 for weekly)
    """
    anchor = _get_db_latest_date()
    week_start = (anchor - timedelta(days=days_back)).isoformat()
    week_end = anchor.isoformat()

    print("  Building farm summary...")
    farm_df = build_farm_combined_summary(days_back=30)

    print("  Computing KPIs...")
    kpis = [
        _compute_milk_kpi(days_back=days_back),
        _compute_event_kpi(farm_df),
        _compute_active_farms_kpi(farm_df),
    ]

    print("  Running anomaly detection...")
    anomaly_report = run_anomaly_detection(days_back=days_back)

    # Build top alerts (max 5, sorted by severity)
    severity_rank = {"high": 0, "medium": 1, "low": 2}
    sorted_signals = sorted(anomaly_report.signals, key=lambda s: severity_rank.get(s.severity, 9))
    top_alerts = [
        AnomalyAlert(
            farm_id=s.entity_id,
            anomaly_type=s.anomaly_type,
            severity=s.severity,
            reason=s.reason,
            recommended_action=s.recommended_action,
            metric_value=s.metric_value,
            detected_on=s.detected_on,
        )
        for s in sorted_signals[:5]
    ]

    print("  Loading quality snapshot...")
    quality_snapshot = _load_latest_quality_snapshot()

    narrative, status = _build_narrative(kpis, anomaly_report.high_severity, quality_snapshot)

    return WeeklyInsight(
        week_start=week_start,
        week_end=week_end,
        generated_at=datetime.now(timezone.utc).isoformat(),
        kpis=kpis,
        top_alerts=top_alerts,
        farm_risk_ranking=anomaly_report.farm_risk_ranking[:10],
        quality_snapshot=quality_snapshot,
        narrative_summary=narrative,
        status_level=status,
    )


def write_weekly_report(report: WeeklyInsight) -> tuple[Path, Path]:
    """Persist weekly report to JSON and Markdown."""
    OUTPUT_DIR.mkdir(parents=True, exist_ok=True)
    run_ts = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ")

    # JSON
    json_path = OUTPUT_DIR / f"weekly_insight_{run_ts}.json"
    json_path.write_text(json.dumps(asdict(report), indent=2, default=str))

    # Markdown
    md_path = OUTPUT_DIR / f"weekly_insight_{run_ts}.md"
    md_lines = [
        f"# Weekly Analytics Insight",
        f"**Period:** {report.week_start} → {report.week_end}  ",
        f"**Status:** {report.status_level.upper()}  ",
        f"**Generated:** {report.generated_at}",
        "",
        "## Key Performance Indicators",
        "| Metric | Value | Trend |",
        "|--------|-------|-------|",
    ]
    for kpi in report.kpis:
        md_lines.append(f"| {kpi.label} | {kpi.value} {kpi.unit} | {kpi.trend_emoji} {kpi.trend} |")

    md_lines += ["", "## Top Anomaly Alerts"]
    if report.top_alerts:
        for alert in report.top_alerts:
            md_lines.append(f"- **[{alert.severity.upper()}]** Farm {alert.farm_id} — {alert.reason}")
    else:
        md_lines.append("No alerts this period.")

    md_lines += ["", "## Data Quality Snapshot"]
    if report.quality_snapshot:
        md_lines += [
            "| Table | Score | Level |",
            "|-------|-------|-------|",
        ]
        for q in report.quality_snapshot:
            md_lines.append(f"| {q.table_name} | {q.overall_score:.1f} | {q.quality_level} |")

    md_lines += ["", "## Narrative", report.narrative_summary]

    if report.farm_risk_ranking:
        md_lines += ["", "## Top At-Risk Farms", "| Farm ID | Risk Score | Signals | Top Severity |", "|---------|------------|---------|--------------|"]
        for r in report.farm_risk_ranking[:5]:
            md_lines.append(f"| {r['farm_id']} | {r['risk_score']} | {r['signal_count']} | {r['top_severity']} |")

    md_path.write_text("\n".join(md_lines))
    return json_path, md_path
