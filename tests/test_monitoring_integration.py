"""MK-17 — Integration tests for the monitoring API endpoints.

Uses Flask's built-in test client.  The controller layer is mocked so
no live database connection is required.  Covered flows:
    • GET  /api/monitoring/kpis              — KPI catalog shape
    • GET  /api/monitoring/farms             — list profiles
    • GET  /api/monitoring/farms/<id>        — single profile
    • GET  /api/monitoring/farms/<id>        — 404 when missing
    • POST /api/monitoring/farms             — upsert (create) profile
    • POST /api/monitoring/farms             — 400 when farm_id is missing
    • DELETE /api/monitoring/farms/<id>      — deactivate
    • DELETE /api/monitoring/farms/<id>      — 404 when missing
    • GET  /api/monitoring/resolutions       — list resolutions
    • POST /api/monitoring/resolutions       — create resolution
    • POST /api/monitoring/resolutions       — 400 when required fields missing
"""

from __future__ import annotations

import json
import unittest
from unittest import mock

from api.app import app


# ---------------------------------------------------------------------------
# Shared fixtures
# ---------------------------------------------------------------------------

_SAMPLE_KPI = {
    "code": "track_vaccination_events",
    "label": "Vaccination events",
    "group": "Health",
    "description": "Count vaccination events in the period.",
    "indicator_name": "count",
    "default_period_days": 30,
    "default_minimum_count": 1,
    "default_is_good": "Yes",
    "event_types": ["Vaccination"],
    "extraction_rule": "count matching events",
}

_SAMPLE_KPI_SETTING = {
    "farm_id": 99001,
    "kpi_code": "track_vaccination_events",
    "kpi_group": "Health",
    "kpi_label": "Vaccination events",
    "period_days": 30,
    "minimum_count": 1,
    "is_enabled": True,
    "is_good": "Yes",
}

_SAMPLE_PROFILE = {
    "farm_id": 99001,
    "is_active": True,
    "enrolled_by": None,
    "kpi_settings": [_SAMPLE_KPI_SETTING],
    "enabled_kpis_count": 1,
    "total_kpis_count": 11,
}

_SAMPLE_RESOLUTION = {
    "id": 1,
    "farm_id": 99001,
    "kpi_code": "track_vaccination_events",
    "resolution_note": "All animals vaccinated on schedule",
    "resolution_status": "resolved",
    "resolved_by": 5,
    "next_tracking_start_at": "2026-05-01T00:00:00",
    "created_at": "2026-04-25T10:00:00",
    "updated_at": "2026-04-25T10:00:00",
}


# ---------------------------------------------------------------------------
# Test cases
# ---------------------------------------------------------------------------

class MonitoringKpiCatalogTests(unittest.TestCase):
    def setUp(self) -> None:
        app.config["TESTING"] = True
        self.client = app.test_client()

    def test_kpi_catalog_returns_ok_with_count(self) -> None:
        with mock.patch(
            "api.app.list_kpi_catalog",
            return_value=[_SAMPLE_KPI, _SAMPLE_KPI],
        ):
            resp = self.client.get("/api/monitoring/kpis")
        data = resp.get_json()
        self.assertEqual(resp.status_code, 200)
        self.assertEqual(data["status"], "ok")
        self.assertEqual(data["count"], 2)
        self.assertEqual(len(data["data"]), 2)

    def test_kpi_catalog_item_has_required_keys(self) -> None:
        with mock.patch("api.app.list_kpi_catalog", return_value=[_SAMPLE_KPI]):
            resp = self.client.get("/api/monitoring/kpis")
        item = resp.get_json()["data"][0]
        for key in ("code", "label", "group", "default_period_days", "default_minimum_count"):
            self.assertIn(key, item)


class MonitoringProfileListTests(unittest.TestCase):
    def setUp(self) -> None:
        app.config["TESTING"] = True
        self.client = app.test_client()

    def test_list_farms_active_only_default(self) -> None:
        with mock.patch("api.app.list_profiles", return_value=[_SAMPLE_PROFILE]) as m:
            resp = self.client.get("/api/monitoring/farms")
            m.assert_called_once_with(active_only=True)
        data = resp.get_json()
        self.assertEqual(resp.status_code, 200)
        self.assertEqual(data["count"], 1)

    def test_list_farms_all_when_active_only_false(self) -> None:
        with mock.patch("api.app.list_profiles", return_value=[]) as m:
            self.client.get("/api/monitoring/farms?active_only=false")
            m.assert_called_once_with(active_only=False)


class MonitoringProfileGetTests(unittest.TestCase):
    def setUp(self) -> None:
        app.config["TESTING"] = True
        self.client = app.test_client()

    def test_get_existing_profile(self) -> None:
        with mock.patch("api.app.get_profile", return_value=_SAMPLE_PROFILE):
            resp = self.client.get("/api/monitoring/farms/99001")
        data = resp.get_json()
        self.assertEqual(resp.status_code, 200)
        self.assertEqual(data["data"]["farm_id"], 99001)
        self.assertIn("kpi_settings", data["data"])

    def test_get_missing_profile_returns_404(self) -> None:
        with mock.patch("api.app.get_profile", return_value=None):
            resp = self.client.get("/api/monitoring/farms/99999")
        self.assertEqual(resp.status_code, 404)
        self.assertIn("error", resp.get_json())


class MonitoringProfileUpsertTests(unittest.TestCase):
    def setUp(self) -> None:
        app.config["TESTING"] = True
        self.client = app.test_client()

    def test_upsert_creates_profile(self) -> None:
        body = {
            "farm_id": 99001,
            "kpi_settings": [_SAMPLE_KPI_SETTING],
        }
        with mock.patch("api.app.upsert_profile", return_value=_SAMPLE_PROFILE):
            resp = self.client.post(
                "/api/monitoring/farms",
                data=json.dumps(body),
                content_type="application/json",
            )
        data = resp.get_json()
        self.assertEqual(resp.status_code, 201)
        self.assertEqual(data["status"], "ok")
        self.assertEqual(data["data"]["farm_id"], 99001)
        self.assertIn("kpi_settings", data["data"])

    def test_upsert_without_farm_id_returns_400(self) -> None:
        resp = self.client.post(
            "/api/monitoring/farms",
            data=json.dumps({"some_key": "value"}),
            content_type="application/json",
        )
        self.assertEqual(resp.status_code, 400)
        self.assertIn("farm_id", resp.get_json()["error"])

    def test_upsert_propagates_value_error_as_400(self) -> None:
        with mock.patch("api.app.upsert_profile", side_effect=ValueError("farm_id is required")):
            resp = self.client.post(
                "/api/monitoring/farms",
                data=json.dumps({"farm_id": 99001}),
                content_type="application/json",
            )
        self.assertEqual(resp.status_code, 400)


class MonitoringProfileDeactivateTests(unittest.TestCase):
    def setUp(self) -> None:
        app.config["TESTING"] = True
        self.client = app.test_client()

    def test_deactivate_existing_farm(self) -> None:
        with mock.patch("api.app.deactivate_profile", return_value=True):
            resp = self.client.delete("/api/monitoring/farms/99001")
        data = resp.get_json()
        self.assertEqual(resp.status_code, 200)
        self.assertEqual(data["status"], "ok")
        self.assertIn("deactivated", data["message"])

    def test_deactivate_missing_farm_returns_404(self) -> None:
        with mock.patch("api.app.deactivate_profile", return_value=False):
            resp = self.client.delete("/api/monitoring/farms/99999")
        self.assertEqual(resp.status_code, 404)


class MonitoringResolutionTests(unittest.TestCase):
    def setUp(self) -> None:
        app.config["TESTING"] = True
        self.client = app.test_client()

    def test_list_resolutions_returns_all(self) -> None:
        with mock.patch("api.app.list_issue_resolutions", return_value=[_SAMPLE_RESOLUTION]) as m:
            resp = self.client.get("/api/monitoring/resolutions")
            m.assert_called_once_with(farm_id=None, limit=100)
        data = resp.get_json()
        self.assertEqual(resp.status_code, 200)
        self.assertEqual(data["count"], 1)

    def test_list_resolutions_scoped_to_farm(self) -> None:
        with mock.patch("api.app.list_issue_resolutions", return_value=[_SAMPLE_RESOLUTION]) as m:
            self.client.get("/api/monitoring/resolutions?farm_id=99001&limit=10")
            m.assert_called_once_with(farm_id=99001, limit=10)

    def test_create_resolution_returns_201(self) -> None:
        body = {
            "farm_id": 99001,
            "kpi_code": "track_vaccination_events",
            "resolution_note": "All animals vaccinated",
        }
        with mock.patch("api.app.create_issue_resolution", return_value=_SAMPLE_RESOLUTION):
            resp = self.client.post(
                "/api/monitoring/resolutions",
                data=json.dumps(body),
                content_type="application/json",
            )
        data = resp.get_json()
        self.assertEqual(resp.status_code, 201)
        self.assertEqual(data["status"], "ok")
        self.assertEqual(data["data"]["kpi_code"], "track_vaccination_events")

    def test_create_resolution_missing_note_returns_400(self) -> None:
        with mock.patch(
            "api.app.create_issue_resolution",
            side_effect=ValueError("resolution_note is required"),
        ):
            resp = self.client.post(
                "/api/monitoring/resolutions",
                data=json.dumps({"farm_id": 99001, "kpi_code": "track_vaccination_events"}),
                content_type="application/json",
            )
        self.assertEqual(resp.status_code, 400)
        self.assertIn("resolution_note", resp.get_json()["error"])

    def test_create_resolution_empty_body_returns_400(self) -> None:
        resp = self.client.post(
            "/api/monitoring/resolutions",
            data="",
            content_type="application/json",
        )
        self.assertEqual(resp.status_code, 400)


if __name__ == "__main__":
    unittest.main()
