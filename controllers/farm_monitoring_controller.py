"""Farm Monitoring Profile controller.

Provides CRUD operations and live evaluation for U-LITS farm monitoring profiles.
Each profile stores per-farm benchmark KPIs; the evaluation engine pulls live data
from the ``animals`` and ``events`` tables (plus ``farms``) and compares it against
those benchmarks, producing a structured result with pass/warning/breach per KPI.

Public API
----------
    list_profiles()                    → list[dict]
    get_profile(farm_id)               → dict | None
    upsert_profile(data)               → dict
    deactivate_profile(farm_id)        → bool
    delete_profile(farm_id)            → bool
    evaluate_farm(farm_id)             → EvaluationResult (dict)
    evaluate_all()                     → list[EvaluationResult]
"""

from __future__ import annotations

import math
import json
from dataclasses import dataclass, field
from datetime import datetime, timezone, timedelta
from typing import Any, Optional

import pandas as pd

from config.db import get_session
from db.models import (
    FarmMonitoringAlert,
    FarmMonitoringKpiResult,
    FarmMonitoringProfile,
    FarmMonitoringRun,
    FarmMonitoringSnapshot,
)
from data_access.base import BaseExtractor


# ---------------------------------------------------------------------------
# Tiny read-only helpers (avoids importing heavy extractor classes)
# ---------------------------------------------------------------------------

def _query(sql: str, params: dict | None = None) -> pd.DataFrame:
    """Execute a raw SQL query and return a DataFrame."""

    class _Inline(BaseExtractor):
        table_name = ""

        def fetch(self, limit=None):  # noqa: D102
            return self._run_query(sql, params)

    return _Inline().fetch()


# ---------------------------------------------------------------------------
# Evaluation result dataclasses
# ---------------------------------------------------------------------------

@dataclass
class KpiResult:
    """Result for a single KPI check."""
    name: str
    """KPI identifier (snake_case, matches the model column name)."""
    label: str
    """Human-friendly label shown in the UI."""
    status: str  # "pass" | "warning" | "breach" | "skipped"
    """Outcome of the check."""
    threshold: Any
    """The benchmark value that was compared against."""
    actual: Any
    """The live value that was measured."""
    message: str
    """Short sentence explaining the result."""


@dataclass
class EvaluationResult:
    """Full evaluation report for one farm."""
    farm_id: int
    farm_name: str
    evaluated_at: str  # ISO-8601 UTC
    overall_status: str  # "healthy" | "warning" | "critical" | "no_data"
    score: float  # 0–100 composite score
    kpis: list[KpiResult] = field(default_factory=list)
    breaches: list[str] = field(default_factory=list)
    warnings: list[str] = field(default_factory=list)
    errors: list[str] = field(default_factory=list)

    def to_dict(self) -> dict:
        return {
            "farm_id": self.farm_id,
            "farm_name": self.farm_name,
            "evaluated_at": self.evaluated_at,
            "overall_status": self.overall_status,
            "score": self.score,
            "breaches": self.breaches,
            "warnings": self.warnings,
            "kpis": [
                {
                    "name": k.name,
                    "label": k.label,
                    "status": k.status,
                    "threshold": k.threshold,
                    "actual": k.actual,
                    "message": k.message,
                }
                for k in self.kpis
            ],
            "errors": self.errors,
        }


# ---------------------------------------------------------------------------
# CRUD helpers
# ---------------------------------------------------------------------------

def _profile_to_dict(profile: FarmMonitoringProfile) -> dict:
    return profile.to_dict()


def list_profiles(active_only: bool = True) -> list[dict]:
    """Return all monitoring profiles, optionally filtering to active ones."""
    with get_session() as session:
        q = session.query(FarmMonitoringProfile)
        if active_only:
            q = q.filter(FarmMonitoringProfile.is_active.is_(True))
        return [_profile_to_dict(p) for p in q.order_by(FarmMonitoringProfile.farm_id).all()]


def get_profile(farm_id: int) -> Optional[dict]:
    """Return the monitoring profile for a specific farm, or None if not found."""
    with get_session() as session:
        profile = (
            session.query(FarmMonitoringProfile)
            .filter(FarmMonitoringProfile.farm_id == farm_id)
            .first()
        )
        return _profile_to_dict(profile) if profile else None


def upsert_profile(data: dict) -> dict:
    """Create or update the monitoring profile for a farm.

    ``data`` must include ``farm_id``.  All other fields are optional; only
    keys present in ``data`` will be written (None explicitly clears a field).

    Returns the updated profile as a dict.
    """
    farm_id = data.get("farm_id")
    if not farm_id:
        raise ValueError("farm_id is required")

    # Build a whitelist of valid column names from the ORM model
    valid_columns = {c.key for c in FarmMonitoringProfile.__mapper__.columns} - {
        "id",
        "created_at",
        "updated_at",
    }

    with get_session() as session:
        profile = (
            session.query(FarmMonitoringProfile)
            .filter(FarmMonitoringProfile.farm_id == farm_id)
            .first()
        )

        if profile is None:
            profile = FarmMonitoringProfile(farm_id=farm_id)
            session.add(profile)

        for key, value in data.items():
            if key in valid_columns:
                setattr(profile, key, value)

        profile.updated_at = datetime.now(timezone.utc).replace(tzinfo=None)
        session.flush()
        result = _profile_to_dict(profile)
        session.commit()
        session.refresh(profile)
        result = _profile_to_dict(profile)
    return result


def deactivate_profile(farm_id: int) -> bool:
    """Soft-delete: mark the farm's profile as inactive without removing data.

    Returns True if a profile was found and updated, False otherwise.
    """
    with get_session() as session:
        profile = (
            session.query(FarmMonitoringProfile)
            .filter(FarmMonitoringProfile.farm_id == farm_id)
            .first()
        )
        if profile is None:
            return False
        profile.is_active = False
        profile.updated_at = datetime.now(timezone.utc).replace(tzinfo=None)
        session.commit()
    return True




def delete_profile(farm_id: int) -> bool:
    """Hard-delete the monitoring profile for a farm.

    Returns True if a row was deleted, False if no profile existed.
    """
    with get_session() as session:
        profile = (
            session.query(FarmMonitoringProfile)
            .filter(FarmMonitoringProfile.farm_id == farm_id)
            .first()
        )
        if profile is None:
            return False
        session.delete(profile)
        session.commit()
    return True


# ---------------------------------------------------------------------------
# Evaluation engine
# ---------------------------------------------------------------------------

def _safe_pct(numerator: float, denominator: float) -> float:
    """Return numerator/denominator * 100, or 0.0 if denominator is zero."""
    if not denominator:
        return 0.0
    return round((numerator / denominator) * 100, 2)


def _kpi(
    name: str,
    label: str,
    threshold: Any,
    actual: Any,
    direction: str = "min",  # "min" (actual >= threshold = pass) or "max" (actual <= threshold = pass)
    warn_pct: float = 0.15,  # 15 % grace band triggers warning instead of breach
) -> KpiResult:
    """Build a KpiResult by comparing actual vs threshold.

    direction="min" → lower is worse (e.g. min milk litres)
    direction="max" → higher is worse (e.g. max sick animals %)
    """
    if threshold is None or actual is None or (isinstance(actual, float) and math.isnan(actual)):
        return KpiResult(
            name=name, label=label, status="skipped",
            threshold=threshold, actual=actual,
            message="Not enough data or threshold not configured.",
        )

    if direction == "min":
        if actual >= threshold:
            status = "pass"
            msg = f"{actual} meets minimum threshold of {threshold}."
        else:
            gap = threshold - actual
            grace = threshold * warn_pct
            status = "warning" if gap <= grace else "breach"
            msg = f"{actual} is below minimum threshold of {threshold} (gap: {gap:.2f})."
    else:  # max
        if actual <= threshold:
            status = "pass"
            msg = f"{actual} is within maximum threshold of {threshold}."
        else:
            excess = actual - threshold
            grace = threshold * warn_pct
            status = "warning" if excess <= grace else "breach"
            msg = f"{actual} exceeds maximum threshold of {threshold} (excess: {excess:.2f})."

    return KpiResult(
        name=name, label=label, status=status,
        threshold=threshold, actual=actual, message=msg,
    )


def evaluate_farm(farm_id: int) -> EvaluationResult:
    """Run live evaluation of a farm against its stored monitoring benchmarks.

    The function pulls current data from the ``animals`` and ``events`` tables
    for the given farm, computes the live metrics, then compares each metric
    against the profile thresholds to produce a scored ``EvaluationResult``.
    """
    now_utc = datetime.now(timezone.utc)
    iso_now = now_utc.isoformat(timespec="seconds")

    # 1. Load profile
    profile_dict = get_profile(farm_id)
    if profile_dict is None:
        return EvaluationResult(
            farm_id=farm_id,
            farm_name=str(farm_id),
            evaluated_at=iso_now,
            overall_status="no_data",
            score=0.0,
            errors=[f"No monitoring profile found for farm_id={farm_id}."],
        )

    # 2. Load farm name
    farm_row = _query(
        "SELECT id, name AS farm_name FROM farms WHERE id = :fid LIMIT 1",
        {"fid": farm_id},
    )
    farm_name = farm_row.iloc[0]["farm_name"] if not farm_row.empty else str(farm_id)

    # 3. Load animals for this farm
    animals_df = _query(
        """
        SELECT id, status, sex, dob, e_id, v_id, created_at
        FROM animals
        WHERE farm_id = :fid
        """,
        {"fid": farm_id},
    )

    # 4. Load events for this farm (last 90 days for performance)
    # String versions for SQL params; Timestamp versions for pandas comparisons.
    cutoff_90 = (now_utc - timedelta(days=90)).strftime("%Y-%m-%d %H:%M:%S")
    cutoff_30 = (now_utc - timedelta(days=30)).strftime("%Y-%m-%d %H:%M:%S")
    cutoff_7 = (now_utc - timedelta(days=7)).strftime("%Y-%m-%d %H:%M:%S")
    cutoff_14 = (now_utc - timedelta(days=14)).strftime("%Y-%m-%d %H:%M:%S")

    ts_cutoff_90 = pd.Timestamp(now_utc - timedelta(days=90)).replace(tzinfo=None)
    ts_cutoff_30 = pd.Timestamp(now_utc - timedelta(days=30)).replace(tzinfo=None)
    ts_cutoff_7  = pd.Timestamp(now_utc - timedelta(days=7)).replace(tzinfo=None)
    ts_cutoff_14 = pd.Timestamp(now_utc - timedelta(days=14)).replace(tzinfo=None)

    events_df = _query(
        """
        SELECT id, animal_id, type, status, milk, weight, vaccine_id, created_at
        FROM events
        WHERE farm_id = :fid
          AND created_at >= :cutoff
        ORDER BY created_at DESC
        """,
        {"fid": farm_id, "cutoff": cutoff_90},
    )

    # Parse datetime columns once so all pandas comparisons are type-safe.
    if not events_df.empty and "created_at" in events_df.columns:
        events_df["created_at"] = pd.to_datetime(events_df["created_at"], errors="coerce")
    if not animals_df.empty and "created_at" in animals_df.columns:
        animals_df["created_at"] = pd.to_datetime(animals_df["created_at"], errors="coerce")

    kpis: list[KpiResult] = []

    # ------------------------------------------------------------------
    # Section A: Animal Register KPIs
    # ------------------------------------------------------------------
    total_animals = len(animals_df)
    active_animals = int((animals_df["status"] == "active").sum()) if total_animals else 0
    inactive_animals = total_animals - active_animals
    inactive_pct = _safe_pct(inactive_animals, total_animals)

    kpis.append(_kpi(
        "min_total_animals", "Minimum Total Animals",
        profile_dict.get("min_total_animals"), total_animals, "min",
    ))

    kpis.append(_kpi(
        "max_inactive_animals_pct", "Max Inactive Animals %",
        profile_dict.get("max_inactive_animals_pct"), inactive_pct, "max",
    ))

    # Animals registered in the last 30 days
    if not animals_df.empty and "created_at" in animals_df.columns:
        new_animals_30d = int((animals_df["created_at"] >= ts_cutoff_30).sum())
    else:
        new_animals_30d = 0

    kpis.append(_kpi(
        "expected_new_animals_per_month", "New Animal Registrations / Month",
        profile_dict.get("expected_new_animals_per_month"), new_animals_30d, "min",
    ))

    # Untagged animals (missing both e_id and v_id)
    if not animals_df.empty:
        untagged = int(
            (animals_df["e_id"].isna() & animals_df["v_id"].isna()).sum()
        )
    else:
        untagged = 0
    untagged_pct = _safe_pct(untagged, total_animals)

    kpis.append(_kpi(
        "max_untagged_animals_pct", "Max Untagged Animals %",
        profile_dict.get("max_untagged_animals_pct"), untagged_pct, "max",
    ))

    # Animals with no events since registration (within configured window)
    gap_days = profile_dict.get("max_days_since_animal_registered_without_event") or 14
    if not animals_df.empty and not events_df.empty:
        animals_with_events = set(events_df["animal_id"].dropna().astype(int).tolist())
        ts_cutoff_reg = pd.Timestamp(now_utc - timedelta(days=gap_days)).replace(tzinfo=None)
        old_enough = animals_df[animals_df["created_at"] <= ts_cutoff_reg]
        no_event_count = int(
            old_enough["id"].apply(lambda x: x not in animals_with_events).sum()
        )
    else:
        no_event_count = 0

    kpis.append(_kpi(
        "max_days_since_animal_registered_without_event",
        "Animals w/o Event (registered >{} days ago)".format(gap_days),
        0,  # threshold = 0 breaches allowed
        no_event_count,
        "max",
    ))

    # ------------------------------------------------------------------
    # Section B: Milking / Production KPIs
    # ------------------------------------------------------------------
    milking_events = events_df[events_df["type"] == "milking"] if not events_df.empty else pd.DataFrame()

    # Daily milking records over the last 7-day window
    window = profile_dict.get("milking_record_window_days") or 7
    milking_events_7d = milking_events[
        milking_events["created_at"] >= ts_cutoff_7
    ] if not milking_events.empty else pd.DataFrame()

    daily_milking_avg = round(len(milking_events_7d) / window, 2) if window else 0.0

    kpis.append(_kpi(
        "min_milking_records_per_day", "Avg Daily Milking Records ({}d window)".format(window),
        profile_dict.get("min_milking_records_per_day"), daily_milking_avg, "min",
    ))

    # Distinct animals milked per day (7-day average)
    if not milking_events_7d.empty and "created_at" in milking_events_7d.columns:
        milking_events_7d = milking_events_7d.copy()
        milking_events_7d["day"] = pd.to_datetime(milking_events_7d["created_at"]).dt.date
        animals_per_day = milking_events_7d.groupby("day")["animal_id"].nunique()
        avg_animals_milked = round(animals_per_day.mean(), 2) if not animals_per_day.empty else 0.0
    else:
        avg_animals_milked = 0.0

    kpis.append(_kpi(
        "min_animals_milked_per_day", "Avg Animals Milked / Day",
        profile_dict.get("min_animals_milked_per_day"), avg_animals_milked, "min",
    ))

    # Average milk litres per animal per milking event (7d)
    if not milking_events_7d.empty and "milk" in milking_events_7d.columns:
        valid_milk = pd.to_numeric(milking_events_7d["milk"], errors="coerce").dropna()
        avg_milk_per_event = round(valid_milk.mean(), 2) if not valid_milk.empty else 0.0
    else:
        avg_milk_per_event = 0.0

    kpis.append(_kpi(
        "min_milk_litres_per_animal_per_day", "Avg Milk Litres / Animal / Event",
        profile_dict.get("min_milk_litres_per_animal_per_day"), avg_milk_per_event, "min",
    ))

    # Milking gap: consecutive days with zero milking activity (last 14d)
    milking_14d = milking_events[
        milking_events["created_at"] >= ts_cutoff_14
    ] if not milking_events.empty else pd.DataFrame()

    if not milking_14d.empty:
        milking_14d = milking_14d.copy()
        milking_14d["day"] = pd.to_datetime(milking_14d["created_at"]).dt.date
        days_with_milking = set(milking_14d["day"].unique())
        date_range = {
            (now_utc - timedelta(days=i)).date()
            for i in range(1, 15)
        }
        consecutive_gap = 0
        for d in sorted(date_range, reverse=True):
            if d not in days_with_milking:
                consecutive_gap += 1
            else:
                break
    else:
        consecutive_gap = 14

    kpis.append(_kpi(
        "max_milking_gap_days", "Max Consecutive Days Without Milking",
        profile_dict.get("max_milking_gap_days"), consecutive_gap, "max",
    ))

    # ------------------------------------------------------------------
    # Section C: Event Activity KPIs
    # ------------------------------------------------------------------
    events_30d = events_df[
        events_df["created_at"] >= ts_cutoff_30
    ] if not events_df.empty else pd.DataFrame()

    # Events per animal per month (last 30 days)
    if not events_30d.empty and active_animals > 0:
        events_per_animal_30d = round(len(events_30d) / active_animals, 2)
    else:
        events_per_animal_30d = 0.0

    kpis.append(_kpi(
        "min_events_per_animal_per_month", "Events / Active Animal / Month",
        profile_dict.get("min_events_per_animal_per_month"), events_per_animal_30d, "min",
    ))

    # ------------------------------------------------------------------
    # Section D: Calving / Reproduction KPIs
    # ------------------------------------------------------------------
    calving_events_30d = events_30d[
        events_30d["type"].isin(["calving", "birth"])
    ] if not events_30d.empty else pd.DataFrame()
    calvings_this_month = len(calving_events_30d)

    kpis.append(_kpi(
        "expected_calvings_per_month", "Calvings This Month",
        profile_dict.get("expected_calvings_per_month"), calvings_this_month, "min",
    ))

    # ------------------------------------------------------------------
    # Section E: Health & Vaccination KPIs
    # ------------------------------------------------------------------
    vacc_events = events_df[
        events_df["vaccine_id"].notna()
    ] if not events_df.empty else pd.DataFrame()
    vaccinated_animals = vacc_events["animal_id"].nunique() if not vacc_events.empty else 0
    vacc_coverage_pct = _safe_pct(vaccinated_animals, active_animals)

    kpis.append(_kpi(
        "min_vaccination_coverage_pct", "Vaccination Coverage % (90-day window)",
        profile_dict.get("min_vaccination_coverage_pct"), vacc_coverage_pct, "min",
    ))

    # ------------------------------------------------------------------
    # Scoring
    # ------------------------------------------------------------------
    checked = [k for k in kpis if k.status != "skipped"]
    breach_count = sum(1 for k in checked if k.status == "breach")
    warning_count = sum(1 for k in checked if k.status == "warning")
    pass_count = sum(1 for k in checked if k.status == "pass")

    if checked:
        score = round((pass_count + warning_count * 0.5) / len(checked) * 100, 1)
    else:
        score = 0.0

    if breach_count >= 3 or score < 40:
        overall_status = "critical"
    elif breach_count > 0 or warning_count >= 3:
        overall_status = "warning"
    elif not checked:
        overall_status = "no_data"
    else:
        overall_status = "healthy"

    return EvaluationResult(
        farm_id=farm_id,
        farm_name=str(farm_name),
        evaluated_at=iso_now,
        overall_status=overall_status,
        score=score,
        kpis=kpis,
        breaches=[k.message for k in kpis if k.status == "breach"],
        warnings=[k.message for k in kpis if k.status == "warning"],
    )


def evaluate_all() -> list[dict]:
    """Evaluate all active monitored farms and return a list of result dicts."""
    profiles = list_profiles(active_only=True)
    results = []
    for profile in profiles:
        try:
            result = evaluate_farm(profile["farm_id"])
        except Exception as exc:
            result = EvaluationResult(
                farm_id=profile["farm_id"],
                farm_name=str(profile["farm_id"]),
                evaluated_at=datetime.now(timezone.utc).isoformat(timespec="seconds"),
                overall_status="no_data",
                score=0.0,
                errors=[str(exc)],
            )
        results.append(result.to_dict())
    return results


def _serialize_datetime_fields(data: dict) -> dict:
    """Convert datetime values to ISO-8601 strings for JSON responses."""
    converted: dict[str, Any] = {}
    for key, value in data.items():
        if isinstance(value, datetime):
            converted[key] = value.isoformat(timespec="seconds")
        else:
            converted[key] = value
    return converted


def _run_error_result(farm_id: int, exc: Exception) -> EvaluationResult:
    return EvaluationResult(
        farm_id=farm_id,
        farm_name=str(farm_id),
        evaluated_at=datetime.now(timezone.utc).isoformat(timespec="seconds"),
        overall_status="no_data",
        score=0.0,
        errors=[str(exc)],
    )


def run_live_monitoring(
    farm_ids: Optional[list[int]] = None,
    run_mode: str = "manual",
    trigger_source: str = "api",
) -> dict:
    """Execute and persist a monitoring run for active or selected farms.

    This is the central orchestration point that powers a live-monitoring UI:
    it evaluates farms, writes run/snapshot/KPI/alert history, and returns
    a run summary with per-farm status.
    """
    requested_ids: list[int] = []
    for fid in (farm_ids or []):
        text = str(fid).strip()
        if not text:
            continue
        try:
            requested_ids.append(int(text))
        except (TypeError, ValueError):
            continue

    with get_session() as session:
        profile_query = session.query(FarmMonitoringProfile).filter(
            FarmMonitoringProfile.is_active.is_(True)
        )
        if requested_ids:
            profiles = profile_query.filter(FarmMonitoringProfile.farm_id.in_(requested_ids)).all()
            target_scope = "selected"
        else:
            profiles = profile_query.all()
            target_scope = "active"

        run = FarmMonitoringRun(
            run_mode=run_mode,
            trigger_source=trigger_source,
            target_scope=target_scope,
            status="running",
            started_at=datetime.now(timezone.utc).replace(tzinfo=None),
            total_farms=len(profiles),
        )
        session.add(run)
        session.flush()

        results: list[EvaluationResult] = []
        for profile in profiles:
            try:
                result = evaluate_farm(profile.farm_id)
            except Exception as exc:
                result = _run_error_result(profile.farm_id, exc)
            results.append(result)

        healthy = sum(1 for r in results if r.overall_status == "healthy")
        warning = sum(1 for r in results if r.overall_status == "warning")
        critical = sum(1 for r in results if r.overall_status == "critical")
        evaluated_count = len(results)
        average_score = round(sum(r.score for r in results) / evaluated_count, 2) if evaluated_count else 0.0

        run.farms_evaluated = evaluated_count
        run.farms_healthy = healthy
        run.farms_warning = warning
        run.farms_critical = critical
        run.average_score = average_score
        run.completed_at = datetime.now(timezone.utc).replace(tzinfo=None)
        run.status = "completed"

        for res in results:
            result_dict = res.to_dict()
            checked_kpis = [k for k in res.kpis if k.status != "skipped"]
            snapshot = FarmMonitoringSnapshot(
                run_id=run.id,
                farm_id=res.farm_id,
                farm_name=res.farm_name,
                overall_status=res.overall_status,
                score=res.score,
                breaches_count=len(res.breaches),
                warnings_count=len(res.warnings),
                kpis_checked=len(checked_kpis),
                evaluated_at=datetime.now(timezone.utc).replace(tzinfo=None),
                raw_json=json.dumps(result_dict, default=str),
            )
            session.add(snapshot)
            session.flush()

            for k in res.kpis:
                kpi_row = FarmMonitoringKpiResult(
                    run_id=run.id,
                    snapshot_id=snapshot.id,
                    farm_id=res.farm_id,
                    kpi_name=k.name,
                    kpi_label=k.label,
                    status=k.status,
                    threshold_text=None if k.threshold is None else str(k.threshold),
                    actual_text=None if k.actual is None else str(k.actual),
                    message=k.message,
                )
                session.add(kpi_row)

                if k.status in {"warning", "breach"}:
                    severity = "critical" if k.status == "breach" else "warning"
                    alert = FarmMonitoringAlert(
                        run_id=run.id,
                        snapshot_id=snapshot.id,
                        farm_id=res.farm_id,
                        severity=severity,
                        alert_type="kpi_breach",
                        kpi_name=k.name,
                        title=f"{res.farm_name} - {k.label}",
                        message=k.message,
                    )
                    session.add(alert)

        session.commit()
        session.refresh(run)

        return {
            "run": _serialize_datetime_fields(run.to_dict()),
            "results": [r.to_dict() for r in results],
            "summary": {
                "total_farms": len(profiles),
                "evaluated": evaluated_count,
                "healthy": healthy,
                "warning": warning,
                "critical": critical,
                "average_score": average_score,
            },
        }


def get_latest_live_run() -> Optional[dict]:
    """Return the newest completed monitoring run."""
    with get_session() as session:
        run = (
            session.query(FarmMonitoringRun)
            .order_by(FarmMonitoringRun.id.desc())
            .first()
        )
        if run is None:
            return None
        return _serialize_datetime_fields(run.to_dict())


def get_live_overview(limit_runs: int = 10) -> dict:
    """Overview payload for live dashboard cards and farm switching dropdown."""
    with get_session() as session:
        runs = (
            session.query(FarmMonitoringRun)
            .order_by(FarmMonitoringRun.id.desc())
            .limit(max(1, min(limit_runs, 100)))
            .all()
        )
        latest_run = runs[0] if runs else None

        active_profiles = (
            session.query(FarmMonitoringProfile)
            .filter(FarmMonitoringProfile.is_active.is_(True))
            .order_by(FarmMonitoringProfile.farm_id.asc())
            .all()
        )

        latest_snapshots = []
        if latest_run is not None:
            latest_snapshots = (
                session.query(FarmMonitoringSnapshot)
                .filter(FarmMonitoringSnapshot.run_id == latest_run.id)
                .order_by(FarmMonitoringSnapshot.score.asc())
                .all()
            )

        open_alerts = (
            session.query(FarmMonitoringAlert)
            .filter(FarmMonitoringAlert.is_acknowledged.is_(False))
            .count()
        )

        return {
            "latest_run": _serialize_datetime_fields(latest_run.to_dict()) if latest_run else None,
            "recent_runs": [_serialize_datetime_fields(r.to_dict()) for r in runs],
            "active_farms": [
                {
                    "farm_id": p.farm_id,
                    "is_active": p.is_active,
                    "updated_at": p.updated_at.isoformat(timespec="seconds") if p.updated_at else None,
                }
                for p in active_profiles
            ],
            "latest_snapshots": [_serialize_datetime_fields(s.to_dict()) for s in latest_snapshots],
            "open_alerts": open_alerts,
        }


def get_latest_farm_snapshot(farm_id: int) -> Optional[dict]:
    """Return the latest persisted snapshot for a specific farm."""
    with get_session() as session:
        snapshot = (
            session.query(FarmMonitoringSnapshot)
            .filter(FarmMonitoringSnapshot.farm_id == farm_id)
            .order_by(FarmMonitoringSnapshot.id.desc())
            .first()
        )
        if snapshot is None:
            return None

        kpis = (
            session.query(FarmMonitoringKpiResult)
            .filter(FarmMonitoringKpiResult.snapshot_id == snapshot.id)
            .order_by(FarmMonitoringKpiResult.id.asc())
            .all()
        )

        alerts = (
            session.query(FarmMonitoringAlert)
            .filter(FarmMonitoringAlert.snapshot_id == snapshot.id)
            .order_by(FarmMonitoringAlert.id.desc())
            .all()
        )

        payload = _serialize_datetime_fields(snapshot.to_dict())
        payload["kpis"] = [_serialize_datetime_fields(k.to_dict()) for k in kpis]
        payload["alerts"] = [_serialize_datetime_fields(a.to_dict()) for a in alerts]
        return payload


def get_farm_timeline(farm_id: int, limit: int = 30) -> list[dict]:
    """Return latest timeline entries for a farm to support farm switching views."""
    with get_session() as session:
        rows = (
            session.query(FarmMonitoringSnapshot)
            .filter(FarmMonitoringSnapshot.farm_id == farm_id)
            .order_by(FarmMonitoringSnapshot.id.desc())
            .limit(max(1, min(limit, 200)))
            .all()
        )
        return [_serialize_datetime_fields(r.to_dict()) for r in rows]


def list_alerts(
    farm_id: Optional[int] = None,
    active_only: bool = True,
    limit: int = 100,
) -> list[dict]:
    """List monitoring alerts, optionally scoped by farm."""
    with get_session() as session:
        query = session.query(FarmMonitoringAlert)
        if farm_id is not None:
            query = query.filter(FarmMonitoringAlert.farm_id == farm_id)
        if active_only:
            query = query.filter(FarmMonitoringAlert.is_acknowledged.is_(False))

        rows = (
            query.order_by(FarmMonitoringAlert.id.desc())
            .limit(max(1, min(limit, 500)))
            .all()
        )
        return [_serialize_datetime_fields(r.to_dict()) for r in rows]


def acknowledge_alert(alert_id: int, acknowledged_by: Optional[int] = None) -> Optional[dict]:
    """Mark an alert as acknowledged."""
    with get_session() as session:
        row = (
            session.query(FarmMonitoringAlert)
            .filter(FarmMonitoringAlert.id == alert_id)
            .first()
        )
        if row is None:
            return None

        row.is_acknowledged = True
        row.acknowledged_by = acknowledged_by
        row.acknowledged_at = datetime.now(timezone.utc).replace(tzinfo=None)
        session.commit()
        session.refresh(row)
        return _serialize_datetime_fields(row.to_dict())
