"""Pydantic v2 request-body validators for U-LITS analytics API.

Each model maps 1-to-1 to a POST endpoint body schema. Unknown extra fields
are ignored (model_config extra='ignore') so the API stays forward-compatible
with clients that send additional metadata.

Usage in Flask handlers
-----------------------
    from api.validators import MonitoringProfileCreate, validate_body

    validated, err = validate_body(MonitoringProfileCreate, request.get_json(force=True, silent=True))
    if err:
        return err   # returns (flask.Response, 422)
    # validated is a typed MonitoringProfileCreate instance
"""
from __future__ import annotations

from typing import Any, Literal, Optional

from pydantic import BaseModel, ConfigDict, Field, ValidationError
from flask import jsonify


# ── Shared base ──────────────────────────────────────────────────────────────

class _Base(BaseModel):
    model_config = ConfigDict(extra="ignore", str_strip_whitespace=True)


# ── Monitoring ────────────────────────────────────────────────────────────────

class MonitoringProfileCreate(_Base):
    """POST /api/monitoring/farms"""
    farm_id: int = Field(gt=0, description="Must reference a valid farm")
    tracking_start_date: Optional[str] = Field(None, pattern=r"^\d{4}-\d{2}-\d{2}$")
    kpi_settings: Optional[list[dict]] = None
    # Benchmark numeric fields are optional; allow any extra numeric columns through extra=ignore
    model_config = ConfigDict(extra="allow", str_strip_whitespace=True)


class LiveRunRequest(_Base):
    """POST /api/monitoring/live/run"""
    farm_ids: list[int] = Field(default_factory=list, max_length=500)
    run_mode: Literal["manual", "scheduled", "debug"] = "manual"
    trigger_source: str = Field(default="api", max_length=64)
    existing_snapshot_behavior: Literal["skip", "update"] = "skip"
    force_override_reset: bool = False
    snapshot_date: Optional[str] = Field(None, pattern=r"^\d{4}-\d{2}-\d{2}$")


class ResolutionCreate(_Base):
    """POST /api/monitoring/resolutions"""
    farm_id: int = Field(gt=0)
    kpi_code: str = Field(min_length=1, max_length=64)
    resolution_note: str = Field(min_length=1, max_length=2000)
    snapshot_id: Optional[int] = None
    alert_id: Optional[int] = None
    issue_title: Optional[str] = Field(None, max_length=256)
    issue_details: Optional[str] = Field(None, max_length=5000)
    resolution_status: Literal["resolved", "wont_fix", "monitoring"] = "resolved"
    resolved_by: Optional[int] = None
    next_tracking_start_at: Optional[str] = None


class KpiResolveRequest(_Base):
    """POST /api/monitoring/snapshots/<snap_id>/kpis/<kpi_name>/resolve"""
    resolution_note: str = Field(min_length=1, max_length=2000)
    override_dq_points: Optional[int] = Field(None, ge=-10, le=10)
    override_kpi_points: Optional[int] = Field(None, ge=-10, le=10)
    override_dq_status: Optional[Literal["pass", "warning", "breach"]] = None
    override_kpi_status: Optional[Literal["pass", "warning", "breach"]] = None
    next_tracking_start_at: Optional[str] = None
    resolved_by: Optional[int] = None


# ── Animal face ───────────────────────────────────────────────────────────────

class TrainSessionCreate(_Base):
    """POST /api/animal-face/training/sessions"""
    session_name: Optional[str] = Field(None, max_length=128)
    notes: Optional[str] = Field(None, max_length=2000)
    animal_ids: Optional[list[int]] = Field(None, max_length=2000)


class SelectedAnimalsRequest(_Base):
    """POST /api/animal-face/training/selected-animals"""
    animal_ids: list[int] = Field(default_factory=list, max_length=500)


class FeedbackCreate(_Base):
    """POST /api/animal-face/feedback"""
    prediction_id: str = Field(min_length=1, max_length=256)
    status: Literal["correct", "wrong", "unknown"] = "correct"
    predicted_animal_id: Optional[int] = Field(None, gt=0)
    correct_animal_id: Optional[int] = Field(None, gt=0)
    confidence: Optional[float] = Field(None, ge=0.0, le=1.0)
    notes: Optional[str] = Field(None, max_length=1000)
    model_config = ConfigDict(extra="allow", str_strip_whitespace=True)


# ── Streaming anomaly ─────────────────────────────────────────────────────────

class StreamEventsRequest(_Base):
    """POST /api/events/stream"""
    events: list[dict[str, Any]] = Field(min_length=1, max_length=1000)


# ── Validation helper ─────────────────────────────────────────────────────────

def validate_body(model_class: type[_Base], data: dict | None) -> tuple[Any, Any]:
    """Validate `data` against `model_class`.

    Returns:
        (model_instance, None)              — on success
        (None, (flask.Response, 422))       — on validation failure

    Usage::

        validated, err = validate_body(MonitoringProfileCreate, request.get_json(...))
        if err:
            return err
    """
    if data is None:
        return None, (
            jsonify({"code": "0", "message": "Request body must be valid JSON.", "errors": []}),
            400,
        )
    try:
        return model_class(**data), None
    except ValidationError as exc:
        errors = [
            {
                "field": ".".join(str(loc) for loc in err["loc"]),
                "message": err["msg"],
                "type": err["type"],
            }
            for err in exc.errors()
        ]
        return None, (
            jsonify({"code": "0", "message": "Validation failed.", "errors": errors}),
            422,
        )
