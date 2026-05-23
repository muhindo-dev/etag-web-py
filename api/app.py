"""Flask Analytics API — serves dashboard widgets and analytics outputs."""

from __future__ import annotations

import json
import logging
import os
import csv
import sys
from io import StringIO
from pathlib import Path
from datetime import date, datetime, timedelta, timezone
from uuid import uuid4

# Fix OpenMP duplicate-library crash on macOS (faiss-cpu + torch both use libomp)
os.environ.setdefault("KMP_DUPLICATE_LIB_OK", "TRUE")

from flask import Flask, jsonify, request, Response, send_file, g, stream_with_context

# Allow running as `python api/app.py` by adding project root to import path.
PROJECT_ROOT = Path(__file__).resolve().parents[1]
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

# Configure structured logging before any module imports write their first log.
from config.logging_config import configure_logging, get_recent_logs  # noqa: E402
from api.validators import (  # noqa: E402
    validate_body,
    MonitoringProfileCreate,
    LiveRunRequest,
    ResolutionCreate,
    KpiResolveRequest,
    TrainSessionCreate,
    SelectedAnimalsRequest,
    FeedbackCreate,
    StreamEventsRequest,
)
from api.rate_limiter import init_limiter, detect_limit, retrain_limit  # noqa: E402
_debug_mode = os.environ.get("FLASK_ENV", "development") != "production"
configure_logging(debug=_debug_mode)

app = Flask(__name__)
logger = logging.getLogger(__name__)
init_limiter(app)

from api.metrics import init_metrics  # noqa: E402
init_metrics(app)

from config.settings import get_output_path  # noqa: E402 — must follow sys.path setup
from config.cache import cached_result, invalidate_all as _cache_invalidate_all, cache_stats as _cache_stats  # noqa: E402

_cors_env = os.environ.get(
    "CORS_ORIGINS",
    "https://u-lits.com,http://localhost:8888,http://localhost:3000",
)
ALLOWED_ORIGINS: frozenset[str] = frozenset(
    o.strip() for o in _cors_env.split(",") if o.strip()
)


@app.before_request
def _set_request_id() -> None:
    """Attach a UUID request_id to Flask g so all log records carry it."""
    g.request_id = str(uuid4())
    g.farm_id = request.args.get("farm_id") or request.view_args and request.view_args.get("farm_id")
    g._request_start = datetime.now(timezone.utc)


@app.before_request
def handle_preflight():
    """Return 204 immediately for all CORS preflight requests."""
    if request.method == "OPTIONS":
        resp = Response(status=204)
        origin = request.headers.get("Origin")
        if origin and origin in ALLOWED_ORIGINS:
            resp.headers["Access-Control-Allow-Origin"] = origin
        else:
            resp.headers["Access-Control-Allow-Origin"] = "*"
        resp.headers["Access-Control-Allow-Methods"] = "GET, POST, PUT, PATCH, DELETE, OPTIONS"
        resp.headers["Access-Control-Allow-Headers"] = "Content-Type, Authorization, user"
        resp.headers["Vary"] = "Origin"
        return resp


@app.after_request
def add_default_headers(response: Response):
    """Apply CORS and security headers."""
    origin = request.headers.get("Origin")
    response.headers["Vary"] = "Origin"
    if origin and origin in ALLOWED_ORIGINS:
        response.headers["Access-Control-Allow-Origin"] = origin
    else:
        response.headers["Access-Control-Allow-Origin"] = "*"
    response.headers["Access-Control-Allow-Methods"] = "GET, POST, PUT, PATCH, DELETE, OPTIONS"
    response.headers["Access-Control-Allow-Headers"] = "Content-Type, Authorization, user"
    response.headers["Referrer-Policy"] = "strict-origin-when-cross-origin"
    response.headers["X-Request-ID"] = getattr(g, "request_id", "")
    return response


# ── Admin: logs ──────────────────────────────────────────────────────────────

@app.route("/api/logs/recent")
def api_logs_recent():
    """Return recent in-memory log entries for admin inspection.

    Query params:
      level=ERROR   — only return records at this level or above
      limit=50      — max records to return (default 100, capped at 500)
    """
    level = request.args.get("level")
    limit = min(int(request.args.get("limit", 100)), 500)
    entries = get_recent_logs(level=level, limit=limit)
    return jsonify({"count": len(entries), "logs": entries})


# ============================================================================
# Helpers
# ============================================================================

def _latest_file(directory: str, prefix: str) -> Path | None:
    """Return the most recently created file in outputs/{directory}/ matching prefix."""
    folder = get_output_path(directory)
    if not folder.exists():
        return None
    matches = sorted(folder.glob(f"{prefix}_*.json"), reverse=True)
    return matches[0] if matches else None


@cached_result("json_file_cache", ttl=300)
def _load_json(path: Path) -> dict | list | None:
    try:
        return json.loads(path.read_text())
    except Exception:
        return None


def _ok(data=None, message: str = "Success", http_code: int = 200):
    """Standard success envelope: {"code": "1", "message": "...", "data": ...}"""
    return jsonify({"code": "1", "message": message, "data": data}), http_code


def _error(message: str, code: int = 400, error_code: str = "ERROR"):
    """Standard error envelope: {"code": "0", "message": "...", "error_code": "...", "data": null}"""
    return jsonify({"code": "0", "message": message, "error_code": error_code, "data": None}), code


# ── Global error handlers ─────────────────────────────────────────────────────

@app.errorhandler(400)
def handle_400(exc):
    return _error(str(exc) or "Bad request", 400, "BAD_REQUEST")


@app.errorhandler(404)
def handle_404(exc):
    return _error(str(exc) or "Not found", 404, "NOT_FOUND")


@app.errorhandler(405)
def handle_405(exc):
    return _error("Method not allowed", 405, "METHOD_NOT_ALLOWED")


@app.errorhandler(422)
def handle_422(exc):
    return _error(str(exc) or "Unprocessable entity", 422, "UNPROCESSABLE")


@app.errorhandler(429)
def handle_429(exc):
    return _error("Too many requests — please slow down", 429, "RATE_LIMITED")


@app.errorhandler(500)
def handle_500(exc):
    return _error("Internal server error", 500, "INTERNAL_ERROR")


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
    """Comprehensive health check — DB, models, disk, output directory."""
    import shutil
    from config.settings import get_output_path

    now_ts = datetime.now(timezone.utc).isoformat(timespec="seconds")
    checks: dict = {}
    critical_failures: list[str] = []

    # ── DB connectivity ────────────────────────────────────────────────────
    try:
        from config.db import create_db_engine
        from sqlalchemy import text as _text
        with create_db_engine().connect() as _conn:
            _conn.execute(_text("SELECT 1"))
        checks["db"] = "connected"
    except Exception as exc:
        checks["db"] = f"error: {exc}"
        critical_failures.append("db")

    # ── Animal face model ──────────────────────────────────────────────────
    try:
        model_dir = get_output_path("animal_face", "model")
        meta_files = sorted(model_dir.glob("*/metadata.json"), key=lambda p: p.stat().st_mtime, reverse=True)
        if meta_files:
            meta = json.loads(meta_files[0].read_text())
            checks["animal_face_model"] = {
                "version": meta.get("version"),
                "trained_at": meta.get("trained_at"),
                "loaded": True,
                "n_animals": meta.get("n_animals", 0),
                "n_images": meta.get("n_images", 0),
                "top1_accuracy": meta.get("top1_accuracy"),
            }
        else:
            checks["animal_face_model"] = {"loaded": False, "reason": "no model files found"}
    except Exception as exc:
        checks["animal_face_model"] = {"loaded": False, "error": str(exc)}

    # ── Disease risk model ─────────────────────────────────────────────────
    try:
        risk_dir = get_output_path("models")
        risk_files = sorted(risk_dir.glob("disease_risk_*.json"), key=lambda p: p.stat().st_mtime, reverse=True)
        if risk_files:
            risk_data = json.loads(risk_files[0].read_text())
            model_meta = risk_data.get("model_metadata", {})
            checks["disease_risk_model"] = {
                "loaded": True,
                "version": model_meta.get("model_version"),
                "trained_at": model_meta.get("trained_at"),
                "n_farms": risk_data.get("n_farms"),
            }
        else:
            checks["disease_risk_model"] = {"loaded": False, "reason": "no model files found"}
    except Exception as exc:
        checks["disease_risk_model"] = {"loaded": False, "error": str(exc)}

    # ── Milk forecast model ────────────────────────────────────────────────
    try:
        forecast_dir = get_output_path("models")
        fc_files = sorted(forecast_dir.glob("milk_forecast_v2_*.json"), key=lambda p: p.stat().st_mtime, reverse=True)
        if fc_files:
            fc_data = json.loads(fc_files[0].read_text())
            checks["milk_forecast_model"] = {
                "loaded": True,
                "generated_at": fc_data.get("generated_at"),
                "n_farms": len(fc_data.get("farms", [])),
                "horizon_days": fc_data.get("horizon_days"),
                "backend": fc_data.get("backend"),
            }
        else:
            checks["milk_forecast_model"] = {"loaded": False, "reason": "no forecast files found"}
    except Exception as exc:
        checks["milk_forecast_model"] = {"loaded": False, "error": str(exc)}

    # ── Disk space ─────────────────────────────────────────────────────────
    try:
        output_dir = get_output_path()
        usage = shutil.disk_usage(str(output_dir))
        checks["disk_free_gb"] = round(usage.free / 1e9, 2)
        checks["disk_total_gb"] = round(usage.total / 1e9, 2)
        if usage.free < 1e9:  # < 1 GB free
            critical_failures.append("disk_low")
    except Exception as exc:
        checks["disk_free_gb"] = None
        checks["disk_error"] = str(exc)

    # ── Output directory writable ──────────────────────────────────────────
    try:
        output_dir = get_output_path()
        output_dir.mkdir(parents=True, exist_ok=True)
        _test_file = output_dir / ".health_write_test"
        _test_file.write_text("ok")
        _test_file.unlink()
        checks["output_dir_writable"] = True
    except Exception as exc:
        checks["output_dir_writable"] = False
        checks["output_dir_error"] = str(exc)
        critical_failures.append("output_dir")

    overall = "ok" if not critical_failures else "degraded"
    status_code = 200 if overall == "ok" else 503
    return jsonify({"status": overall, "timestamp": now_ts, **checks}), status_code


@app.route("/api/health/deep", methods=["GET"])
def health_deep():
    """Deep health check — runs a test inference with a synthetic image."""
    import io
    import struct
    import zlib

    now_ts = datetime.now(timezone.utc).isoformat(timespec="seconds")

    # Build a minimal valid 8×8 white PNG in pure Python (no Pillow needed)
    def _tiny_png(w: int = 8, h: int = 8) -> bytes:
        def _chunk(name: bytes, data: bytes) -> bytes:
            c = struct.pack(">I", len(data)) + name + data
            return c + struct.pack(">I", zlib.crc32(name + data) & 0xFFFFFFFF)
        header = b"\x89PNG\r\n\x1a\n"
        ihdr = _chunk(b"IHDR", struct.pack(">IIBBBBB", w, h, 8, 2, 0, 0, 0))
        raw = b"".join(b"\x00" + b"\xFF\xFF\xFF" * w for _ in range(h))
        idat = _chunk(b"IDAT", zlib.compress(raw))
        iend = _chunk(b"IEND", b"")
        return header + ihdr + idat + iend

    model_loaded = False
    model_detail: str = "not checked"
    inference_note: str = "not attempted"
    try:
        import tempfile
        import os
        from models.animal_face.pipeline import get_pipeline
        pipeline = get_pipeline()
        status_info = pipeline.get_status()
        model_loaded = status_info.get("is_trained", False)
        model_detail = (
            f"v{status_info.get('version')} n_animals={status_info.get('n_animals')}"
            if model_loaded else status_info.get("message", "not trained")
        )
        # Attempt inference on synthetic image — failure here is non-critical
        if model_loaded:
            dummy_bytes = _tiny_png()
            with tempfile.NamedTemporaryFile(suffix=".png", delete=False) as tf:
                tf.write(dummy_bytes)
                tmp_path = tf.name
            try:
                result = pipeline.predict(tmp_path, top_k=1)
                predictions = result.get("predictions") or []
                top = predictions[0] if predictions else {}
                inference_note = f"top match animal_id={top.get('animal_id')} confidence={top.get('probability')}"
            except Exception as inf_exc:
                inference_note = f"synthetic image inference skipped: {inf_exc}"
            finally:
                os.unlink(tmp_path)
    except Exception as exc:
        model_detail = str(exc)

    # 503 only if the model cannot be loaded at all
    status = "ok" if model_loaded else "degraded"
    return jsonify({
        "status": status,
        "timestamp": now_ts,
        "model": {"loaded": model_loaded, "detail": model_detail},
        "inference_note": inference_note,
    }), (200 if model_loaded else 503)


# ============================================================================
# Cache Admin
# ============================================================================

@app.route("/api/cache/stats", methods=["GET"])
def cache_stats_endpoint():
    """Return in-process cache statistics (size, maxsize, ttl per namespace)."""
    return _ok(_cache_stats(), "Cache statistics")


@app.route("/api/cache/invalidate", methods=["POST"])
def cache_invalidate_endpoint():
    """Flush all in-process caches. Call after running rebuild scripts."""
    _cache_invalidate_all()
    return _ok(None, "All caches flushed")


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


@app.route("/api/anomalies/isolation-forest", methods=["GET"])
def anomalies_isolation_forest():
    """Return the latest tuned Isolation Forest anomaly report.

    Contamination is estimated from data (not fixed at 0.1). Hyperparameters
    (n_estimators, max_samples, max_features) selected by score-stability grid search.

    Query params:
      severity : str — filter to 'high' | 'medium' | 'low' (optional)
      farm_id  : int — filter to a single farm (optional)
    """
    path = _latest_file("anomalies", "isolation_forest")
    if not path:
        return _error("No IF report found. Run: python -m anomaly.isolation_forest_detector")
    data = _load_json(path)
    if data is None:
        return _error("Failed to parse IF report", 500)

    signals = data.get("signals", [])
    severity = request.args.get("severity")
    farm_id  = request.args.get("farm_id")

    if severity:
        signals = [s for s in signals if s.get("severity") == severity]
    if farm_id:
        try:
            fid = int(farm_id)
            signals = [s for s in signals if s.get("entity_id") == fid]
        except (ValueError, TypeError):
            pass

    return jsonify({
        "generated_at":        data.get("generated_at"),
        "days_analyzed":       data.get("days_analyzed"),
        "farms_processed":     data.get("farms_processed"),
        "contamination_used":  data.get("contamination_used"),
        "best_hyperparams":    data.get("best_hyperparams"),
        "feature_cols":        data.get("feature_cols"),
        "evaluation":          data.get("evaluation"),
        "anomalies_returned":  len(signals),
        "signals":             signals,
        "top_anomalies":       data.get("top_anomalies", [])[:20],
    })


@app.route("/api/anomalies/isolation-forest/run", methods=["POST"])
def anomalies_isolation_forest_run():
    """Trigger a fresh Isolation Forest detection run (synchronous).

    Body params (JSON, optional):
      days_back : int — training window in days (default 180)
    """
    try:
        from anomaly.isolation_forest_detector import run_isolation_forest_detection, save_if_result
        body = request.get_json(silent=True) or {}
        days_back = int(body.get("days_back", 180))
        days_back = max(30, min(730, days_back))
        result = run_isolation_forest_detection(days_back=days_back)
        path   = save_if_result(result)
        return jsonify({
            "status":             "ok",
            "farms_processed":    result.farms_processed,
            "anomalies_flagged":  len(result.signals),
            "contamination_used": result.contamination_used,
            "best_hyperparams":   result.best_hyperparams,
            "saved_to":           str(path.name),
        })
    except Exception as exc:
        return _error(f"IF detection failed: {exc}", 500)


@app.route("/api/anomalies/multivariate", methods=["GET"])
def anomalies_multivariate():
    """Return the latest HBOS+COPOD+MatrixProfile ensemble anomaly report.

    Three complementary detectors flagging points by vote count:
      - HBOS / LOF fallback — histogram-based marginal outliers
      - COPOD / EllipticEnvelope fallback — copula multivariate dependence
      - Matrix Profile / z-score fallback — time-series subsequence anomalies

    A point flagged by ≥ 2 detectors gets severity='high'.

    Query params:
      severity   : str — filter 'high' | 'medium' | 'low' (optional)
      farm_id    : int — filter to one farm (optional)
      min_votes  : int — only return points flagged by ≥ N detectors (optional)
    """
    path = _latest_file("anomalies", "multivariate_anomaly")
    if not path:
        return _error("No multivariate report found. Run: python -m anomaly.multivariate")
    data = _load_json(path)
    if data is None:
        return _error("Failed to parse multivariate report", 500)

    signals = data.get("signals", [])
    severity  = request.args.get("severity")
    farm_id   = request.args.get("farm_id")
    min_votes = request.args.get("min_votes")

    if severity:
        signals = [s for s in signals if s.get("severity") == severity]
    if farm_id:
        try:
            fid = int(farm_id)
            signals = [s for s in signals if s.get("entity_id") == fid]
        except (ValueError, TypeError):
            pass

    top_anomalies = data.get("top_anomalies", [])
    if min_votes:
        try:
            mv = int(min_votes)
            top_anomalies = [t for t in top_anomalies if t.get("vote_count", 0) >= mv]
        except (ValueError, TypeError):
            pass

    return jsonify({
        "generated_at":       data.get("generated_at"),
        "days_analyzed":      data.get("days_analyzed"),
        "farms_processed":    data.get("farms_processed"),
        "pyod_available":     data.get("pyod_available"),
        "stumpy_available":   data.get("stumpy_available"),
        "detectors_run":      data.get("detectors_run"),
        "summary":            data.get("summary"),
        "anomalies_returned": len(signals),
        "signals":            signals,
        "top_anomalies":      top_anomalies[:20],
    })


@app.route("/api/anomalies/multivariate/run", methods=["POST"])
def anomalies_multivariate_run():
    """Trigger a fresh multivariate ensemble detection run.

    Body params (JSON, optional):
      days_back : int — training window (default 180)
    """
    try:
        from anomaly.multivariate import run_multivariate_detection, save_multivariate_result
        body = request.get_json(silent=True) or {}
        days_back = int(body.get("days_back", 180))
        days_back = max(30, min(730, days_back))
        result = run_multivariate_detection(days_back=days_back)
        path   = save_multivariate_result(result)
        return jsonify({
            "status":            "ok",
            "farms_processed":   result.farms_processed,
            "detectors_run":     result.detectors_run,
            "summary":           result.summary,
            "saved_to":          str(path.name),
        })
    except Exception as exc:
        return _error(f"Multivariate detection failed: {exc}", 500)


@app.route("/api/anomalies/contextual", methods=["GET"])
def anomalies_contextual():
    """Return the latest contextual (Uganda seasonal) anomaly report.

    Anomalies are scored against each farm's own seasonal baseline:
      wet_long (Mar-May): +20% expected → drops are anomalous
      dry_long (Jun-Aug, Jan-Feb): -25% expected → drops are normal
      wet_short (Oct-Nov): +10% expected
      transition (Sep, Dec): neutral

    Campaign-window suppression removes false positives from scheduled
    batch treatments / vaccinations (±3 days around each campaign).

    Query params:
      severity : str — filter 'high' | 'medium' | 'low' (optional)
      farm_id  : int — filter to one farm (optional)
      season   : str — filter 'wet_long' | 'dry_long' | 'wet_short' | 'transition' (optional)
    """
    path = _latest_file("anomalies", "contextual_anomaly")
    if not path:
        return _error("No contextual report found. Run: python -m anomaly.contextual")
    data = _load_json(path)
    if data is None:
        return _error("Failed to parse contextual report", 500)

    signals = data.get("signals", [])
    top     = data.get("top_anomalies", [])

    severity = request.args.get("severity")
    farm_id  = request.args.get("farm_id")
    season   = request.args.get("season")

    if severity:
        signals = [s for s in signals if s.get("severity") == severity]
    if farm_id:
        try:
            fid = int(farm_id)
            signals = [s for s in signals if s.get("entity_id") == fid]
            top     = [t for t in top     if t.get("farm_id")   == fid]
        except (ValueError, TypeError):
            pass
    if season:
        top = [t for t in top if t.get("season") == season]

    return jsonify({
        "generated_at":     data.get("generated_at"),
        "days_analyzed":    data.get("days_analyzed"),
        "farms_processed":  data.get("farms_processed"),
        "summary":          data.get("summary"),
        "suppressed_count": data.get("suppressed_count"),
        "signals_returned": len(signals),
        "signals":          signals,
        "top_anomalies":    top[:20],
    })


@app.route("/api/anomalies/contextual/run", methods=["POST"])
def anomalies_contextual_run():
    """Trigger a fresh contextual detection run.

    Body params (JSON, optional):
      days_back : int — training window (default 180)
    """
    try:
        from anomaly.contextual import run_contextual_detection, save_contextual_result
        body = request.get_json(silent=True) or {}
        days_back = int(body.get("days_back", 180))
        days_back = max(30, min(730, days_back))
        result = run_contextual_detection(days_back=days_back)
        path   = save_contextual_result(result)
        return jsonify({
            "status":            "ok",
            "farms_processed":   result.farms_processed,
            "anomalies_flagged": len(result.signals),
            "suppressed":        result.suppressed_count,
            "summary":           result.summary,
            "saved_to":          str(path.name),
        })
    except Exception as exc:
        return _error(f"Contextual detection failed: {exc}", 500)


@app.route("/api/events/stream", methods=["POST"])
def events_stream():
    """Receive a batch of new events from Laravel and score them in real-time.

    Called by Laravel after each batch of events is saved. Runs incremental
    HalfSpaceTrees (or z-score fallback) per farm. Fires a StreamingAlert if
    a farm scores above 0.8 for 3 consecutive events.

    Body (JSON):
      {
        "events": [
          {"farm_id": 186, "type": "Milking", "milk": 12.5, "weight": null, ...},
          ...
        ]
      }

    Response:
      {
        "status":      "ok",
        "scored":      N,
        "new_alerts":  K,
        "alerts":      [{farm_id, triggered_at, anomaly_score, message, ...}]
      }
    """
    try:
        from anomaly.streaming import score_events
        from dataclasses import asdict
        validated, err = validate_body(StreamEventsRequest, request.get_json(silent=True))
        if err:
            return err
        alerts, scored = score_events(validated.events)
        return jsonify({
            "status":     "ok",
            "scored":     scored,
            "new_alerts": len(alerts),
            "alerts":     [asdict(a) for a in alerts],
        })
    except Exception as exc:
        return _error(f"Streaming score failed: {exc}", 500)


@app.route("/api/anomalies/streaming/status", methods=["GET"])
def streaming_status():
    """Return current streaming anomaly detector status and recent score trend.

    Query params:
      farm_id : int — filter to a single farm (optional)
    """
    try:
        from anomaly.streaming import get_streaming_status
        farm_id = request.args.get("farm_id")
        fid = int(farm_id) if farm_id else None
        return jsonify(get_streaming_status(farm_id=fid))
    except Exception as exc:
        return _error(f"Streaming status failed: {exc}", 500)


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
    """Return the latest 7-day milk forecast per farm (v1 Linear Regression)."""
    path = _latest_file("models", "milk_forecast")
    if not path:
        return _error("No forecast found. Run: python -m models.train_milk_forecast")
    data = _load_json(path)
    if data is None:
        return _error("Failed to parse forecast file", 500)
    return jsonify(data)


@app.route("/api/forecast/milk/v2", methods=["GET"])
def forecast_milk_v2():
    """Return the latest 30-day milk forecast with uncertainty bands (v2 Prophet/LightGBM).

    Picks the newest milk_forecast_v2_*.json. Each farm record includes:
      forecast[].yhat_lower, yhat_upper  — 90% prediction interval
      cv_mae, cv_rmse                    — rolling-origin CV accuracy
      model_backend                      — prophet | lightgbm | ridge
      regressors_used                    — extra signals incorporated

    Query params:
      farm_id : int — filter to a single farm (optional)
    """
    path = _latest_file("models", "milk_forecast_v2")
    if not path:
        return _error("No v2 forecast found. Run: python -m models.train_milk_forecast_v2")
    data = _load_json(path)
    if data is None:
        return _error("Failed to parse v2 forecast file", 500)

    farm_id = request.args.get("farm_id")
    if farm_id:
        try:
            fid = int(farm_id)
            data = dict(data)
            data["forecasts"] = [f for f in data.get("forecasts", []) if f.get("farm_id") == fid]
        except (ValueError, TypeError):
            pass

    return jsonify(data)


@app.route("/api/forecast/milk/v2/benchmark", methods=["GET"])
def forecast_milk_v2_benchmark():
    """Return v1 vs v2 rolling-origin CV benchmark from the latest v2 report."""
    path = _latest_file("models", "milk_forecast_v2")
    if not path:
        return _error("No v2 forecast found. Run: python -m models.train_milk_forecast_v2")
    data = _load_json(path)
    if data is None:
        return _error("Failed to parse v2 forecast file", 500)

    benchmark = data.get("benchmark", [])
    v2_wins = sum(1 for b in benchmark if b.get("winner") == "v2")
    v1_wins = sum(1 for b in benchmark if b.get("winner") == "v1")
    ties    = sum(1 for b in benchmark if b.get("winner") == "tie")
    return jsonify({
        "summary": {"v2_wins": v2_wins, "v1_wins": v1_wins, "ties": ties, "total_farms": len(benchmark)},
        "avg_cv_mae": data.get("avg_cv_mae"),
        "avg_cv_rmse": data.get("avg_cv_rmse"),
        "model_backend": data.get("model_backend"),
        "benchmark": benchmark,
    })


@app.route("/api/forecast/milk/accuracy", methods=["GET"])
def forecast_milk_accuracy():
    """Return per-farm MAPE by month and consecutive-week alert flags.

    Evaluates past forecast dates against actual milking events, then
    returns a monthly MAPE summary and any retraining alerts.

    Query params:
      months_back : int — how many months of history to summarise (default 3)
      evaluate    : bool — if '1', run a fresh evaluation pass first (default 0)
    """
    try:
        from models.forecast_accuracy_tracker import (
            evaluate_latest_forecast, get_accuracy_summary
        )
        if request.args.get("evaluate", "0") == "1":
            new_rows = evaluate_latest_forecast()
            evaluated = len(new_rows)
        else:
            evaluated = None

        months_back = int(request.args.get("months_back", 3))
        months_back = max(1, min(24, months_back))
        summary = get_accuracy_summary(months_back=months_back)
        if evaluated is not None:
            summary["newly_evaluated_pairs"] = evaluated
        return jsonify(summary)
    except Exception as exc:
        return _error(f"Accuracy summary failed: {exc}", 500)


@app.route("/api/forecast/milk/accuracy/evaluate", methods=["POST"])
def forecast_milk_accuracy_evaluate():
    """Trigger a one-shot forecast accuracy evaluation pass (background-safe).

    Compares all past forecast dates in the newest forecast file against
    actual milking events and writes new rows to milk_forecast_accuracy_log.
    Idempotent — already-logged (farm, date, run_ts) triplets are skipped.
    """
    try:
        from models.forecast_accuracy_tracker import evaluate_latest_forecast
        new_rows = evaluate_latest_forecast()
        return jsonify({"status": "ok", "new_pairs_scored": len(new_rows)})
    except Exception as exc:
        return _error(f"Evaluation failed: {exc}", 500)


@app.route("/api/risk/uncertainty/summary", methods=["GET"])
def risk_uncertainty_summary():
    """Return disease risk scores with Wilson 95% confidence intervals.

    Reads the latest v2 (or v1 fallback) disease risk report and enriches
    each animal record with lower_bound, upper_bound, and n_observations.
    Records with fewer than 10 observations are flagged as insufficient_data.

    Query params:
      limit : int — max animals to return (default 100)
    """
    try:
        from models.uncertainty import add_uncertainty, MIN_OBSERVATIONS

        limit = int(request.args.get("limit", 100))
        limit = max(1, min(500, limit))

        # Try v2 first, then v1
        path = _latest_file("models", "disease_risk_v2") or _latest_file("models", "disease_risk")
        if not path:
            return _error("No disease risk data found. Run train_disease_risk or train_disease_risk_v2.", 404)
        data = _load_json(path)
        if data is None:
            return _error("Failed to parse disease risk file", 500)

        per_animal = data.get("per_animal_risk", [])[:limit]
        if not per_animal:
            top_risks = data.get("top_risks", [])[:limit]
            enriched = []
            for r in top_risks:
                n_obs = r.get("events_total", 0) or 10
                unc = add_uncertainty(
                    risk_score=float(r.get("risk_probability", r.get("risk_score", 0.5))),
                    n_observations=int(n_obs),
                )
                enriched.append({**r, **{
                    "confidence_interval": {
                        "lower_bound": unc.lower_bound,
                        "upper_bound": unc.upper_bound,
                        "interval_width": unc.interval_width,
                        "confidence_level": "95%",
                        "method": unc.method,
                    },
                    "n_observations": unc.n_observations,
                    "uncertainty_status": unc.status,
                }})
        else:
            # v2 per_animal records — n_observations comes from shap/feature data
            # Use a default estimate of 30 obs if not present
            enriched = []
            for r in per_animal:
                n_obs = int(r.get("n_observations", 30))
                unc = add_uncertainty(
                    risk_score=float(r.get("risk_score", 0.5)),
                    n_observations=n_obs,
                )
                enriched.append({**r, **{
                    "confidence_interval": {
                        "lower_bound": unc.lower_bound,
                        "upper_bound": unc.upper_bound,
                        "interval_width": unc.interval_width,
                        "confidence_level": "95%",
                        "method": unc.method,
                    },
                    "n_observations": n_obs,
                    "uncertainty_status": unc.status,
                }})

        return _ok({
            "model_type": data.get("model_type", "unknown"),
            "generated_at": data.get("generated_at"),
            "n_records": len(enriched),
            "min_observations_threshold": MIN_OBSERVATIONS,
            "records": enriched,
        })
    except Exception as exc:
        return _error(str(exc), 500)


@app.route("/api/risk/labels/readiness", methods=["GET"])
def risk_labels_readiness():
    """Check whether enough vet-confirmed labels exist to train supervised risk models.

    Returns readiness status for both disease and mortality, including how many
    more labels are needed and how many collection days remain before the
    minimum 90-day window is satisfied.
    """
    try:
        from features.label_pipeline import check_label_readiness
        return _ok(check_label_readiness())
    except Exception as exc:
        return _error(str(exc), 500)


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


@app.route("/api/risk/disease/v2", methods=["GET"])
def risk_disease_v2():
    """Return the latest XGBoost-based disease risk report (v2).

    Falls back to proxy model output when labels are insufficient.
    """
    path = _latest_file("models", "disease_risk_v2")
    if not path:
        return _error(
            "No disease risk v2 output found. Run: python -m models.train_disease_risk_v2",
            404,
        )
    data = _load_json(path)
    if data is None:
        return _error("Failed to parse disease risk v2 file", 500)
    return _ok(data)


@app.route("/api/risk/disease/explain/<int:animal_id>", methods=["GET"])
def risk_disease_explain(animal_id: int):
    """Return SHAP explanation for a specific animal's disease risk score.

    Reads from the latest v2 report. Returns the top-3 contributing features
    and their direction (risk-increasing vs risk-decreasing).
    """
    path = _latest_file("models", "disease_risk_v2")
    if not path:
        return _error("No disease risk v2 output. Run train_disease_risk_v2 first.", 404)
    data = _load_json(path)
    if data is None:
        return _error("Failed to parse disease risk v2 file", 500)
    if data.get("model_type") != "xgboost":
        return _error(
            "SHAP explanations only available for XGBoost model. "
            "Current model is proxy-based (insufficient labels).",
            400,
        )
    per_animal = data.get("per_animal_risk", [])
    animal_record = next((r for r in per_animal if r.get("animal_id") == animal_id), None)
    if animal_record is None:
        return _error(f"Animal {animal_id} not found in risk report", 404)
    return _ok({
        "animal_id": animal_id,
        "risk_score": animal_record["risk_score"],
        "risk_level": animal_record["risk_level"],
        "shap_top3": animal_record.get("shap_top3", []),
        "model_version": data.get("model_version"),
        "generated_at": data.get("generated_at"),
    })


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
    submit_feedback as submit_animal_face_feedback,
    attach_training_images,
    training_image_absolute_path,
    update_training_image_flags,
    get_confidence_trend_for_animal,
    list_model_versions,
    activate_model_version,
    run_drift_check,
    get_drift_trend,
    enroll_animals_from_gallery_batch,
    enroll_animals_from_gallery_stream,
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
        return _ok([])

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
        return _ok(records)
    except Exception as exc:
        return _error(str(exc), 500)


@app.route("/api/monitoring/farms", methods=["GET"])
def monitoring_list_farms():
    """GET /api/monitoring/farms — list all enrolled farm monitoring profiles."""
    active_only = request.args.get("active_only", "true").lower() != "false"
    try:
        profiles = list_profiles(active_only=active_only)
        return _ok(profiles)
    except Exception as exc:
        return _error(str(exc), 500)


@app.route("/api/monitoring/kpis", methods=["GET"])
def monitoring_kpi_catalog():
    """GET /api/monitoring/kpis — return the monitoring KPI catalog metadata."""
    try:
        rows = list_kpi_catalog()
        return _ok(rows)
    except Exception as exc:
        return _error(str(exc), 500)


@app.route("/api/monitoring/farms/<int:farm_id>", methods=["GET"])
def monitoring_get_farm(farm_id: int):
    """GET /api/monitoring/farms/<farm_id> — get the monitoring profile for a farm."""
    try:
        profile = get_profile(farm_id)
        if profile is None:
            return _error(f"No monitoring profile found for farm_id={farm_id}", 404)
        return _ok(profile)
    except Exception as exc:
        return _error(str(exc), 500)


@app.route("/api/monitoring/farms", methods=["POST"])
def monitoring_upsert_farm():
    """POST /api/monitoring/farms — create or update a monitoring profile.

    Body (JSON): { farm_id: int, ...benchmark_fields }
    """
    validated, err = validate_body(MonitoringProfileCreate, request.get_json(force=True, silent=True))
    if err:
        return err
    try:
        result = upsert_profile(validated.model_dump())
        return _ok(result, http_code=201)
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
        return _ok(None, f"Farm {farm_id} monitoring deactivated.")
    except Exception as exc:
        return _error(str(exc), 500)


@app.route("/api/monitoring/farms/<int:farm_id>/evaluate", methods=["GET"])
def monitoring_evaluate_farm(farm_id: int):
    """GET /api/monitoring/farms/<farm_id>/evaluate — run live KPI evaluation for a farm."""
    try:
        result = evaluate_farm(farm_id)
        return _ok(result.to_dict())
    except Exception as exc:
        return _error(str(exc), 500)


@app.route("/api/monitoring/evaluate-all", methods=["GET"])
def monitoring_evaluate_all():
    """GET /api/monitoring/evaluate-all — evaluate all active monitored farms."""
    try:
        results = evaluate_all()
        return _ok(results)
    except Exception as exc:
        return _error(str(exc), 500)


@app.route("/api/monitoring/live/run", methods=["POST"])
def monitoring_live_run():
    """POST /api/monitoring/live/run — execute and persist a live monitoring run."""
    body = request.get_json(force=True, silent=True) or {}
    # Support comma-separated farm_ids string from legacy clients before Pydantic validation
    if isinstance(body.get("farm_ids"), str):
        body["farm_ids"] = [int(x) for x in body["farm_ids"].split(",") if x.strip().isdigit()]
    validated, err = validate_body(LiveRunRequest, body)
    if err:
        return err
    farm_ids = validated.farm_ids
    run_mode = validated.run_mode
    trigger_source = validated.trigger_source
    existing_snapshot_behavior = validated.existing_snapshot_behavior
    force_override_reset = validated.force_override_reset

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
        return _ok(payload, http_code=201)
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
        return _ok(payload)
    except Exception as exc:
        return _error(str(exc), 500)


@app.route("/api/monitoring/live/farms/<int:farm_id>/latest", methods=["GET"])
def monitoring_live_farm_latest(farm_id: int):
    """GET /api/monitoring/live/farms/<farm_id>/latest — latest snapshot + KPI details + alerts."""
    try:
        payload = get_latest_farm_snapshot(farm_id)
        if payload is None:
            return _error(f"No live monitoring snapshot found for farm_id={farm_id}", 404)
        return _ok(payload)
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
        return _ok(rows)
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
        return _ok(rows)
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
        return _ok(row)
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
        return _ok(rows)
    except Exception as exc:
        return _error(str(exc), 500)


@app.route("/api/monitoring/resolutions", methods=["POST"])
def monitoring_create_resolution():
    """POST /api/monitoring/resolutions — create an issue resolution record."""
    validated, err = validate_body(ResolutionCreate, request.get_json(force=True, silent=True))
    if err:
        return err
    try:
        row = create_issue_resolution(validated.model_dump())
        return _ok(row, http_code=201)
    except ValueError as exc:
        return _error(str(exc), 400)
    except Exception as exc:
        return _error(str(exc), 500)


@app.route("/api/monitoring/resolutions/<int:resolution_id>", methods=["DELETE"])
def monitoring_delete_resolution(resolution_id: int):
    """DELETE /api/monitoring/resolutions/<id> — remove a resolution (unresolve)."""
    try:
        result = unresolve_kpi_result(resolution_id)
        return _ok(result)
    except ValueError as exc:
        return _error(str(exc), 404)
    except Exception as exc:
        return _error(str(exc), 500)


@app.route("/api/monitoring/snapshots/<int:snapshot_id>/resolutions", methods=["GET"])
def monitoring_snapshot_resolutions(snapshot_id: int):
    """GET /api/monitoring/snapshots/<snapshot_id>/resolutions — list overrides for a snapshot."""
    try:
        rows = get_snapshot_resolutions(snapshot_id)
        return _ok(rows)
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
    validated, err = validate_body(KpiResolveRequest, request.get_json(force=True, silent=True))
    if err:
        return err
    try:
        result = resolve_kpi_result(snapshot_id, kpi_name, validated.model_dump())
        return _ok(result, http_code=201)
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
        return _ok(rows)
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
        return _ok(rows)
    except Exception as exc:
        return _error(str(exc), 500)


@app.route("/api/monitoring/snapshots/runs/<int:run_id>", methods=["GET"])
def monitoring_snapshots_run_detail(run_id: int):
    """GET /api/monitoring/snapshots/runs/<run_id> — all farm snapshots for a specific run."""
    try:
        payload = get_run_snapshots(run_id)
        if payload is None:
            return _error(f"Monitoring run not found: id={run_id}", 404)
        return _ok(payload)
    except Exception as exc:
        return _error(str(exc), 500)


@app.route("/api/monitoring/snapshots/<int:snapshot_id>", methods=["DELETE"])
def monitoring_snapshots_delete(snapshot_id: int):
    """DELETE /api/monitoring/snapshots/<snapshot_id> — remove one farm snapshot."""
    try:
        result = delete_snapshot(snapshot_id)
        return _ok(result)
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
        return _ok(rows)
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
        return _ok(rows)
    except Exception as exc:
        return _error(str(exc), 500)


@app.route("/api/animal-face/training/sessions", methods=["POST"])
def animal_face_training_session_create():
    """Create a new training session from selected existing animals."""
    validated, err = validate_body(TrainSessionCreate, request.get_json(force=True, silent=True) or {})
    if err:
        return err
    try:
        row = create_training_session(validated.model_dump(exclude_none=True))
        return _ok(row, http_code=201)
    except ValueError as exc:
        return _error(str(exc), 400)
    except Exception as exc:
        return _error(str(exc), 500)


@app.route("/api/animal-face/training/selected-animals", methods=["GET"])
def animal_face_selected_animals_list():
    """Return animals currently selected in training sidebar."""
    try:
        rows = list_selected_training_animals()
        return _ok(rows)
    except Exception as exc:
        return _error(str(exc), 500)


@app.route("/api/animal-face/training/selected-animals", methods=["POST"])
def animal_face_selected_animals_save():
    """Save selected training animals from click-to-select table interactions."""
    validated, err = validate_body(SelectedAnimalsRequest, request.get_json(force=True, silent=True) or {})
    if err:
        return err
    try:
        rows = save_selected_training_animals(validated.animal_ids)
        return _ok(rows)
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
        return _ok(row)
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
        return _ok(row)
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
        return _ok(row)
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
        return _ok(row)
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
        return _ok(row)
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
        return _ok(row)
    except ValueError as exc:
        return _error(str(exc), 404)
    except Exception as exc:
        return _error(str(exc), 500)


@app.route("/api/animal-face/detect", methods=["POST"])
@detect_limit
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
        return _ok(result)
    except ValueError as exc:
        return _error(str(exc), 400)
    except Exception as exc:
        return _error(str(exc), 500)


@app.route("/api/animal-face/feedback", methods=["POST"])
def animal_face_feedback():
    """Capture user feedback for prediction correctness."""
    validated, err = validate_body(FeedbackCreate, request.get_json(force=True, silent=True))
    if err:
        return err
    try:
        row = submit_animal_face_feedback(validated.model_dump())
        return _ok(row, http_code=201)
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
        return _ok(result, http_code=201)
    except ValueError as exc:
        return _error(str(exc), 400)
    except Exception as exc:
        return _error(str(exc), 500)


@app.route("/api/animal-face/enroll-from-gallery/stream", methods=["POST"])
def animal_face_enroll_from_gallery_stream():
    """SSE stream of per-animal enrollment progress.

    Body: { "animal_ids": [int], "limit": int }
    Events: { step, progress, total, animal_id?, success?, imported?, error?, message }
    Final:  { step:"done", success, failed, total_imported, message }
    """
    body = request.get_json(force=True, silent=True) or {}
    animal_ids = body.get("animal_ids") or []
    if not isinstance(animal_ids, list) or len(animal_ids) == 0:
        return _error("animal_ids must be a non-empty list of integers", 400)
    try:
        limit = max(1, min(50, int(body.get("limit", 12))))
    except (TypeError, ValueError):
        return _error("limit must be an integer", 400)

    gen = enroll_animals_from_gallery_stream(
        [int(aid) for aid in animal_ids], limit=limit
    )
    return Response(
        stream_with_context(gen),
        content_type="text/event-stream",
        headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"},
    )


@app.route("/api/animal-face/enroll-from-gallery", methods=["POST"])
def animal_face_enroll_from_gallery():
    """Batch-enroll animals using their existing Laravel gallery images.

    No need to add them to the training portal first — this is the one-tap
    mobile path.  Body: { "animal_ids": [int], "limit": int, "auto_retrain": bool }
    """
    body = request.get_json(force=True, silent=True) or {}
    animal_ids = body.get("animal_ids") or []
    if not isinstance(animal_ids, list) or len(animal_ids) == 0:
        return _error("animal_ids must be a non-empty list of integers", 400)
    try:
        limit = max(1, min(50, int(body.get("limit", 12))))
    except (TypeError, ValueError):
        return _error("limit must be an integer", 400)
    auto_retrain = bool(body.get("auto_retrain", False))
    try:
        result = enroll_animals_from_gallery_batch(
            [int(aid) for aid in animal_ids],
            limit=limit,
            auto_retrain=auto_retrain,
        )
        return _ok(result)
    except Exception as exc:
        return _error(str(exc), 500)


@app.route("/api/animal-face/predictions", methods=["GET"])
def animal_face_predictions():
    """Return recent prediction events with full schema (top5, scores, feedback status)."""
    try:
        limit = max(1, min(200, int(request.args.get("limit", 50))))
        return _ok(list_predictions(limit))
    except Exception as exc:
        return _error(str(exc), 500)


@app.route("/api/animal-face/embeddings/cache", methods=["GET"])
def animal_face_embeddings_cache():
    """Return mean embedding per animal for offline cosine-similarity matching.

    Intended for Flutter's offline prediction cache. Response is a list of
    {animal_id, embedding: [float, ...], n_images} objects — one per enrolled
    animal.  Limit via ?limit=50 (default 50).
    """
    try:
        from models.animal_face.pipeline import get_pipeline
        import numpy as np

        limit = max(1, min(200, int(request.args.get("limit", 50))))
        pipeline = get_pipeline()

        if not pipeline._is_loaded or not hasattr(pipeline, "store"):
            return _ok([], "No trained model — embedding cache is empty")

        records = pipeline.store._records
        if not records:
            return _ok([], "No embeddings in store")

        # Group by animal_id and average
        from collections import defaultdict
        by_animal: dict[int, list] = defaultdict(list)
        for rec in records:
            by_animal[rec.animal_id].append(rec.embedding)

        result = []
        for aid, embs in sorted(by_animal.items()):
            mean_emb = np.mean(np.stack(embs, axis=0), axis=0)
            # L2-normalise mean before sending
            norm = np.linalg.norm(mean_emb)
            if norm > 0:
                mean_emb = mean_emb / norm
            result.append({
                "animal_id": int(aid),
                "n_images": len(embs),
                "embedding": mean_emb.tolist(),
            })
            if len(result) >= limit:
                break

        return _ok(result, f"{len(result)} animal embeddings")
    except Exception as exc:
        return _error(str(exc), 500)


@app.route("/api/animal-face/experiments", methods=["GET"])
def animal_face_experiments():
    """Return MLflow / JSONL experiment run history."""
    try:
        limit = max(1, min(100, int(request.args.get("limit", 20))))
        return _ok(list_experiment_runs(limit))
    except Exception as exc:
        return _error(str(exc), 500)


@app.route("/api/animal-face/retrain", methods=["POST"])
@retrain_limit
def animal_face_retrain():
    """Start a full retrain job asynchronously."""
    try:
        result = start_retrain_job(source="manual")
        status_code = 202 if result.get("started") else 200
        return _ok(result, http_code=status_code)
    except ValueError as exc:
        return _error(str(exc), 400)
    except Exception as exc:
        return _error(str(exc), 500)


@app.route("/api/animal-face/retrain/from-disk", methods=["POST"])
@retrain_limit
def animal_face_retrain_from_disk():
    """Start a full retrain using images discovered on disk (no portal queue needed)."""
    try:
        from controllers.animal_face_controller import _discover_portal_animals_from_disk, start_retrain_job
        animals = _discover_portal_animals_from_disk()
        if not animals:
            return _error("No animal image folders found on disk.", 400)
        result = start_retrain_job(source="disk")
        result["disk_animals_found"] = len(animals)
        http_code = 202 if result.get("started") else 200
        return _ok(result, http_code=http_code)
    except ValueError as exc:
        return _error(str(exc), 400)
    except Exception as exc:
        return _error(str(exc), 500)


@app.route("/api/animal-face/retrain/from-feedback", methods=["POST"])
@retrain_limit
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
        return _ok(get_retrain_job_status())
    except Exception as exc:
        return _error(str(exc), 500)


@app.route("/api/animal-face/retrain/stream", methods=["GET"])
def animal_face_retrain_stream():
    """Server-Sent Events stream for retrain progress.

    Emits one JSON event per second while a job is running, then a final
    ``done`` event when status is completed/failed/idle.  Flutter can listen
    with an HTTP client chunked-read loop.

    Event format (newline-delimited JSON):
        {"step": "training", "progress": 45, "total": 100, "message": "..."}
        {"step": "done",     "progress": 100, "total": 100, "status": "completed", ...}
    """
    import time as _time

    from controllers.animal_face_controller import get_retrain_job_status

    def _generate():
        MAX_IDLE_POLLS = 5   # stop after 5 consecutive idle polls (no job running)
        idle_count = 0
        while True:
            state = get_retrain_job_status()
            status = state.get("status", "idle")
            stage  = state.get("stage", "idle")
            prog   = int(state.get("progress", 0))
            msg    = state.get("message", "")

            if status in ("idle",) and stage == "idle":
                idle_count += 1
                if idle_count >= MAX_IDLE_POLLS:
                    event = json.dumps({
                        "step": "idle", "progress": 0, "total": 100,
                        "message": "No active retrain job.",
                    })
                    yield f"data: {event}\n\n"
                    break
            else:
                idle_count = 0

            event_data: dict = {
                "step": stage,
                "progress": prog,
                "total": 100,
                "message": msg,
                "status": status,
            }

            if status in ("completed", "failed"):
                result = state.get("result") or {}
                event_data["step"] = "done"
                event_data["accuracy_before"] = result.get("accuracy_before")
                event_data["accuracy_after"]  = result.get("top1_accuracy") or result.get("accuracy_after")
                event_data["error"] = state.get("error")
                yield f"data: {json.dumps(event_data)}\n\n"
                break

            yield f"data: {json.dumps(event_data)}\n\n"
            _time.sleep(1)

    return Response(
        _generate(),
        mimetype="text/event-stream",
        headers={
            "Cache-Control": "no-cache",
            "X-Accel-Buffering": "no",  # disable nginx buffering
        },
    )


@app.route("/api/experiments", methods=["GET"])
def experiments_list():
    """List animal-face training runs from the experiment tracker.

    Query params:
      n     : int  — max runs to return (default 20, max 100)
      best  : bool — if 'true', also return the best run by top1_accuracy

    Returns the local JSONL runs (always available) merged with MLflow metadata
    when the tracking URI is reachable.
    """
    try:
        from models.animal_face.pipeline import get_pipeline
        pipeline = get_pipeline()
        n = min(int(request.args.get("n", 20)), 100)
        runs = pipeline.tracker.list_runs(n=n)
        result: dict = {"runs": runs, "count": len(runs)}
        if request.args.get("best", "").lower() == "true":
            result["best_run"] = pipeline.tracker.get_best_run("top1_accuracy")
        return jsonify({"code": "1", "message": "ok", "data": result})
    except Exception as exc:
        return jsonify({"code": "0", "message": str(exc), "data": None}), 500


@app.route("/api/animal-face/retrain/history", methods=["GET"])
def animal_face_retrain_history():
    """Return persistent retrain job history (all past jobs, newest first).

    Query params:
      limit : int — max jobs to return (default 20)
    """
    try:
        from api.tasks import list_recent_jobs
        limit = int(request.args.get("limit", 20))
        limit = max(1, min(100, limit))
        return _ok(list_recent_jobs(limit=limit))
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
        return _ok({})
    try:
        result = lookup_animals_by_ids(ids)
        return _ok(result)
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
        return _ok(data)
    except ValueError as exc:
        return _error(str(exc), 404)
    except Exception as exc:
        return _error(str(exc), 500)


@app.route("/api/animal-face/training/animals/form-options", methods=["GET"])
def animal_face_training_form_options():
    """Return selectable form options for animal editor controls."""
    try:
        data = get_animal_form_options()
        return _ok(data)
    except Exception as exc:
        return _error(str(exc), 500)


@app.route("/api/animal-face/training/animals/<int:animal_id>/basic-info", methods=["POST", "PATCH"])
def animal_face_training_update_basic_info(animal_id: int):
    """Update editable animal fields used in training workflow."""
    body = request.get_json(force=True, silent=True) or {}
    try:
        data = update_animal_basic_info(animal_id=animal_id, payload=body)
        return _ok(data)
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
        return _ok(data)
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
        return _ok(data)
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
        return _ok(data)
    except ValueError as exc:
        return _error(str(exc), 400)
    except Exception as exc:
        return _error(str(exc), 500)


@app.route("/api/animal-face/training/animals/<int:animal_id>/remote-gallery/<int:image_id>", methods=["DELETE"])
def animal_face_training_remote_gallery_delete(animal_id: int, image_id: int):
    """Delete one image from remote Laravel gallery."""
    try:
        data = remote_gallery_delete(animal_id=animal_id, image_id=image_id)
        return _ok(data)
    except ValueError as exc:
        return _error(str(exc), 400)
    except Exception as exc:
        return _error(str(exc), 500)


@app.route("/api/animal-face/model/status", methods=["GET"])
def animal_face_model_status():
    """Return model readiness, training sessions, and training-data stats for dashboard UI."""
    try:
        return _ok(get_model_status())
    except Exception as exc:
        return _error(str(exc), 500)


@app.route("/api/animal-face/versions", methods=["GET"])
def animal_face_versions_list():
    """List model version history with status and accuracy metrics."""
    try:
        limit = int(request.args.get("limit", 20))
        return _ok(list_model_versions(limit=limit))
    except Exception as exc:
        return _error(str(exc), 500)


@app.route("/api/animal-face/versions/<version_uuid>/activate", methods=["POST"])
def animal_face_version_activate(version_uuid: str):
    """Manually activate a specific model version (rollback / re-activate)."""
    try:
        result = activate_model_version(version_uuid)
        if not result["success"]:
            return _error(result["message"], 404)
        return _ok(result)
    except Exception as exc:
        return _error(str(exc), 500)


@app.route("/api/animal-face/confidence-trend/<int:animal_id>", methods=["GET"])
def animal_face_confidence_trend(animal_id: int):
    """Return per-animal recognition confidence trend and 7-day rolling average.

    Query params:
      days  : int  — lookback window in days (default 30)

    Response includes daily aggregates, rolling_7d_avg, accuracy, and a
    low_confidence_alert flag when rolling_7d_avg < 0.50.
    """
    try:
        days = int(request.args.get("days", 30))
        days = max(1, min(365, days))
        return _ok(get_confidence_trend_for_animal(animal_id, days=days))
    except Exception as exc:
        return _error(str(exc), 500)


@app.route("/api/animal-face/drift/check", methods=["POST"])
def animal_face_drift_check():
    """Run an MMD+PSI drift check comparing recent inference vs training distribution.

    Persists the result to the model_drift_log DB table.
    Returns drift_detected=True with reasons if MMD² > 0.05 or max PSI > 0.20.
    """
    try:
        result = run_drift_check()
        return _ok(result, "Drift check complete")
    except Exception as exc:
        return _error(str(exc), 500)


@app.route("/api/animal-face/drift/trend", methods=["GET"])
def animal_face_drift_trend():
    """Return drift check history from the model_drift_log table.

    Query params:
      days : int — lookback window in days (default 30)
    """
    try:
        days = int(request.args.get("days", 30))
        days = max(1, min(365, days))
        return _ok(get_drift_trend(days=days))
    except Exception as exc:
        return _error(str(exc), 500)


# ============================================================================
# General model feedback endpoint
# ============================================================================

@app.route("/api/feedback", methods=["POST"])
def submit_feedback():
    """Accept user feedback for any prediction type (disease, milk, mortality, growth).

    Body (JSON):
      model_type   : str  — "disease_risk" | "milk_forecast" | "mortality_risk" | "growth"
      entity_id    : int  — animal_id or farm_id the prediction was for
      entity_type  : str  — "animal" | "farm"
      prediction   : any  — the value that was predicted (for logging)
      label        : any  — the correct outcome the user observed
      user_id      : int  — the reporting user (optional)
      notes        : str  — free-text context (optional)
    """
    try:
        body = request.get_json(force=True, silent=True) or {}
        model_type  = str(body.get("model_type", "")).strip()
        entity_id   = body.get("entity_id")
        entity_type = str(body.get("entity_type", "animal")).strip()
        prediction  = body.get("prediction")
        label       = body.get("label")
        user_id     = body.get("user_id")
        notes       = str(body.get("notes", "")).strip()

        if not model_type:
            return _error("model_type is required", 400)
        if entity_id is None:
            return _error("entity_id is required", 400)

        # Persist to a JSONL log so the feedback can be used for future retraining
        feedback_dir = get_output_path("feedback")
        feedback_dir.mkdir(parents=True, exist_ok=True)
        feedback_file = feedback_dir / f"feedback_{model_type}.jsonl"

        record = {
            "model_type":  model_type,
            "entity_id":   entity_id,
            "entity_type": entity_type,
            "prediction":  prediction,
            "label":       label,
            "user_id":     user_id,
            "notes":       notes,
            "submitted_at": datetime.now(timezone.utc).isoformat(),
        }
        with feedback_file.open("a") as fh:
            fh.write(json.dumps(record) + "\n")

        logger.info("Feedback recorded: model=%s entity=%s/%s", model_type, entity_type, entity_id)
        return _ok({"recorded": True}, "Feedback recorded. Thank you!")
    except Exception as exc:
        logger.exception("Failed to record feedback")
        return _error(str(exc), 500)


@app.route("/api/feedback/<model_type>", methods=["GET"])
def get_feedback(model_type: str):
    """Return stored feedback records for a given model type.

    Query params:
      limit : int — max records to return (default 100, max 1000)
    """
    try:
        limit = min(int(request.args.get("limit", 100)), 1000)
        feedback_dir = get_output_path("feedback")
        feedback_file = feedback_dir / f"feedback_{model_type}.jsonl"
        if not feedback_file.exists():
            return _ok({"records": [], "count": 0})
        records = []
        with feedback_file.open() as fh:
            for line in fh:
                line = line.strip()
                if line:
                    try:
                        records.append(json.loads(line))
                    except json.JSONDecodeError:
                        continue
        records = records[-limit:]
        return _ok({"records": records, "count": len(records), "model_type": model_type})
    except Exception as exc:
        return _error(str(exc), 500)


# ============================================================================
# AI / ML endpoints — Drug Recommendation, Health Risk, Drug Anomaly, Survival
# ============================================================================

@app.route("/api/ai/drug-recommendation/<int:farm_id>", methods=["GET"])
def ai_drug_recommendation(farm_id: int):
    """Return drug demand forecast and order recommendations for a farm.

    Loads the most recent persisted drug demand report for this farm.
    If none exists, triggers a fresh training run (may be slow on first call).

    Query params:
      months_back   : int — training window in months (default 30)
      force_retrain : 1   — force fresh training even if cached report exists
    """
    try:
        from models.train_drug_demand import load_latest_report, get_drug_recommendations

        force = request.args.get("force_retrain", "0") == "1"
        report = None if force else load_latest_report(farm_id)

        if report is None:
            months_back = int(request.args.get("months_back", 30))
            months_back = max(6, min(60, months_back))
            logger.info("No cached drug demand report for farm %d — training now", farm_id)
            recommendations = get_drug_recommendations(farm_id=farm_id, months_back=months_back)
            return _ok({
                "farm_id": farm_id,
                "source": "fresh_training",
                "recommendations": [vars(r) if hasattr(r, "__dict__") else r
                                    for r in recommendations],
                "count": len(recommendations),
            })

        forecasts = report.get("forecasts", [])
        forecasts = [f for f in forecasts if f.get("farm_id") == farm_id or "farm_id" not in f]
        return _ok({
            "farm_id":         farm_id,
            "source":          "cached",
            "model_version":   report.get("model_version"),
            "generated_at":    report.get("generated_at"),
            "recommendations": forecasts,
            "count":           len(forecasts),
        })
    except Exception as exc:
        logger.exception("Drug recommendation failed for farm %d", farm_id)
        return _error(f"Drug recommendation failed: {exc}", 500)


@app.route("/api/ai/drug-recommendation/<int:farm_id>/run", methods=["POST"])
def ai_drug_recommendation_run(farm_id: int):
    """Trigger fresh drug demand training for a specific farm (synchronous).

    Body params (JSON, optional):
      months_back : int — training window (default 30)
    """
    try:
        from models.train_drug_demand import get_drug_recommendations
        body = request.get_json(silent=True) or {}
        months_back = int(body.get("months_back", 30))
        months_back = max(6, min(60, months_back))

        recommendations = get_drug_recommendations(farm_id=farm_id, months_back=months_back)
        return _ok({
            "status":          "ok",
            "farm_id":         farm_id,
            "months_back":     months_back,
            "recommendations": [vars(r) if hasattr(r, "__dict__") else r
                                for r in recommendations],
            "count":           len(recommendations),
        })
    except Exception as exc:
        logger.exception("Drug recommendation training failed for farm %d", farm_id)
        return _error(f"Training failed: {exc}", 500)


@app.route("/api/ai/health-risk/<int:farm_id>", methods=["GET"])
def ai_health_risk(farm_id: int):
    """Return cattle disease risk predictions for a farm.

    Reads the latest v2 (XGBoost/proxy) report from disk and filters
    per-animal scores to those belonging to the requested farm.

    Query params:
      min_risk : float — minimum risk score to include (0.0–1.0, default 0.0)
      limit    : int   — max animals to return (default 100)
    """
    try:
        # Use v2 report first; fall back to v1 baseline
        path = _latest_file("models", "disease_risk_v2") or _latest_file("models", "disease_risk")
        if not path:
            return _error(
                f"No health risk data found. "
                f"Run: python -m models.train_disease_risk_v2",
                404,
            )
        report = _load_json(path)
        if report is None:
            return _error("Failed to read health risk report from disk.", 500)

        min_risk = float(request.args.get("min_risk", 0.0))
        limit    = min(int(request.args.get("limit", 100)), 1000)

        per_animal = report.get("per_animal_risk", report.get("top_risks", []))
        # Filter by farm_id where available
        if per_animal and per_animal[0].get("farm_id") is not None:
            per_animal = [a for a in per_animal if a.get("farm_id") == farm_id]
        if min_risk > 0:
            per_animal = [a for a in per_animal
                          if (a.get("risk_score") or a.get("risk_probability") or 0) >= min_risk]
        per_animal = per_animal[:limit]

        return _ok({
            "farm_id":           farm_id,
            "model_type":        report.get("model_type", "unknown"),
            "generated_at":      report.get("generated_at"),
            "model_version":     report.get("model_version"),
            "cv_auc_mean":       report.get("cv_auc_mean"),
            "animals_scored":    report.get("animals_scored"),
            "high_risk_animals": report.get("high_risk_animals"),
            "per_animal_risk":   per_animal,
            "count":             len(per_animal),
        })
    except Exception as exc:
        logger.exception("Health risk query failed for farm %d", farm_id)
        return _error(f"Health risk query failed: {exc}", 500)


@app.route("/api/ai/health-risk/<int:farm_id>/run", methods=["POST"])
def ai_health_risk_run(farm_id: int):
    """Trigger fresh disease risk model training (synchronous, system-wide).

    The v2 model trains on all enrolled farms at once — farm_id is used
    for the response summary only.

    Body params (JSON, optional):
      days_back : int — training window in days (default 365)
    """
    try:
        from models.train_disease_risk_v2 import run_disease_risk_v2
        body     = request.get_json(silent=True) or {}
        days_back = int(body.get("days_back", 365))
        days_back = max(90, min(730, days_back))

        result = run_disease_risk_v2(days_back=days_back)
        return _ok({
            "status":            "ok",
            "farm_id":           farm_id,
            "days_back":         days_back,
            "model_type":        result.get("model_type"),
            "cv_auc_mean":       result.get("cv_auc_mean"),
            "animals_scored":    result.get("animals_scored"),
            "high_risk_animals": result.get("high_risk_animals"),
            "saved_to":          Path(result.get("_output_path", "")).name,
        })
    except ImportError as exc:
        return _error(f"Disease risk module not available: {exc}", 503)
    except Exception as exc:
        logger.exception("Health risk training failed for farm %d", farm_id)
        return _error(f"Training failed: {exc}", 500)


@app.route("/api/ai/drug-anomaly", methods=["GET"])
def ai_drug_anomaly():
    """Return drug usage anomaly signals (all enrolled farms or one farm).

    Loads the most recent persisted drug anomaly report.

    Query params:
      farm_id  : int — filter to a single farm (optional)
      severity : str — filter to 'high' | 'medium' | 'low' (optional)
    """
    try:
        from anomaly.drug_usage import load_latest_drug_anomaly_report

        farm_id_str = request.args.get("farm_id")
        farm_id = int(farm_id_str) if farm_id_str else None
        severity = request.args.get("severity")

        report = load_latest_drug_anomaly_report(farm_id=farm_id)
        if report is None:
            return _error(
                "No drug anomaly data. Run: python -m anomaly.drug_usage",
                404,
            )

        signals = report.get("signals", [])
        if farm_id:
            signals = [s for s in signals if s.get("entity_id") == farm_id]
        if severity:
            signals = [s for s in signals if s.get("severity") == severity]

        return _ok({
            "generated_at":    report.get("generated_at"),
            "months_analyzed": report.get("months_analyzed"),
            "farms_processed": report.get("farms_processed"),
            "total_signals":   report.get("total_signals"),
            "high_severity":   report.get("high_severity"),
            "medium_severity": report.get("medium_severity"),
            "low_severity":    report.get("low_severity"),
            "signals_returned": len(signals),
            "signals":         signals,
        })
    except Exception as exc:
        logger.exception("Drug anomaly API failed")
        return _error(f"Drug anomaly query failed: {exc}", 500)


@app.route("/api/ai/drug-anomaly/run", methods=["POST"])
def ai_drug_anomaly_run():
    """Trigger fresh drug anomaly detection (synchronous).

    Body params (JSON, optional):
      farm_id     : int — restrict to one farm (optional)
      months_back : int — training window (default 24)
    """
    try:
        from anomaly.drug_usage import run_drug_anomaly_detection, save_drug_anomaly_report
        body = request.get_json(silent=True) or {}
        farm_id = body.get("farm_id")
        if farm_id is not None:
            farm_id = int(farm_id)
        months_back = int(body.get("months_back", 24))
        months_back = max(6, min(60, months_back))

        report = run_drug_anomaly_detection(farm_id=farm_id, months_back=months_back)
        path = save_drug_anomaly_report(report)

        return _ok({
            "status":          "ok",
            "farm_id":         farm_id,
            "months_back":     months_back,
            "farms_processed": report.farms_processed,
            "total_signals":   report.total_signals,
            "high_severity":   report.high_severity,
            "medium_severity": report.medium_severity,
            "low_severity":    report.low_severity,
            "saved_to":        path.name,
        })
    except Exception as exc:
        logger.exception("Drug anomaly run failed")
        return _error(f"Drug anomaly detection failed: {exc}", 500)


@app.route("/api/ai/survival/<int:farm_id>", methods=["GET"])
def ai_survival_report(farm_id: int):
    """Return the latest cattle survival analysis report for a farm.

    Includes Kaplan-Meier breed curves, Cox PH hazard ratios, and RSF C-index.
    """
    try:
        from models.train_survival_model import load_latest_survival_report
        report = load_latest_survival_report(farm_id=farm_id)
        if report is None:
            return _error(
                f"No survival report for farm {farm_id}. "
                f"Run: python -m models.train_survival_model --farm {farm_id}",
                404,
            )
        return _ok(report)
    except ImportError as exc:
        return _error(f"Survival model module not available: {exc}", 503)
    except Exception as exc:
        logger.exception("Survival report query failed for farm %d", farm_id)
        return _error(f"Survival report query failed: {exc}", 500)


@app.route("/api/ai/survival/<int:farm_id>/run", methods=["POST"])
def ai_survival_run(farm_id: int):
    """Trigger fresh survival model training for a farm (synchronous)."""
    try:
        from models.train_survival_model import train_survival_model
        report = train_survival_model(farm_id=farm_id)
        return _ok({
            "status":      "ok",
            "farm_id":     farm_id,
            "n_animals":   getattr(report, "n_animals_total", None),
            "n_deaths":    getattr(report, "n_deaths", None),
            "rsf_c_index": getattr(report, "rsf_concordance_index", None),
        })
    except ImportError as exc:
        return _error(f"Survival model module not available: {exc}", 503)
    except Exception as exc:
        logger.exception("Survival training failed for farm %d", farm_id)
        return _error(f"Survival training failed: {exc}", 500)


# ============================================================================
# AI — Outbreak Detection
# ============================================================================

@app.route("/api/ai/outbreak-risk", methods=["GET"])
def ai_outbreak_report():
    """Return the latest district-level outbreak early-warning report.

    Query params:
      district_id : int — filter to one district (optional)
      farm_id     : int — filter to one farm (optional)
      level       : str — filter alert level: watch|warning|alert|critical (optional)
    """
    try:
        from models.train_outbreak_detector import load_latest_outbreak_report
        report = load_latest_outbreak_report()
        if report is None:
            return _error(
                "No outbreak report found. "
                "Run: python -m models.train_outbreak_detector",
                404,
            )

        district_id = request.args.get("district_id")
        farm_id     = request.args.get("farm_id")
        level       = request.args.get("level")

        district_alerts = report.get("district_alerts", [])
        farm_alerts     = report.get("farm_alerts", [])

        if district_id:
            try:
                did = int(district_id)
                district_alerts = [a for a in district_alerts if a.get("district_id") == did]
                farm_alerts     = [a for a in farm_alerts     if a.get("district_id") == did]
            except (ValueError, TypeError):
                pass
        if farm_id:
            try:
                fid = int(farm_id)
                farm_alerts = [a for a in farm_alerts if a.get("farm_id") == fid]
            except (ValueError, TypeError):
                pass
        if level:
            district_alerts = [a for a in district_alerts if a.get("alert_level") == level]
            farm_alerts     = [a for a in farm_alerts     if a.get("alert_level") == level]

        # Derive overall_level from severity counts stored in the JSON
        c = report.get("critical_count", 0) or 0
        a = report.get("alert_count",    0) or 0
        w = report.get("warning_count",  0) or 0
        wt = report.get("watch_count",   0) or 0
        overall = ("critical" if c > 0 else
                   "alert"    if a > 0 else
                   "warning"  if w > 0 else
                   "watch"    if wt > 0 else "none")

        return _ok({
            "generated_at":          report.get("generated_at"),
            "overall_level":         overall,
            "total_district_alerts": report.get("total_district_alerts", len(district_alerts)),
            "total_farm_alerts":     report.get("total_farm_alerts", len(farm_alerts)),
            "critical_count":        c,
            "alert_count":           a,
            "warning_count":         w,
            "watch_count":           wt,
            "district_alerts":       district_alerts,
            "farm_alerts":           farm_alerts[:50],
            "notes":                 report.get("notes", []),
        })
    except ImportError as exc:
        return _error(f"Outbreak detector module not available: {exc}", 503)
    except Exception as exc:
        logger.exception("Outbreak report query failed")
        return _error(f"Outbreak report query failed: {exc}", 500)


@app.route("/api/ai/outbreak-risk/run", methods=["POST"])
def ai_outbreak_run():
    """Trigger a fresh outbreak detection run (synchronous).

    Body params (JSON, optional):
      district_id : int — restrict to one district
      farm_id     : int — restrict to one farm
      months_back : int — look-back window (default 3)
    """
    try:
        from models.train_outbreak_detector import run_outbreak_detection
        body        = request.get_json(silent=True) or {}
        district_id = body.get("district_id")
        farm_id     = body.get("farm_id")
        months_back = int(body.get("months_back", 3))
        months_back = max(1, min(24, months_back))

        from models.train_outbreak_detector import save_outbreak_report
        report = run_outbreak_detection(
            district_id=int(district_id) if district_id else None,
            farm_id=int(farm_id) if farm_id else None,
            months_back=months_back,
        )
        saved = save_outbreak_report(report)
        # Derive overall level from severity counts
        if report.critical_count > 0:
            overall = "critical"
        elif report.alert_count > 0:
            overall = "alert"
        elif report.warning_count > 0:
            overall = "warning"
        elif report.watch_count > 0:
            overall = "watch"
        else:
            overall = "none"
        return _ok({
            "status":                "ok",
            "overall_level":         overall,
            "total_district_alerts": report.total_district_alerts,
            "total_farm_alerts":     report.total_farm_alerts,
            "critical_count":        report.critical_count,
            "alert_count":           report.alert_count,
            "warning_count":         report.warning_count,
            "watch_count":           report.watch_count,
            "saved_to":              saved.name,
        })
    except ImportError as exc:
        return _error(f"Outbreak detector module not available: {exc}", 503)
    except Exception as exc:
        logger.exception("Outbreak detection run failed")
        return _error(f"Outbreak detection run failed: {exc}", 500)


# ============================================================================
# AI — Causal Effects
# ============================================================================

@app.route("/api/ai/causal-effects/<int:farm_id>", methods=["GET"])
def ai_causal_effects_report(farm_id: int):
    """Return the latest causal treatment-effect estimates for a farm.

    Query params:
      drug : str — canonical drug name to filter (optional)
    """
    try:
        from models.train_causal_effects import load_latest_causal_report
        report = load_latest_causal_report(farm_id=farm_id)
        if report is None:
            return _error(
                f"No causal effects report for farm {farm_id}. "
                f"Run: python -m models.train_causal_effects --farm {farm_id}",
                404,
            )

        drug_filter = request.args.get("drug")
        effects = report.get("drug_effects", [])
        if drug_filter:
            effects = [e for e in effects if e.get("drug_canonical") == drug_filter]

        return _ok({
            "generated_at":    report.get("generated_at"),
            "farm_id":         report.get("farm_id"),
            "months_back":     report.get("months_back"),
            "n_drugs_analyzed": report.get("n_drugs_analyzed"),
            "n_drugs_skipped":  report.get("n_drugs_skipped"),
            "drug_effects":    effects,
            "notes":           report.get("notes", []),
        })
    except ImportError as exc:
        return _error(f"Causal effects module not available: {exc}", 503)
    except Exception as exc:
        logger.exception("Causal effects query failed for farm %d", farm_id)
        return _error(f"Causal effects query failed: {exc}", 500)


@app.route("/api/ai/causal-effects/<int:farm_id>/run", methods=["POST"])
def ai_causal_effects_run(farm_id: int):
    """Trigger causal effect estimation for a farm (synchronous).

    Body params (JSON, optional):
      drug        : str — canonical drug name to analyse (optional; runs all if omitted)
      months_back : int — look-back window (default 12)
    """
    try:
        from models.train_causal_effects import estimate_causal_effects
        body        = request.get_json(silent=True) or {}
        drug        = body.get("drug")
        months_back = int(body.get("months_back", 12))
        months_back = max(1, min(36, months_back))

        from models.train_causal_effects import save_causal_report
        report = estimate_causal_effects(
            farm_id=farm_id,
            drug_canonical=drug,
            months_back=months_back,
        )
        saved = save_causal_report(report)
        return _ok({
            "status":           "ok",
            "farm_id":          farm_id,
            "n_drugs_analyzed": report.n_drugs_analyzed,
            "saved_to":         saved.name,
        })
    except ImportError as exc:
        return _error(f"Causal effects module not available: {exc}", 503)
    except Exception as exc:
        logger.exception("Causal effects run failed for farm %d", farm_id)
        return _error(f"Causal effects run failed: {exc}", 500)


# ============================================================================
# AI — Drift Monitoring
# ============================================================================

@app.route("/api/ai/drift-report", methods=["GET"])
def ai_drift_report():
    """Return the latest ML feature drift monitoring report.

    Compares current week's feature distributions against an 8-week reference
    window using PSI and KS tests. Optionally uses Evidently for richer output.

    Query params:
      dataset : str — filter to 'drug_demand' | 'cattle_health' | 'spatial' (optional)
      level   : str — filter drift level: none|moderate|significant (optional)
    """
    try:
        from orchestration.run_drift_monitoring import load_latest_drift_report
        report = load_latest_drift_report()
        if report is None:
            return _error(
                "No drift report found. "
                "Run: python -m orchestration.run_drift_monitoring",
                404,
            )

        dataset_filter = request.args.get("dataset")
        level_filter   = request.args.get("level")

        feature_drift = report.get("feature_drift", [])
        top_drifting  = report.get("top_drifting_features", [])

        if dataset_filter:
            feature_drift = [f for f in feature_drift if f.get("dataset") == dataset_filter]
            top_drifting  = [f for f in top_drifting  if f.get("dataset") == dataset_filter]
        if level_filter:
            feature_drift = [f for f in feature_drift if f.get("drift_level") == level_filter]

        return _ok({
            "generated_at":          report.get("generated_at"),
            "farm_id":               report.get("farm_id"),
            "reference_window_start": report.get("reference_window_start"),
            "current_window_start":  report.get("current_window_start"),
            "overall_drift_level":   report.get("overall_drift_level"),
            "features_analyzed":     report.get("features_analyzed"),
            "significant_drifts":    report.get("significant_drifts"),
            "moderate_drifts":       report.get("moderate_drifts"),
            "evidently_used":        report.get("evidently_used"),
            "notes":                 report.get("notes", []),
            "top_drifting_features": top_drifting[:10],
            "feature_drift":         feature_drift,
        })
    except ImportError as exc:
        return _error(f"Drift monitoring module not available: {exc}", 503)
    except Exception as exc:
        logger.exception("Drift report query failed")
        return _error(f"Drift report query failed: {exc}", 500)


@app.route("/api/ai/drift-report/run", methods=["POST"])
def ai_drift_run():
    """Trigger a fresh weekly drift monitoring run (synchronous).

    Body params (JSON, optional):
      farm_id : int — restrict to one farm (optional)
    """
    try:
        from orchestration.run_drift_monitoring import run_drift_monitoring
        body    = request.get_json(silent=True) or {}
        farm_id = body.get("farm_id")

        report = run_drift_monitoring(
            farm_id=int(farm_id) if farm_id else None,
        )
        return _ok({
            "status":             "ok",
            "overall_drift_level": report["overall_drift_level"],
            "features_analyzed":  report["features_analyzed"],
            "significant_drifts": report["significant_drifts"],
            "moderate_drifts":    report["moderate_drifts"],
            "evidently_used":     report["evidently_used"],
            "saved_to":           report.get("_saved_path"),
        })
    except ImportError as exc:
        return _error(f"Drift monitoring module not available: {exc}", 503)
    except Exception as exc:
        logger.exception("Drift monitoring run failed")
        return _error(f"Drift monitoring run failed: {exc}", 500)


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
