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
from collections import defaultdict
from dataclasses import dataclass, field
from datetime import date, datetime, timezone, timedelta
from typing import Any, Optional

import pandas as pd

from config.db import get_session, transaction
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


def _parse_date_field(value) -> Optional[date]:
    """Coerce any common date representation to a plain ``date`` object.

    Accepts:
    - ``datetime.date`` / ``datetime.datetime`` objects
    - ISO strings: ``"YYYY-MM-DD"`` or ``"YYYY-MM-DDThh:mm:ss…"``
    - RFC-2822 / HTTP-date strings e.g. ``"Fri, 24 Apr 2026 00:00:00 GMT"``
    - Epoch millisecond ints / floats
    Returns ``None`` when the value is empty or unparseable.
    """
    if value is None:
        return None
    if isinstance(value, datetime):
        return value.date()
    if isinstance(value, date):
        return value
    if isinstance(value, (int, float)):
        try:
            return datetime.utcfromtimestamp(value / 1000 if value > 1e10 else value).date()
        except Exception:
            return None
    s = str(value).strip()
    if not s:
        return None
    # ISO YYYY-MM-DD (possibly with time component)
    if len(s) >= 10 and s[4] == "-":
        try:
            return date.fromisoformat(s[:10])
        except ValueError:
            pass
    # Fallback: parse with email.utils (handles RFC-2822 / HTTP-date)
    try:
        from email.utils import parsedate  # stdlib, always available
        parts = parsedate(s)
        if parts:
            return date(parts[0], parts[1], parts[2])
    except Exception:
        pass
    return None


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
    data_quality_status: Optional[str] = None
    data_quality_message: Optional[str] = None
    data_quality_points: Optional[int] = None
    kpi_status: Optional[str] = None
    kpi_message: Optional[str] = None
    kpi_points: Optional[int] = None
    combined_status: Optional[str] = None
    combined_points: Optional[int] = None
    point_weight: int = 5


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
    total_data_quality_points: int = 0
    total_kpi_points: int = 0
    total_combined_points: int = 0
    max_points_possible: int = 0
    points_percent: float = 0.0

    def to_dict(self) -> dict:
        return {
            "farm_id": self.farm_id,
            "farm_name": self.farm_name,
            "evaluated_at": self.evaluated_at,
            "overall_status": self.overall_status,
            "score": self.score,
            "breaches": self.breaches,
            "warnings": self.warnings,
            "total_data_quality_points": self.total_data_quality_points,
            "total_kpi_points": self.total_kpi_points,
            "total_combined_points": self.total_combined_points,
            "max_points_possible": self.max_points_possible,
            "points_percent": self.points_percent,
            "kpis": [
                {
                    "name": k.name,
                    "label": k.label,
                    "status": k.status,
                    "threshold": k.threshold,
                    "actual": k.actual,
                    "message": k.message,
                    "data_quality_status": k.data_quality_status,
                    "data_quality_message": k.data_quality_message,
                    "data_quality_points": k.data_quality_points,
                    "kpi_status": k.kpi_status,
                    "kpi_message": k.kpi_message,
                    "kpi_points": k.kpi_points,
                    "combined_points": k.combined_points,
                    "point_weight": k.point_weight,
                    "combined_status": k.combined_status or k.status,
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
              "point_weight": item.get("default_point_weight", 5),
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


def _build_kpi_settings_bulk(session, farm_ids: list[int]) -> dict[int, list[dict]]:
    """Batch-load KPI settings for multiple farms in one query.

    Replaces N calls to _build_kpi_settings_view() with a single IN query.
    Returns {farm_id: [merged_setting_dict, ...]}.
    """
    if not farm_ids:
        return {}
    catalog = list_kpi_catalog()
    all_stored = (
        session.query(FarmMonitoringKpiSetting)
        .filter(FarmMonitoringKpiSetting.farm_id.in_(farm_ids))
        .order_by(FarmMonitoringKpiSetting.kpi_group.asc(), FarmMonitoringKpiSetting.kpi_label.asc())
        .all()
    )
    stored_by_farm: dict[int, dict[str, FarmMonitoringKpiSetting]] = defaultdict(dict)
    for row in all_stored:
        stored_by_farm[row.farm_id][row.kpi_code] = row

    result: dict[int, list[dict]] = {}
    for farm_id in farm_ids:
        stored = stored_by_farm.get(farm_id, {})
        merged: list[dict] = []
        for item in catalog:
            row = stored.get(item["code"])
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
                    "point_weight": item.get("default_point_weight", 5),
                    "is_enabled": False,
                    "event_types_csv": ", ".join(item.get("event_types") or []),
                    "extraction_rule": item.get("extraction_rule"),
                    "notes": None,
                })
            else:
                merged.append(_kpi_setting_to_dict(row))
        result[farm_id] = merged
    return result


def list_profiles(active_only: bool = True) -> list[dict]:
    """Return all monitoring profiles, optionally filtering to active ones."""
    with get_session() as session:
        q = session.query(FarmMonitoringProfile)
        if active_only:
            q = q.filter(FarmMonitoringProfile.is_active.is_(True))
        rows = q.order_by(FarmMonitoringProfile.farm_id).all()
        if not rows:
            return []
        # One query for all KPI settings instead of N separate queries (N+1 fix)
        farm_ids = [p.farm_id for p in rows]
        bulk_settings = _build_kpi_settings_bulk(session, farm_ids)
        results = []
        for p in rows:
            payload = _profile_to_dict(p)
            kpi_settings = bulk_settings.get(p.farm_id, [])
            payload["kpi_settings"] = kpi_settings
            payload["enabled_kpis_count"] = sum(1 for s in kpi_settings if s.get("is_enabled"))
            payload["total_kpis_count"] = len(kpi_settings)
            results.append(payload)
        return results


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
        normalized.setdefault("point_weight", meta.get("default_point_weight", 5))
        normalized["point_weight"] = _normalize_point_weight(
            normalized.get("point_weight"),
            default=meta.get("default_point_weight", 5),
        )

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

    with transaction() as session:
        profile = (
            session.query(FarmMonitoringProfile)
            .filter(FarmMonitoringProfile.farm_id == farm_id)
            .first()
        )

        if profile is None:
            profile = FarmMonitoringProfile(farm_id=farm_id)
            # Default tracking_start_date to today when not supplied by the caller.
            if not data.get("tracking_start_date"):
                profile.tracking_start_date = datetime.now(timezone.utc).date()
            session.add(profile)

        for key, value in data.items():
            if key in valid_columns:
                # Normalize date strings to plain date objects before persisting.
                if key == "tracking_start_date" and value not in (None, ""):
                    value = _parse_date_field(value)
                setattr(profile, key, value)

        if isinstance(kpi_settings, list):
            _sync_kpi_settings(session, int(farm_id), kpi_settings)

        profile.updated_at = datetime.now(timezone.utc).replace(tzinfo=None)
        session.flush()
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


def _recalculate_snapshot_totals(session, snapshot: "FarmMonitoringSnapshot") -> None:
    """Recompute DQ/KPI totals on a snapshot from its current KPI result rows."""
    kpi_rows = (
        session.query(FarmMonitoringKpiResult)
        .filter(FarmMonitoringKpiResult.snapshot_id == snapshot.id)
        .all()
    )
    total_dq = sum(int(r.data_quality_points or 0) for r in kpi_rows)
    total_kpi = sum(int(r.kpi_points or 0) for r in kpi_rows)
    total_combined = sum(int(r.combined_points or 0) for r in kpi_rows)
    max_pts = sum(abs(int(r.point_weight or 0)) for r in kpi_rows)

    snapshot.total_data_quality_points = total_dq
    snapshot.total_kpi_points = total_kpi
    snapshot.total_combined_points = total_combined
    snapshot.max_points_possible = max_pts

    # Re-derive overall status from current kpi_status fields
    statuses = [str(r.kpi_status or r.status or "").lower() for r in kpi_rows]
    if "breach" in statuses:
        snapshot.overall_status = "critical"
    elif "warning" in statuses:
        snapshot.overall_status = "warning"
    elif any(s == "pass" for s in statuses):
        snapshot.overall_status = "healthy"
    else:
        snapshot.overall_status = "no_data"

    # Recompute points_percent (same formula as the evaluation engine)
    if max_pts > 0:
        snapshot.points_percent = round(
            ((total_dq + total_kpi + 2 * max_pts) / (4 * max_pts)) * 100, 2
        )
    else:
        snapshot.points_percent = 0.0

    # Patch the raw_json blob so the API read path also reflects overrides
    try:
        raw = json.loads(snapshot.raw_json or "{}")
        raw["total_data_quality_points"] = total_dq
        raw["total_kpi_points"] = total_kpi
        raw["total_combined_points"] = total_combined
        raw["max_points_possible"] = max_pts
        raw["points_percent"] = snapshot.points_percent
        raw["overall_status"] = snapshot.overall_status
        snapshot.raw_json = json.dumps(raw, default=str)
    except Exception:
        pass


def resolve_kpi_result(snapshot_id: int, kpi_name: str, data: dict) -> dict:
    """
    Mark a KPI result in a snapshot as resolved with optional score override.

    data fields:
      resolution_note (str, required)
      override_dq_points (int|None)
      override_kpi_points (int|None)
      override_dq_status (str|None)  'pass'|'warning'|'breach'
      override_kpi_status (str|None)
      next_tracking_start_at (str|None)  pause future alerting
      resolved_by (int|None)
    """
    resolution_note = str(data.get("resolution_note") or "").strip()
    if not resolution_note:
        raise ValueError("resolution_note is required")

    override_dq_points  = data.get("override_dq_points")
    override_kpi_points = data.get("override_kpi_points")
    override_dq_status  = data.get("override_dq_status")
    override_kpi_status = data.get("override_kpi_status")
    is_score_override = any(v is not None for v in [
        override_dq_points, override_kpi_points, override_dq_status, override_kpi_status
    ])

    next_tracking_start_at = data.get("next_tracking_start_at")
    parsed_next = None
    if next_tracking_start_at:
        parsed_next = pd.to_datetime(next_tracking_start_at, errors="coerce")
        if pd.isna(parsed_next):
            raise ValueError("next_tracking_start_at must be a valid datetime/date value")
        parsed_next = parsed_next.to_pydatetime().replace(tzinfo=None)

    with transaction() as session:
        kpi_row = (
            session.query(FarmMonitoringKpiResult)
            .filter(
                FarmMonitoringKpiResult.snapshot_id == snapshot_id,
                FarmMonitoringKpiResult.kpi_name == kpi_name,
            )
            .first()
        )
        if kpi_row is None:
            raise ValueError(f"KPI result not found: snapshot={snapshot_id}, kpi={kpi_name}")

        snapshot = session.query(FarmMonitoringSnapshot).get(snapshot_id)
        if snapshot is None:
            raise ValueError(f"Snapshot {snapshot_id} not found")

        # If already resolved, remove the old resolution and start fresh
        if kpi_row.is_resolved and kpi_row.resolution_id:
            old_res = session.query(FarmMonitoringIssueResolution).get(kpi_row.resolution_id)
            if old_res is not None:
                session.delete(old_res)

        # Create resolution record
        resolution = FarmMonitoringIssueResolution(
            farm_id=snapshot.farm_id,
            kpi_code=kpi_name,
            snapshot_id=snapshot_id,
            resolution_note=resolution_note,
            resolution_status="resolved",
            resolved_by=data.get("resolved_by"),
            next_tracking_start_at=parsed_next,
            is_score_override=is_score_override,
            override_dq_points=int(override_dq_points) if override_dq_points is not None else None,
            override_kpi_points=int(override_kpi_points) if override_kpi_points is not None else None,
            override_dq_status=override_dq_status,
            override_kpi_status=override_kpi_status,
        )
        session.add(resolution)
        session.flush()  # get resolution.id before using it below

        # Apply overrides to the kpi_row
        if is_score_override:
            if override_dq_points is not None:
                kpi_row.data_quality_points = int(override_dq_points)
            if override_kpi_points is not None:
                kpi_row.kpi_points = int(override_kpi_points)
                kpi_row.combined_points = int(override_kpi_points)
            if override_dq_status is not None:
                kpi_row.data_quality_status = override_dq_status
            if override_kpi_status is not None:
                kpi_row.kpi_status = override_kpi_status
                kpi_row.status = override_kpi_status
                kpi_row.combined_status = override_kpi_status

            # Append a note to the message so analysts can see the override
            note_suffix = f" [Resolved override applied: {resolution_note}]"
            kpi_row.message = (kpi_row.message or "") + note_suffix
            kpi_row.kpi_message = (kpi_row.kpi_message or "") + note_suffix

        kpi_row.is_resolved = True
        kpi_row.resolution_id = resolution.id

        # Recalculate snapshot totals
        if is_score_override:
            _recalculate_snapshot_totals(session, snapshot)

        # transaction() auto-commits resolution + kpi_row + snapshot atomically on exit
        return {
            "resolution": _serialize_datetime_fields(resolution.to_dict()),
            "kpi_result": _serialize_datetime_fields(kpi_row.to_dict()),
            "snapshot": {
                "id": snapshot.id,
                "total_data_quality_points": snapshot.total_data_quality_points,
                "total_kpi_points": snapshot.total_kpi_points,
                "max_points_possible": snapshot.max_points_possible,
                "points_percent": snapshot.points_percent,
                "overall_status": snapshot.overall_status,
            },
        }


def unresolve_kpi_result(resolution_id: int) -> dict:
    """Remove a score-override resolution and restore original computed values."""
    with transaction() as session:
        resolution = session.query(FarmMonitoringIssueResolution).get(resolution_id)
        if resolution is None:
            raise ValueError(f"Resolution {resolution_id} not found")

        snapshot_id = resolution.snapshot_id
        kpi_name = resolution.kpi_code

        # Clear the resolved flags on the kpi_row
        kpi_row = None
        if snapshot_id and kpi_name:
            kpi_row = (
                session.query(FarmMonitoringKpiResult)
                .filter(
                    FarmMonitoringKpiResult.snapshot_id == snapshot_id,
                    FarmMonitoringKpiResult.kpi_name == kpi_name,
                    FarmMonitoringKpiResult.resolution_id == resolution_id,
                )
                .first()
            )

        session.delete(resolution)

        if kpi_row is not None:
            kpi_row.is_resolved = False
            kpi_row.resolution_id = None
            # Strip the override note suffix from messages
            for attr in ("message", "kpi_message"):
                val = getattr(kpi_row, attr) or ""
                idx = val.find(" [Resolved override applied:")
                if idx != -1:
                    setattr(kpi_row, attr, val[:idx])

            # NOTE: points/status are NOT automatically restored here because we
            # don't store the original values. The caller should re-generate the
            # snapshot to recompute from raw data.

        return {"deleted_resolution_id": resolution_id, "kpi_result_cleared": kpi_row is not None}


def get_snapshot_resolutions(snapshot_id: int) -> list[dict]:
    """Return all resolution records linked to a specific snapshot."""
    with get_session() as session:
        rows = (
            session.query(FarmMonitoringIssueResolution)
            .filter(FarmMonitoringIssueResolution.snapshot_id == snapshot_id)
            .order_by(FarmMonitoringIssueResolution.id.desc())
            .all()
        )
        return [_serialize_datetime_fields(r.to_dict()) for r in rows]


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


def _status_rank(status: str) -> int:
    lookup = {
        "breach": 4,
        "warning": 3,
        "pass": 2,
        "skipped": 1,
        "no_data": 1,
    }
    return lookup.get(_normalize_text(status), 0)


def _normalize_point_weight(value: Any, default: int = 5) -> int:
    """Clamp point-weight values to the supported 1..10 scale."""
    try:
        points = int(value)
    except (TypeError, ValueError):
        points = int(default)
    return max(1, min(10, points))


def _status_points(status: str, point_weight: int) -> int:
    """Map status to signed points: pass=+w, warning/neutral=0, breach=-w."""
    normalized = _normalize_text(status)
    if normalized == "pass":
        return int(point_weight)
    if normalized in {"warning", "neutral"}:
        return 0
    if normalized == "breach":
        return -int(point_weight)
    return 0


def _combine_status(data_quality_status: str, kpi_status: str) -> str:
    """Return the worst meaningful status across data quality and KPI outcomes."""
    dq = _normalize_text(data_quality_status)
    ks = _normalize_text(kpi_status)

    # If KPI is not evaluable, keep the data-quality signal.
    if ks in {"", "skipped", "no_data"}:
        return dq or "skipped"
    if dq in {"", "skipped", "no_data"}:
        return ks or "skipped"
    return dq if _status_rank(dq) >= _status_rank(ks) else ks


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
        # Canonical types: Slaughter, Mortality, Death — 'Home slaughter' is not an accepted event type.
        mortality_types = configured_types or ["Slaughter", "Mortality", "Death"]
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

    if code == "track_purchase_intake_events":
        # Purchases are stored on the animals table (was_purchases='Yes', purchase_date),
        # not as events. Count animals purchased within the period.
        if animals_df.empty or "was_purchases" not in animals_df.columns:
            return 0
        purchased = animals_df[
            animals_df["was_purchases"].astype(str).str.strip().str.lower().eq("yes")
        ]
        if purchased.empty or not period_days or period_days <= 0:
            return int(len(purchased))
        if "purchase_date" not in purchased.columns:
            return int(len(purchased))
        cutoff = pd.Timestamp(now_utc - timedelta(days=int(period_days))).replace(tzinfo=None)
        dates = pd.to_datetime(purchased["purchase_date"], errors="coerce")
        return int((dates >= cutoff).sum())

    # track_drying_off_events and track_offline_sync_events: no accepted event type exists
    # in the system for these activities — always return 0 until a data source is added.
    if code in ("track_drying_off_events", "track_offline_sync_events"):
        return 0

    return _count_matching_events(period_events, configured_types)


def _evaluate_kpi_setting(setting: dict, actual: float) -> KpiResult:
    code = setting.get("kpi_code")
    label = setting.get("kpi_label") or code
    threshold = setting.get("minimum_count")
    polarity = _normalize_text(setting.get("is_good"))
    indicator_name = setting.get("indicator_name") or "count"
    point_weight = _normalize_point_weight(setting.get("point_weight"), default=5)

    if not setting.get("is_enabled"):
        return KpiResult(
            name=code,
            label=label,
            status="skipped",
            threshold=threshold,
            actual=actual,
            message="KPI tracking is disabled for this farm.",
            data_quality_status="skipped",
            data_quality_message="Data quality check skipped because KPI tracking is disabled.",
            data_quality_points=0,
            kpi_status="skipped",
            kpi_message="KPI threshold check skipped because KPI tracking is disabled.",
            kpi_points=0,
            combined_status="skipped",
            combined_points=0,
            point_weight=point_weight,
        )

    if threshold is None:
        return KpiResult(
            name=code,
            label=label,
            status="skipped",
            threshold=threshold,
            actual=actual,
            message="KPI threshold is not configured.",
            data_quality_status="skipped",
            data_quality_message="Data quality check skipped because expected event threshold is missing.",
            data_quality_points=0,
            kpi_status="skipped",
            kpi_message="KPI threshold check skipped because threshold is not configured.",
            kpi_points=0,
            combined_status="skipped",
            combined_points=0,
            point_weight=point_weight,
        )

    # 1) Data quality result: verify the expected event count was actually captured.
    data_quality = _kpi(code, label, threshold, actual, "min")

    # 2) KPI result: interpret the same observed value using KPI polarity semantics.
    kpi_eval: KpiResult
    if polarity == "yes":
        kpi_eval = _kpi(code, label, threshold, actual, "min")
    elif polarity == "no":
        # "Bad when present" KPIs (event counters) should penalize any occurrence.
        # If an event happened (actual > 0), KPI must go negative.
        if _normalize_text(indicator_name) in {"event_count", "count"}:
            kpi_eval = _kpi(code, label, 0, actual, "max")
        else:
            kpi_eval = _kpi(code, label, threshold, actual, "max")
    else:
        kpi_eval = KpiResult(
            name=code,
            label=label,
            status="pass",
            threshold=threshold,
            actual=actual,
            message=f"Tracked for observation only ({indicator_name}); threshold reference is {threshold}.",
        )

    # 3) KPI pass is only valid when data quality also passes.
    kpi_status = kpi_eval.status
    kpi_message = kpi_eval.message
    kpi_was_dq_gated = False
    if _normalize_text(kpi_eval.status) == "pass" and _normalize_text(data_quality.status) != "pass":
        kpi_was_dq_gated = True
        kpi_status = data_quality.status
        kpi_message = (
            f"{kpi_eval.message} Downgraded because data quality is {data_quality.status}."
        )

    # 4) Combined result: take both outcomes and promote the worst status.
    combined_status = _combine_status(data_quality.status, kpi_status)
    data_quality_points = _status_points(data_quality.status, point_weight)

    # KPI points follow evaluated KPI status for good/bad KPIs:
    # pass=+weight, warning=0, breach=-weight.
    # For neutral/observation KPIs, always keep 0 points.
    base_kpi_points = 0 if kpi_was_dq_gated else _status_points(kpi_status, point_weight)
    if polarity in {"yes", "no"}:
        kpi_points = base_kpi_points
    else:
        kpi_points = 0

    combined_points = _status_points(combined_status, point_weight)
    combined_message = (
        f"Combined result is {combined_status}: "
        f"data quality={data_quality.status}, kpi={kpi_status}."
    )

    return KpiResult(
        name=code,
        label=label,
        status=combined_status,
        threshold=threshold,
        actual=actual,
        message=combined_message,
        data_quality_status=data_quality.status,
        data_quality_message=data_quality.message,
        data_quality_points=data_quality_points,
        kpi_status=kpi_status,
        kpi_message=kpi_message,
        kpi_points=kpi_points,
        combined_status=combined_status,
        combined_points=combined_points,
        point_weight=point_weight,
    )


def _run_evaluation(
    farm_id: int,
    profile_dict: dict,
    farm_name: str,
    animals_df: pd.DataFrame,
    events_df: pd.DataFrame,
) -> EvaluationResult:
    """Pure evaluation logic given pre-loaded DataFrames — no DB I/O.

    Separated from evaluate_farm() so run_live_monitoring() can call it with
    batch-loaded data instead of issuing one set of queries per farm.
    """
    now_utc = datetime.now(timezone.utc)
    iso_now = now_utc.isoformat(timespec="seconds")

    tracking_start_raw = profile_dict.get("tracking_start_date")
    tracking_start_dt: Optional[datetime] = None
    if tracking_start_raw:
        try:
            tracking_start_dt = pd.Timestamp(tracking_start_raw).to_pydatetime().replace(tzinfo=None)
        except Exception:
            pass

    if not events_df.empty and "created_at" in events_df.columns:
        events_df = events_df.copy()
        events_df["created_at"] = pd.to_datetime(events_df["created_at"], errors="coerce")
        if tracking_start_dt is not None:
            events_df = events_df[events_df["created_at"] >= pd.Timestamp(tracking_start_dt)]
        events_df = _prepare_event_frames(events_df)
    if not animals_df.empty and "created_at" in animals_df.columns:
        animals_df = animals_df.copy()
        animals_df["created_at"] = pd.to_datetime(animals_df["created_at"], errors="coerce")

    kpis: list[KpiResult] = []
    for setting in profile_dict.get("kpi_settings") or []:
        actual = _compute_kpi_actual(setting, animals_df, events_df, now_utc)
        kpis.append(_evaluate_kpi_setting(setting, actual))

    checked = [k for k in kpis if k.status != "skipped"]
    breach_count = sum(1 for k in checked if k.status == "breach")
    warning_count = sum(1 for k in checked if k.status == "warning")

    max_points_possible = sum(_normalize_point_weight(k.point_weight) for k in checked)
    total_data_quality_points = sum(int(k.data_quality_points or 0) for k in checked)
    total_kpi_points = sum(int(k.kpi_points or 0) for k in checked)
    total_combined_points = sum(int(k.combined_points or 0) for k in checked)

    if max_points_possible > 0:
        points_percent = round(((total_combined_points + max_points_possible) / (2 * max_points_possible)) * 100, 1)
    else:
        points_percent = 0.0

    score = points_percent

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
        total_data_quality_points=total_data_quality_points,
        total_kpi_points=total_kpi_points,
        total_combined_points=total_combined_points,
        max_points_possible=max_points_possible,
        points_percent=points_percent,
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
        SELECT id, status, sex, dob, e_id, v_id, created_at, was_purchases, purchase_date
        FROM animals
        WHERE farm_id = :fid
        """,
        {"fid": farm_id},
    )

    # 4. Load events (last 90 days, pushed back to tracking_start_date if more recent)
    cutoff_90 = (now_utc - timedelta(days=90)).strftime("%Y-%m-%d %H:%M:%S")
    tracking_start_raw = profile_dict.get("tracking_start_date")
    if tracking_start_raw:
        try:
            ts_dt = pd.Timestamp(tracking_start_raw).to_pydatetime().replace(tzinfo=None)
            cutoff_90_dt = now_utc.replace(tzinfo=None) - timedelta(days=90)
            cutoff_90 = max(cutoff_90_dt, ts_dt).strftime("%Y-%m-%d %H:%M:%S")
        except Exception:
            pass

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

    return _run_evaluation(farm_id, profile_dict, farm_name, animals_df, events_df)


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
        elif isinstance(value, date):
            converted[key] = value.isoformat()  # YYYY-MM-DD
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
    snapshot_date: Optional[date] = None,
    existing_snapshot_behavior: str = "skip",
    force_override_reset: bool = False,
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

    snapshot_day = snapshot_date or datetime.now(timezone.utc).date()
    day_start = datetime.combine(snapshot_day, datetime.min.time())
    day_end = day_start + timedelta(days=1)
    behavior = (existing_snapshot_behavior or "skip").strip().lower()
    if behavior not in {"skip", "update"}:
        behavior = "skip"

    with transaction() as session:
        profile_query = session.query(FarmMonitoringProfile).filter(
            FarmMonitoringProfile.is_active.is_(True)
        )
        if requested_ids:
            profiles = profile_query.filter(FarmMonitoringProfile.farm_id.in_(requested_ids)).all()
            target_scope = "selected"
        else:
            profiles = profile_query.all()
            target_scope = "active"

        eligible_profiles = []
        skipped_before_tracking_start = 0
        for profile in profiles:
            if profile.tracking_start_date and snapshot_day < profile.tracking_start_date:
                skipped_before_tracking_start += 1
                continue
            eligible_profiles.append(profile)

        run = FarmMonitoringRun(
            run_mode=run_mode,
            trigger_source=trigger_source,
            target_scope=target_scope,
            status="running",
            started_at=datetime.now(timezone.utc).replace(tzinfo=None),
            total_farms=len(eligible_profiles),
        )
        session.add(run)
        session.flush()

        # ── Batch-load data for all eligible farms (N+1 fix) ─────────────────
        now_utc_batch = datetime.now(timezone.utc)
        fids = [p.farm_id for p in eligible_profiles]
        _farm_name_map: dict[int, str] = {}
        _animals_by_farm: dict[int, pd.DataFrame] = {}
        _events_by_farm: dict[int, pd.DataFrame] = {}
        _profile_dict_map: dict[int, dict] = {}

        if fids:
            fids_csv = ", ".join(str(int(f)) for f in fids)

            # 1) KPI settings — batch-load for all farms in one IN query
            bulk_kpi = _build_kpi_settings_bulk(session, fids)
            for p in eligible_profiles:
                pd_dict = _profile_to_dict(p)
                kpi_settings = bulk_kpi.get(p.farm_id, [])
                pd_dict["kpi_settings"] = kpi_settings
                pd_dict["enabled_kpis_count"] = sum(1 for s in kpi_settings if s.get("is_enabled"))
                pd_dict["total_kpis_count"] = len(kpi_settings)
                _profile_dict_map[p.farm_id] = pd_dict

            # 2) Farm names — one query for all
            farm_names_df = _query(
                f"SELECT id, name AS farm_name FROM farms WHERE id IN ({fids_csv})"
            )
            if not farm_names_df.empty:
                for _, row in farm_names_df.iterrows():
                    _farm_name_map[int(row["id"])] = str(row["farm_name"])

            # 3) Animals — one query for all farms
            animals_all = _query(
                f"""
                SELECT id, farm_id, status, sex, dob, e_id, v_id, created_at,
                       was_purchases, purchase_date
                FROM animals WHERE farm_id IN ({fids_csv})
                """
            )
            if not animals_all.empty:
                for fid, grp in animals_all.groupby("farm_id"):
                    _animals_by_farm[int(fid)] = grp.reset_index(drop=True)

            # 4) Events — one query for all farms (90-day global cutoff; per-farm
            #    tracking_start filtering happens inside _run_evaluation)
            global_cutoff = (now_utc_batch - timedelta(days=90)).strftime("%Y-%m-%d %H:%M:%S")
            events_all = _query(
                f"""
                SELECT id, farm_id, animal_id, type, status, milk, weight,
                       vaccine_id, disease_id, disease_text, created_at
                FROM events
                WHERE farm_id IN ({fids_csv})
                  AND created_at >= '{global_cutoff}'
                ORDER BY created_at DESC
                """
            )
            if not events_all.empty:
                for fid, grp in events_all.groupby("farm_id"):
                    _events_by_farm[int(fid)] = grp.reset_index(drop=True)

        # ── Evaluate all farms with pre-loaded data ───────────────────────────
        results: list[EvaluationResult] = []
        for profile in eligible_profiles:
            farm_id = profile.farm_id
            try:
                result = _run_evaluation(
                    farm_id,
                    _profile_dict_map.get(farm_id) or {},
                    _farm_name_map.get(farm_id, str(farm_id)),
                    _animals_by_farm.get(farm_id, pd.DataFrame()),
                    _events_by_farm.get(farm_id, pd.DataFrame()),
                )
            except Exception as exc:
                result = _run_error_result(farm_id, exc)
            results.append(result)

        healthy = sum(1 for r in results if r.overall_status == "healthy")
        warning = sum(1 for r in results if r.overall_status == "warning")
        critical = sum(1 for r in results if r.overall_status == "critical")
        evaluated_count = len(results)
        average_score = round(sum(r.score for r in results) / evaluated_count, 2) if evaluated_count else 0.0
        average_points = round(sum(r.total_combined_points for r in results) / evaluated_count, 2) if evaluated_count else 0.0

        run.farms_evaluated = evaluated_count
        run.farms_healthy = healthy
        run.farms_warning = warning
        run.farms_critical = critical
        run.average_score = average_score
        run.average_points = average_points
        run.completed_at = datetime.now(timezone.utc).replace(tzinfo=None)
        run.status = "completed"

        written_snapshots = 0
        skipped_snapshots = 0
        updated_snapshots = 0

        for res in results:
            result_dict = res.to_dict()
            checked_kpis = [k for k in res.kpis if k.status != "skipped"]
            existing_snapshot = (
                session.query(FarmMonitoringSnapshot)
                .filter(FarmMonitoringSnapshot.farm_id == res.farm_id)
                .filter(FarmMonitoringSnapshot.evaluated_at >= day_start)
                .filter(FarmMonitoringSnapshot.evaluated_at < day_end)
                .order_by(FarmMonitoringSnapshot.id.desc())
                .first()
            )

            if existing_snapshot is not None and behavior == "skip":
                skipped_snapshots += 1
                continue

            if existing_snapshot is not None:
                snapshot = existing_snapshot
                # Do NOT change snapshot.run_id — keep it linked to the original creation run
                # so history is preserved cleanly.  The current run is just a data refresh.
                snapshot.farm_name = res.farm_name
                snapshot.overall_status = res.overall_status
                snapshot.score = res.score
                snapshot.breaches_count = len(res.breaches)
                snapshot.warnings_count = len(res.warnings)
                snapshot.kpis_checked = len(checked_kpis)
                snapshot.total_data_quality_points = res.total_data_quality_points
                snapshot.total_kpi_points = res.total_kpi_points
                snapshot.total_combined_points = res.total_combined_points
                snapshot.max_points_possible = res.max_points_possible
                snapshot.points_percent = res.points_percent
                snapshot.evaluated_at = day_start
                snapshot.raw_json = json.dumps(result_dict, default=str)

                session.query(FarmMonitoringKpiResult).filter(
                    FarmMonitoringKpiResult.snapshot_id == snapshot.id
                ).delete(synchronize_session=False)
                session.query(FarmMonitoringAlert).filter(
                    FarmMonitoringAlert.snapshot_id == snapshot.id
                ).delete(synchronize_session=False)

                updated_snapshots += 1
            else:
                snapshot = FarmMonitoringSnapshot(
                    run_id=run.id,
                    farm_id=res.farm_id,
                    farm_name=res.farm_name,
                    overall_status=res.overall_status,
                    score=res.score,
                    breaches_count=len(res.breaches),
                    warnings_count=len(res.warnings),
                    kpis_checked=len(checked_kpis),
                    total_data_quality_points=res.total_data_quality_points,
                    total_kpi_points=res.total_kpi_points,
                    total_combined_points=res.total_combined_points,
                    max_points_possible=res.max_points_possible,
                    points_percent=res.points_percent,
                    evaluated_at=day_start,
                    raw_json=json.dumps(result_dict, default=str),
                )
                session.add(snapshot)
                session.flush()
                written_snapshots += 1

            if existing_snapshot is not None:
                session.flush()

            # Load any active score overrides for this snapshot so we can reapply them
            # after writing fresh KPI rows (unless the caller wants a full reset).
            active_overrides: dict[str, "FarmMonitoringIssueResolution"] = {}
            if not force_override_reset and snapshot is not None:
                override_rows = (
                    session.query(FarmMonitoringIssueResolution)
                    .filter(
                        FarmMonitoringIssueResolution.snapshot_id == snapshot.id,
                        FarmMonitoringIssueResolution.is_score_override.is_(True),
                    )
                    .all()
                )
                active_overrides = {r.kpi_code: r for r in override_rows}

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

                # Determine effective values — start from computed then apply override
                eff_dq_status = k.data_quality_status
                eff_dq_points = k.data_quality_points
                eff_kpi_status = k.kpi_status
                eff_kpi_points = k.kpi_points
                eff_combined_status = k.combined_status or k.status
                eff_combined_points = k.combined_points
                eff_status = k.status
                eff_is_resolved = False
                eff_resolution_id = None

                override = active_overrides.get(k.name)
                if override is not None:
                    if override.override_dq_points is not None:
                        eff_dq_points = override.override_dq_points
                    if override.override_kpi_points is not None:
                        eff_kpi_points = override.override_kpi_points
                        eff_combined_points = override.override_kpi_points
                    if override.override_dq_status is not None:
                        eff_dq_status = override.override_dq_status
                    if override.override_kpi_status is not None:
                        eff_kpi_status = override.override_kpi_status
                        eff_combined_status = override.override_kpi_status
                        eff_status = override.override_kpi_status
                    note_suffix = f" [Resolved override applied: {override.resolution_note}]"
                    kpi_message = (kpi_message or "") + note_suffix
                    eff_is_resolved = True
                    eff_resolution_id = override.id

                kpi_row = FarmMonitoringKpiResult(
                    run_id=run.id,
                    snapshot_id=snapshot.id,
                    farm_id=res.farm_id,
                    kpi_name=k.name,
                    kpi_label=k.label,
                    status=eff_status,
                    combined_status=eff_combined_status,
                    data_quality_status=eff_dq_status,
                    data_quality_message=k.data_quality_message,
                    data_quality_points=eff_dq_points,
                    kpi_status=eff_kpi_status,
                    kpi_message=k.kpi_message,
                    kpi_points=eff_kpi_points,
                    point_weight=_normalize_point_weight(k.point_weight),
                    combined_points=eff_combined_points,
                    threshold_text=None if k.threshold is None else str(k.threshold),
                    actual_text=None if k.actual is None else str(k.actual),
                    message=kpi_message,
                    is_resolved=eff_is_resolved,
                    resolution_id=eff_resolution_id,
                )
                session.add(kpi_row)

                if k.status in {"warning", "breach"} and suppression is None and override is None:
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

            # If any overrides were reapplied, recalculate snapshot totals to reflect them
            if active_overrides:
                session.flush()
                _recalculate_snapshot_totals(session, snapshot)

        if written_snapshots == 0:
            # No new snapshots created — either all were skipped or all were refreshed in place.
            # Delete this run so it doesn't pollute history; snapshot data was updated transparently.
            session.delete(run)
            msg = (
                f"Refreshed data for {updated_snapshots} existing snapshot(s)."
                if updated_snapshots
                else "All snapshots already exist and were skipped."
            )
            return {
                "run": None,
                "results": [r.to_dict() for r in results],
                "snapshot_date": snapshot_day.isoformat(),
                "existing_snapshot_behavior": behavior,
                "message": msg,
                "summary": {
                    "total_farms": len(eligible_profiles),
                    "evaluated": evaluated_count,
                    "healthy": healthy,
                    "warning": warning,
                    "critical": critical,
                    "average_score": average_score,
                    "snapshots_created": written_snapshots,
                    "snapshots_updated": updated_snapshots,
                    "snapshots_skipped": skipped_snapshots,
                    "farms_skipped_before_tracking_start": skipped_before_tracking_start,
                },
            }

        session.refresh(run)

        return {
            "run": _serialize_datetime_fields(run.to_dict()),
            "results": [r.to_dict() for r in results],
            "snapshot_date": snapshot_day.isoformat(),
            "existing_snapshot_behavior": behavior,
            "summary": {
                "total_farms": len(profiles),
                "evaluated": evaluated_count,
                "healthy": healthy,
                "warning": warning,
                "critical": critical,
                "average_score": average_score,
                "snapshots_created": written_snapshots,
                "snapshots_updated": updated_snapshots,
                "snapshots_skipped": skipped_snapshots,
                "farms_skipped_before_tracking_start": skipped_before_tracking_start,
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
        run_ids_with_snapshots = (
            session.query(FarmMonitoringSnapshot.run_id)
            .distinct()
            .subquery()
        )

        runs = (
            session.query(FarmMonitoringRun)
            .filter(FarmMonitoringRun.id.in_(session.query(run_ids_with_snapshots.c.run_id)))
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


# ---------------------------------------------------------------------------
# Snapshot history queries
# ---------------------------------------------------------------------------

def list_runs(limit: int = 50) -> list[dict]:
    """Return monitoring run records, newest first."""
    with get_session() as session:
        run_ids_with_snapshots = (
            session.query(FarmMonitoringSnapshot.run_id)
            .distinct()
            .subquery()
        )

        runs = (
            session.query(FarmMonitoringRun)
            .filter(FarmMonitoringRun.id.in_(session.query(run_ids_with_snapshots.c.run_id)))
            .order_by(FarmMonitoringRun.id.desc())
            .limit(max(1, min(limit, 500)))
            .all()
        )

        payload = [_serialize_datetime_fields(r.to_dict()) for r in runs]
        if not payload:
            return payload

        run_ids = [row["id"] for row in payload if row.get("id") is not None]
        snapshots = (
            session.query(FarmMonitoringSnapshot)
            .filter(FarmMonitoringSnapshot.run_id.in_(run_ids))
            .all()
        )

        by_run_ids: dict[int, set[str]] = defaultdict(set)
        by_run_names: dict[int, set[str]] = defaultdict(set)
        by_run_dates: dict[int, set[str]] = defaultdict(set)
        by_run_dq: dict[int, list[int]] = defaultdict(list)
        by_run_kpi: dict[int, list[int]] = defaultdict(list)
        by_run_combined: dict[int, list[int]] = defaultdict(list)
        by_run_max: dict[int, list[int]] = defaultdict(list)
        by_run_pct: dict[int, list[float]] = defaultdict(list)
        for snapshot in snapshots:
            rid = snapshot.run_id
            if snapshot.farm_id is not None:
                by_run_ids[rid].add(str(snapshot.farm_id))
            if snapshot.farm_name:
                by_run_names[rid].add(str(snapshot.farm_name))
            if snapshot.evaluated_at is not None:
                by_run_dates[rid].add(snapshot.evaluated_at.date().isoformat())
            by_run_dq[rid].append(int(snapshot.total_data_quality_points or 0))
            by_run_kpi[rid].append(int(snapshot.total_kpi_points or 0))
            by_run_combined[rid].append(int(snapshot.total_combined_points or 0))
            by_run_max[rid].append(int(snapshot.max_points_possible or 0))
            by_run_pct[rid].append(float(snapshot.points_percent or 0.0))

        for row in payload:
            run_id = row.get("id")
            farm_ids = sorted(by_run_ids.get(run_id, set()), key=lambda x: int(x) if str(x).isdigit() else str(x))
            farm_names = sorted(by_run_names.get(run_id, set()), key=lambda x: x.lower())
            snapshot_dates = sorted(by_run_dates.get(run_id, set()))
            row["farm_ids"] = farm_ids
            row["farm_names"] = farm_names
            row["snapshot_dates"] = snapshot_dates
            row["snapshot_date"] = snapshot_dates[0] if len(snapshot_dates) == 1 else None

            # Aggregate points data from linked snapshots for card display.
            total_max = sum(by_run_max.get(run_id, []))
            total_dq = sum(by_run_dq.get(run_id, []))
            total_kpi = sum(by_run_kpi.get(run_id, []))
            total_combined = sum(by_run_combined.get(run_id, []))
            pcts = by_run_pct.get(run_id, [])
            row["agg_total_dq_points"] = total_dq
            row["agg_total_kpi_points"] = total_kpi
            row["agg_total_combined_points"] = total_combined
            row["agg_max_points"] = total_max
            row["agg_avg_points_percent"] = round(sum(pcts) / len(pcts), 1) if pcts else 0.0
            # Per-stream percent (same ((pts + max) / (2*max)) * 100 formula; 0 if no enabled KPIs)
            row["agg_dq_percent"] = round(((total_dq + total_max) / (2 * total_max)) * 100, 1) if total_max else 0.0
            row["agg_kpi_percent"] = round(((total_kpi + total_max) / (2 * total_max)) * 100, 1) if total_max else 0.0

        return payload


def get_run_snapshots(run_id: int) -> Optional[dict]:
    """Return all per-farm snapshots for a specific monitoring run."""
    with get_session() as session:
        run = (
            session.query(FarmMonitoringRun)
            .filter(FarmMonitoringRun.id == run_id)
            .first()
        )
        if run is None:
            return None

        snapshots = (
            session.query(FarmMonitoringSnapshot)
            .filter(FarmMonitoringSnapshot.run_id == run_id)
            .order_by(FarmMonitoringSnapshot.score.asc())
            .all()
        )

        # Batch-load KPI results for all snapshots in one query (N+1 fix)
        snapshot_ids = [s.id for s in snapshots]
        all_kpi_rows = (
            session.query(FarmMonitoringKpiResult)
            .filter(FarmMonitoringKpiResult.snapshot_id.in_(snapshot_ids))
            .order_by(FarmMonitoringKpiResult.status.asc(), FarmMonitoringKpiResult.kpi_label.asc())
            .all()
        )
        kpis_by_snapshot: dict[int, list] = defaultdict(list)
        for k in all_kpi_rows:
            kpis_by_snapshot[k.snapshot_id].append(k)

        snapshot_dicts = []
        for s in snapshots:
            sd = _serialize_datetime_fields(s.to_dict())
            sd["kpis"] = [
                _serialize_datetime_fields(k.to_dict())
                for k in kpis_by_snapshot.get(s.id, [])
            ]
            snapshot_dicts.append(sd)

        return {
            "run": _serialize_datetime_fields(run.to_dict()),
            "snapshots": snapshot_dicts,
            "summary": {
                "total_farms": run.total_farms,
                "farms_healthy": run.farms_healthy,
                "farms_warning": run.farms_warning,
                "farms_critical": run.farms_critical,
                "average_score": run.average_score,
            },
        }


def delete_snapshot(snapshot_id: int) -> dict:
    """Delete one monitoring snapshot and its dependent records.

    Removes KPI results, alerts, and issue resolutions linked to the snapshot,
    then deletes the snapshot itself. If the parent run no longer has snapshots,
    the run record is also deleted to keep history clean.
    """
    with transaction() as session:
        snapshot = (
            session.query(FarmMonitoringSnapshot)
            .filter(FarmMonitoringSnapshot.id == snapshot_id)
            .first()
        )
        if snapshot is None:
            raise ValueError(f"Snapshot not found: id={snapshot_id}")

        run_id = snapshot.run_id
        farm_id = snapshot.farm_id

        session.query(FarmMonitoringIssueResolution).filter(
            FarmMonitoringIssueResolution.snapshot_id == snapshot_id
        ).delete(synchronize_session=False)

        session.query(FarmMonitoringKpiResult).filter(
            FarmMonitoringKpiResult.snapshot_id == snapshot_id
        ).delete(synchronize_session=False)

        session.query(FarmMonitoringAlert).filter(
            FarmMonitoringAlert.snapshot_id == snapshot_id
        ).delete(synchronize_session=False)

        session.delete(snapshot)
        session.flush()

        remaining_snapshots = (
            session.query(FarmMonitoringSnapshot)
            .filter(FarmMonitoringSnapshot.run_id == run_id)
            .count()
        )

        deleted_run = False
        if remaining_snapshots == 0:
            run_row = (
                session.query(FarmMonitoringRun)
                .filter(FarmMonitoringRun.id == run_id)
                .first()
            )
            if run_row is not None:
                session.delete(run_row)
                deleted_run = True

        return {
            "snapshot_id": snapshot_id,
            "farm_id": farm_id,
            "run_id": run_id,
            "deleted_run": deleted_run,
            "remaining_snapshots_in_run": 0 if deleted_run else remaining_snapshots,
        }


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


def get_farm_points_trend(farm_id: int, limit: int = 60) -> list[dict]:
    """Return per-snapshot points trend data for a farm, oldest-to-newest.

    Used by the frontend to draw a time-series performance chart.
    """
    with get_session() as session:
        rows = (
            session.query(FarmMonitoringSnapshot)
            .filter(FarmMonitoringSnapshot.farm_id == farm_id)
            .order_by(FarmMonitoringSnapshot.evaluated_at.asc())
            .limit(max(1, min(limit, 200)))
            .all()
        )
        result = []
        for r in rows:
            evaluated_at = r.evaluated_at
            snapshot_date = evaluated_at.date().isoformat() if evaluated_at else None
            result.append({
                "snapshot_id": r.id,
                "snapshot_date": snapshot_date,
                "evaluated_at": evaluated_at.isoformat() if evaluated_at else None,
                "overall_status": r.overall_status,
                "score": float(r.score or 0),
                "total_data_quality_points": int(r.total_data_quality_points or 0),
                "total_kpi_points": int(r.total_kpi_points or 0),
                "total_combined_points": int(r.total_combined_points or 0),
                "max_points_possible": int(r.max_points_possible or 0),
                "points_percent": float(r.points_percent or 0),
                "kpis_checked": int(r.kpis_checked or 0),
                "breaches_count": int(r.breaches_count or 0),
                "warnings_count": int(r.warnings_count or 0),
            })
        return result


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
