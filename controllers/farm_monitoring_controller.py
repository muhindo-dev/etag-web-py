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
    FarmMonitoringIssueResolution,
    FarmMonitoringKpiResult,
    FarmMonitoringKpiSetting,
    FarmMonitoringProfile,
    FarmMonitoringRun,
    FarmMonitoringSnapshot,
)
from controllers.farm_monitoring_kpis import get_kpi_catalog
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


def _kpi_setting_to_dict(row: FarmMonitoringKpiSetting) -> dict:
    return row.to_dict()


def list_kpi_catalog() -> list[dict]:
    """Return the canonical monitoring KPI catalog for UI/forms/docs."""
    return get_kpi_catalog()


def _catalog_map() -> dict[str, dict]:
    return {item["code"]: item for item in list_kpi_catalog()}


def _build_kpi_settings_view(session, farm_id: int) -> list[dict]:
    """Return all KPI definitions merged with stored settings for a farm."""
    catalog = list_kpi_catalog()
    stored_rows = (
        session.query(FarmMonitoringKpiSetting)
        .filter(FarmMonitoringKpiSetting.farm_id == farm_id)
        .order_by(FarmMonitoringKpiSetting.kpi_group.asc(), FarmMonitoringKpiSetting.kpi_label.asc())
        .all()
    )
    stored_by_code = {row.kpi_code: row for row in stored_rows}

    merged: list[dict] = []
    for item in catalog:
      row = stored_by_code.get(item["code"])
      if row is None:
          merged.append({
              "farm_id": farm_id,
              "kpi_code": item["code"],
              "kpi_group": item["group"],
              "kpi_label": item["label"],
              "description": item["description"],
              "indicator_name": item["indicator_name"],
              "period_days": item["default_period_days"],
              "minimum_count": item["default_minimum_count"],
              "is_good": item["default_is_good"],
              "is_enabled": False,
              "event_types_csv": ", ".join(item.get("event_types") or []),
              "extraction_rule": item.get("extraction_rule"),
              "notes": None,
          })
      else:
          merged.append(_kpi_setting_to_dict(row))
    return merged


def _build_profile_payload(session, profile: FarmMonitoringProfile) -> dict:
    payload = _profile_to_dict(profile)
    kpi_settings = _build_kpi_settings_view(session, profile.farm_id)
    payload["kpi_settings"] = kpi_settings
    payload["enabled_kpis_count"] = sum(1 for row in kpi_settings if row.get("is_enabled"))
    payload["total_kpis_count"] = len(kpi_settings)
    return payload


def list_profiles(active_only: bool = True) -> list[dict]:
    """Return all monitoring profiles, optionally filtering to active ones."""
    with get_session() as session:
        q = session.query(FarmMonitoringProfile)
        if active_only:
            q = q.filter(FarmMonitoringProfile.is_active.is_(True))
        rows = q.order_by(FarmMonitoringProfile.farm_id).all()
        return [_build_profile_payload(session, p) for p in rows]


def get_profile(farm_id: int) -> Optional[dict]:
    """Return the monitoring profile for a specific farm, or None if not found."""
    with get_session() as session:
        profile = (
            session.query(FarmMonitoringProfile)
            .filter(FarmMonitoringProfile.farm_id == farm_id)
            .first()
        )
        return _build_profile_payload(session, profile) if profile else None


def _sync_kpi_settings(session, farm_id: int, settings_payload: list[dict]) -> None:
    catalog = _catalog_map()
    existing_rows = (
        session.query(FarmMonitoringKpiSetting)
        .filter(FarmMonitoringKpiSetting.farm_id == farm_id)
        .all()
    )
    existing_by_code = {row.kpi_code: row for row in existing_rows}
    seen_codes: set[str] = set()

    valid_columns = {c.key for c in FarmMonitoringKpiSetting.__mapper__.columns} - {
        "id",
        "created_at",
        "updated_at",
    }

    for raw in settings_payload:
        code = str(raw.get("kpi_code") or "").strip()
        if not code or code not in catalog:
            continue
        meta = catalog[code]
        seen_codes.add(code)
        row = existing_by_code.get(code)
        if row is None:
            row = FarmMonitoringKpiSetting(farm_id=farm_id, kpi_code=code)
            session.add(row)

        normalized = dict(raw)
        normalized["farm_id"] = farm_id
        normalized.setdefault("kpi_group", meta["group"])
        normalized.setdefault("kpi_label", meta["label"])
        normalized.setdefault("description", meta["description"])
        normalized.setdefault("indicator_name", meta["indicator_name"])
        normalized.setdefault("event_types_csv", ", ".join(meta.get("event_types") or []))
        normalized.setdefault("extraction_rule", meta.get("extraction_rule"))
        normalized.setdefault("is_good", meta["default_is_good"])

        for key, value in normalized.items():
            if key in valid_columns:
                setattr(row, key, value)

    for code, row in existing_by_code.items():
        if code not in seen_codes:
            session.delete(row)


def upsert_profile(data: dict) -> dict:
    """Create or update the monitoring profile for a farm.

    ``data`` must include ``farm_id``.  All other fields are optional; only
    keys present in ``data`` will be written (None explicitly clears a field).

    Returns the updated profile as a dict.
    """
    farm_id = data.get("farm_id")
    if not farm_id:
        raise ValueError("farm_id is required")

    kpi_settings = data.get("kpi_settings")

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

        if isinstance(kpi_settings, list):
            _sync_kpi_settings(session, int(farm_id), kpi_settings)

        profile.updated_at = datetime.now(timezone.utc).replace(tzinfo=None)
        session.flush()
        session.commit()
        session.refresh(profile)
        result = _build_profile_payload(session, profile)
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


def list_issue_resolutions(farm_id: Optional[int] = None, limit: int = 100) -> list[dict]:
    """List KPI issue resolutions, optionally scoped to a farm."""
    with get_session() as session:
        query = session.query(FarmMonitoringIssueResolution)
        if farm_id is not None:
            query = query.filter(FarmMonitoringIssueResolution.farm_id == farm_id)

        rows = (
            query.order_by(FarmMonitoringIssueResolution.id.desc())
            .limit(max(1, min(limit, 500)))
            .all()
        )
        return [_serialize_datetime_fields(r.to_dict()) for r in rows]


def create_issue_resolution(data: dict) -> dict:
    """Create a resolution record for a KPI issue and optional suppress-until date."""
    farm_id = data.get("farm_id")
    kpi_code = str(data.get("kpi_code") or "").strip()
    resolution_note = str(data.get("resolution_note") or "").strip()
    if not farm_id:
        raise ValueError("farm_id is required")
    if not kpi_code:
        raise ValueError("kpi_code is required")
    if not resolution_note:
        raise ValueError("resolution_note is required")

    next_tracking_start_at = data.get("next_tracking_start_at")
    parsed_next = None
    if next_tracking_start_at:
        parsed_next = pd.to_datetime(next_tracking_start_at, errors="coerce")
        if pd.isna(parsed_next):
            raise ValueError("next_tracking_start_at must be a valid datetime/date value")
        parsed_next = parsed_next.to_pydatetime().replace(tzinfo=None)

    with get_session() as session:
        row = FarmMonitoringIssueResolution(
            farm_id=int(farm_id),
            kpi_code=kpi_code,
            snapshot_id=data.get("snapshot_id"),
            alert_id=data.get("alert_id"),
            issue_title=data.get("issue_title"),
            issue_details=data.get("issue_details"),
            resolution_note=resolution_note,
            resolution_status=data.get("resolution_status") or "resolved",
            resolved_by=data.get("resolved_by"),
            next_tracking_start_at=parsed_next,
        )
        session.add(row)
        session.commit()
        session.refresh(row)
        return _serialize_datetime_fields(row.to_dict())


def _get_resolution_suppression(session, farm_id: int, kpi_code: str, as_of: datetime):
    return (
        session.query(FarmMonitoringIssueResolution)
        .filter(FarmMonitoringIssueResolution.farm_id == farm_id)
        .filter(FarmMonitoringIssueResolution.kpi_code == kpi_code)
        .filter(FarmMonitoringIssueResolution.next_tracking_start_at.is_not(None))
        .filter(FarmMonitoringIssueResolution.next_tracking_start_at > as_of)
        .order_by(FarmMonitoringIssueResolution.id.desc())
        .first()
    )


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


def _normalize_text(value: Any) -> str:
    return str(value or "").strip().lower()


def _prepare_event_frames(events_df: pd.DataFrame) -> pd.DataFrame:
    if events_df.empty:
        return events_df
    prepared = events_df.copy()
    prepared["_type_norm"] = prepared["type"].map(_normalize_text)
    return prepared


def _events_in_period(events_df: pd.DataFrame, days: Optional[int], now_utc: datetime) -> pd.DataFrame:
    if events_df.empty:
        return events_df
    if not days or days <= 0:
        return events_df
    cutoff = pd.Timestamp(now_utc - timedelta(days=int(days))).replace(tzinfo=None)
    return events_df[events_df["created_at"] >= cutoff]


def _count_matching_events(period_events: pd.DataFrame, event_types: list[str]) -> int:
    if period_events.empty:
        return 0
    lookup = {_normalize_text(item) for item in event_types if str(item).strip()}
    if not lookup:
        return 0
    return int(period_events[period_events["_type_norm"].isin(lookup)].shape[0])


def _compute_kpi_actual(
    setting: dict,
    animals_df: pd.DataFrame,
    events_df: pd.DataFrame,
    now_utc: datetime,
) -> float:
    code = setting.get("kpi_code")
    period_days = setting.get("period_days")
    period_events = _events_in_period(events_df, period_days, now_utc)
    configured_types = [
        chunk.strip() for chunk in str(setting.get("event_types_csv") or "").split(",") if chunk.strip()
    ]

    if code == "track_new_animal_events":
        if animals_df.empty or "created_at" not in animals_df.columns:
            return 0
        if not period_days or period_days <= 0:
            return int(len(animals_df))
        cutoff = pd.Timestamp(now_utc - timedelta(days=int(period_days))).replace(tzinfo=None)
        return int((animals_df["created_at"] >= cutoff).sum())

    if code == "track_minimum_event_of_animal_in_period":
        active_animals = 0
        if not animals_df.empty and "status" in animals_df.columns:
            active_animals = int(animals_df["status"].astype(str).str.lower().eq("active").sum())
        elif not animals_df.empty:
            active_animals = int(len(animals_df))
        if active_animals <= 0:
            return 0.0
        return round(float(len(period_events)) / float(active_animals), 2)

    if code == "track_disease_events":
        if period_events.empty:
            return 0
        mask = period_events["_type_norm"].eq("disease test")
        if "disease_id" in period_events.columns:
            mask = mask | period_events["disease_id"].notna()
        if "disease_text" in period_events.columns:
            mask = mask | period_events["disease_text"].fillna("").astype(str).str.strip().ne("")
        return int(period_events[mask].shape[0])

    if code == "track_mortality_events":
        mortality_types = configured_types or ["Slaughter", "Home slaughter", "Mortality", "Death"]
        return _count_matching_events(period_events, mortality_types)

    if code == "track_untagged_animals_count":
        if animals_df.empty:
            return 0
        active = animals_df
        if "status" in animals_df.columns:
            active = animals_df[animals_df["status"].astype(str).str.lower().eq("active")]
        if active.empty:
            return 0
        missing_eid = active["e_id"].isna() if "e_id" in active.columns else pd.Series([True] * len(active))
        missing_vid = active["v_id"].isna() if "v_id" in active.columns else pd.Series([True] * len(active))
        return int((missing_eid & missing_vid).sum())

    if code == "track_animals_without_recent_events":
        if animals_df.empty:
            return 0
        active = animals_df
        if "status" in animals_df.columns:
            active = animals_df[animals_df["status"].astype(str).str.lower().eq("active")]
        if active.empty:
            return 0
        if period_events.empty or "animal_id" not in period_events.columns:
            return int(len(active))
        animals_with_events = set(period_events["animal_id"].dropna().astype(int).tolist())
        animal_ids = set(active["id"].astype(int).tolist()) if "id" in active.columns else set()
        return int(len(animal_ids - animals_with_events))

    return _count_matching_events(period_events, configured_types)


def _evaluate_kpi_setting(setting: dict, actual: float) -> KpiResult:
    code = setting.get("kpi_code")
    label = setting.get("kpi_label") or code
    threshold = setting.get("minimum_count")
    polarity = _normalize_text(setting.get("is_good"))
    indicator_name = setting.get("indicator_name") or "count"

    if not setting.get("is_enabled"):
        return KpiResult(
            name=code,
            label=label,
            status="skipped",
            threshold=threshold,
            actual=actual,
            message="KPI tracking is disabled for this farm.",
        )

    if threshold is None:
        return KpiResult(
            name=code,
            label=label,
            status="skipped",
            threshold=threshold,
            actual=actual,
            message="KPI threshold is not configured.",
        )

    if polarity == "yes":
        return _kpi(code, label, threshold, actual, "min")
    if polarity == "no":
        return _kpi(code, label, threshold, actual, "max")

    return KpiResult(
        name=code,
        label=label,
        status="pass",
        threshold=threshold,
        actual=actual,
        message=f"Tracked for observation only ({indicator_name}); threshold reference is {threshold}.",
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
    ts_cutoff_7 = pd.Timestamp(now_utc - timedelta(days=7)).replace(tzinfo=None)
    ts_cutoff_14 = pd.Timestamp(now_utc - timedelta(days=14)).replace(tzinfo=None)

    events_df = _query(
        """
        SELECT id, animal_id, type, status, milk, weight, vaccine_id, disease_id, disease_text, created_at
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
        events_df = _prepare_event_frames(events_df)
    if not animals_df.empty and "created_at" in animals_df.columns:
        animals_df["created_at"] = pd.to_datetime(animals_df["created_at"], errors="coerce")

    kpis: list[KpiResult] = []
    for setting in profile_dict.get("kpi_settings") or []:
        actual = _compute_kpi_actual(setting, animals_df, events_df, now_utc)
        kpis.append(_evaluate_kpi_setting(setting, actual))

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
                kpi_message = k.message
                suppression = None
                if k.status in {"warning", "breach"}:
                    suppression = _get_resolution_suppression(
                        session,
                        res.farm_id,
                        k.name,
                        snapshot.evaluated_at,
                    )
                    if suppression is not None and suppression.next_tracking_start_at is not None:
                        suppressed_until = suppression.next_tracking_start_at.isoformat(timespec="seconds")
                        kpi_message = f"{k.message} Alert suppressed until {suppressed_until} by resolution {suppression.id}."

                kpi_row = FarmMonitoringKpiResult(
                    run_id=run.id,
                    snapshot_id=snapshot.id,
                    farm_id=res.farm_id,
                    kpi_name=k.name,
                    kpi_label=k.label,
                    status=k.status,
                    threshold_text=None if k.threshold is None else str(k.threshold),
                    actual_text=None if k.actual is None else str(k.actual),
                    message=kpi_message,
                )
                session.add(kpi_row)

                if k.status in {"warning", "breach"} and suppression is None:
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
