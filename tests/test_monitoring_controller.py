from __future__ import annotations

from contextlib import contextmanager
from datetime import datetime, timezone
import unittest
from unittest import mock

import pandas as pd
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker

from controllers import farm_monitoring_controller as controller
from db.base import Base
from db.models import FarmMonitoringIssueResolution


class MonitoringControllerUnitTests(unittest.TestCase):
    def setUp(self) -> None:
        self.now_utc = datetime(2026, 4, 25, 12, 0, tzinfo=timezone.utc)

    def test_compute_kpi_actual_covers_all_current_extractors(self) -> None:
        animals_df = pd.DataFrame(
            [
                {"id": 1, "status": "active", "created_at": pd.Timestamp("2026-04-20 08:00:00")},
                {"id": 2, "status": "active", "created_at": pd.Timestamp("2026-04-10 08:00:00")},
                {"id": 3, "status": "inactive", "created_at": pd.Timestamp("2026-03-01 08:00:00")},
            ]
        )
        events_df = controller._prepare_event_frames(
            pd.DataFrame(
                [
                    {
                        "type": "Vaccination",
                        "created_at": pd.Timestamp("2026-04-24 09:00:00"),
                        "disease_id": None,
                        "disease_text": None,
                    },
                    {
                        "type": "Disease test",
                        "created_at": pd.Timestamp("2026-04-23 09:00:00"),
                        "disease_id": 99,
                        "disease_text": "FMD",
                    },
                    {
                        "type": "Mortality",
                        "created_at": pd.Timestamp("2026-04-22 09:00:00"),
                        "disease_id": None,
                        "disease_text": None,
                    },
                    {
                        "type": "Treatment",
                        "created_at": pd.Timestamp("2026-04-15 09:00:00"),
                        "disease_id": None,
                        "disease_text": None,
                    },
                    {
                        "type": "Vaccination",
                        "created_at": pd.Timestamp("2026-03-01 09:00:00"),
                        "disease_id": None,
                        "disease_text": None,
                    },
                ]
            )
        )

        cases = [
            (
                "track_new_animal_events",
                {
                    "kpi_code": "track_new_animal_events",
                    "period_days": 7,
                    "event_types_csv": "",
                },
                1,
            ),
            (
                "track_minimum_event_of_animal_in_period",
                {
                    "kpi_code": "track_minimum_event_of_animal_in_period",
                    "period_days": 30,
                    "event_types_csv": "",
                },
                2.0,
            ),
            (
                "track_disease_events",
                {
                    "kpi_code": "track_disease_events",
                    "period_days": 30,
                    "event_types_csv": "Disease test",
                },
                1,
            ),
            (
                "track_mortality_events",
                {
                    "kpi_code": "track_mortality_events",
                    "period_days": 30,
                    "event_types_csv": "Mortality, Death",
                },
                1,
            ),
            (
                "default_event_counter",
                {
                    "kpi_code": "track_vaccination_events",
                    "period_days": 30,
                    "event_types_csv": "Vaccination",
                },
                1,
            ),
        ]

        for label, setting, expected in cases:
            with self.subTest(label=label):
                actual = controller._compute_kpi_actual(setting, animals_df, events_df, self.now_utc)
                self.assertEqual(actual, expected)

    def test_evaluate_kpi_setting_respects_enablement_and_polarity(self) -> None:
        disabled = controller._evaluate_kpi_setting(
            {
                "kpi_code": "track_vaccination_events",
                "kpi_label": "Vaccinations",
                "minimum_count": 2,
                "is_good": "Yes",
                "is_enabled": False,
            },
            actual=10,
        )
        self.assertEqual(disabled.status, "skipped")

        min_polarity = controller._evaluate_kpi_setting(
            {
                "kpi_code": "track_vaccination_events",
                "kpi_label": "Vaccinations",
                "minimum_count": 5,
                "is_good": "Yes",
                "is_enabled": True,
            },
            actual=3,
        )
        self.assertEqual(min_polarity.status, "breach")

        max_polarity = controller._evaluate_kpi_setting(
            {
                "kpi_code": "track_mortality_events",
                "kpi_label": "Mortality",
                "minimum_count": 2,
                "is_good": "No",
                "is_enabled": True,
                "point_weight": 8,
            },
            actual=1,
        )
        self.assertEqual(max_polarity.kpi_status, "breach")
        self.assertEqual(max_polarity.data_quality_status, "breach")
        self.assertEqual(max_polarity.status, "breach")
        self.assertEqual(max_polarity.combined_status, "breach")
        self.assertEqual(max_polarity.point_weight, 8)
        self.assertEqual(max_polarity.data_quality_points, -8)
        self.assertEqual(max_polarity.kpi_points, -8)
        self.assertEqual(max_polarity.combined_points, -8)
        self.assertIn("exceeds maximum threshold", max_polarity.kpi_message)

        neutral = controller._evaluate_kpi_setting(
            {
                "kpi_code": "track_roll_call_events",
                "kpi_label": "Roll calls",
                "minimum_count": 4,
                "indicator_name": "count",
                "is_good": "Neutral",
                "is_enabled": True,
            },
            actual=1,
        )
        self.assertEqual(neutral.kpi_status, "breach")
        self.assertEqual(neutral.data_quality_status, "breach")
        self.assertEqual(neutral.status, "breach")
        self.assertEqual(neutral.data_quality_points, -5)
        self.assertEqual(neutral.kpi_points, 0)
        self.assertEqual(neutral.combined_points, -5)
        self.assertIn("Combined result is breach", neutral.message)

    def test_resolution_suppression_returns_only_future_resolution(self) -> None:
        session = self._build_in_memory_session()
        session.add_all(
            [
                FarmMonitoringIssueResolution(
                    farm_id=24263,
                    kpi_code="track_abortion_events",
                    resolution_note="old deferment",
                    next_tracking_start_at=datetime(2026, 4, 20, 0, 0),
                ),
                FarmMonitoringIssueResolution(
                    farm_id=24263,
                    kpi_code="track_abortion_events",
                    resolution_note="current deferment",
                    next_tracking_start_at=datetime(2026, 4, 30, 0, 0),
                ),
            ]
        )
        session.commit()

        row = controller._get_resolution_suppression(
            session,
            farm_id=24263,
            kpi_code="track_abortion_events",
            as_of=datetime(2026, 4, 25, 0, 0),
        )
        self.assertIsNotNone(row)
        self.assertEqual(row.resolution_note, "current deferment")

        expired = controller._get_resolution_suppression(
            session,
            farm_id=24263,
            kpi_code="track_abortion_events",
            as_of=datetime(2026, 5, 1, 0, 0),
        )
        self.assertIsNone(expired)

    def test_create_issue_resolution_persists_and_serializes(self) -> None:
        session = self._build_in_memory_session()

        @contextmanager
        def fake_get_session():
            try:
                yield session
            finally:
                session.close()

        with mock.patch.object(controller, "get_session", fake_get_session):
            created = controller.create_issue_resolution(
                {
                    "farm_id": 24263,
                    "kpi_code": "track_abortion_events",
                    "resolution_note": "Vet reviewed and corrected records",
                    "issue_title": "Abortion spike",
                    "resolution_status": "resolved",
                    "resolved_by": 7,
                    "next_tracking_start_at": "2026-04-30",
                }
            )

        self.assertEqual(created["farm_id"], 24263)
        self.assertEqual(created["kpi_code"], "track_abortion_events")
        self.assertEqual(created["resolution_status"], "resolved")
        self.assertEqual(created["resolved_by"], 7)
        self.assertTrue(str(created["next_tracking_start_at"]).startswith("2026-04-30T00:00:00"))

        persisted = session.query(FarmMonitoringIssueResolution).one()
        self.assertEqual(persisted.issue_title, "Abortion spike")
        self.assertEqual(persisted.resolution_note, "Vet reviewed and corrected records")

    def _build_in_memory_session(self):
        engine = create_engine("sqlite:///:memory:")
        Base.metadata.create_all(engine, tables=[FarmMonitoringIssueResolution.__table__])
        session_factory = sessionmaker(bind=engine)
        return session_factory()


class ExpandedKpiCatalogTests(unittest.TestCase):
    """MK-20 — tests for the four new KPI groups added to the catalog."""

    def setUp(self) -> None:
        self.now_utc = datetime(2026, 4, 25, 12, 0, tzinfo=timezone.utc)
        # 3 active animals, 1 inactive; animals 2 and 3 are untagged.
        # Animal 2 is marked as purchased within the period.
        self.animals_df = pd.DataFrame(
            [
                {"id": 1, "status": "active", "e_id": "E001", "v_id": "V001",
                 "created_at": pd.Timestamp("2026-04-20 08:00:00"),
                 "was_purchases": "No", "purchase_date": None},
                {"id": 2, "status": "active", "e_id": None, "v_id": None,
                 "created_at": pd.Timestamp("2026-04-10 08:00:00"),
                 "was_purchases": "Yes", "purchase_date": pd.Timestamp("2026-04-10 08:00:00")},
                {"id": 3, "status": "active", "e_id": None, "v_id": None,
                 "created_at": pd.Timestamp("2026-04-01 08:00:00"),
                 "was_purchases": "No", "purchase_date": None},
                {"id": 4, "status": "inactive", "e_id": None, "v_id": None,
                 "created_at": pd.Timestamp("2026-03-01 08:00:00"),
                 "was_purchases": "No", "purchase_date": None},
            ]
        )
        # Events in the last 30 days only (animal 4 never appears)
        self.events_df = controller._prepare_event_frames(
            pd.DataFrame(
                [
                    {"animal_id": 1, "type": "Pregnancy check",
                     "created_at": pd.Timestamp("2026-04-24 09:00:00"),
                     "disease_id": None, "disease_text": None},
                    {"animal_id": 1, "type": "Insemination",
                     "created_at": pd.Timestamp("2026-04-20 09:00:00"),
                     "disease_id": None, "disease_text": None},
                    {"animal_id": 1, "type": "Drying off",
                     "created_at": pd.Timestamp("2026-04-15 09:00:00"),
                     "disease_id": None, "disease_text": None},
                    {"animal_id": 2, "type": "Sale",
                     "created_at": pd.Timestamp("2026-04-18 09:00:00"),
                     "disease_id": None, "disease_text": None},
                    {"animal_id": 2, "type": "Purchase",
                     "created_at": pd.Timestamp("2026-04-10 09:00:00"),
                     "disease_id": None, "disease_text": None},
                    {"animal_id": 1, "type": "Batch Treatment",
                     "created_at": pd.Timestamp("2026-04-12 09:00:00"),
                     "disease_id": None, "disease_text": None},
                ]
            )
        )

    def _compute(self, code: str, period_days: int = 30, event_types: str = "") -> float:
        return controller._compute_kpi_actual(
            {"kpi_code": code, "period_days": period_days, "event_types_csv": event_types},
            self.animals_df,
            self.events_df,
            self.now_utc,
        )

    # ---- Reproduction Detail ----

    def test_pregnancy_check_events_counted(self) -> None:
        result = self._compute("track_pregnancy_check_events", event_types="Pregnancy check, Pregnancy")
        self.assertEqual(result, 1)

    def test_insemination_events_counted(self) -> None:
        result = self._compute("track_insemination_events", event_types="Insemination, AI, Breeding")
        self.assertEqual(result, 1)

    def test_drying_off_events_counted(self) -> None:
        result = self._compute("track_drying_off_events", event_types="Drying off, Dry off")
        self.assertEqual(result, 0)

    # ---- Financial ----

    def test_offtake_events_counted(self) -> None:
        result = self._compute("track_offtake_events", event_types="Slaughter, Home slaughter, Sale, Offtake")
        self.assertEqual(result, 1)

    def test_purchase_intake_events_counted(self) -> None:
        result = self._compute("track_purchase_intake_events", event_types="Purchase, Intake, Transfer in")
        self.assertEqual(result, 1)

    # ---- Data Quality ----

    def test_untagged_animals_counts_only_active_missing_both_tags(self) -> None:
        # animals 2 and 3 are active and missing both tags; animal 4 is inactive (excluded)
        result = self._compute("track_untagged_animals_count")
        self.assertEqual(result, 2)

    def test_animals_without_recent_events_excludes_animals_with_events(self) -> None:
        # animal 1 has events, animal 2 has events — only animal 3 has no events in period
        result = self._compute("track_animals_without_recent_events", period_days=30)
        self.assertEqual(result, 1)

    def test_animals_without_recent_events_all_dormant_when_no_events(self) -> None:
        empty_events = controller._prepare_event_frames(pd.DataFrame(
            columns=["animal_id", "type", "created_at", "disease_id", "disease_text"]
        ))
        result = controller._compute_kpi_actual(
            {"kpi_code": "track_animals_without_recent_events", "period_days": 30, "event_types_csv": ""},
            self.animals_df,
            empty_events,
            self.now_utc,
        )
        # 3 active animals, 0 have events → all 3 flagged
        self.assertEqual(result, 3)

    # ---- Sync & Offline Ops ----

    def test_batch_operations_counted(self) -> None:
        result = self._compute("track_batch_operations", event_types="Batch Treatment")
        self.assertEqual(result, 1)

    def test_offline_sync_events_returns_zero_when_no_matching_type(self) -> None:
        result = self._compute("track_offline_sync_events", event_types="Offline sync, Sync")
        self.assertEqual(result, 0)

    # ---- Catalog completeness ----

    def test_catalog_contains_all_four_new_groups(self) -> None:
        from controllers.farm_monitoring_kpis import get_kpi_catalog
        catalog = get_kpi_catalog()
        groups = {item["group"] for item in catalog}
        for expected_group in ("Reproduction Detail", "Financial", "Data Quality", "Sync & Offline Ops"):
            self.assertIn(expected_group, groups, f"Group '{expected_group}' missing from catalog")

    def test_catalog_total_count_is_twenty(self) -> None:
        from controllers.farm_monitoring_kpis import get_kpi_catalog
        self.assertEqual(len(get_kpi_catalog()), 20)

    def test_catalog_exposes_point_weight_defaults(self) -> None:
        from controllers.farm_monitoring_kpis import get_kpi_catalog

        catalog = get_kpi_catalog()
        for item in catalog:
            self.assertIn("default_point_weight", item)
            self.assertGreaterEqual(int(item["default_point_weight"]), 1)
            self.assertLessEqual(int(item["default_point_weight"]), 10)


if __name__ == "__main__":
    unittest.main()