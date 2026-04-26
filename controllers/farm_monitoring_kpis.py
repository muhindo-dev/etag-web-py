"""Canonical KPI catalog for farm monitoring.

This module is the shared definition layer for:
- monitoring settings UI metadata
- backend validation and default row creation
- KPI documentation generation inputs
"""

from __future__ import annotations


KPI_CATALOG = [
    {
        "code": "track_abortion_events",
        "group": "Sanitary Events",
        "label": "Abortion Events",
        "description": "Tracks abortion events to surface reproductive health issues and herd stress signals.",
        "indicator_name": "event_count",
        "default_period_days": 30,
        "default_minimum_count": 1,
        "default_is_good": "No",
        "event_types": ["Abortion"],
        "extraction_rule": "Count events where type = 'Abortion' in the selected rolling window.",
    },
    {
        "code": "track_disease_events",
        "group": "Sanitary Events",
        "label": "Disease Events",
        "description": "Tracks disease-related events to quantify disease pressure and intervention need.",
        "indicator_name": "event_count",
        "default_period_days": 30,
        "default_minimum_count": 1,
        "default_is_good": "No",
        "event_types": ["Disease test"],
        "extraction_rule": "Count events where type = 'Disease test' or disease_id/disease_text is populated within the period.",
    },
    {
        "code": "track_treatment_events",
        "group": "Sanitary Events",
        "label": "Treatment Events",
        "description": "Tracks treatment activity as a proxy for clinical burden and response workload.",
        "indicator_name": "event_count",
        "default_period_days": 30,
        "default_minimum_count": 1,
        "default_is_good": "No",
        "event_types": ["Treatment", "Batch Treatment"],
        "extraction_rule": "Count events where type is 'Treatment' or 'Batch Treatment' in the period.",
    },
    {
        "code": "track_mortality_events",
        "group": "Sanitary Events",
        "label": "Mortality Events",
        "description": "Tracks terminal-loss events. Counts Slaughter, Mortality, and Death events — the three accepted event types that represent animal loss.",
        "indicator_name": "event_count",
        "default_period_days": 30,
        "default_minimum_count": 1,
        "default_is_good": "No",
        "event_types": ["Slaughter", "Mortality", "Death"],
        "extraction_rule": "Count events where type is 'Slaughter', 'Mortality', or 'Death' in the selected period. 'Home slaughter' is not a tracked event type.",
    },
    {
        "code": "track_vaccination_events",
        "group": "Sanitary Events",
        "label": "Vaccination Events",
        "description": "Tracks vaccination event throughput to validate preventive care coverage and campaign activity.",
        "indicator_name": "event_count",
        "default_period_days": 30,
        "default_minimum_count": 1,
        "default_is_good": "Yes",
        "event_types": ["Vaccination"],
        "extraction_rule": "Count events where type = 'Vaccination' in the selected rolling window.",
    },
    {
        "code": "track_rollcall_events",
        "group": "Sanitary Events",
        "label": "Roll Call Events",
        "description": "Tracks roll call activity as a proxy for attendance, census discipline, and regular herd checks.",
        "indicator_name": "event_count",
        "default_period_days": 30,
        "default_minimum_count": 1,
        "default_is_good": "Yes",
        "event_types": ["Roll call"],
        "extraction_rule": "Count events where type = 'Roll call' in the selected period.",
    },
    {
        "code": "track_milk_production_events",
        "group": "Production Events",
        "label": "Milk Production Events",
        "description": "Tracks milking activity as the primary indicator of dairy production discipline and recording completeness.",
        "indicator_name": "event_count",
        "default_period_days": 1,
        "default_minimum_count": 5,
        "default_is_good": "Yes",
        "event_types": ["Milking"],
        "extraction_rule": "Count events where type = 'Milking' in the selected rolling window.",
    },
    {
        "code": "track_weighing_events",
        "group": "Production Events",
        "label": "Weighing Events",
        "description": "Tracks weight-check events to measure growth monitoring discipline and production control.",
        "indicator_name": "event_count",
        "default_period_days": 30,
        "default_minimum_count": 1,
        "default_is_good": "Yes",
        "event_types": ["Weight check"],
        "extraction_rule": "Count events where type = 'Weight check' in the selected period.",
    },
    {
        "code": "track_calving_events",
        "group": "Production Events",
        "label": "Calving Events",
        "description": "Tracks calving output as a core reproduction and herd-expansion KPI.",
        "indicator_name": "event_count",
        "default_period_days": 30,
        "default_minimum_count": 1,
        "default_is_good": "Yes",
        "event_types": ["Calving"],
        "extraction_rule": "Count events where type = 'Calving' in the selected period.",
    },
    {
        "code": "track_new_animal_events",
        "group": "Production Events",
        "label": "New Animal Registrations",
        "description": "Tracks new animals added to the farm register to monitor herd growth and intake activity.",
        "indicator_name": "registration_count",
        "default_period_days": 30,
        "default_minimum_count": 1,
        "default_is_good": "Yes",
        "event_types": [],
        "extraction_rule": "Count animals created within the period for the farm, using animals.created_at.",
    },
    {
        "code": "track_minimum_event_of_animal_in_period",
        "group": "Production Events",
        "label": "Minimum Events per Animal in Period",
        "description": "Tracks average event activity per active animal to detect dormant records and low operational discipline.",
        "indicator_name": "average_events_per_active_animal",
        "default_period_days": 30,
        "default_minimum_count": 1,
        "default_is_good": "Yes",
        "event_types": [],
        "extraction_rule": "Divide total events in the selected period by active animals on the farm.",
    },
    # ------------------------------------------------------------------
    # Reproduction Detail group
    # ------------------------------------------------------------------
    {
        "code": "track_pregnancy_check_events",
        "group": "Reproduction Detail",
        "label": "Pregnancy Check Events",
        "description": "Tracks pregnancy confirmation activity to measure reproductive pipeline discipline.",
        "indicator_name": "event_count",
        "default_period_days": 30,
        "default_minimum_count": 1,
        "default_is_good": "Yes",
        "event_types": ["Pregnancy check"],
        "extraction_rule": "Count events where type = 'Pregnancy check' in the period. 'Pregnancy' is not a separate accepted event type.",
    },
    {
        "code": "track_insemination_events",
        "group": "Reproduction Detail",
        "label": "Insemination / Breeding Events",
        "description": "Tracks all breeding and insemination activity. All AI, natural service, and breeding events are stored as 'Service' events in the system, with the service_type column distinguishing AI from natural service.",
        "indicator_name": "event_count",
        "default_period_days": 30,
        "default_minimum_count": 1,
        "default_is_good": "Yes",
        "event_types": ["Service"],
        "extraction_rule": "Count events where type = 'Service' in the period. All breeding activity (AI, natural service, insemination) is stored as the 'Service' event type.",
    },
    {
        "code": "track_drying_off_events",
        "group": "Reproduction Detail",
        "label": "Drying-Off Events",
        "description": "Tracks drying-off activity. NOTE: no dedicated 'Drying off' event type exists in the system — this KPI currently has no extractable data source and always returns 0.",
        "indicator_name": "event_count",
        "default_period_days": 30,
        "default_minimum_count": 0,
        "default_is_good": "Neutral",
        "event_types": [],
        "extraction_rule": "No 'Drying off' event type exists in the system. Always returns 0 until a dedicated event type is introduced.",
    },
    # ------------------------------------------------------------------
    # Financial group
    # ------------------------------------------------------------------
    {
        "code": "track_offtake_events",
        "group": "Financial",
        "label": "Offtake Events",
        "description": "Tracks slaughter offtake events as a proxy for revenue-generating activity. 'Slaughter' is the only offtake-type accepted event; sale/offtake is managed via the ButcherRecord system, not the events table.",
        "indicator_name": "event_count",
        "default_period_days": 30,
        "default_minimum_count": 1,
        "default_is_good": "Neutral",
        "event_types": ["Slaughter"],
        "extraction_rule": "Count events where type = 'Slaughter' in the period. 'Home slaughter', 'Sale', and 'Offtake' are not accepted event types.",
    },
    {
        "code": "track_purchase_intake_events",
        "group": "Financial",
        "label": "Purchase / Intake Events",
        "description": "Tracks animal purchase/intake activity. Purchase data is stored on the animals table (was_purchases='Yes', purchase_date), not as events — the extractor counts purchased animals whose purchase_date falls within the configured period.",
        "indicator_name": "animal_count",
        "default_period_days": 30,
        "default_minimum_count": 1,
        "default_is_good": "Neutral",
        "event_types": [],
        "extraction_rule": "Count animals where was_purchases = 'Yes' and purchase_date >= period cutoff. 'Purchase', 'Intake', and 'Transfer in' are not accepted event types.",
    },
    # ------------------------------------------------------------------
    # Data Quality group
    # ------------------------------------------------------------------
    {
        "code": "track_untagged_animals_count",
        "group": "Data Quality",
        "label": "Untagged Animals",
        "description": "Counts active animals that are missing both e_id and v_id tags — a core data completeness signal.",
        "indicator_name": "animal_count",
        "default_period_days": None,
        "default_minimum_count": 0,
        "default_is_good": "No",
        "event_types": [],
        "extraction_rule": "Count active animals where both e_id IS NULL and v_id IS NULL in the animals table.",
    },
    {
        "code": "track_animals_without_recent_events",
        "group": "Data Quality",
        "label": "Active Animals Without Recent Events",
        "description": "Counts active animals that have no events recorded within the configured period — flags dormant records.",
        "indicator_name": "animal_count",
        "default_period_days": 30,
        "default_minimum_count": 0,
        "default_is_good": "No",
        "event_types": [],
        "extraction_rule": "Count active animals whose animal_id does not appear in any event within the period.",
    },
    # ------------------------------------------------------------------
    # Sync / Offline Ops group
    # ------------------------------------------------------------------
    {
        "code": "track_offline_sync_events",
        "group": "Sync & Offline Ops",
        "label": "Offline Sync Events",
        "description": "Tracks offline sync activity. NOTE: 'Offline sync' and 'Sync' are not accepted event types in the system — this KPI currently has no extractable data source and always returns 0.",
        "indicator_name": "event_count",
        "default_period_days": 7,
        "default_minimum_count": 0,
        "default_is_good": "Neutral",
        "event_types": [],
        "extraction_rule": "No 'Offline sync' or 'Sync' event type exists in the system. Always returns 0 until offline sync is recorded in the events table.",
    },
    {
        "code": "track_batch_operations",
        "group": "Sync & Offline Ops",
        "label": "Batch Operation Events",
        "description": "Tracks batch treatment and batch operation throughput as a proxy for bulk-operation discipline.",
        "indicator_name": "event_count",
        "default_period_days": 30,
        "default_minimum_count": 1,
        "default_is_good": "Yes",
        "event_types": ["Batch Treatment"],
        "extraction_rule": "Count events where type is 'Batch Treatment' in the period.",
    },
]


DEFAULT_POINT_WEIGHTS = {
    "track_abortion_events": 10,
    "track_disease_events": 10,
    "track_mortality_events": 10,
    "track_treatment_events": 8,
    "track_vaccination_events": 8,
    "track_rollcall_events": 6,
    "track_milk_production_events": 9,
    "track_calving_events": 8,
    "track_weighing_events": 5,
    "track_new_animal_events": 5,
    "track_minimum_event_of_animal_in_period": 7,
    "track_pregnancy_check_events": 7,
    "track_insemination_events": 7,
    "track_drying_off_events": 3,
    "track_offtake_events": 5,
    "track_purchase_intake_events": 4,
    "track_untagged_animals_count": 9,
    "track_animals_without_recent_events": 8,
    "track_offline_sync_events": 3,
    "track_batch_operations": 4,
}


def get_kpi_catalog() -> list[dict]:
    """Return a copy-safe KPI catalog for API/UI consumers."""
    catalog: list[dict] = []
    for item in KPI_CATALOG:
        row = dict(item)
        row.setdefault("default_point_weight", DEFAULT_POINT_WEIGHTS.get(row.get("code"), 5))
        catalog.append(row)
    return catalog
