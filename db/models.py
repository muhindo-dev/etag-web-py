"""ORM model for FarmMonitoringProfile.

This table stores the benchmark KPIs and thresholds for each farm
that U-LITS has explicitly enrolled for active monitoring.  Only farms
with a row in this table will be evaluated against performance targets.

Design rationale
----------------
The model mirrors two core registers in the underlying system:

    Animal Register  — ``animals`` table (registration, breed, sex, status …)
    Event Register   — ``events``  table (milking, calving, treatment, vaccination …)

Every configurable KPI maps back to one or more fields in those registers.
The Python analytics engine reads both registers and compares live numbers
against the thresholds stored here to produce per-farm health scores,
alerts, and intervention recommendations.

Columns are grouped into the following sections:
    1. Identity / enrollment        — which farm, who enrolled it
    2. Animal Register KPIs         — herd composition and lifecycle targets
    3. Milking / Production KPIs    — daily and rate-based milk benchmarks
    4. Event Activity KPIs          — event frequency and response-time targets
    5. Calving / Reproduction KPIs  — reproduction pipeline targets
    6. Health & Vaccination KPIs    — treatment and coverage benchmarks
    7. Finance KPIs                 — revenue, cost, and margin targets
    8. Data Quality KPIs            — completeness and sync timeliness targets
    9. Metadata                     — audit timestamps, notes
"""

from __future__ import annotations

from datetime import datetime, timezone
import uuid

from sqlalchemy import (
    Boolean,
    Column,
    Date,
    DateTime,
    Float,
    Integer,
    String,
    Text,
    UniqueConstraint,
)

from db.base import Base


def _utcnow() -> datetime:
    return datetime.now(timezone.utc).replace(tzinfo=None)


class FarmMonitoringProfile(Base):
    """Per-farm benchmark profile used by the monitoring engine.

    One row = one enrolled farm.  All numeric thresholds are nullable so
    operators can enable monitoring incrementally — only non-null KPIs will
    be evaluated during scoring.
    """

    __tablename__ = "farm_monitoring_profiles"
    __table_args__ = (
        UniqueConstraint("farm_id", name="uq_fmp_farm_id"),
    )

    # ------------------------------------------------------------------
    # 1. Identity / enrollment
    # ------------------------------------------------------------------
    id = Column(Integer, primary_key=True, autoincrement=True)

    farm_id = Column(
        Integer,
        nullable=False,
        index=True,
        comment="FK to farms.id — the farm being monitored.",
    )

    is_active = Column(
        Boolean,
        nullable=False,
        default=True,
        comment="When False the farm is suspended from active monitoring without losing config.",
    )

    tracking_start_date = Column(
        Date,
        nullable=True,
        comment="Date from which KPI tracking begins. Defaults to the profile creation date.",
    )

    enrolled_by = Column(
        Integer,
        nullable=True,
        comment="administrator_id of the user who enrolled this farm.",
    )

    # ------------------------------------------------------------------
    # 2. Animal Register KPIs
    # ------------------------------------------------------------------
    min_total_animals = Column(
        Integer,
        nullable=True,
        comment="Minimum expected number of active animals on the farm at any time.",
    )

    max_inactive_animals_pct = Column(
        Float,
        nullable=True,
        comment=(
            "Alert threshold: percentage of animals with status != active "
            "that triggers a warning (e.g. 20.0 = 20 %)."
        ),
    )

    max_days_since_animal_registered_without_event = Column(
        Integer,
        nullable=True,
        default=14,
        comment=(
            "How many days may pass after an animal is registered before it "
            "must have at least one event recorded.  Breach triggers an "
            "'animal with no events' alert."
        ),
    )

    expected_new_animals_per_month = Column(
        Integer,
        nullable=True,
        comment="Benchmark for expected new animal registrations per calendar month.",
    )

    max_untagged_animals_pct = Column(
        Float,
        nullable=True,
        comment="Maximum allowed % of animals missing both e_id and v_id tags.",
    )

    expected_male_to_female_ratio = Column(
        Float,
        nullable=True,
        comment=(
            "Target male:female ratio (e.g. 0.10 = 10 males per 100 females). "
            "Used in herd-composition alerts."
        ),
    )

    # ------------------------------------------------------------------
    # 3. Milking / Production KPIs
    # ------------------------------------------------------------------
    min_animals_milked_per_day = Column(
        Integer,
        nullable=True,
        comment="Minimum number of distinct animals that must have a milking event each day.",
    )

    min_milking_records_per_day = Column(
        Integer,
        nullable=True,
        default=5,
        comment=(
            "Minimum total milking event records expected per day across the farm. "
            "Falling below this triggers a 'low milking activity' alert."
        ),
    )

    min_milk_litres_per_animal_per_day = Column(
        Float,
        nullable=True,
        comment="Minimum expected litres of milk per milking animal per day.",
    )

    target_milk_litres_per_day = Column(
        Float,
        nullable=True,
        comment="Target (benchmark) total daily milk production for the whole farm in litres.",
    )

    milking_record_window_days = Column(
        Integer,
        nullable=True,
        default=7,
        comment=(
            "Rolling window (days) over which ``min_milking_records_per_day`` is evaluated. "
            "E.g. 7 means the daily average over the last 7 days is checked."
        ),
    )

    max_milking_gap_days = Column(
        Integer,
        nullable=True,
        default=3,
        comment=(
            "Maximum consecutive days with zero milking records before an alert fires. "
            "Catches broken data pipelines or farm inactivity."
        ),
    )

    # ------------------------------------------------------------------
    # 4. Event Activity KPIs  (Event Register)
    # ------------------------------------------------------------------
    min_events_per_animal_per_month = Column(
        Integer,
        nullable=True,
        comment="Minimum number of events (any type) expected per animal per calendar month.",
    )

    min_events_farm_per_day = Column(
        Integer,
        nullable=True,
        comment="Minimum total events of any type expected across the farm per day.",
    )

    max_event_gap_per_animal_days = Column(
        Integer,
        nullable=True,
        default=30,
        comment=(
            "Maximum days an active animal may go without any new event before "
            "it is flagged as 'dormant'."
        ),
    )

    expected_health_events_per_animal_per_quarter = Column(
        Integer,
        nullable=True,
        default=1,
        comment=(
            "Expected count of health-related events (disease, treatment, vaccination) "
            "per animal per quarter."
        ),
    )

    # ------------------------------------------------------------------
    # 5. Calving / Reproduction KPIs
    # ------------------------------------------------------------------
    expected_calvings_per_month = Column(
        Integer,
        nullable=True,
        comment="Benchmark number of calving events expected per calendar month.",
    )

    expected_calvings_per_week = Column(
        Integer,
        nullable=True,
        comment="Benchmark number of calving events expected per week (for intensive farms).",
    )

    expected_calvings_per_year = Column(
        Integer,
        nullable=True,
        comment="Annual calving target for strategic planning views.",
    )

    calving_registration_window_days = Column(
        Integer,
        nullable=True,
        default=3,
        comment=(
            "Maximum days between a calf being born and being registered in the system. "
            "Exceeding this window triggers a 'late calf registration' alert."
        ),
    )

    min_conception_rate_pct = Column(
        Float,
        nullable=True,
        comment=(
            "Minimum expected conception rate percentage "
            "(conceptions / total breeding attempts × 100)."
        ),
    )

    min_pregnancy_confirmation_within_days = Column(
        Integer,
        nullable=True,
        default=90,
        comment=(
            "Expected maximum days between a breeding event and a pregnancy-confirmation "
            "event being logged."
        ),
    )

    expected_lactation_cycles_per_cow_per_year = Column(
        Float,
        nullable=True,
        default=1.0,
        comment="Benchmark lactation cycles per breeding female per year (typically 1).",
    )

    # ------------------------------------------------------------------
    # 6. Health & Vaccination KPIs
    # ------------------------------------------------------------------
    min_vaccination_coverage_pct = Column(
        Float,
        nullable=True,
        default=80.0,
        comment=(
            "Minimum % of animals that must have an up-to-date vaccination record. "
            "Below this triggers a 'low vaccination coverage' alert."
        ),
    )

    max_sick_animals_pct = Column(
        Float,
        nullable=True,
        comment=(
            "Alert threshold: % of animals flagged as sick at one time "
            "(e.g. 10.0 = 10 %)."
        ),
    )

    max_treatment_resolution_days = Column(
        Integer,
        nullable=True,
        default=14,
        comment=(
            "Maximum days a sick animal may remain without a treatment/recovery event "
            "before escalating to a high-priority alert."
        ),
    )

    min_deworming_events_per_animal_per_year = Column(
        Integer,
        nullable=True,
        default=2,
        comment="Minimum expected deworming events per animal per year.",
    )

    # ------------------------------------------------------------------
    # 7. Finance KPIs
    # ------------------------------------------------------------------
    min_revenue_per_animal_per_month = Column(
        Float,
        nullable=True,
        comment="Minimum expected revenue contribution per animal per month (local currency).",
    )

    target_farm_monthly_revenue = Column(
        Float,
        nullable=True,
        comment="Monthly revenue target for the whole farm.",
    )

    max_cost_to_revenue_ratio = Column(
        Float,
        nullable=True,
        comment=(
            "Maximum acceptable cost-to-revenue ratio "
            "(e.g. 0.60 = costs must not exceed 60 % of revenue)."
        ),
    )

    min_slaughter_value_per_animal = Column(
        Float,
        nullable=True,
        comment="Minimum expected sale/slaughter value per animal.",
    )

    # ------------------------------------------------------------------
    # 8. Data Quality KPIs
    # ------------------------------------------------------------------
    max_sync_lag_hours = Column(
        Integer,
        nullable=True,
        default=48,
        comment=(
            "Maximum acceptable hours between a field event being recorded offline "
            "and it appearing in the server database.  Triggers a 'sync lag' alert."
        ),
    )

    min_data_completeness_pct = Column(
        Float,
        nullable=True,
        default=85.0,
        comment=(
            "Minimum acceptable data-completeness score for this farm's records "
            "(0–100). Below this triggers a 'poor data quality' warning."
        ),
    )

    max_duplicate_event_pct = Column(
        Float,
        nullable=True,
        default=2.0,
        comment="Maximum tolerated % of duplicate event records per rolling 30-day window.",
    )

    # ------------------------------------------------------------------
    # 9. Metadata
    # ------------------------------------------------------------------
    notes = Column(
        Text,
        nullable=True,
        comment="Free-text notes by the enrolling admin (monitoring scope, agreements, etc.).",
    )

    created_at = Column(
        DateTime,
        nullable=False,
        default=_utcnow,
        comment="UTC timestamp when this profile was first created.",
    )

    updated_at = Column(
        DateTime,
        nullable=False,
        default=_utcnow,
        onupdate=_utcnow,
        comment="UTC timestamp of the last update to this profile.",
    )

    def to_dict(self) -> dict:
        """Return a plain dict representation (suitable for JSON serialisation)."""
        return {c.key: getattr(self, c.key) for c in self.__mapper__.columns}

    def __repr__(self) -> str:
        return f"<FarmMonitoringProfile farm_id={self.farm_id} active={self.is_active}>"


class FarmMonitoringKpiSetting(Base):
    """Per-farm KPI configuration row for the monitoring engine.

    This normalized table replaces the old single-row-many-columns approach.
    Each farm can enable or disable each KPI independently and set its own
    period, threshold, and polarity semantics.
    """

    __tablename__ = "farm_monitoring_kpi_settings"
    __table_args__ = (
        UniqueConstraint("farm_id", "kpi_code", name="uq_fmks_farm_kpi"),
    )

    id = Column(Integer, primary_key=True, autoincrement=True)
    farm_id = Column(Integer, nullable=False, index=True)
    kpi_code = Column(String(120), nullable=False, index=True)
    kpi_group = Column(String(80), nullable=False, default="General")
    kpi_label = Column(String(255), nullable=False)
    description = Column(Text, nullable=True)

    is_enabled = Column(Boolean, nullable=False, default=False)
    indicator_name = Column(String(120), nullable=False, default="count")
    period_days = Column(Integer, nullable=True)
    minimum_count = Column(Integer, nullable=True)
    is_good = Column(
        String(16),
        nullable=False,
        default="Neutral",
        comment="Yes = more is good, No = more is bad, Neutral = informational only.",
    )
    point_weight = Column(
        Integer,
        nullable=False,
        default=5,
        comment="Relative KPI importance weight from 1..10 used in points scoring.",
    )

    event_types_csv = Column(
        Text,
        nullable=True,
        comment="Comma-separated canonical event types used by this KPI extractor.",
    )
    extraction_rule = Column(
        Text,
        nullable=True,
        comment="Human-readable extraction rule or implementation note for this KPI.",
    )
    notes = Column(Text, nullable=True)

    created_at = Column(DateTime, nullable=False, default=_utcnow)
    updated_at = Column(DateTime, nullable=False, default=_utcnow, onupdate=_utcnow)

    def to_dict(self) -> dict:
        return {c.key: getattr(self, c.key) for c in self.__mapper__.columns}


class FarmMonitoringIssueResolution(Base):
    """Resolution register for a specific KPI issue on a farm.

    A resolution can suppress new issue escalation for the same KPI until
    ``next_tracking_start_at``.
    """

    __tablename__ = "farm_monitoring_issue_resolutions"

    id = Column(Integer, primary_key=True, autoincrement=True)
    farm_id = Column(Integer, nullable=False, index=True)
    kpi_code = Column(String(120), nullable=False, index=True)
    snapshot_id = Column(Integer, nullable=True, index=True)
    alert_id = Column(Integer, nullable=True, index=True)

    issue_title = Column(String(255), nullable=True)
    issue_details = Column(Text, nullable=True)
    resolution_note = Column(Text, nullable=False)
    resolution_status = Column(String(32), nullable=False, default="resolved")
    resolved_by = Column(Integer, nullable=True)
    resolved_at = Column(DateTime, nullable=False, default=_utcnow)
    next_tracking_start_at = Column(DateTime, nullable=True, index=True)

    # Score override — when set, the snapshot engine uses these values instead of re-computing
    is_score_override = Column(Boolean, nullable=False, default=False, index=True)
    override_dq_points = Column(Integer, nullable=True)   # custom data-quality points
    override_kpi_points = Column(Integer, nullable=True)  # custom KPI points
    override_dq_status = Column(String(20), nullable=True)  # 'pass' | 'warning' | 'breach'
    override_kpi_status = Column(String(20), nullable=True)

    created_at = Column(DateTime, nullable=False, default=_utcnow)
    updated_at = Column(DateTime, nullable=False, default=_utcnow, onupdate=_utcnow)

    def to_dict(self) -> dict:
        return {c.key: getattr(self, c.key) for c in self.__mapper__.columns}


class FarmMonitoringRun(Base):
    """A single live-monitoring execution over one or more farms."""

    __tablename__ = "farm_monitoring_runs"

    id = Column(Integer, primary_key=True, autoincrement=True)
    run_uuid = Column(String(36), nullable=False, unique=True, default=lambda: str(uuid.uuid4()))
    run_mode = Column(String(24), nullable=False, default="manual")
    trigger_source = Column(String(32), nullable=False, default="api")
    target_scope = Column(String(16), nullable=False, default="active")

    total_farms = Column(Integer, nullable=False, default=0)
    farms_evaluated = Column(Integer, nullable=False, default=0)
    farms_healthy = Column(Integer, nullable=False, default=0)
    farms_warning = Column(Integer, nullable=False, default=0)
    farms_critical = Column(Integer, nullable=False, default=0)
    average_score = Column(Float, nullable=True)
    average_points = Column(Float, nullable=True)

    status = Column(String(20), nullable=False, default="running")
    error_text = Column(Text, nullable=True)

    started_at = Column(DateTime, nullable=False, default=_utcnow)
    completed_at = Column(DateTime, nullable=True)
    created_at = Column(DateTime, nullable=False, default=_utcnow)

    def to_dict(self) -> dict:
        return {c.key: getattr(self, c.key) for c in self.__mapper__.columns}


class FarmMonitoringSnapshot(Base):
    """Per-farm summary produced by a monitoring run."""

    __tablename__ = "farm_monitoring_snapshots"

    id = Column(Integer, primary_key=True, autoincrement=True)
    run_id = Column(Integer, nullable=False, index=True)
    farm_id = Column(Integer, nullable=False, index=True)
    farm_name = Column(String(255), nullable=True)

    overall_status = Column(String(20), nullable=False)
    score = Column(Float, nullable=False, default=0.0)
    breaches_count = Column(Integer, nullable=False, default=0)
    warnings_count = Column(Integer, nullable=False, default=0)
    kpis_checked = Column(Integer, nullable=False, default=0)
    total_data_quality_points = Column(Integer, nullable=False, default=0)
    total_kpi_points = Column(Integer, nullable=False, default=0)
    total_combined_points = Column(Integer, nullable=False, default=0)
    max_points_possible = Column(Integer, nullable=False, default=0)
    points_percent = Column(Float, nullable=False, default=0.0)

    raw_json = Column(Text, nullable=True)
    evaluated_at = Column(DateTime, nullable=False, default=_utcnow)
    created_at = Column(DateTime, nullable=False, default=_utcnow)

    def to_dict(self) -> dict:
        return {c.key: getattr(self, c.key) for c in self.__mapper__.columns}


class FarmMonitoringKpiResult(Base):
    """KPI-level outcome for a specific farm snapshot."""

    __tablename__ = "farm_monitoring_kpi_results"

    id = Column(Integer, primary_key=True, autoincrement=True)
    run_id = Column(Integer, nullable=False, index=True)
    snapshot_id = Column(Integer, nullable=False, index=True)
    farm_id = Column(Integer, nullable=False, index=True)

    kpi_name = Column(String(120), nullable=False, index=True)
    kpi_label = Column(String(255), nullable=False)
    status = Column(String(20), nullable=False, index=True)
    combined_status = Column(String(20), nullable=True, index=True)

    data_quality_status = Column(String(20), nullable=True, index=True)
    data_quality_message = Column(Text, nullable=True)
    data_quality_points = Column(Integer, nullable=True)

    kpi_status = Column(String(20), nullable=True, index=True)
    kpi_message = Column(Text, nullable=True)
    kpi_points = Column(Integer, nullable=True)

    point_weight = Column(Integer, nullable=False, default=5)
    combined_points = Column(Integer, nullable=True)

    threshold_text = Column(String(128), nullable=True)
    actual_text = Column(String(128), nullable=True)
    message = Column(Text, nullable=True)
    created_at = Column(DateTime, nullable=False, default=_utcnow)

    # Resolution link — set when a resolution override is applied
    is_resolved = Column(Boolean, nullable=False, default=False, index=True)
    resolution_id = Column(Integer, nullable=True, index=True)

    def to_dict(self) -> dict:
        return {c.key: getattr(self, c.key) for c in self.__mapper__.columns}


class FarmMonitoringAlert(Base):
    """Materialized alert emitted from KPI breaches/warnings."""

    __tablename__ = "farm_monitoring_alerts"

    id = Column(Integer, primary_key=True, autoincrement=True)
    run_id = Column(Integer, nullable=False, index=True)
    snapshot_id = Column(Integer, nullable=False, index=True)
    farm_id = Column(Integer, nullable=False, index=True)

    severity = Column(String(16), nullable=False, index=True)  # warning|critical
    alert_type = Column(String(80), nullable=False, default="kpi_breach")
    kpi_name = Column(String(120), nullable=True, index=True)
    title = Column(String(255), nullable=False)
    message = Column(Text, nullable=False)

    is_acknowledged = Column(Boolean, nullable=False, default=False, index=True)
    acknowledged_by = Column(Integer, nullable=True)
    acknowledged_at = Column(DateTime, nullable=True)
    created_at = Column(DateTime, nullable=False, default=_utcnow)

    def to_dict(self) -> dict:
        return {c.key: getattr(self, c.key) for c in self.__mapper__.columns}
