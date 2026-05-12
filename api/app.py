"""Flask Analytics API — serves dashboard widgets and analytics outputs."""

from __future__ import annotations

import json
import os
import csv
import sys
from io import StringIO
from pathlib import Path
from datetime import date, datetime, timedelta, timezone

# Fix OpenMP duplicate-library crash on macOS (faiss-cpu + torch both use libomp)
os.environ.setdefault("KMP_DUPLICATE_LIB_OK", "TRUE")

from flask import Flask, jsonify, request, Response, send_file

# Allow running as `python api/app.py` by adding project root to import path.
PROJECT_ROOT = Path(__file__).resolve().parents[1]
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

app = Flask(__name__)

OUTPUTS = Path("outputs")

ALLOWED_DEV_ORIGINS = {
    "http://localhost:3000",
    "http://127.0.0.1:3000",
    "http://localhost:5173",
    "http://127.0.0.1:5173",
    "http://localhost:5174",
    "http://127.0.0.1:5174",
}


@app.after_request
def add_default_headers(response: Response):
    """Apply consistent security and CORS headers for browser AJAX clients."""
    origin = request.headers.get("Origin")
    if origin and origin in ALLOWED_DEV_ORIGINS:
        response.headers["Access-Control-Allow-Origin"] = origin
        response.headers["Vary"] = "Origin"
    else:
        response.headers["Access-Control-Allow-Origin"] = "*"

    response.headers["Access-Control-Allow-Methods"] = "GET, POST, PUT, PATCH, DELETE, OPTIONS"
    response.headers["Access-Control-Allow-Headers"] = "Content-Type, Authorization, user"
    response.headers["Referrer-Policy"] = "strict-origin-when-cross-origin"
    return response


@app.route("/api/<path:_path>", methods=["OPTIONS"])
def api_options(_path: str):
    """CORS preflight handler for API routes."""
    return ("", 204)


# ============================================================================
# Helpers
# ============================================================================

def _latest_file(directory: str, prefix: str) -> Path | None:
    """Return the most recently created file in outputs/{directory}/ matching prefix."""
    folder = OUTPUTS / directory
    if not folder.exists():
        return None
    matches = sorted(folder.glob(f"{prefix}_*.json"), reverse=True)
    return matches[0] if matches else None


def _load_json(path: Path) -> dict | list | None:
    try:
        return json.loads(path.read_text())
    except Exception:
        return None


def _error(message: str, code: int = 404):
    return jsonify({"error": message}), code


def _csv_response(filename: str, headers: list[str], rows: list[list]):
    """Build a CSV download response."""
    output = StringIO()
    writer = csv.writer(output)
    writer.writerow(headers)
    writer.writerows(rows)
    csv_text = output.getvalue()
    output.close()
    return Response(
        csv_text,
        mimetype="text/csv",
        headers={"Content-Disposition": f"attachment; filename={filename}"},
    )


def _parse_bool_value(value, field_name: str):
    if isinstance(value, bool):
        return value
    if isinstance(value, (int, float)):
        if value in (0, 1):
            return bool(value)
        raise ValueError(f"Invalid '{field_name}' value. Must be a boolean.")
    if isinstance(value, str):
        lowered = value.strip().lower()
        if lowered in {"1", "true", "t", "yes", "y", "on"}:
            return True
        if lowered in {"0", "false", "f", "no", "n", "off"}:
            return False
    raise ValueError(f"Invalid '{field_name}' value. Must be a boolean.")


# ============================================================================
# Health
# ============================================================================

@app.route("/", methods=["GET"])
def root():
    """Basic service info for browser root path."""
    return jsonify({
        "service": "U-LITS Analytics API",
        "status": "ok",
        "health": "/api/health",
    })

@app.route("/api/health", methods=["GET"])
def health():
    """Liveness check."""
    return jsonify({
        "status": "ok",
        "timestamp": datetime.now(timezone.utc).isoformat(),
        "version": "1.0.0",
    })


# ============================================================================
# Farms Summary
# ============================================================================

@app.route("/api/farms/summary", methods=["GET"])
def farms_summary():
    """Return the latest farm-level summary dataset."""
    path = _latest_file("datasets", "farm_summary")
    if not path:
        return _error("No farm summary data found. Run: python -m orchestration.build_datasets")
    data = _load_json(path)
    if data is None:
        return _error("Failed to parse farm summary file", 500)
    return jsonify({
        "source_file": path.name,
        "farm_count": len(data),
        "data": data,
    })


# ============================================================================
# Daily Milk Trend
# ============================================================================

@app.route("/api/daily-milk", methods=["GET"])
def daily_milk():
    """Return daily milk trend. Query param: ?days=90 (used for display only)."""
    path = _latest_file("datasets", "daily_milk")
    if not path:
        return _error("No daily milk data found. Run: python -m orchestration.build_datasets")
    data = _load_json(path)
    if data is None:
        return _error("Failed to parse daily milk file", 500)
    return jsonify({
        "source_file": path.name,
        "row_count": len(data),
        "data": data,
    })


# ============================================================================
# Anomalies
# ============================================================================

@app.route("/api/anomalies", methods=["GET"])
def anomalies():
    """Return the latest anomaly detection report."""
    path = _latest_file("anomalies", "anomaly_report")
    if not path:
        return _error("No anomaly data found. Run: python -m orchestration.detect_anomalies")
    data = _load_json(path)
    if data is None:
        return _error("Failed to parse anomaly report", 500)
    return jsonify(data)


@app.route("/api/anomalies/advanced", methods=["GET"])
def anomalies_advanced():
    """Return the latest advanced anomaly report."""
    path = _latest_file("anomalies", "advanced_anomaly_report")
    if not path:
        return _error("No advanced anomaly data found. Run: python -m orchestration.detect_advanced_anomalies")
    data = _load_json(path)
    if data is None:
        return _error("Failed to parse advanced anomaly report", 500)
    return jsonify(data)


@app.route("/api/anomalies/preventive-ops", methods=["GET"])
def anomalies_preventive_ops():
    """Return the latest preventive-health and sync-risk anomaly report."""
    path = _latest_file("anomalies", "preventive_ops")
    if not path:
        return _error("No preventive-ops anomaly data found. Run: python -m orchestration.detect_preventive_ops_anomalies")
    data = _load_json(path)
    if data is None:
        return _error("Failed to parse preventive-ops anomaly report", 500)
    return jsonify(data)


# ============================================================================
# Data Quality
# ============================================================================

@app.route("/api/quality", methods=["GET"])
def quality():
    """Return the latest data quality scorecard."""
    path = _latest_file("quality_scores", "quality_scorecard")
    if not path:
        return _error("No quality data found. Run: python -m orchestration.score_data_quality")
    data = _load_json(path)
    if data is None:
        return _error("Failed to parse quality scorecard", 500)
    return jsonify(data)


# ============================================================================
# Weekly Report
# ============================================================================

@app.route("/api/weekly-report", methods=["GET"])
def weekly_report():
    """Return the latest weekly analytics insight report."""
    path = _latest_file("reports", "weekly_insight")
    if not path:
        return _error("No weekly report found. Run: python -m orchestration.generate_weekly_report")
    data = _load_json(path)
    if data is None:
        return _error("Failed to parse weekly report", 500)
    return jsonify(data)


# ============================================================================
# Milk Forecast
# ============================================================================

@app.route("/api/forecast/milk", methods=["GET"])
def forecast_milk():
    """Return the latest 7-day milk forecast per farm."""
    path = _latest_file("models", "milk_forecast")
    if not path:
        return _error("No forecast found. Run: python -m models.train_milk_forecast")
    data = _load_json(path)
    if data is None:
        return _error("Failed to parse forecast file", 500)
    return jsonify(data)


@app.route("/api/risk/disease", methods=["GET"])
def risk_disease():
    """Return the latest baseline disease risk report."""
    path = _latest_file("models", "disease_risk")
    if not path:
        return _error("No disease risk model output found. Run: python -m orchestration.train_disease_risk")
    data = _load_json(path)
    if data is None:
        return _error("Failed to parse disease risk file", 500)
    return jsonify(data)


@app.route("/api/risk/mortality", methods=["GET"])
def risk_mortality():
    """Return the latest baseline mortality/culling risk report."""
    path = _latest_file("models", "mortality_risk")
    if not path:
        return _error("No mortality risk model output found. Run: python -m orchestration.train_mortality_risk")
    data = _load_json(path)
    if data is None:
        return _error("Failed to parse mortality risk file", 500)
    return jsonify(data)


@app.route("/api/warnings/early", methods=["GET"])
def early_warnings():
    """Return latest fused early warning report."""
    path = _latest_file("warnings", "early_warning")
    if not path:
        return _error("No early warning output found. Run: python -m orchestration.generate_early_warnings")
    data = _load_json(path)
    if data is None:
        return _error("Failed to parse early warning file", 500)
    return jsonify(data)


@app.route("/api/alerts/outbox", methods=["GET"])
def alerts_outbox():
    """Return latest alert outbox payload produced by delivery stub."""
    path = _latest_file("alerts", "alert_outbox")
    if not path:
        return _error("No alert outbox found. Run: python -m orchestration.deliver_alerts")
    data = _load_json(path)
    if data is None:
        return _error("Failed to parse alert outbox file", 500)
    return jsonify(data)


@app.route("/api/alerts/operational", methods=["GET"])
def alerts_operational():
    """Return latest operational alerts generated from preventive-health and sync-risk signals."""
    path = _latest_file("alerts", "operational_alerts")
    if not path:
        return _error("No operational alerts found. Run: python -m orchestration.generate_operational_alerts")
    data = _load_json(path)
    if data is None:
        return _error("Failed to parse operational alerts file", 500)
    return jsonify(data)


@app.route("/api/butchery/summary", methods=["GET"])
def butchery_summary():
    """Return latest butchery analytics summary artifact."""
    path = _latest_file("butchery", "butchery_summary")
    if not path:
        return _error("No butchery summary found. Run: python -m orchestration.build_butchery_analytics")
    data = _load_json(path)
    if data is None:
        return _error("Failed to parse butchery summary file", 500)
    return jsonify(data)


# ============================================================================
# District Summary
# ============================================================================

@app.route("/api/districts/summary", methods=["GET"])
def districts_summary():
    """Return the latest district-level aggregated summary."""
    path = _latest_file("datasets", "district_summary")
    if not path:
        return _error("No district data found. Run: python -m orchestration.build_datasets")
    data = _load_json(path)
    if data is None:
        return _error("Failed to parse district summary", 500)
    return jsonify({
        "source_file": path.name,
        "district_count": len(data),
        "data": data,
    })


# ============================================================================
# Financial Summary (B6-01)
# ============================================================================

@app.route("/api/financial/summary", methods=["GET"])
def financial_summary():
    """Return the latest financial analytics report."""
    path = _latest_file("financial", "financial_report")
    if not path:
        return _error("No financial data found. Run: python -m orchestration.analyze_financial_metrics")
    data = _load_json(path)
    if data is None:
        return _error("Failed to parse financial report", 500)
    return jsonify({
        "source_file": path.name,
        "period": data.get("period"),
        "summary": data.get("summary"),
        "by_category": data.get("by_category"),
        "farm_count": len(data.get("farm_metrics", {})),
        "profitability_rank": data.get("profitability_rank", [])[:5],  # Top 5
    })


@app.route("/api/financial/trends", methods=["GET"])
def financial_trends():
    """Return financial trends data."""
    path = _latest_file("financial", "financial_report")
    if not path:
        return _error("No financial data found. Run: python -m orchestration.analyze_financial_metrics")
    data = _load_json(path)
    if data is None:
        return _error("Failed to parse financial report", 500)
    return jsonify({
        "source_file": path.name,
        "period": data.get("period"),
        "trends": data.get("trends", {}),
        "forecast": data.get("forecast_30_days", {}),
    })


# ============================================================================
# Reproduction Summary (B6-02)
# ============================================================================

@app.route("/api/reproduction/summary", methods=["GET"])
def reproduction_summary():
    """Return the latest reproduction analytics report."""
    path = _latest_file("reproduction", "reproduction_report")
    if not path:
        return _error("No reproduction data found. Run: python -m orchestration.analyze_reproduction_metrics")
    data = _load_json(path)
    if data is None:
        return _error("Failed to parse reproduction report", 500)
    return jsonify({
        "source_file": path.name,
        "period": data.get("period"),
        "summary": data.get("summary"),
        "pregnancy_status_distribution": data.get("pregnancy_status_distribution"),
        "pregnancy_analytics": data.get("pregnancy_analytics"),
        "fertility_score": data.get("fertility_score", {}),
    })


@app.route("/api/reproduction/pregnancies", methods=["GET"])
def reproduction_pregnancies():
    """Return active pregnancies list."""
    path = _latest_file("reproduction", "reproduction_report")
    if not path:
        return _error("No reproduction data found. Run: python -m orchestration.analyze_reproduction_metrics")
    data = _load_json(path)
    if data is None:
        return _error("Failed to parse reproduction report", 500)
    return jsonify({
        "source_file": path.name,
        "active_pregnancies": data.get("active_pregnancies", {}),
        "calving_interval": data.get("calving_interval", {}),
    })


# ============================================================================
# Vaccination Analytics (B7-01)
# ============================================================================

@app.route("/api/vaccination/summary", methods=["GET"])
def vaccination_summary():
    """Return the latest vaccination analytics report."""
    path = _latest_file("vaccination", "vaccination_report")
    if not path:
        return _error("No vaccination data found. Run: python -m orchestration.analyze_vaccination_metrics")
    data = _load_json(path)
    if data is None:
        return _error("Failed to parse vaccination report", 500)
    return jsonify({
        "source_file": path.name,
        "period": data.get("period"),
        "summary": data.get("summary"),
        "district_metrics": data.get("district_metrics", {}),
        "campaign_breakdown": data.get("campaign_breakdown", [])[:10],
        "watchlist": (data.get("farm_analysis") or {}).get("watchlist", []),
    })


@app.route("/api/vaccination/trends", methods=["GET"])
def vaccination_trends():
    """Return vaccination throughput trends and farm rollups."""
    path = _latest_file("vaccination", "vaccination_report")
    if not path:
        return _error("No vaccination data found. Run: python -m orchestration.analyze_vaccination_metrics")
    data = _load_json(path)
    if data is None:
        return _error("Failed to parse vaccination report", 500)
    return jsonify({
        "source_file": path.name,
        "period": data.get("period"),
        "trends": data.get("trends", {}),
        "farm_analysis": data.get("farm_analysis", {}),
    })


# ============================================================================
# Offline Sync Analytics (B7-02)
# ============================================================================

@app.route("/api/offline-sync/summary", methods=["GET"])
def offline_sync_summary():
    """Return the latest offline sync reliability report."""
    path = _latest_file("offline_sync", "offline_sync_report")
    if not path:
        return _error("No offline sync data found. Run: python -m orchestration.analyze_offline_sync")
    data = _load_json(path)
    if data is None:
        return _error("Failed to parse offline sync report", 500)
    return jsonify({
        "source_file": path.name,
        "period": data.get("period"),
        "summary": data.get("summary"),
        "status_breakdown": data.get("status_breakdown", {}),
        "change_type_breakdown": data.get("change_type_breakdown", []),
    })


@app.route("/api/offline-sync/failures", methods=["GET"])
def offline_sync_failures():
    """Return offline sync failure details and daily queue trends."""
    path = _latest_file("offline_sync", "offline_sync_report")
    if not path:
        return _error("No offline sync data found. Run: python -m orchestration.analyze_offline_sync")
    data = _load_json(path)
    if data is None:
        return _error("Failed to parse offline sync report", 500)
    return jsonify({
        "source_file": path.name,
        "period": data.get("period"),
        "failures": data.get("failures", {}),
        "trends": data.get("trends", []),
    })


# ============================================================================
# Intervention Outcomes (B8-01)
# ============================================================================

@app.route("/api/interventions/outcomes", methods=["GET"])
def intervention_outcomes():
    """Return intervention outcome intelligence summary and rankings."""
    path = _latest_file("interventions", "intervention_outcomes")
    if not path:
        return _error("No intervention outcomes found. Run: python -m orchestration.analyze_intervention_outcomes")
    data = _load_json(path)
    if data is None:
        return _error("Failed to parse intervention outcomes report", 500)
    return jsonify({
        "source_file": path.name,
        "period": data.get("period"),
        "summary": data.get("summary", {}),
        "top_improvements": data.get("top_improvements", [])[:20],
        "top_declines": data.get("top_declines", [])[:20],
    })


@app.route("/api/interventions/system", methods=["GET"])
def intervention_system_outcomes():
    """Return system-level sync reliability outcomes for intervention tracking."""
    path = _latest_file("interventions", "intervention_outcomes")
    if not path:
        return _error("No intervention outcomes found. Run: python -m orchestration.analyze_intervention_outcomes")
    data = _load_json(path)
    if data is None:
        return _error("Failed to parse intervention outcomes report", 500)
    return jsonify({
        "source_file": path.name,
        "period": data.get("period"),
        "system_sync_outcomes": data.get("system_sync_outcomes", {}),
    })


# ============================================================================
# Geo Hotspots (B8-02)
# ============================================================================

@app.route("/api/hotspots/districts", methods=["GET"])
def hotspot_districts():
    """Return district hotspot indices for campaign and disease pressure."""
    path = _latest_file("hotspots", "geo_hotspots")
    if not path:
        return _error("No geo hotspot report found. Run: python -m orchestration.analyze_geo_hotspots")
    data = _load_json(path)
    if data is None:
        return _error("Failed to parse geo hotspot report", 500)
    return jsonify({
        "source_file": path.name,
        "period": data.get("period"),
        "summary": data.get("summary", {}),
        "district_hotspots": data.get("district_hotspots", [])[:100],
    })


@app.route("/api/hotspots/subcounties", methods=["GET"])
def hotspot_subcounties():
    """Return sub-county hotspot risk index rows."""
    path = _latest_file("hotspots", "geo_hotspots")
    if not path:
        return _error("No geo hotspot report found. Run: python -m orchestration.analyze_geo_hotspots")
    data = _load_json(path)
    if data is None:
        return _error("Failed to parse geo hotspot report", 500)
    return jsonify({
        "source_file": path.name,
        "period": data.get("period"),
        "summary": data.get("summary", {}),
        "sub_county_hotspots": data.get("sub_county_hotspots", [])[:150],
    })


# ============================================================================
# Field Reliability Scorecards (B8-03)
# ============================================================================

@app.route("/api/reliability/operators", methods=["GET"])
def reliability_operators():
    """Return per-operator offline change reliability scorecards."""
    path = _latest_file("reliability", "field_reliability")
    if not path:
        return _error("No reliability report found. Run: python -m orchestration.analyze_field_reliability")
    data = _load_json(path)
    if data is None:
        return _error("Failed to parse field reliability report", 500)
    return jsonify({
        "source_file": path.name,
        "period": data.get("period"),
        "summary": data.get("summary", {}),
        "operator_scorecards": data.get("operator_scorecards", []),
        "operator_event_attribution": data.get("operator_event_attribution", [])[:100],
    })


@app.route("/api/reliability/workflows", methods=["GET"])
def reliability_workflows():
    """Return per-event-type workflow error rate scorecards."""
    path = _latest_file("reliability", "field_reliability")
    if not path:
        return _error("No reliability report found. Run: python -m orchestration.analyze_field_reliability")
    data = _load_json(path)
    if data is None:
        return _error("Failed to parse field reliability report", 500)
    return jsonify({
        "source_file": path.name,
        "period": data.get("period"),
        "summary": data.get("summary", {}),
        "workflow_scorecards": data.get("workflow_scorecards", []),
    })


# ============================================================================
# Cost of Delay Analytics (B8-04)
# ============================================================================

@app.route("/api/cost-of-delay/summary", methods=["GET"])
def cost_of_delay_summary():
    """Return cost-of-delay summary and farm-level impact rankings."""
    path = _latest_file("cost_of_delay", "cost_of_delay")
    if not path:
        return _error("No cost-of-delay report found. Run: python -m orchestration.analyze_cost_of_delay")
    data = _load_json(path)
    if data is None:
        return _error("Failed to parse cost-of-delay report", 500)
    return jsonify({
        "source_file": path.name,
        "period": data.get("period"),
        "summary": data.get("summary", {}),
        "farm_delay_costs": data.get("farm_delay_costs", [])[:50],
    })


@app.route("/api/cost-of-delay/signals", methods=["GET"])
def cost_of_delay_signals():
    """Return ranked unresolved signal cost estimates."""
    path = _latest_file("cost_of_delay", "cost_of_delay")
    if not path:
        return _error("No cost-of-delay report found. Run: python -m orchestration.analyze_cost_of_delay")
    data = _load_json(path)
    if data is None:
        return _error("Failed to parse cost-of-delay report", 500)
    return jsonify({
        "source_file": path.name,
        "period": data.get("period"),
        "summary": data.get("summary", {}),
        "top_signal_costs": data.get("top_signal_costs", [])[:100],
    })


# ============================================================================
# Decision Queue (B8-05)
# ============================================================================

@app.route("/api/decision-queue", methods=["GET"])
def decision_queue():
    """Return the ranked next-best-actions decision queue."""
    path = _latest_file("decision_queue", "decision_queue")
    if not path:
        return _error("No decision queue found. Run: python -m orchestration.generate_decision_queue")
    data = _load_json(path)
    if data is None:
        return _error("Failed to parse decision queue", 500)

    # Optional scope/action_type filter via query params
    scope_filter = request.args.get("scope")
    action_type_filter = request.args.get("action_type")
    actions = data.get("actions", [])
    if scope_filter:
        actions = [a for a in actions if a.get("scope") == scope_filter]
    if action_type_filter:
        actions = [a for a in actions if a.get("action_type") == action_type_filter]

    return jsonify({
        "source_file": path.name,
        "generated_at": data.get("generated_at"),
        "summary": data.get("summary", {}),
        "actions": actions[:100],
    })


@app.route("/api/decision-queue/farm/<farm_id>", methods=["GET"])
def decision_queue_farm(farm_id: str):
    """Return decision queue filtered to a specific farm."""
    path = _latest_file("decision_queue", "decision_queue")
    if not path:
        return _error("No decision queue found. Run: python -m orchestration.generate_decision_queue")
    data = _load_json(path)
    if data is None:
        return _error("Failed to parse decision queue", 500)

    farm_actions = [
        a for a in data.get("actions", [])
        if str(a.get("entity_id")) == str(farm_id) and a.get("scope") == "farm"
    ]
    return jsonify({
        "source_file": path.name,
        "generated_at": data.get("generated_at"),
        "farm_id": farm_id,
        "actions": farm_actions,
    })


# ============================================================================
# CSV Export (B6/B7/B8)
# ============================================================================

@app.route("/api/export/<report_type>", methods=["GET"])
def export_report(report_type: str):
    """Export dashboard-ready CSV for health, finance, reproduction, and Batch 7 reports."""
    if report_type == "health":
        disease_path = _latest_file("models", "disease_risk")
        mortality_path = _latest_file("models", "mortality_risk")
        if not disease_path or not mortality_path:
            return _error("Missing health risk data. Generate disease and mortality risk reports first.")

        disease_data = _load_json(disease_path) or {}
        mortality_data = _load_json(mortality_path) or {}
        disease_farms = disease_data.get("farms", {})
        mortality_farms = mortality_data.get("farms", {})

        farm_ids = sorted(set(disease_farms.keys()) | set(mortality_farms.keys()), key=lambda x: str(x))
        rows = []
        for farm_id in farm_ids:
            d_score = float((disease_farms.get(farm_id) or {}).get("score", 0) or 0)
            m_score = float((mortality_farms.get(farm_id) or {}).get("score", 0) or 0)
            rows.append([farm_id, round(d_score, 4), round(m_score, 4), round((d_score + m_score) / 2, 4)])

        return _csv_response(
            "health_risk_export.csv",
            ["farm_id", "disease_risk_score", "mortality_risk_score", "combined_risk_score"],
            rows,
        )

    if report_type == "finance":
        path = _latest_file("financial", "financial_report")
        if not path:
            return _error("No financial report found. Run: python -m orchestration.analyze_financial_metrics")

        data = _load_json(path) or {}
        farm_metrics = data.get("farm_metrics", {})
        rows = []
        for farm_id, metrics in farm_metrics.items():
            income = float(metrics.get("total_income", 0) or 0)
            expense = float(metrics.get("total_expense", 0) or 0)
            net = income - expense
            margin = (net / income * 100) if income else 0
            rows.append([farm_id, round(income, 2), round(expense, 2), round(net, 2), round(margin, 2)])

        return _csv_response(
            "financial_export.csv",
            ["farm_id", "total_income", "total_expense", "net_profit", "profit_margin_percent"],
            rows,
        )

    if report_type == "reproduction":
        path = _latest_file("reproduction", "reproduction_report")
        if not path:
            return _error("No reproduction report found. Run: python -m orchestration.analyze_reproduction_metrics")

        data = _load_json(path) or {}
        active = (data.get("active_pregnancies") or {}).get("pregnancies", [])
        rows = []
        for p in active:
            rows.append([
                p.get("pregnancy_id"),
                p.get("animal_id"),
                p.get("farm_id"),
                p.get("conception_date"),
                p.get("expected_calving_date"),
                p.get("days_until_calving"),
                p.get("pregnancy_stage"),
            ])

        return _csv_response(
            "reproduction_export.csv",
            [
                "pregnancy_id",
                "animal_id",
                "farm_id",
                "conception_date",
                "expected_calving_date",
                "days_until_calving",
                "pregnancy_stage",
            ],
            rows,
        )

    if report_type == "vaccination":
        path = _latest_file("vaccination", "vaccination_report")
        if not path:
            return _error("No vaccination report found. Run: python -m orchestration.analyze_vaccination_metrics")

        data = _load_json(path) or {}
        farm_metrics = (data.get("farm_analysis") or {}).get("farm_metrics", {})
        rows = []
        for farm_id, metrics in farm_metrics.items():
            rows.append([
                farm_id,
                metrics.get("district_id"),
                metrics.get("farmer_name"),
                metrics.get("records"),
                metrics.get("total_doses"),
                metrics.get("total_animals_vaccinated"),
                metrics.get("dose_to_animal_ratio"),
                metrics.get("campaign_batches"),
            ])

        return _csv_response(
            "vaccination_export.csv",
            [
                "farm_id",
                "district_id",
                "farmer_name",
                "records",
                "total_doses",
                "total_animals_vaccinated",
                "dose_to_animal_ratio",
                "campaign_batches",
            ],
            rows,
        )

    if report_type == "offline-sync":
        path = _latest_file("offline_sync", "offline_sync_report")
        if not path:
            return _error("No offline sync report found. Run: python -m orchestration.analyze_offline_sync")

        data = _load_json(path) or {}
        rows = []
        for item in data.get("change_type_breakdown", []):
            rows.append([
                item.get("change_type"),
                item.get("total"),
                item.get("synced"),
                item.get("failed"),
                item.get("pending"),
                item.get("success_rate_pct"),
                item.get("avg_processing_seconds"),
            ])

        return _csv_response(
            "offline_sync_export.csv",
            [
                "change_type",
                "total",
                "synced",
                "failed",
                "pending",
                "success_rate_pct",
                "avg_processing_seconds",
            ],
            rows,
        )

    if report_type == "interventions":
        path = _latest_file("interventions", "intervention_outcomes")
        if not path:
            return _error("No intervention outcomes report found. Run: python -m orchestration.analyze_intervention_outcomes")

        data = _load_json(path) or {}
        rows = []
        for item in data.get("farm_outcomes", []):
            deltas = item.get("deltas", {})
            rows.append([
                item.get("farm_id"),
                item.get("intervention_alerts"),
                item.get("outcome_score"),
                item.get("outcome_status"),
                deltas.get("vaccination_animals_pct"),
                deltas.get("sick_cases_pct"),
                deltas.get("net_profit_pct"),
            ])

        return _csv_response(
            "intervention_outcomes_export.csv",
            [
                "farm_id",
                "intervention_alerts",
                "outcome_score",
                "outcome_status",
                "vaccination_animals_delta_pct",
                "sick_cases_delta_pct",
                "net_profit_delta_pct",
            ],
            rows,
        )

    if report_type == "hotspots":
        path = _latest_file("hotspots", "geo_hotspots")
        if not path:
            return _error("No geo hotspot report found. Run: python -m orchestration.analyze_geo_hotspots")

        data = _load_json(path) or {}
        rows = []
        for item in data.get("district_hotspots", []):
            rows.append([
                item.get("district_id"),
                item.get("farm_count"),
                item.get("total_animals"),
                item.get("vaccination_coverage"),
                item.get("disease_rate"),
                item.get("anomaly_signals"),
                item.get("hotspot_score"),
                item.get("hotspot_level"),
            ])

        return _csv_response(
            "geo_hotspots_export.csv",
            [
                "district_id",
                "farm_count",
                "total_animals",
                "vaccination_coverage",
                "disease_rate",
                "anomaly_signals",
                "hotspot_score",
                "hotspot_level",
            ],
            rows,
        )

    if report_type == "reliability":
        path = _latest_file("reliability", "field_reliability")
        if not path:
            return _error("No field reliability report found. Run: python -m orchestration.analyze_field_reliability")

        data = _load_json(path) or {}
        rows = []
        for item in data.get("workflow_scorecards", []):
            rows.append([
                item.get("event_type"),
                item.get("total_events"),
                item.get("error_events"),
                item.get("farms_affected"),
                item.get("operators_involved"),
                item.get("error_rate_pct"),
                item.get("success_rate_pct"),
                item.get("reliability_grade"),
            ])

        return _csv_response(
            "field_reliability_export.csv",
            [
                "event_type",
                "total_events",
                "error_events",
                "farms_affected",
                "operators_involved",
                "error_rate_pct",
                "success_rate_pct",
                "reliability_grade",
            ],
            rows,
        )

    if report_type == "cost-of-delay":
        path = _latest_file("cost_of_delay", "cost_of_delay")
        if not path:
            return _error("No cost-of-delay report found. Run: python -m orchestration.analyze_cost_of_delay")

        data = _load_json(path) or {}
        rows = []
        for item in data.get("top_signal_costs", []):
            rows.append([
                item.get("source"),
                item.get("entity_type"),
                item.get("entity_id"),
                item.get("farm_id"),
                item.get("anomaly_type"),
                item.get("severity"),
                item.get("delay_days"),
                item.get("estimated_cost_ugx"),
                item.get("urgency"),
                item.get("reason"),
            ])

        return _csv_response(
            "cost_of_delay_export.csv",
            [
                "source",
                "entity_type",
                "entity_id",
                "farm_id",
                "anomaly_type",
                "severity",
                "delay_days",
                "estimated_cost_ugx",
                "urgency",
                "reason",
            ],
            rows,
        )

    if report_type == "decisions":
        path = _latest_file("decision_queue", "decision_queue")
        if not path:
            return _error("No decision queue found. Run: python -m orchestration.generate_decision_queue")

        data = _load_json(path) or {}
        rows = []
        for item in data.get("actions", []):
            rows.append([
                item.get("rank"),
                item.get("scope"),
                item.get("entity_id"),
                item.get("action_type"),
                item.get("priority_score"),
                item.get("severity"),
                item.get("urgency"),
                item.get("estimated_cost_ugx"),
                item.get("source"),
                item.get("anomaly_type"),
                item.get("reason"),
                item.get("recommended_action"),
            ])

        return _csv_response(
            "decision_queue_export.csv",
            [
                "rank",
                "scope",
                "entity_id",
                "action_type",
                "priority_score",
                "severity",
                "urgency",
                "estimated_cost_ugx",
                "source",
                "anomaly_type",
                "reason",
                "recommended_action",
            ],
            rows,
        )

    return _error("Unsupported export type. Use: health, finance, reproduction, vaccination, offline-sync, interventions, hotspots, reliability, cost-of-delay, decisions", 400)


# ============================================================================
# Entrypoint
# ============================================================================

# ============================================================================
# Farm Monitoring Profile routes
# ============================================================================

from controllers.farm_monitoring_controller import (  # noqa: E402
    acknowledge_alert,
    create_issue_resolution,
    delete_snapshot,
    get_farm_points_trend,
    get_farm_timeline,
    get_latest_farm_snapshot,
    get_live_overview,
    get_run_snapshots,
    list_issue_resolutions,
    list_kpi_catalog,
    list_profiles,
    list_alerts,
    list_runs,
    get_profile,
    run_live_monitoring,
    upsert_profile,
    deactivate_profile,
    delete_profile,
    evaluate_farm,
    evaluate_all,
    resolve_kpi_result,
    unresolve_kpi_result,
    get_snapshot_resolutions,
)
from controllers.animal_face_controller import (  # noqa: E402
    complete_training_session,
    create_training_session,
    delete_training_image,
    detect_animal_face,
    detect_animal_face_from_upload,
    enroll_animal,
    enroll_animal_from_upload,
    get_model_status,
    import_training_images_from_laravel,
    list_experiment_runs,
    list_predictions,
    list_selected_training_animals,
    list_training_candidates,
    list_training_sessions,
    lookup_animals_by_ids,
    get_animal_editor_payload,
    get_animal_form_options,
    update_animal_basic_info,
    remote_gallery_list,
    remote_gallery_upload,
    remote_gallery_set_main,
    remote_gallery_delete,
    replace_training_image_with_crop,
    start_retrain_job,
    start_retrain_from_feedback_job,
    get_retrain_job_status,
    save_selected_training_animals,
    submit_feedback,
    attach_training_images,
    training_image_absolute_path,
    update_training_image_flags,
)


@app.route("/api/farms/search", methods=["GET"])
def farms_search():
    """GET /api/farms/search?q=<term>&limit=15

    Full-text AJAX search across farms.  Matches against:
      - farm id (exact / prefix)
      - name (LIKE)
      - holding_code (LIKE)
      - local_id (LIKE)
      - farm_owner_name (LIKE)
      - farm_owner_phone_number (LIKE)

    Returns up to `limit` results (max 50) with enough detail for an autocomplete dropdown.
    """
    from controllers.farm_monitoring_controller import _query as _mc_query  # noqa: PLC0415
    q = str(request.args.get("q", "")).strip()
    try:
        limit = min(int(request.args.get("limit", 15)), 50)
    except (TypeError, ValueError):
        limit = 15

    if not q:
        return jsonify({"status": "ok", "data": [], "count": 0})

    # Build reusable match patterns for relevance ranking.
    id_clause = ""
    params: dict = {
        "pattern": f"%{q}%",
        "prefix": f"{q}%",
        "exact_text": q,
        "limit": limit,
    }
    if q.isdigit():
        id_clause = "OR f.id = :exact_id OR CAST(f.id AS CHAR) LIKE :prefix OR CAST(f.id AS CHAR) LIKE :pattern"
        params["exact_id"] = int(q)

    sql = f"""
        SELECT
            f.id,
            f.name,
            f.holding_code,
            f.local_id,
            f.farm_type,
            f.village,
            f.farm_owner_name,
            f.farm_owner_phone_number,
            CASE
                WHEN COALESCE(f.animals_count, 0) > 0 THEN f.animals_count
                ELSE COALESCE(f.cattle_count, 0)
                    + COALESCE(f.sheep_count, 0)
                    + COALESCE(f.goats_count, 0)
                    + COALESCE(f.pigs_count, 0)
            END AS animals_count,
            f.cattle_count,
            f.sheep_count,
            f.goats_count,
            f.pigs_count,
            d.name AS district_name,
            sc.name AS sub_county_name
        FROM farms f
        LEFT JOIN districts d ON d.id = f.district_id
        LEFT JOIN sub_counties sc ON sc.id = f.sub_county_id
        WHERE (
            f.name LIKE :pattern
            OR f.holding_code LIKE :pattern
            OR f.local_id LIKE :pattern
            OR f.farm_owner_name LIKE :pattern
            OR f.farm_owner_phone_number LIKE :pattern
            {id_clause}
        )
        ORDER BY
            CASE
                WHEN CAST(f.id AS CHAR) = :exact_text THEN 0
                WHEN CAST(f.id AS CHAR) LIKE :prefix THEN 1
                WHEN f.holding_code = :exact_text THEN 2
                WHEN f.name LIKE :prefix THEN 3
                WHEN f.farm_owner_name LIKE :prefix THEN 4
                WHEN f.farm_owner_phone_number LIKE :prefix THEN 5
                WHEN f.holding_code LIKE :prefix THEN 6
                WHEN f.local_id LIKE :prefix THEN 7
                WHEN f.name LIKE :pattern THEN 8
                WHEN f.farm_owner_name LIKE :pattern THEN 9
                WHEN f.farm_owner_phone_number LIKE :pattern THEN 10
                WHEN f.holding_code LIKE :pattern THEN 11
                WHEN f.local_id LIKE :pattern THEN 12
                ELSE 99
            END,
            f.name ASC
        LIMIT :limit
    """
    try:
        df = _mc_query(sql, params)
        records = df.where(df.notna(), other=None).to_dict(orient="records")
        return jsonify({"status": "ok", "data": records, "count": len(records)})
    except Exception as exc:
        return _error(str(exc), 500)


@app.route("/api/monitoring/farms", methods=["GET"])
def monitoring_list_farms():
    """GET /api/monitoring/farms — list all enrolled farm monitoring profiles."""
    active_only = request.args.get("active_only", "true").lower() != "false"
    try:
        profiles = list_profiles(active_only=active_only)
        return jsonify({"status": "ok", "data": profiles, "count": len(profiles)})
    except Exception as exc:
        return _error(str(exc), 500)


@app.route("/api/monitoring/kpis", methods=["GET"])
def monitoring_kpi_catalog():
    """GET /api/monitoring/kpis — return the monitoring KPI catalog metadata."""
    try:
        rows = list_kpi_catalog()
        return jsonify({"status": "ok", "data": rows, "count": len(rows)})
    except Exception as exc:
        return _error(str(exc), 500)


@app.route("/api/monitoring/farms/<int:farm_id>", methods=["GET"])
def monitoring_get_farm(farm_id: int):
    """GET /api/monitoring/farms/<farm_id> — get the monitoring profile for a farm."""
    try:
        profile = get_profile(farm_id)
        if profile is None:
            return _error(f"No monitoring profile found for farm_id={farm_id}", 404)
        return jsonify({"status": "ok", "data": profile})
    except Exception as exc:
        return _error(str(exc), 500)


@app.route("/api/monitoring/farms", methods=["POST"])
def monitoring_upsert_farm():
    """POST /api/monitoring/farms — create or update a monitoring profile.

    Body (JSON): { farm_id: int, ...benchmark_fields }
    """
    body = request.get_json(force=True, silent=True)
    if not body or not body.get("farm_id"):
        return _error("Request body must be JSON and include 'farm_id'.", 400)
    try:
        result = upsert_profile(body)
        return jsonify({"status": "ok", "data": result}), 201
    except ValueError as exc:
        return _error(str(exc), 400)
    except Exception as exc:
        return _error(str(exc), 500)


@app.route("/api/monitoring/farms/<int:farm_id>", methods=["DELETE"])
def monitoring_delete_farm(farm_id: int):
    """DELETE /api/monitoring/farms/<farm_id> — soft-deactivate monitoring for a farm."""
    try:
        found = deactivate_profile(farm_id)
        if not found:
            return _error(f"No monitoring profile found for farm_id={farm_id}", 404)
        return jsonify({"status": "ok", "message": f"Farm {farm_id} monitoring deactivated."})
    except Exception as exc:
        return _error(str(exc), 500)


@app.route("/api/monitoring/farms/<int:farm_id>/evaluate", methods=["GET"])
def monitoring_evaluate_farm(farm_id: int):
    """GET /api/monitoring/farms/<farm_id>/evaluate — run live KPI evaluation for a farm."""
    try:
        result = evaluate_farm(farm_id)
        return jsonify({"status": "ok", "data": result.to_dict()})
    except Exception as exc:
        return _error(str(exc), 500)


@app.route("/api/monitoring/evaluate-all", methods=["GET"])
def monitoring_evaluate_all():
    """GET /api/monitoring/evaluate-all — evaluate all active monitored farms."""
    try:
        results = evaluate_all()
        return jsonify({"status": "ok", "data": results, "count": len(results)})
    except Exception as exc:
        return _error(str(exc), 500)


@app.route("/api/monitoring/live/run", methods=["POST"])
def monitoring_live_run():
    """POST /api/monitoring/live/run — execute and persist a live monitoring run."""
    body = request.get_json(force=True, silent=True) or {}
    farm_ids = body.get("farm_ids") or []
    if isinstance(farm_ids, str):
        farm_ids = [chunk.strip() for chunk in farm_ids.split(",") if chunk.strip()]
    elif not isinstance(farm_ids, list):
        return _error("'farm_ids' must be an array of IDs or comma-separated string.", 400)
    run_mode = body.get("run_mode", "manual")
    trigger_source = body.get("trigger_source", "api")
    existing_snapshot_behavior = str(body.get("existing_snapshot_behavior", "skip")).strip().lower()
    if existing_snapshot_behavior not in {"skip", "update"}:
        return _error("'existing_snapshot_behavior' must be either 'skip' or 'update'.", 400)
    force_override_reset = bool(body.get("force_override_reset", False))

    start_date_raw = body.get("start_date")
    end_date_raw = body.get("end_date")

    def _parse_iso_day(value, field_name):
        if value in (None, ""):
            return None
        try:
            return date.fromisoformat(str(value))
        except Exception:
            raise ValueError(f"Invalid '{field_name}'. Expected YYYY-MM-DD.")

    try:
        start_day = _parse_iso_day(start_date_raw, "start_date")
        end_day = _parse_iso_day(end_date_raw, "end_date")
    except ValueError as exc:
        return _error(str(exc), 400)

    if start_day and not end_day:
        end_day = start_day
    if end_day and not start_day:
        start_day = end_day

    if start_day and end_day and end_day < start_day:
        return _error("'end_date' cannot be earlier than 'start_date'.", 400)

    run_days: list[date] = []
    if start_day and end_day:
        current = start_day
        while current <= end_day:
            run_days.append(current)
            current = current + timedelta(days=1)
        if len(run_days) > 366:
            return _error("Date range is too large. Maximum supported span is 366 days.", 400)
    else:
        run_days.append(datetime.utcnow().date())

    try:
        run_payloads = []
        for run_day in run_days:
            payload = run_live_monitoring(
                farm_ids=farm_ids,
                run_mode=run_mode,
                trigger_source=trigger_source,
                snapshot_date=run_day,
                existing_snapshot_behavior=existing_snapshot_behavior,
                force_override_reset=force_override_reset,
            )
            # Ignore no-op days where nothing was created/updated (skip-existing behavior).
            if payload.get("run") is not None:
                run_payloads.append(payload)

        if len(run_payloads) == 0:
            payload = {
                "range": {
                    "start_date": run_days[0].isoformat(),
                    "end_date": run_days[-1].isoformat(),
                    "total_days": len(run_days),
                    "existing_snapshot_behavior": existing_snapshot_behavior,
                },
                "runs": [],
                "message": "No new snapshots were persisted for the selected range.",
            }
        elif len(run_payloads) == 1:
            payload = run_payloads[0]
        else:
            payload = {
                "range": {
                    "start_date": run_days[0].isoformat(),
                    "end_date": run_days[-1].isoformat(),
                    "total_days": len(run_days),
                    "existing_snapshot_behavior": existing_snapshot_behavior,
                },
                "runs": run_payloads,
            }
        return jsonify({"status": "ok", "data": payload}), 201
    except Exception as exc:
        return _error(str(exc), 500)


@app.route("/api/monitoring/live/overview", methods=["GET"])
def monitoring_live_overview():
    """GET /api/monitoring/live/overview — latest monitoring run + active farms + open alerts."""
    try:
        limit_runs = int(request.args.get("limit_runs", 10))
    except (TypeError, ValueError):
        return _error("Invalid 'limit_runs' value. Must be an integer.", 400)
    try:
        payload = get_live_overview(limit_runs=limit_runs)
        return jsonify({"status": "ok", "data": payload})
    except Exception as exc:
        return _error(str(exc), 500)


@app.route("/api/monitoring/live/farms/<int:farm_id>/latest", methods=["GET"])
def monitoring_live_farm_latest(farm_id: int):
    """GET /api/monitoring/live/farms/<farm_id>/latest — latest snapshot + KPI details + alerts."""
    try:
        payload = get_latest_farm_snapshot(farm_id)
        if payload is None:
            return _error(f"No live monitoring snapshot found for farm_id={farm_id}", 404)
        return jsonify({"status": "ok", "data": payload})
    except Exception as exc:
        return _error(str(exc), 500)


@app.route("/api/monitoring/live/farms/<int:farm_id>/timeline", methods=["GET"])
def monitoring_live_farm_timeline(farm_id: int):
    """GET /api/monitoring/live/farms/<farm_id>/timeline — historical run snapshots for a farm."""
    try:
        limit = int(request.args.get("limit", 30))
    except (TypeError, ValueError):
        return _error("Invalid 'limit' value. Must be an integer.", 400)
    try:
        rows = get_farm_timeline(farm_id=farm_id, limit=limit)
        return jsonify({"status": "ok", "data": rows, "count": len(rows)})
    except Exception as exc:
        return _error(str(exc), 500)


@app.route("/api/monitoring/live/alerts", methods=["GET"])
def monitoring_live_alerts():
    """GET /api/monitoring/live/alerts — list active/acknowledged alerts, optionally by farm."""
    farm_id_param = request.args.get("farm_id")
    active_only = request.args.get("active_only", "true").lower() != "false"
    try:
        limit = int(request.args.get("limit", 100))
    except (TypeError, ValueError):
        return _error("Invalid 'limit' value. Must be an integer.", 400)

    try:
        farm_id = int(farm_id_param) if farm_id_param else None
    except (TypeError, ValueError):
        return _error("Invalid 'farm_id' value. Must be an integer.", 400)
    try:
        rows = list_alerts(farm_id=farm_id, active_only=active_only, limit=limit)
        return jsonify({"status": "ok", "data": rows, "count": len(rows)})
    except Exception as exc:
        return _error(str(exc), 500)


@app.route("/api/monitoring/live/alerts/<int:alert_id>/acknowledge", methods=["POST"])
def monitoring_live_alert_acknowledge(alert_id: int):
    """POST /api/monitoring/live/alerts/<alert_id>/acknowledge — mark alert as acknowledged."""
    body = request.get_json(force=True, silent=True) or {}
    acknowledged_by = body.get("acknowledged_by")

    try:
        row = acknowledge_alert(alert_id=alert_id, acknowledged_by=acknowledged_by)
        if row is None:
            return _error(f"Alert not found: id={alert_id}", 404)
        return jsonify({"status": "ok", "data": row})
    except Exception as exc:
        return _error(str(exc), 500)


@app.route("/api/monitoring/resolutions", methods=["GET"])
def monitoring_list_resolutions():
    """GET /api/monitoring/resolutions — list KPI issue resolutions."""
    farm_id_param = request.args.get("farm_id")
    try:
        limit = int(request.args.get("limit", 100))
    except (TypeError, ValueError):
        return _error("Invalid 'limit' value. Must be an integer.", 400)

    try:
        farm_id = int(farm_id_param) if farm_id_param else None
    except (TypeError, ValueError):
        return _error("Invalid 'farm_id' value. Must be an integer.", 400)

    try:
        rows = list_issue_resolutions(farm_id=farm_id, limit=limit)
        return jsonify({"status": "ok", "data": rows, "count": len(rows)})
    except Exception as exc:
        return _error(str(exc), 500)


@app.route("/api/monitoring/resolutions", methods=["POST"])
def monitoring_create_resolution():
    """POST /api/monitoring/resolutions — create an issue resolution record."""
    body = request.get_json(force=True, silent=True)
    if not body:
        return _error("Request body must be JSON.", 400)
    try:
        row = create_issue_resolution(body)
        return jsonify({"status": "ok", "data": row}), 201
    except ValueError as exc:
        return _error(str(exc), 400)
    except Exception as exc:
        return _error(str(exc), 500)


@app.route("/api/monitoring/resolutions/<int:resolution_id>", methods=["DELETE"])
def monitoring_delete_resolution(resolution_id: int):
    """DELETE /api/monitoring/resolutions/<id> — remove a resolution (unresolve)."""
    try:
        result = unresolve_kpi_result(resolution_id)
        return jsonify({"status": "ok", "data": result})
    except ValueError as exc:
        return _error(str(exc), 404)
    except Exception as exc:
        return _error(str(exc), 500)


@app.route("/api/monitoring/snapshots/<int:snapshot_id>/resolutions", methods=["GET"])
def monitoring_snapshot_resolutions(snapshot_id: int):
    """GET /api/monitoring/snapshots/<snapshot_id>/resolutions — list overrides for a snapshot."""
    try:
        rows = get_snapshot_resolutions(snapshot_id)
        return jsonify({"status": "ok", "data": rows, "count": len(rows)})
    except Exception as exc:
        return _error(str(exc), 500)


@app.route("/api/monitoring/snapshots/<int:snapshot_id>/kpis/<kpi_name>/resolve", methods=["POST"])
def monitoring_resolve_kpi(snapshot_id: int, kpi_name: str):
    """POST /api/monitoring/snapshots/<snap_id>/kpis/<kpi_name>/resolve

    Mark a KPI result as resolved with optional score override.

    Body:
      resolution_note (str, required)
      override_dq_points (int|null)
      override_kpi_points (int|null)
      override_dq_status ('pass'|'warning'|'breach'|null)
      override_kpi_status ('pass'|'warning'|'breach'|null)
      next_tracking_start_at (ISO datetime|null)
      resolved_by (int|null)
    """
    body = request.get_json(force=True, silent=True)
    if not body:
        return _error("Request body must be JSON.", 400)
    try:
        result = resolve_kpi_result(snapshot_id, kpi_name, body)
        return jsonify({"status": "ok", "data": result}), 201
    except ValueError as exc:
        return _error(str(exc), 400)
    except Exception as exc:
        return _error(str(exc), 500)


@app.route("/api/monitoring/farms/<int:farm_id>/trend", methods=["GET"])
def monitoring_farm_trend(farm_id: int):
    """GET /api/monitoring/farms/<farm_id>/trend — time-series points trend for a farm."""
    try:
        limit = int(request.args.get("limit", 60))
    except (TypeError, ValueError):
        return _error("Invalid 'limit' value. Must be an integer.", 400)
    try:
        rows = get_farm_points_trend(farm_id=farm_id, limit=limit)
        return jsonify({"status": "ok", "data": rows, "count": len(rows)})
    except Exception as exc:
        return _error(str(exc), 500)


@app.route("/api/monitoring/snapshots/runs", methods=["GET"])
def monitoring_snapshots_list_runs():
    """GET /api/monitoring/snapshots/runs?limit=50 — list all monitoring runs, newest first."""
    try:
        limit = int(request.args.get("limit", 50))
    except (TypeError, ValueError):
        return _error("Invalid 'limit' value. Must be an integer.", 400)
    try:
        rows = list_runs(limit=limit)
        return jsonify({"status": "ok", "data": rows, "count": len(rows)})
    except Exception as exc:
        return _error(str(exc), 500)


@app.route("/api/monitoring/snapshots/runs/<int:run_id>", methods=["GET"])
def monitoring_snapshots_run_detail(run_id: int):
    """GET /api/monitoring/snapshots/runs/<run_id> — all farm snapshots for a specific run."""
    try:
        payload = get_run_snapshots(run_id)
        if payload is None:
            return _error(f"Monitoring run not found: id={run_id}", 404)
        return jsonify({"status": "ok", "data": payload})
    except Exception as exc:
        return _error(str(exc), 500)


@app.route("/api/monitoring/snapshots/<int:snapshot_id>", methods=["DELETE"])
def monitoring_snapshots_delete(snapshot_id: int):
    """DELETE /api/monitoring/snapshots/<snapshot_id> — remove one farm snapshot."""
    try:
        result = delete_snapshot(snapshot_id)
        return jsonify({"status": "ok", "data": result})
    except ValueError as exc:
        return _error(str(exc), 404)
    except Exception as exc:
        return _error(str(exc), 500)


# ============================================================================
# Animal Face Portal (template-first integration)
# ============================================================================

@app.route("/api/animal-face/training/candidates", methods=["GET"])
def animal_face_training_candidates():
    """List selectable animals for training enrollment in the web portal."""
    search = request.args.get("search", "")
    farm_id_param = request.args.get("farm_id")
    min_events_param = request.args.get("min_events", "0")
    limit_param = request.args.get("limit", "100")

    try:
        farm_id = int(farm_id_param) if farm_id_param not in (None, "") else None
        min_events = max(0, int(min_events_param))
        limit = int(limit_param)
    except (TypeError, ValueError):
        return _error("Invalid numeric query parameter (farm_id, min_events, or limit).", 400)

    try:
        rows = list_training_candidates(
            search=search,
            farm_id=farm_id,
            min_events=min_events,
            limit=limit,
        )
        return jsonify({"status": "ok", "data": rows, "count": len(rows)})
    except Exception as exc:
        return _error(str(exc), 500)


@app.route("/api/animal-face/training/sessions", methods=["GET"])
def animal_face_training_sessions_list():
    """List training sessions created from the web interface."""
    try:
        limit = int(request.args.get("limit", 50))
    except (TypeError, ValueError):
        return _error("Invalid 'limit' value. Must be an integer.", 400)

    try:
        rows = list_training_sessions(limit=limit)
        return jsonify({"status": "ok", "data": rows, "count": len(rows)})
    except Exception as exc:
        return _error(str(exc), 500)


@app.route("/api/animal-face/training/sessions", methods=["POST"])
def animal_face_training_session_create():
    """Create a new training session from selected existing animals."""
    body = request.get_json(force=True, silent=True) or {}
    try:
        row = create_training_session(body)
        return jsonify({"status": "ok", "data": row}), 201
    except ValueError as exc:
        return _error(str(exc), 400)
    except Exception as exc:
        return _error(str(exc), 500)


@app.route("/api/animal-face/training/selected-animals", methods=["GET"])
def animal_face_selected_animals_list():
    """Return animals currently selected in training sidebar."""
    try:
        rows = list_selected_training_animals()
        return jsonify({"status": "ok", "data": rows, "count": len(rows)})
    except Exception as exc:
        return _error(str(exc), 500)


@app.route("/api/animal-face/training/selected-animals", methods=["POST"])
def animal_face_selected_animals_save():
    """Save selected training animals from click-to-select table interactions."""
    body = request.get_json(force=True, silent=True) or {}
    animal_ids = body.get("animal_ids") or []
    if not isinstance(animal_ids, list):
        return _error("animal_ids must be an array", 400)
    try:
        rows = save_selected_training_animals(animal_ids)
        return jsonify({"status": "ok", "data": rows, "count": len(rows)})
    except ValueError as exc:
        return _error(str(exc), 400)
    except Exception as exc:
        return _error(str(exc), 500)


@app.route("/api/animal-face/training/animals/<int:animal_id>/images", methods=["POST"])
def animal_face_attach_training_images(animal_id: int):
    """Upload and attach training images (main + additional) for a selected animal."""
    main_image = request.files.get("main_image")
    extra_images = request.files.getlist("images")
    if (main_image is None or not main_image.filename) and len(extra_images) == 0:
        return _error("At least one file is required: main_image or images[]", 400)
    try:
        row = attach_training_images(animal_id=animal_id, main_image=main_image, extra_images=extra_images)
        return jsonify({"status": "ok", "data": row})
    except ValueError as exc:
        return _error(str(exc), 400)
    except Exception as exc:
        return _error(str(exc), 500)


@app.route("/api/animal-face/training/animals/<int:animal_id>/images", methods=["DELETE"])
def animal_face_delete_training_image(animal_id: int):
    """Delete one training image for a selected animal."""
    body = request.get_json(force=True, silent=True) or {}
    image_path = str(body.get("image_path") or body.get("imagePath") or "").strip()
    if not image_path:
        return _error("image_path is required", 400)
    try:
        row = delete_training_image(animal_id=animal_id, image_path=image_path)
        return jsonify({"status": "ok", "data": row})
    except ValueError as exc:
        return _error(str(exc), 400)
    except Exception as exc:
        return _error(str(exc), 500)


@app.route("/api/animal-face/training/animals/<int:animal_id>/images/flags", methods=["POST", "PATCH"])
def animal_face_training_image_flags(animal_id: int):
    """Update clean/ready flags for one training image."""
    body = request.get_json(force=True, silent=True) or {}
    image_path = str(body.get("image_path") or body.get("imagePath") or "").strip()
    if not image_path:
        return _error("image_path is required", 400)
    is_clean = body.get("is_clean") if "is_clean" in body else body.get("isClean")
    ready_for_training = (
        body.get("ready_for_training")
        if "ready_for_training" in body
        else body.get("readyForTraining")
    )
    try:
        row = update_training_image_flags(
            animal_id=animal_id,
            image_path=image_path,
            is_clean=is_clean,
            ready_for_training=ready_for_training,
        )
        return jsonify({"status": "ok", "data": row})
    except ValueError as exc:
        return _error(str(exc), 400)
    except Exception as exc:
        return _error(str(exc), 500)


@app.route("/api/animal-face/training/animals/<int:animal_id>/images/crop", methods=["POST"])
def animal_face_training_image_crop(animal_id: int):
    """Replace one training image with a cropped version."""
    image_path = str(request.form.get("image_path") or "").strip()
    cropped = request.files.get("cropped_image")
    if not image_path:
        return _error("image_path is required", 400)
    if cropped is None or not cropped.filename:
        return _error("cropped_image file is required", 400)
    try:
        row = replace_training_image_with_crop(
            animal_id=animal_id,
            image_path=image_path,
            cropped_image=cropped,
        )
        return jsonify({"status": "ok", "data": row})
    except ValueError as exc:
        return _error(str(exc), 400)
    except Exception as exc:
        return _error(str(exc), 500)


@app.route("/api/animal-face/training/animals/<int:animal_id>/import-laravel-gallery", methods=["POST"])
def animal_face_import_laravel_gallery(animal_id: int):
    """Fetch remote gallery URLs from Laravel and attach downloaded images to training media."""
    body = request.get_json(force=True, silent=True) or {}
    try:
        limit = int(body.get("limit", 12))
    except (TypeError, ValueError):
        return _error("Invalid 'limit' value. Must be an integer.", 400)

    set_main_if_missing = body.get("set_main_if_missing")
    if set_main_if_missing is None:
        set_main_if_missing = body.get("setMainIfMissing")
    if set_main_if_missing is None:
        set_main_if_missing = True
    else:
        try:
            set_main_if_missing = _parse_bool_value(set_main_if_missing, "set_main_if_missing")
        except ValueError as exc:
            return _error(str(exc), 400)
    try:
        row = import_training_images_from_laravel(
            animal_id=animal_id,
            limit=limit,
            set_main_if_missing=set_main_if_missing,
        )
        return jsonify({"status": "ok", "data": row})
    except ValueError as exc:
        return _error(str(exc), 400)
    except Exception as exc:
        return _error(str(exc), 500)


@app.route("/api/animal-face/training/files/<path:relative_path>", methods=["GET"])
def animal_face_training_file(relative_path: str):
    """Serve uploaded training images for UI previews."""
    try:
        file_path = training_image_absolute_path(relative_path)
        if not file_path.exists():
            return _error("File not found", 404)
        return send_file(file_path)
    except ValueError as exc:
        return _error(str(exc), 400)
    except Exception as exc:
        return _error(str(exc), 500)


@app.route("/api/animal-face/training/sessions/<session_id>/complete", methods=["POST"])
def animal_face_training_session_complete(session_id: str):
    """Mark a queued training session as completed (template integration hook)."""
    try:
        row = complete_training_session(session_id)
        return jsonify({"status": "ok", "data": row})
    except ValueError as exc:
        return _error(str(exc), 404)
    except Exception as exc:
        return _error(str(exc), 500)


@app.route("/api/animal-face/detect", methods=["POST"])
def animal_face_detect():
    """Inference endpoint. Accepts multipart/form-data with 'image' file OR JSON with image_path."""
    content_type = request.content_type or ""
    try:
        if "multipart/form-data" in content_type:
            file = request.files.get("image")
            if not file:
                return _error("No 'image' file in multipart upload.", 400)
            result = detect_animal_face_from_upload(file)
        else:
            body = request.get_json(force=True, silent=True) or {}
            result = detect_animal_face(body)
        return jsonify({"status": "ok", "data": result})
    except ValueError as exc:
        return _error(str(exc), 400)
    except Exception as exc:
        return _error(str(exc), 500)


@app.route("/api/animal-face/feedback", methods=["POST"])
def animal_face_feedback():
    """Capture user feedback for prediction correctness."""
    body = request.get_json(force=True, silent=True) or {}
    try:
        row = submit_feedback(body)
        return jsonify({"status": "ok", "data": row}), 201
    except ValueError as exc:
        return _error(str(exc), 400)
    except Exception as exc:
        return _error(str(exc), 500)


@app.route("/api/animal-face/enroll", methods=["POST"])
def animal_face_enroll():
    """Enroll a new animal by adding its face images to the embedding store.

    Accepts multipart/form-data (animal_id + image files) OR JSON { animal_id, images: [paths] }.
    """
    content_type = request.content_type or ""
    try:
        if "multipart/form-data" in content_type:
            animal_id = request.form.get("animal_id")
            if not animal_id:
                return _error("animal_id is required in form data.", 400)
            files = request.files.getlist("images")
            if not files:
                return _error("At least one 'images' file is required.", 400)
            result = enroll_animal_from_upload(int(animal_id), files)
        else:
            body = request.get_json(force=True, silent=True) or {}
            result = enroll_animal(body)
        return jsonify({"status": "ok", "data": result}), 201
    except ValueError as exc:
        return _error(str(exc), 400)
    except Exception as exc:
        return _error(str(exc), 500)


@app.route("/api/animal-face/predictions", methods=["GET"])
def animal_face_predictions():
    """Return recent prediction events with full schema (top5, scores, feedback status)."""
    try:
        limit = max(1, min(200, int(request.args.get("limit", 50))))
        return jsonify({"status": "ok", "data": list_predictions(limit)})
    except Exception as exc:
        return _error(str(exc), 500)


@app.route("/api/animal-face/experiments", methods=["GET"])
def animal_face_experiments():
    """Return MLflow / JSONL experiment run history."""
    try:
        limit = max(1, min(100, int(request.args.get("limit", 20))))
        return jsonify({"status": "ok", "data": list_experiment_runs(limit)})
    except Exception as exc:
        return _error(str(exc), 500)


@app.route("/api/animal-face/retrain", methods=["POST"])
def animal_face_retrain():
    """Start a full retrain job asynchronously."""
    try:
        result = start_retrain_job(source="manual")
        status_code = 202 if result.get("started") else 200
        return jsonify({"status": "ok", "data": result}), status_code
    except ValueError as exc:
        return _error(str(exc), 400)
    except Exception as exc:
        return _error(str(exc), 500)


@app.route("/api/animal-face/retrain/from-feedback", methods=["POST"])
def animal_face_retrain_from_feedback():
    """Start a retrain job seeded by user feedback corrections."""
    try:
        result = start_retrain_from_feedback_job()
        status_code = 202 if result.get("started") else 409
        http_status = "ok" if result.get("started") else "conflict"
        return jsonify({"status": http_status, "data": result}), status_code
    except ValueError as exc:
        return _error(str(exc), 400)
    except Exception as exc:
        return _error(str(exc), 500)


@app.route("/api/animal-face/retrain/status", methods=["GET"])
def animal_face_retrain_status():
    """Get currently active/last retrain job status and progress."""
    try:
        return jsonify({"status": "ok", "data": get_retrain_job_status()})
    except Exception as exc:
        return _error(str(exc), 500)


@app.route("/api/animal-face/animals/lookup", methods=["GET"])
def animal_face_animal_lookup():
    """Look up animal names/photos from DB by IDs. Query: ?ids=1,2,3"""
    ids_param = request.args.get("ids", "")
    try:
        ids = [int(x.strip()) for x in ids_param.split(",") if x.strip()]
    except ValueError:
        return _error("ids must be comma-separated integers.", 400)
    if not ids:
        return jsonify({"status": "ok", "data": {}})
    try:
        result = lookup_animals_by_ids(ids)
        return jsonify({"status": "ok", "data": result})
    except Exception as exc:
        return _error(str(exc), 500)


@app.route("/api/animal-face/training/animals/<int:animal_id>/editor", methods=["GET"])
def animal_face_training_animal_editor(animal_id: int):
    """Return editor payload: basic animal fields + remote Laravel gallery."""
    try:
        limit = int(request.args.get("gallery_limit", 24))
    except (TypeError, ValueError):
        return _error("Invalid 'gallery_limit' value. Must be an integer.", 400)
    try:
        data = get_animal_editor_payload(animal_id=animal_id, gallery_limit=limit)
        return jsonify({"status": "ok", "data": data})
    except ValueError as exc:
        return _error(str(exc), 404)
    except Exception as exc:
        return _error(str(exc), 500)


@app.route("/api/animal-face/training/animals/form-options", methods=["GET"])
def animal_face_training_form_options():
    """Return selectable form options for animal editor controls."""
    try:
        data = get_animal_form_options()
        return jsonify({"status": "ok", "data": data})
    except Exception as exc:
        return _error(str(exc), 500)


@app.route("/api/animal-face/training/animals/<int:animal_id>/basic-info", methods=["POST", "PATCH"])
def animal_face_training_update_basic_info(animal_id: int):
    """Update editable animal fields used in training workflow."""
    body = request.get_json(force=True, silent=True) or {}
    try:
        data = update_animal_basic_info(animal_id=animal_id, payload=body)
        return jsonify({"status": "ok", "data": data})
    except ValueError as exc:
        return _error(str(exc), 400)
    except Exception as exc:
        return _error(str(exc), 500)


@app.route("/api/animal-face/training/animals/<int:animal_id>/remote-gallery", methods=["GET"])
def animal_face_training_remote_gallery_list(animal_id: int):
    """Read remote Laravel gallery for one animal."""
    try:
        limit = int(request.args.get("limit", 24))
    except (TypeError, ValueError):
        return _error("Invalid 'limit' value. Must be an integer.", 400)
    try:
        data = remote_gallery_list(animal_id=animal_id, limit=limit)
        return jsonify({"status": "ok", "data": data})
    except ValueError as exc:
        return _error(str(exc), 400)
    except Exception as exc:
        return _error(str(exc), 500)


@app.route("/api/animal-face/training/animals/<int:animal_id>/remote-gallery/upload", methods=["POST"])
def animal_face_training_remote_gallery_upload(animal_id: int):
    """Upload one/many files into Laravel animal gallery (proxied through Flask)."""
    upload_files = []
    upload_files.extend(request.files.getlist("images"))
    upload_files.extend(request.files.getlist("images[]"))
    if len(upload_files) == 0:
        single = request.files.get("image")
        if single is not None:
            upload_files.append(single)

    if len(upload_files) == 0 and request.files:
        # Accept uniquely named multipart file fields (e.g. image_0, image_1)
        for key in request.files.keys():
            upload_files.extend(request.files.getlist(key))

    if len(upload_files) == 0:
        return _error("At least one image file is required.", 400)

    raw_set_main = request.form.get("set_main")
    if raw_set_main is None:
        raw_set_main = request.form.get("setMain")
    if raw_set_main is None:
        set_main = False
    else:
        try:
            set_main = _parse_bool_value(raw_set_main, "set_main")
        except ValueError as exc:
            return _error(str(exc), 400)

    note = request.form.get("note")
    try:
        data = remote_gallery_upload(
            animal_id=animal_id,
            uploads=upload_files,
            set_main=set_main,
            note=note,
        )
        return jsonify({"status": "ok", "data": data})
    except ValueError as exc:
        return _error(str(exc), 400)
    except Exception as exc:
        return _error(str(exc), 500)


@app.route("/api/animal-face/training/animals/<int:animal_id>/remote-gallery/main", methods=["POST", "PATCH"])
def animal_face_training_remote_gallery_set_main(animal_id: int):
    """Set one remote gallery image as main animal photo."""
    body = request.get_json(force=True, silent=True) or {}
    image_id_raw = body.get("image_id") if "image_id" in body else body.get("imageId")
    src = str(body.get("src") or "").strip() or None
    image_id = None
    if image_id_raw not in (None, ""):
        try:
            image_id = int(image_id_raw)
        except (TypeError, ValueError):
            return _error("image_id must be an integer", 400)
    try:
        data = remote_gallery_set_main(animal_id=animal_id, image_id=image_id, src=src)
        return jsonify({"status": "ok", "data": data})
    except ValueError as exc:
        return _error(str(exc), 400)
    except Exception as exc:
        return _error(str(exc), 500)


@app.route("/api/animal-face/training/animals/<int:animal_id>/remote-gallery/<int:image_id>", methods=["DELETE"])
def animal_face_training_remote_gallery_delete(animal_id: int, image_id: int):
    """Delete one image from remote Laravel gallery."""
    try:
        data = remote_gallery_delete(animal_id=animal_id, image_id=image_id)
        return jsonify({"status": "ok", "data": data})
    except ValueError as exc:
        return _error(str(exc), 400)
    except Exception as exc:
        return _error(str(exc), 500)


@app.route("/api/animal-face/model/status", methods=["GET"])
def animal_face_model_status():
    """Return model readiness, training sessions, and training-data stats for dashboard UI."""
    try:
        return jsonify({"status": "ok", "data": get_model_status()})
    except Exception as exc:
        return _error(str(exc), 500)


# ============================================================================
# Entrypoint
# ============================================================================

if __name__ == "__main__":
    port = int(os.environ.get("PORT", 5001))
    debug_mode = os.environ.get("FLASK_DEBUG", "0") == "1"
    print(f"Starting Analytics API on http://localhost:{port}")
    app.run(
        debug=debug_mode,
        use_reloader=debug_mode,
        host="0.0.0.0",
        port=port,
    )


if __name__ == "__main__":
    port = int(os.environ.get("PORT", 5001))
    debug_mode = os.environ.get("FLASK_DEBUG", "0") == "1"
    print(f"Starting Analytics API on http://localhost:{port}")
    app.run(
        debug=debug_mode,
        use_reloader=debug_mode,
        host="0.0.0.0",
        port=port,
    )
