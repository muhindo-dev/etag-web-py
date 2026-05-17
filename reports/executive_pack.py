"""Executive analytics pack builder for PDF, Excel, JSON, and Markdown outputs."""

from __future__ import annotations

from dataclasses import asdict, is_dataclass
from datetime import datetime, timezone
import json
from pathlib import Path
from typing import Any

from reports.generate_excel import write_excel_pack
from reports.generate_pdf import write_pdf_pack
from reports.weekly_generator import generate_weekly_report, write_weekly_report
from config.settings import get_output_path


OUTPUT_DIR = get_output_path("reports", "executive")


def _latest_file(directory: Path, prefix: str) -> Path | None:
    if not directory.exists():
        return None
    files = sorted(directory.glob(f"{prefix}_*.json"), reverse=True)
    return files[0] if files else None


def _load_json(path: Path | None) -> dict[str, Any] | list[Any]:
    if not path:
        return {}
    try:
        return json.loads(path.read_text())
    except Exception:
        return {}


def _to_plain(value: Any) -> Any:
    if is_dataclass(value):
        return asdict(value)
    if isinstance(value, list):
        return [_to_plain(item) for item in value]
    if isinstance(value, dict):
        return {key: _to_plain(item) for key, item in value.items()}
    return value


def _quality_level(quality: dict[str, Any]) -> str:
    if not isinstance(quality, dict):
        return "unknown"
    return str(quality.get("system_quality_level") or "unknown")


def build_executive_pack(days_back: int = 30, refresh_weekly: bool = True) -> dict[str, Any]:
    """Assemble a cross-artifact executive pack payload."""
    weekly_report = None
    weekly_json_path: Path | None = None
    weekly_md_path: Path | None = None
    if refresh_weekly:
        weekly_report = generate_weekly_report(days_back=days_back)
        weekly_json_path, weekly_md_path = write_weekly_report(weekly_report)
        weekly_data = _to_plain(weekly_report)
    else:
        weekly_path = _latest_file(get_output_path("reports"), "weekly_insight")
        weekly_data = _load_json(weekly_path)
        weekly_json_path = weekly_path
        if weekly_path is not None:
            weekly_md_candidate = weekly_path.with_suffix(".md")
            weekly_md_path = weekly_md_candidate if weekly_md_candidate.exists() else None
        if not isinstance(weekly_data, dict) or not weekly_data:
            weekly_report = generate_weekly_report(days_back=days_back)
            weekly_json_path, weekly_md_path = write_weekly_report(weekly_report)
            weekly_data = _to_plain(weekly_report)

    disease_path = _latest_file(get_output_path("models"), "disease_risk")
    mortality_path = _latest_file(get_output_path("models"), "mortality_risk")
    forecast_path = _latest_file(get_output_path("models"), "milk_forecast")
    quality_path = _latest_file(get_output_path("quality_scores"), "quality_scorecard")
    warning_path = _latest_file(get_output_path("warnings"), "early_warning")
    anomaly_path = _latest_file(get_output_path("anomalies"), "advanced_anomaly_report")
    butchery_path = _latest_file(get_output_path("butchery"), "butchery_summary")
    delivery_path = _latest_file(get_output_path("alerts"), "alert_outbox")

    disease_data = _load_json(disease_path)
    mortality_data = _load_json(mortality_path)
    forecast_data = _load_json(forecast_path)
    quality_data = _load_json(quality_path)
    warning_data = _load_json(warning_path)
    anomaly_data = _load_json(anomaly_path)
    butchery_data = _load_json(butchery_path)
    delivery_data = _load_json(delivery_path)

    weekly_kpis = weekly_data.get("kpis", []) if isinstance(weekly_data, dict) else []
    early_warnings = warning_data.get("warnings", []) if isinstance(warning_data, dict) else []
    mortality_risks = mortality_data.get("top_risks", []) if isinstance(mortality_data, dict) else []
    disease_risks = disease_data.get("top_risks", []) if isinstance(disease_data, dict) else []
    advanced_anomalies = anomaly_data.get("signals", []) if isinstance(anomaly_data, dict) else []
    quality_rows = quality_data.get("table_scores", []) if isinstance(quality_data, dict) else []
    forecast_rows = forecast_data.get("forecasts", []) if isinstance(forecast_data, dict) else []

    summary = {
        "status_level": weekly_data.get("status_level", "unknown") if isinstance(weekly_data, dict) else "unknown",
        "anchor_date": disease_data.get("anchor_date") or mortality_data.get("anchor_date") or weekly_data.get("week_end"),
        "narrative_summary": weekly_data.get("narrative_summary", "No narrative available.") if isinstance(weekly_data, dict) else "No narrative available.",
        "farms_scored": mortality_data.get("farms_scored") or disease_data.get("farms_scored") or 0,
        "warnings_total": warning_data.get("total_warnings", 0) if isinstance(warning_data, dict) else 0,
        "warnings_high": warning_data.get("high_count", 0) if isinstance(warning_data, dict) else 0,
        "disease_high_risk_farms": disease_data.get("high_risk_farms", 0) if isinstance(disease_data, dict) else 0,
        "mortality_high_risk_farms": mortality_data.get("high_risk_farms", 0) if isinstance(mortality_data, dict) else 0,
        "advanced_anomaly_signals": anomaly_data.get("total_signals", 0) if isinstance(anomaly_data, dict) else 0,
        "advanced_high_severity": anomaly_data.get("high_severity", 0) if isinstance(anomaly_data, dict) else 0,
        "forecast_farms_modeled": forecast_data.get("farms_modeled", 0) if isinstance(forecast_data, dict) else 0,
        "quality_level": _quality_level(quality_data),
    }

    return {
        "generated_at": datetime.now(timezone.utc).isoformat(),
        "days_back": days_back,
        "summary": summary,
        "sources": {
            "weekly_json": str(weekly_json_path) if weekly_json_path else None,
            "weekly_markdown": str(weekly_md_path) if weekly_md_path else None,
            "disease_risk": str(disease_path) if disease_path else None,
            "mortality_risk": str(mortality_path) if mortality_path else None,
            "milk_forecast": str(forecast_path) if forecast_path else None,
            "quality_scorecard": str(quality_path) if quality_path else None,
            "early_warning": str(warning_path) if warning_path else None,
            "advanced_anomalies": str(anomaly_path) if anomaly_path else None,
            "butchery_summary": str(butchery_path) if butchery_path else None,
            "alert_delivery": str(delivery_path) if delivery_path else None,
        },
        "sections": {
            "weekly_kpis": weekly_kpis,
            "weekly_top_alerts": weekly_data.get("top_alerts", []) if isinstance(weekly_data, dict) else [],
            "early_warnings": early_warnings[:25],
            "mortality_top_risks": mortality_risks[:25],
            "disease_top_risks": disease_risks[:25],
            "advanced_anomalies": advanced_anomalies[:25],
            "quality_snapshot": quality_rows,
            "forecast_preview": forecast_rows[:10],
            "butchery_summary": butchery_data if isinstance(butchery_data, dict) else {},
            "alert_delivery": delivery_data if isinstance(delivery_data, dict) else {},
        },
    }


def _markdown_summary(bundle: dict[str, Any]) -> str:
    summary = bundle.get("summary", {}) if isinstance(bundle.get("summary"), dict) else {}
    sections = bundle.get("sections", {}) if isinstance(bundle.get("sections"), dict) else {}

    lines = [
        "# Executive Analytics Pack",
        f"Generated: {bundle.get('generated_at', '-')}",
        f"Window: {bundle.get('days_back', '-')} days",
        f"Status: {summary.get('status_level', 'unknown')}",
        f"Anchor date: {summary.get('anchor_date', '-')}",
        "",
        "## Summary",
    ]
    for key, value in summary.items():
        lines.append(f"- {key.replace('_', ' ').title()}: {value}")

    lines.extend([
        "",
        "## Narrative",
        str(summary.get("narrative_summary", "No narrative available.")),
        "",
        "## Key KPIs",
        "| KPI | Value | Unit | Trend |",
        "|-----|-------|------|-------|",
    ])
    for item in sections.get("weekly_kpis", []):
        lines.append(f"| {item.get('label')} | {item.get('value')} | {item.get('unit')} | {item.get('trend')} |")

    lines.extend(["", "## Top Early Warnings"])
    for item in sections.get("early_warnings", [])[:10]:
        lines.append(
            f"- Farm {item.get('farm_id')}: {item.get('warning_level')} ({item.get('warning_score')}) - {item.get('recommended_action')}"
        )

    lines.extend(["", "## Top Mortality Risks"])
    for item in sections.get("mortality_top_risks", [])[:10]:
        lines.append(
            f"- Farm {item.get('farm_id')}: {item.get('risk_level')} ({item.get('risk_probability')}) - {item.get('notes')}"
        )

    lines.extend(["", "## Advanced Anomalies"])
    for item in sections.get("advanced_anomalies", [])[:10]:
        lines.append(
            f"- {item.get('anomaly_type')} / {item.get('severity')}: {item.get('reason')}"
        )
    return "\n".join(lines)


def write_executive_pack(bundle: dict[str, Any]) -> dict[str, Path]:
    """Persist the executive pack in JSON, Markdown, Excel, and PDF formats."""
    OUTPUT_DIR.mkdir(parents=True, exist_ok=True)
    run_ts = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ")

    json_path = OUTPUT_DIR / f"executive_pack_{run_ts}.json"
    md_path = OUTPUT_DIR / f"executive_pack_{run_ts}.md"
    xlsx_path = OUTPUT_DIR / f"executive_pack_{run_ts}.xlsx"
    pdf_path = OUTPUT_DIR / f"executive_pack_{run_ts}.pdf"

    json_path.write_text(json.dumps(bundle, indent=2, default=str))
    md_path.write_text(_markdown_summary(bundle))
    write_excel_pack(bundle, xlsx_path)
    write_pdf_pack(bundle, pdf_path)

    return {
        "json": json_path,
        "markdown": md_path,
        "excel": xlsx_path,
        "pdf": pdf_path,
    }
