"""Integration smoke tests for the U-LITS analytics pipeline.

These tests validate that the core Batch 4 pipeline can generate outputs and
that Flask API endpoints expose the latest artifacts.
"""

from __future__ import annotations

from datetime import datetime, timezone
import unittest
from pathlib import Path

from alerts.rules import (
    ALERT_STATE_PATH,
    EarlyWarningReport,
    EarlyWarningSignal,
    deliver_alerts,
    generate_operational_alerts,
    generate_early_warning_report,
    save_early_warning_report,
)
from analysis.butchery_analytics import build_butchery_summary, save_butchery_artifacts
from analysis.financial_analytics import generate_financial_report
from analysis.reproduction_analytics import generate_reproduction_report
from analysis.vaccination_analytics import generate_vaccination_report
from analysis.offline_sync_analytics import generate_offline_sync_report
from analysis.geo_hotspots import generate_geo_hotspot_report
from analysis.field_reliability import generate_field_reliability_report
from analysis.cost_of_delay import generate_cost_of_delay_report
from analysis.decision_queue import generate_decision_queue
from api.app import app
from anomaly.advanced import run_advanced_anomaly_detection, save_advanced_anomaly_report
from anomaly.preventive_ops import run_preventive_ops_anomaly_detection, save_preventive_ops_report
from analysis.intervention_outcomes import generate_intervention_outcomes_report
from models.train_disease_risk import run_disease_risk_scoring, save_disease_risk_report
from models.train_mortality_risk import run_mortality_risk_scoring, save_mortality_risk_report
from orchestration.retention import cleanup_output_artifacts
from reports.executive_pack import build_executive_pack, write_executive_pack


def _latest_file(directory: str, prefix: str):
    folder = Path("outputs") / directory
    if not folder.exists():
        return None
    files = sorted(folder.glob(f"{prefix}_*.json"), reverse=True)
    return files[0] if files else None


class PipelineSmokeTests(unittest.TestCase):
    def test_financial_report_generation(self) -> None:
        report = generate_financial_report(days=1000, include_forecast=True)
        self.assertIn("summary", report)
        self.assertIn("period", report)
        self.assertIn("farm_metrics", report)
        self.assertGreaterEqual(report["summary"]["total_income"], 0)
        self.assertIn("forecast_30_days", report)

    def test_reproduction_report_generation(self) -> None:
        report = generate_reproduction_report(days=365)
        self.assertIn("summary", report)
        self.assertIn("pregnancy_analytics", report)
        self.assertIn("active_pregnancies", report)
        self.assertGreaterEqual(report["summary"]["active_pregnancies"], 0)
        self.assertIn("counts", report["pregnancy_status_distribution"])

    def test_disease_risk_report_generation(self) -> None:
        report = run_disease_risk_scoring(days_back=180)
        self.assertGreater(report.farms_scored, 0)
        self.assertTrue(report.anchor_date)
        path = save_disease_risk_report(report)
        self.assertTrue(Path(path).exists())

    def test_early_warning_generation(self) -> None:
        report = generate_early_warning_report(max_items=50)
        self.assertGreaterEqual(report.total_warnings, 0)
        self.assertEqual(report.total_warnings, len(report.warnings))
        path = save_early_warning_report(report)
        self.assertTrue(Path(path).exists())

    def test_mortality_risk_report_generation(self) -> None:
        report = run_mortality_risk_scoring(days_back=180)
        self.assertGreater(report.farms_scored, 0)
        path = save_mortality_risk_report(report)
        self.assertTrue(Path(path).exists())

    def test_advanced_anomaly_generation(self) -> None:
        report = run_advanced_anomaly_detection(days_back=180)
        self.assertGreaterEqual(report.total_signals, 0)
        path = save_advanced_anomaly_report(report)
        self.assertTrue(Path(path).exists())

    def test_preventive_ops_anomaly_generation(self) -> None:
        report = run_preventive_ops_anomaly_detection(days_back=365)
        self.assertGreaterEqual(report.total_signals, 0)
        path = save_preventive_ops_report(report)
        self.assertTrue(Path(path).exists())

    def test_operational_alert_generation(self) -> None:
        # Ensure prerequisite Batch 7 artifacts exist.
        generate_vaccination_report(days=365)
        generate_offline_sync_report(days=365)
        save_preventive_ops_report(run_preventive_ops_anomaly_detection(days_back=365))

        result = generate_operational_alerts(max_items=50, min_level="medium")
        self.assertIn("output_file", result)
        self.assertTrue(Path(result["output_file"]).exists())
        self.assertIn("alert_count", result)

    def test_intervention_outcomes_generation(self) -> None:
        # Ensure upstream artifacts exist for intervention analysis.
        generate_vaccination_report(days=365)
        generate_offline_sync_report(days=365)
        save_preventive_ops_report(run_preventive_ops_anomaly_detection(days_back=365))
        generate_operational_alerts(max_items=50, min_level="medium")

        report = generate_intervention_outcomes_report(days=60)
        self.assertIn("summary", report)
        self.assertIn("farm_outcomes", report)
        self.assertIn("system_sync_outcomes", report)

    def test_decision_queue_generation(self) -> None:
        report = generate_decision_queue(min_priority=30.0, limit=50)
        self.assertIsNotNone(report)
        self.assertIn("summary", report)
        self.assertIn("actions", report)
        self.assertGreaterEqual(report["summary"]["total_actions"], 0)

    def test_cost_of_delay_generation(self) -> None:
        # Ensure prerequisite artifacts exist.
        if not _latest_file("alerts", "operational_alerts"):
            generate_operational_alerts(max_items=50, min_level="medium")

        report = generate_cost_of_delay_report(days=90)
        self.assertIsNotNone(report)
        self.assertIn("summary", report)
        self.assertIn("farm_delay_costs", report)
        self.assertIn("top_signal_costs", report)
        self.assertGreaterEqual(report["summary"]["signals_analyzed"], 0)

    def test_field_reliability_generation(self) -> None:
        report = generate_field_reliability_report(days=365)
        self.assertIsNotNone(report)
        self.assertIn("summary", report)
        self.assertIn("operator_scorecards", report)
        self.assertIn("workflow_scorecards", report)
        self.assertIn("operator_event_attribution", report)

    def test_geo_hotspot_generation(self) -> None:
        # Ensure prerequisite analytics artifacts exist for hotspot enrichment.
        if not _latest_file("vaccination", "vaccination_report"):
            generate_vaccination_report(days=365)
        if not _latest_file("anomalies", "preventive_ops"):
            save_preventive_ops_report(run_preventive_ops_anomaly_detection(days_back=365))

        report = generate_geo_hotspot_report(days=90)
        self.assertIsNotNone(report)
        self.assertIn("summary", report)
        self.assertIn("district_hotspots", report)
        self.assertIn("sub_county_hotspots", report)

    def test_alert_delivery_outbox(self) -> None:
        report = generate_early_warning_report(max_items=20)
        result = deliver_alerts(report, channels=["json_outbox", "webhook_stub"], min_level="high")
        self.assertIn("delivered", result)
        delivered = result["delivered"]
        if "json_outbox" in delivered:
            self.assertTrue(Path(delivered["json_outbox"]).exists())
        if "webhook_stub" in delivered:
            self.assertTrue(Path(delivered["webhook_stub"]).exists())

    def test_alert_cooldown_and_escalation(self) -> None:
        previous_state = ALERT_STATE_PATH.read_text() if ALERT_STATE_PATH.exists() else None
        if ALERT_STATE_PATH.exists():
            ALERT_STATE_PATH.unlink()

        try:
            report = EarlyWarningReport(
                generated_at="2026-04-19T01:30:00+00:00",
                total_warnings=1,
                critical_count=0,
                high_count=1,
                medium_count=0,
                low_count=0,
                inputs={},
                warnings=[
                    EarlyWarningSignal(
                        farm_id=999001,
                        warning_score=62.5,
                        warning_level="high",
                        disease_risk_probability=0.58,
                        anomaly_signal_count=2,
                        top_anomaly_severity="high",
                        quality_penalty=6.0,
                        inactivity_days=12,
                        trigger_reasons=["test anomaly pressure"],
                        recommended_action="Investigate this week",
                    )
                ],
            )

            first = deliver_alerts(
                report,
                channels=["json_outbox"],
                min_level="high",
                current_time=datetime(2026, 4, 19, 1, 30, tzinfo=timezone.utc),
            )
            self.assertEqual(first["alerts_selected"], 1)
            self.assertEqual(first["alerts_suppressed"], 0)

            second = deliver_alerts(
                report,
                channels=["json_outbox"],
                min_level="high",
                current_time=datetime(2026, 4, 19, 2, 30, tzinfo=timezone.utc),
            )
            self.assertEqual(second["alerts_selected"], 0)
            self.assertEqual(second["alerts_suppressed"], 1)

            escalated_report = EarlyWarningReport(
                generated_at="2026-04-19T03:30:00+00:00",
                total_warnings=1,
                critical_count=1,
                high_count=0,
                medium_count=0,
                low_count=0,
                inputs={},
                warnings=[
                    EarlyWarningSignal(
                        farm_id=999001,
                        warning_score=88.0,
                        warning_level="critical",
                        disease_risk_probability=0.74,
                        anomaly_signal_count=4,
                        top_anomaly_severity="high",
                        quality_penalty=8.0,
                        inactivity_days=12,
                        trigger_reasons=["escalated pressure"],
                        recommended_action="Immediate escalation",
                    )
                ],
            )

            third = deliver_alerts(
                escalated_report,
                channels=["json_outbox"],
                min_level="high",
                current_time=datetime(2026, 4, 19, 3, 30, tzinfo=timezone.utc),
            )
            self.assertEqual(third["alerts_selected"], 1)
            self.assertEqual(third["alerts_suppressed"], 0)
        finally:
            if ALERT_STATE_PATH.exists():
                ALERT_STATE_PATH.unlink()
            if previous_state is not None:
                ALERT_STATE_PATH.parent.mkdir(parents=True, exist_ok=True)
                ALERT_STATE_PATH.write_text(previous_state)

    def test_butchery_analytics_outputs(self) -> None:
        datasets = build_butchery_summary(days_back=365)
        self.assertIn("slaughter_overview", datasets)
        self.assertIn("packaging_throughput", datasets)
        saved = save_butchery_artifacts(datasets, "smoketest", 365)
        self.assertTrue(Path(saved["summary"]).exists())

    def test_executive_pack_outputs(self) -> None:
        bundle = build_executive_pack(days_back=30, refresh_weekly=True)
        artifacts = write_executive_pack(bundle)
        self.assertTrue(Path(artifacts["json"]).exists())
        self.assertTrue(Path(artifacts["markdown"]).exists())
        self.assertTrue(Path(artifacts["excel"]).exists())
        self.assertTrue(Path(artifacts["pdf"]).exists())

    def test_retention_policy_keeps_latest_artifacts(self) -> None:
        root = Path("outputs/retention_test")
        root.mkdir(parents=True, exist_ok=True)
        files = [
            root / "sample_20260419T010000Z.json",
            root / "sample_20260419T020000Z.json",
            root / "sample_20260419T030000Z.json",
        ]
        for file_path in files:
            file_path.write_text("{}")

        try:
            result = cleanup_output_artifacts(base_dir=root, keep_rules={".": 1}, dry_run=False)
            self.assertEqual(result["deleted_count"], 2)
            self.assertTrue(files[2].exists())
            self.assertFalse(files[0].exists())
            self.assertFalse(files[1].exists())
        finally:
            for file_path in root.glob("*"):
                file_path.unlink(missing_ok=True)
            root.rmdir()

    def test_api_endpoints(self) -> None:
        client = app.test_client()
        endpoints = [
            "/api/health",
            "/api/risk/disease",
            "/api/risk/mortality",
            "/api/warnings/early",
            "/api/anomalies/advanced",
            "/api/alerts/outbox",
            "/api/butchery/summary",
        ]
        for endpoint in endpoints:
            response = client.get(endpoint)
            self.assertEqual(response.status_code, 200, endpoint)

    def test_batch7_api_endpoints(self) -> None:
        # Ensure required artifacts are present before endpoint checks.
        generate_vaccination_report(days=365)
        generate_offline_sync_report(days=365)
        save_preventive_ops_report(run_preventive_ops_anomaly_detection(days_back=365))
        generate_operational_alerts(max_items=50, min_level="medium")

        client = app.test_client()
        endpoints = [
            "/api/vaccination/summary",
            "/api/vaccination/trends",
            "/api/offline-sync/summary",
            "/api/offline-sync/failures",
            "/api/anomalies/preventive-ops",
            "/api/alerts/operational",
        ]
        for endpoint in endpoints:
            response = client.get(endpoint)
            self.assertEqual(response.status_code, 200, endpoint)

    def test_batch8_api_endpoints(self) -> None:
        if not _latest_file("vaccination", "vaccination_report"):
            generate_vaccination_report(days=365)
        if not _latest_file("offline_sync", "offline_sync_report"):
            generate_offline_sync_report(days=365)
        if not _latest_file("anomalies", "preventive_ops"):
            save_preventive_ops_report(run_preventive_ops_anomaly_detection(days_back=365))
        if not _latest_file("alerts", "operational_alerts"):
            generate_operational_alerts(max_items=50, min_level="medium")
        if not _latest_file("interventions", "intervention_outcomes"):
            generate_intervention_outcomes_report(days=60)
        if not _latest_file("hotspots", "geo_hotspots"):
            generate_geo_hotspot_report(days=90)
        if not _latest_file("reliability", "field_reliability"):
            generate_field_reliability_report(days=365)
        if not _latest_file("cost_of_delay", "cost_of_delay"):
            generate_cost_of_delay_report(days=90)
        if not _latest_file("decision_queue", "decision_queue"):
            generate_decision_queue()

        client = app.test_client()
        endpoints = [
            "/api/interventions/outcomes",
            "/api/interventions/system",
            "/api/hotspots/districts",
            "/api/hotspots/subcounties",
            "/api/reliability/operators",
            "/api/reliability/workflows",
            "/api/cost-of-delay/summary",
            "/api/cost-of-delay/signals",
            "/api/decision-queue",
        ]
        for endpoint in endpoints:
            response = client.get(endpoint)
            self.assertEqual(response.status_code, 200, endpoint)

    def test_batch6_api_endpoints(self) -> None:
        client = app.test_client()
        endpoints = [
            "/api/financial/summary",
            "/api/financial/trends",
            "/api/reproduction/summary",
            "/api/reproduction/pregnancies",
        ]
        for endpoint in endpoints:
            response = client.get(endpoint)
            self.assertEqual(response.status_code, 200, endpoint)

    def test_batch6_export_endpoints(self) -> None:
        client = app.test_client()
        export_types = ["health", "finance", "reproduction"]
        for export_type in export_types:
            response = client.get(f"/api/export/{export_type}")
            self.assertEqual(response.status_code, 200, export_type)
            self.assertEqual(response.mimetype, "text/csv")
            content = response.get_data(as_text=True)
            self.assertIn(",", content)
            self.assertGreaterEqual(len(content.splitlines()), 1)

    def test_batch7_export_endpoints(self) -> None:
        generate_vaccination_report(days=365)
        generate_offline_sync_report(days=365)

        client = app.test_client()
        export_types = ["vaccination", "offline-sync"]
        for export_type in export_types:
            response = client.get(f"/api/export/{export_type}")
            self.assertEqual(response.status_code, 200, export_type)
            self.assertEqual(response.mimetype, "text/csv")
            content = response.get_data(as_text=True)
            self.assertIn(",", content)
            self.assertGreaterEqual(len(content.splitlines()), 1)

    def test_batch8_export_endpoints(self) -> None:
        if not _latest_file("vaccination", "vaccination_report"):
            generate_vaccination_report(days=365)
        if not _latest_file("offline_sync", "offline_sync_report"):
            generate_offline_sync_report(days=365)
        if not _latest_file("anomalies", "preventive_ops"):
            save_preventive_ops_report(run_preventive_ops_anomaly_detection(days_back=365))
        if not _latest_file("alerts", "operational_alerts"):
            generate_operational_alerts(max_items=50, min_level="medium")
        if not _latest_file("interventions", "intervention_outcomes"):
            generate_intervention_outcomes_report(days=60)
        if not _latest_file("hotspots", "geo_hotspots"):
            generate_geo_hotspot_report(days=90)
        if not _latest_file("cost_of_delay", "cost_of_delay"):
            generate_cost_of_delay_report(days=90)

        client = app.test_client()
        export_paths = ["/api/export/interventions", "/api/export/hotspots", "/api/export/reliability", "/api/export/cost-of-delay", "/api/export/decisions"]
        for path in export_paths:
            response = client.get(path)
            self.assertEqual(response.status_code, 200)
            self.assertEqual(response.mimetype, "text/csv")
            content = response.get_data(as_text=True)
            self.assertIn(",", content)
            self.assertGreaterEqual(len(content.splitlines()), 1)

    def test_dashboard_health_page_source(self) -> None:
        content = Path("dashboard/ui/src/components/DashboardHealth.jsx").read_text()
        self.assertIn("PlotlyChart", content)
        self.assertIn("exportReport('health')", content)
        self.assertIn("Health and Risk Overview", content)

    def test_dashboard_finance_page_source(self) -> None:
        content = Path("dashboard/ui/src/components/DashboardFinance.jsx").read_text()
        self.assertIn("PlotlyChart", content)
        self.assertIn("exportReport('finance')", content)
        self.assertIn("Financial Performance", content)

    def test_dashboard_reproduction_page_source(self) -> None:
        content = Path("dashboard/ui/src/components/DashboardReproduction.jsx").read_text()
        self.assertIn("PlotlyChart", content)
        self.assertIn("exportReport('reproduction')", content)
        self.assertIn("Reproduction and Breeding", content)

    def test_dashboard_vaccination_page_source(self) -> None:
        content = Path("dashboard/ui/src/components/DashboardVaccination.jsx").read_text()
        self.assertIn("PlotlyChart", content)
        self.assertIn("exportReport('vaccination')", content)
        self.assertIn("Preventive Health and Vaccination Coverage", content)

    def test_dashboard_offline_ops_page_source(self) -> None:
        content = Path("dashboard/ui/src/components/DashboardOfflineOps.jsx").read_text()
        self.assertIn("PlotlyChart", content)
        self.assertIn("exportReport('offline-sync')", content)
        self.assertIn("Offline Operations and Sync Reliability", content)

    def test_dashboard_routing_includes_batch6_pages(self) -> None:
        app_content = Path("dashboard/ui/src/App.jsx").read_text()
        sidebar_content = Path("dashboard/ui/src/components/Sidebar.jsx").read_text()
        self.assertIn('path="health"', app_content)
        self.assertIn('path="finance"', app_content)
        self.assertIn('path="reproduction"', app_content)
        self.assertIn('path="vaccination"', app_content)
        self.assertIn('path="offline-ops"', app_content)
        self.assertIn("/health", sidebar_content)
        self.assertIn("/finance", sidebar_content)
        self.assertIn("/reproduction", sidebar_content)
        self.assertIn("/vaccination", sidebar_content)
        self.assertIn("/offline-ops", sidebar_content)

    def test_plotly_dependency_registered(self) -> None:
        package_json = Path("dashboard/ui/package.json").read_text()
        self.assertIn("plotly.js-dist-min", package_json)


if __name__ == "__main__":
    unittest.main()
