from __future__ import annotations

import json
import os
import random
import re
import threading
import uuid
from datetime import datetime, timezone
from pathlib import Path
from typing import Any
from urllib.error import HTTPError, URLError
from urllib.parse import urlencode, urljoin, urlparse
from urllib.request import Request, urlopen

# ── ML pipeline (lazy import to avoid slowing down other controllers) ─────
def _get_ml_pipeline():
    """Return the module-level AnimalFacePipeline singleton."""
    from models.animal_face.pipeline import get_pipeline
    return get_pipeline()

from sqlalchemy import text
from werkzeug.datastructures import FileStorage
from werkzeug.utils import secure_filename

from config.db import get_session
from config.settings import get_output_path

# Confidence log (best-effort DB writes — never raises)
def _confidence_log():
    from models.animal_face.confidence_log import ensure_table, log_prediction, update_correctness, get_confidence_trend
    return ensure_table, log_prediction, update_correctness, get_confidence_trend

STATE_DIR = get_output_path("animal_face")
STATE_FILE = STATE_DIR / "portal_state.json"
UPLOADS_DIR = STATE_DIR / "uploads"
LARAVEL_GALLERY_BASE_URL = os.getenv("ANIMAL_FACE_LARAVEL_API_BASE_URL", "https://u-lits.com/api")
LARAVEL_PUBLIC_BASE_URL = os.getenv("ANIMAL_FACE_LARAVEL_PUBLIC_BASE_URL", "https://u-lits.com/public")
# Public base URL of this Python API (used to build fallback photo URLs from training images)
PYTHON_API_BASE_URL = os.getenv("ANIMAL_FACE_SELF_BASE_URL", "https://data.u-lits.com")
SUPPORTED_TRAINING_IMAGE_EXTENSIONS = {"jpg", "jpeg", "png", "webp", "bmp"}
SUPPORTED_TRAINING_IMAGE_MIME_TYPES = {
    "image/jpeg",
    "image/png",
    "image/webp",
    "image/bmp",
}
DEFAULT_LARAVEL_UPLOAD_BATCH_BYTES = max(
    1,
    int(os.getenv("ANIMAL_FACE_LARAVEL_UPLOAD_BATCH_BYTES", str(12 * 1024 * 1024))),
)
DEFAULT_LARAVEL_UPLOAD_MAX_FILE_BYTES = max(
    1,
    int(os.getenv("ANIMAL_FACE_LARAVEL_UPLOAD_MAX_FILE_BYTES", str(10 * 1024 * 1024))),
)


class UploadPayloadTooLargeError(ValueError):
    """Raised when upstream Laravel upload endpoint rejects payload size (HTTP 413)."""


def _sniff_image_type(file_bytes: bytes) -> str:
    if not file_bytes:
        return ""
    if file_bytes.startswith(b"\xff\xd8\xff"):
        return "jpeg"
    if file_bytes.startswith(b"\x89PNG\r\n\x1a\n"):
        return "png"
    if file_bytes.startswith(b"RIFF") and file_bytes[8:12] == b"WEBP":
        return "webp"
    if file_bytes.startswith(b"BM"):
        return "bmp"
    return ""

_RETRAIN_STATUS_LOCK = threading.Lock()
# In-memory state mirrors the DB row for fast reads within a single process.
# The DB lock is authoritative; this is a write-through cache.
_RETRAIN_STATUS_STATE: dict[str, Any] = {
    "job_id": None,
    "status": "idle",  # idle | running | completed | failed
    "stage": "idle",
    "progress": 0,
    "message": "No retrain job has run yet.",
    "started_at": None,
    "updated_at": None,
    "completed_at": None,
    "error": None,
    "source": None,
    "result": None,
}


def _FAISS_AVAILABLE_FOR_STATUS() -> bool:
    try:
        import faiss  # noqa: F401
        return True
    except ImportError:
        return False


def _ALBU_AVAILABLE_FOR_STATUS() -> bool:
    try:
        import albumentations  # noqa: F401
        return True
    except ImportError:
        return False


def _utcnow_iso() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def _get_retrain_state() -> dict[str, Any]:
    """Read status from DB (authoritative) with in-memory fallback."""
    try:
        from models.animal_face.retrain_lock_db import get_status as _db_get_status
        return _db_get_status()
    except Exception:
        with _RETRAIN_STATUS_LOCK:
            return dict(_RETRAIN_STATUS_STATE)


def _update_retrain_state(**updates: Any) -> None:
    """Update in-memory cache. DB writes happen via the lock module directly."""
    with _RETRAIN_STATUS_LOCK:
        _RETRAIN_STATUS_STATE.update(updates)
        _RETRAIN_STATUS_STATE["updated_at"] = _utcnow_iso()


def _try_acquire_retrain(job_id: str, source: str, message: str) -> bool:
    """Atomically claim the retrain lock. Returns True if acquired.

    Checks DB first (cross-process safe). Falls back to in-memory atomic
    check-and-set when DB is unavailable (same-process TOCTOU prevention).
    """
    try:
        from models.animal_face.retrain_lock_db import ensure_table, try_acquire as _db_try
        ensure_table()
        acquired = _db_try(job_id, source, message)
        if acquired:
            _update_retrain_state(
                job_id=job_id, status="running", stage="queued", progress=2,
                message=message, source=source, error=None, result=None,
                started_at=_utcnow_iso(), completed_at=None,
            )
        return acquired
    except Exception:
        # DB unavailable — fall back to in-memory atomic acquire
        with _RETRAIN_STATUS_LOCK:
            if _RETRAIN_STATUS_STATE.get("status") == "running":
                return False
            _RETRAIN_STATUS_STATE.update(
                job_id=job_id, status="running", stage="queued", progress=2,
                message=message, source=source, error=None, result=None,
                started_at=_utcnow_iso(), completed_at=None,
                updated_at=_utcnow_iso(),
            )
            return True


def _run_retrain_job(job_id: str, source: str) -> None:
    """Execute the retrain pipeline and write progress to DB + in-memory cache."""
    try:
        from models.animal_face.retrain_lock_db import update_progress as _db_prog, release as _db_release
        _has_db_lock = True
    except Exception:
        _has_db_lock = False

    def _progress(stage: str, pct: int, msg: str) -> None:
        _update_retrain_state(stage=stage, progress=pct, message=msg)
        if _has_db_lock:
            try:
                _db_prog(job_id, stage=stage, progress=pct, message=msg)
            except Exception:
                pass

    _progress("collecting_data", 10, "Collecting and validating training-ready images.")

    import time as _time_mod
    _retrain_t0 = _time_mod.monotonic()

    try:
        _progress("training", 45, "Running full model retraining pipeline.")
        result = retrain_now()

        _progress("evaluating", 85, "Running offline evaluation benchmark (accuracy gate).")
        try:
            from models.animal_face.evaluate import check_retrain_gate
            eval_result = check_retrain_gate(apply_gate=True)
            eval_metrics = {
                "top1_accuracy": eval_result.get("top1_accuracy"),
                "top5_accuracy": eval_result.get("top5_accuracy"),
                "mrr": eval_result.get("mrr"),
                "gate_passed": eval_result.get("gate_passed"),
                "n_images": eval_result.get("n_images"),
            }
        except Exception as _eval_exc:  # noqa: BLE001
            # Eval fixtures missing or model not yet loaded — skip gate, non-fatal
            import logging as _logging
            _logging.getLogger(__name__).warning(
                "Eval gate skipped (%s). Run: python tests/fixtures/generate_eval_fixtures.py",
                _eval_exc,
            )
            eval_metrics = {"gate_skipped": True, "gate_skip_reason": str(_eval_exc)}

        result_payload = {
            "version": result.get("version"),
            "n_animals": result.get("n_animals"),
            "n_images": result.get("n_images"),
            "metrics": result.get("metrics"),
            "eval_metrics": eval_metrics,
        }
        # Prometheus: record retrain wall-clock duration (best-effort)
        try:
            from api.metrics import set_retrain_duration as _prom_retrain
            _prom_retrain(_time_mod.monotonic() - _retrain_t0)
        except Exception:
            pass

        _update_retrain_state(
            status="completed", stage="completed", progress=100,
            message="Retraining completed successfully.",
            completed_at=_utcnow_iso(), result=result_payload, error=None,
        )
        if _has_db_lock:
            try:
                _db_release(
                    job_id, status="completed",
                    result=result_payload,
                    message="Retraining completed successfully.",
                )
            except Exception:
                pass

    except Exception as exc:  # noqa: BLE001
        _update_retrain_state(
            status="failed", stage="failed", progress=100,
            message="Retraining failed.", completed_at=_utcnow_iso(), error=str(exc),
        )
        if _has_db_lock:
            try:
                _db_release(job_id, status="failed", error=str(exc), message="Retraining failed.")
            except Exception:
                pass


def get_retrain_job_status() -> dict[str, Any]:
    return _get_retrain_state()


def start_retrain_from_feedback_job() -> dict[str, Any]:
    """Start an async retrain job triggered by user feedback corrections.

    Validates that there is at least some feedback in the log before kicking
    off the job.  The underlying ``_run_retrain_job`` worker calls
    ``retrain_now()`` which uses the currently-selected training animals, so
    the correction signals from feedback are incorporated as part of the
    full model rebuild.
    """
    state = _ensure_state_shape(_load_state())
    feedback_log = state.get("feedback_log") or []

    wrong_items = [
        row for row in feedback_log
        if row.get("status") == "wrong" and row.get("correct_animal_id") is not None
    ]
    review_items = [row for row in feedback_log if row.get("review_required")]

    n_corrections = len(wrong_items)
    n_review = len(review_items)
    job_id = f"retrain-{uuid.uuid4().hex[:12]}"
    acquire_msg = (
        f"Feedback retrain queued — {n_corrections} correction(s), "
        f"{n_review} item(s) flagged for review."
    )

    if not _try_acquire_retrain(job_id, "feedback", acquire_msg):
        return {
            "started": False,
            "message": "A retrain job is already running.",
            "job": _get_retrain_state(),
        }

    worker = threading.Thread(target=_run_retrain_job, args=(job_id, "feedback"), daemon=True)
    worker.start()

    return {
        "started": True,
        "message": (
            f"Feedback retrain started. {n_corrections} wrong prediction(s) and "
            f"{n_review} review-required item(s) will be incorporated."
        ),
        "feedback_corrections": n_corrections,
        "feedback_for_review": n_review,
        "job": _get_retrain_state(),
    }


def start_retrain_job(source: str = "manual") -> dict[str, Any]:
    job_id = f"retrain-{uuid.uuid4().hex[:12]}"

    if not _try_acquire_retrain(job_id, source, "Retrain job accepted and queued."):
        return {
            "started": False,
            "message": "A retrain job is already running.",
            "job": _get_retrain_state(),
        }

    worker = threading.Thread(target=_run_retrain_job, args=(job_id, source), daemon=True)
    worker.start()

    return {
        "started": True,
        "message": "Retrain job started.",
        "job": _get_retrain_state(),
    }


def _default_state() -> dict[str, Any]:
    return {
        "model": {
            "name": "animal-face-portal-template",
            "version": "v0.1-template",
            "detector": "YOLOv8-nano (ultralytics)",
            "embedder": "ResNet50+PCA-128D",
            "retrieval": "FAISS IndexFlatIP (cosine)",
            "augmentation": "Albumentations (barn-realistic)",
            "experiment_tracking": "MLflow + local JSONL",
            "open_set_threshold": 0.62,
            "last_training_at": None,
            "status": "template_ready",
        },
        "training_sessions": [],
        "feedback_log": [],
        "prediction_log": [],
        "enrollment_log": [],
        "animal_registry": [],
        "selected_training_animals": [],
    }


def _load_state() -> dict[str, Any]:
    if not STATE_FILE.exists():
        state = _default_state()
        _save_state(state)
        return state

    try:
        return json.loads(STATE_FILE.read_text())
    except Exception:
        state = _default_state()
        _save_state(state)
        return state


def _save_state(state: dict[str, Any]) -> None:
    STATE_DIR.mkdir(parents=True, exist_ok=True)
    STATE_FILE.write_text(json.dumps(state, indent=2))


def _ensure_state_shape(state: dict[str, Any]) -> dict[str, Any]:
    if "selected_training_animals" not in state:
        state["selected_training_animals"] = []
    if "animal_registry" not in state:
        state["animal_registry"] = []
    for item in state.get("selected_training_animals") or []:
        main = item.get("main_image")
        if isinstance(main, dict):
            if "usage_count" not in main:
                main["usage_count"] = 0
            if "last_used_at" not in main:
                main["last_used_at"] = None
            if "is_cropped" not in main:
                main["is_cropped"] = False
            if "is_clean" not in main:
                main["is_clean"] = False
            if "ready_for_training" not in main:
                main["ready_for_training"] = False
        extras = item.get("extra_images") or []
        for img in extras:
            if "usage_count" not in img:
                img["usage_count"] = 0
            if "last_used_at" not in img:
                img["last_used_at"] = None
            if "is_cropped" not in img:
                img["is_cropped"] = False
            if "is_clean" not in img:
                img["is_clean"] = False
            if "ready_for_training" not in img:
                img["ready_for_training"] = False
    return state


def _animal_label(row: dict[str, Any]) -> str:
    eid = row.get("e_id")
    vid = row.get("v_id")
    if eid:
        return f"EID-{eid}"
    if vid:
        return f"VID-{vid}"
    return f"ANIMAL-{row.get('id')}"


def _safe_filename(name: str) -> str:
    base = secure_filename(name or "image.jpg")
    if not base:
        base = "image.jpg"
    return re.sub(r"[^a-zA-Z0-9._-]", "_", base)


def _laravel_site_base() -> str:
    """Return https://u-lits.com (strips the /public suffix from LARAVEL_PUBLIC_BASE_URL)."""
    return str(LARAVEL_PUBLIC_BASE_URL).rstrip("/").replace("/public", "")


def _laravel_photo_url(photo_field: Any) -> str | None:
    """Build a full storage URL for a Laravel animal photo field, or None if empty."""
    basename = _photo_basename(photo_field)
    if not basename:
        return None
    return f"{_laravel_site_base()}/storage/images/{basename}"


def _photo_basename(value: Any) -> str:
    raw = str(value or "").strip().replace("\\", "/")
    if not raw:
        return ""
    return raw.split("/")[-1]


def _animal_lookup(animal_ids: list[int]) -> dict[int, dict[str, Any]]:
    if not animal_ids:
        return {}
    placeholders = ",".join(f":id_{idx}" for idx in range(len(animal_ids)))
    sql = text(
        f"""
        SELECT id, farm_id, status, e_id, v_id
        FROM animals
        WHERE id IN ({placeholders})
        """
    )
    params = {f"id_{idx}": aid for idx, aid in enumerate(animal_ids)}
    with get_session() as session:
        rows = [dict(row._mapping) for row in session.execute(sql, params).fetchall()]
    return {int(row["id"]): row for row in rows}


def _selected_animal_from_db_row(animal_id: int, row: dict[str, Any]) -> dict[str, Any]:
    return {
        "animal_id": animal_id,
        "farm_id": row.get("farm_id"),
        "label": _animal_label(row),
        "status": row.get("status"),
        "main_image": None,
        "extra_images": [],
        "updated_at": _utcnow_iso(),
    }


def _image_usage_summary(item: dict[str, Any]) -> dict[str, int]:
    main_images = [item.get("main_image")] if item.get("main_image") else []
    extras = item.get("extra_images") or []
    all_images = [img for img in (main_images + extras) if isinstance(img, dict)]
    total = len(all_images)
    used = sum(1 for img in all_images if int(img.get("usage_count") or 0) > 0)
    ready = sum(1 for img in all_images if bool(img.get("ready_for_training")) and (bool(img.get("is_clean")) or bool(img.get("is_cropped"))))
    return {
        "total_images": total,
        "used_images": used,
        "ready_images": ready,
        "unused_images": max(0, total - used),
    }


def _image_is_training_ready(img: dict[str, Any] | None) -> bool:
    if not isinstance(img, dict):
        return False
    return bool(img.get("ready_for_training")) and (bool(img.get("is_clean")) or bool(img.get("is_cropped")))


def _find_image_ref(item: dict[str, Any], image_path: str) -> dict[str, Any] | None:
    cleaned = str(image_path or "").strip().lstrip("/")
    main = item.get("main_image")
    if isinstance(main, dict) and str(main.get("path") or "").strip().lstrip("/") == cleaned:
        return main
    for img in item.get("extra_images") or []:
        if isinstance(img, dict) and str(img.get("path") or "").strip().lstrip("/") == cleaned:
            return img
    return None


def _coerce_optional_bool(value: Any, field_name: str) -> bool | None:
    if value is None:
        return None
    if isinstance(value, bool):
        return value
    if isinstance(value, (int, float)):
        if value in (0, 1):
            return bool(value)
        raise ValueError(f"{field_name} must be a boolean")
    if isinstance(value, str):
        lowered = value.strip().lower()
        if lowered in {"1", "true", "t", "yes", "y", "on"}:
            return True
        if lowered in {"0", "false", "f", "no", "n", "off"}:
            return False
    raise ValueError(f"{field_name} must be a boolean")


def _enrich_selected_animals(items: list[dict[str, Any]]) -> list[dict[str, Any]]:
    rows: list[dict[str, Any]] = []
    for item in items:
        merged = dict(item)
        merged.update(_image_usage_summary(item))
        rows.append(merged)
    return rows


def _prune_used_selected_animals(state: dict[str, Any]) -> int:
    """Remove animals from selected queue once any of their images have been used for training."""
    selected = state.get("selected_training_animals") or []
    kept: list[dict[str, Any]] = []
    removed = 0
    for item in selected:
        summary = _image_usage_summary(item)
        if int(summary.get("used_images") or 0) > 0:
            removed += 1
            continue
        kept.append(item)
    if removed > 0:
        state["selected_training_animals"] = kept
    return removed


def _prune_selected_animals_by_ids(state: dict[str, Any], animal_ids: list[int] | set[int]) -> int:
    """Remove selected animals from pending queue by animal IDs."""
    ids = {int(x) for x in (animal_ids or [])}
    if not ids:
        return 0

    selected = state.get("selected_training_animals") or []
    kept: list[dict[str, Any]] = []
    removed = 0
    for item in selected:
        aid = int(item.get("animal_id") or 0)
        if aid in ids:
            removed += 1
            continue
        kept.append(item)

    if removed > 0:
        state["selected_training_animals"] = kept
    return removed


def _find_selected_item(state: dict[str, Any], animal_id: int) -> dict[str, Any] | None:
    for item in state.get("selected_training_animals") or []:
        if int(item.get("animal_id") or 0) == int(animal_id):
            return item
    return None


def list_selected_training_animals() -> list[dict[str, Any]]:
    state = _ensure_state_shape(_load_state())
    return _enrich_selected_animals(state.get("selected_training_animals") or [])


def save_selected_training_animals(animal_ids: list[int]) -> list[dict[str, Any]]:
    cleaned_ids = sorted({int(x) for x in animal_ids})
    state = _ensure_state_shape(_load_state())
    existing = {int(item.get("animal_id")): item for item in (state.get("selected_training_animals") or [])}

    lookup = _animal_lookup(cleaned_ids)
    new_rows: list[dict[str, Any]] = []

    for animal_id in cleaned_ids:
        if animal_id in existing:
            item = existing[animal_id]
            item["updated_at"] = _utcnow_iso()
            new_rows.append(item)
            continue

        db_row = lookup.get(animal_id)
        if not db_row:
            continue
        new_rows.append(_selected_animal_from_db_row(animal_id, db_row))

    state["selected_training_animals"] = new_rows
    _save_state(state)
    return new_rows


def attach_training_images(
    animal_id: int,
    main_image: FileStorage | None,
    extra_images: list[FileStorage],
) -> dict[str, Any]:
    state = _ensure_state_shape(_load_state())
    item = _find_selected_item(state, animal_id)
    if item is None:
        raise ValueError("Animal is not in selected training sidebar list")

    animal_dir = UPLOADS_DIR / str(animal_id)
    animal_dir.mkdir(parents=True, exist_ok=True)

    def _save_file(file_obj: FileStorage, prefix: str) -> dict[str, Any]:
        timestamp = datetime.now(timezone.utc).strftime("%Y%m%d%H%M%S%f")
        filename = _safe_filename(file_obj.filename or "image.jpg")
        stored_name = f"{prefix}_{timestamp}_{filename}"
        stored_path = animal_dir / stored_name
        file_obj.save(stored_path)
        rel_path = str(stored_path.relative_to(UPLOADS_DIR)).replace("\\", "/")
        return {
            "path": rel_path,
            "uploaded_at": _utcnow_iso(),
            "filename": filename,
            "usage_count": 0,
            "last_used_at": None,
            "is_cropped": False,
            "is_clean": False,
            "ready_for_training": False,
        }

    if main_image and main_image.filename:
        item["main_image"] = _save_file(main_image, "main")

    extras = item.get("extra_images") or []
    for file_obj in extra_images:
        if file_obj and file_obj.filename:
            extras.append(_save_file(file_obj, "extra"))
    item["extra_images"] = extras
    item["updated_at"] = _utcnow_iso()

    _save_state(state)
    enriched_item = dict(item)
    enriched_item.update(_image_usage_summary(item))
    return enriched_item


def update_training_image_flags(
    animal_id: int,
    image_path: str,
    is_clean: bool | None = None,
    ready_for_training: bool | None = None,
) -> dict[str, Any]:
    state = _ensure_state_shape(_load_state())
    item = _find_selected_item(state, animal_id)
    if item is None:
        raise ValueError("Animal is not in selected training sidebar list")

    image_ref = _find_image_ref(item, image_path)
    if image_ref is None:
        raise ValueError("Image path not found for selected animal")

    parsed_is_clean = _coerce_optional_bool(is_clean, "is_clean")
    parsed_ready = _coerce_optional_bool(ready_for_training, "ready_for_training")

    if parsed_is_clean is not None:
        image_ref["is_clean"] = parsed_is_clean
    if parsed_ready is not None:
        image_ref["ready_for_training"] = parsed_ready

    item["updated_at"] = _utcnow_iso()
    _save_state(state)
    enriched = dict(item)
    enriched.update(_image_usage_summary(item))
    return enriched


def delete_training_image(
    animal_id: int,
    image_path: str,
) -> dict[str, Any]:
    state = _ensure_state_shape(_load_state())
    item = _find_selected_item(state, animal_id)
    if item is None:
        raise ValueError("Animal is not in selected training sidebar list")

    cleaned = str(image_path or "").strip().lstrip("/")
    if not cleaned:
        raise ValueError("Image path is required")

    deleted = False
    main = item.get("main_image")
    if isinstance(main, dict) and str(main.get("path") or "").strip().lstrip("/") == cleaned:
        item["main_image"] = None
        deleted = True
    else:
        extras = item.get("extra_images") or []
        next_extras = [
            img for img in extras
            if str((img or {}).get("path") or "").strip().lstrip("/") != cleaned
        ]
        if len(next_extras) != len(extras):
            item["extra_images"] = next_extras
            deleted = True

    if not deleted:
        raise ValueError("Image path not found for selected animal")

    abs_path = UPLOADS_DIR / cleaned
    try:
        if abs_path.exists() and abs_path.is_file():
            abs_path.unlink()
    except Exception:
        pass

    item["updated_at"] = _utcnow_iso()
    _save_state(state)
    enriched = dict(item)
    enriched.update(_image_usage_summary(item))
    return {
        **enriched,
        "deleted_image_path": cleaned,
    }


def replace_training_image_with_crop(
    animal_id: int,
    image_path: str,
    cropped_image: FileStorage,
) -> dict[str, Any]:
    state = _ensure_state_shape(_load_state())
    item = _find_selected_item(state, animal_id)
    if item is None:
        raise ValueError("Animal is not in selected training sidebar list")

    image_ref = _find_image_ref(item, image_path)
    if image_ref is None:
        raise ValueError("Image path not found for selected animal")
    if cropped_image is None or not cropped_image.filename:
        raise ValueError("Cropped image file is required")

    animal_dir = UPLOADS_DIR / str(animal_id)
    animal_dir.mkdir(parents=True, exist_ok=True)

    timestamp = datetime.now(timezone.utc).strftime("%Y%m%d%H%M%S%f")
    filename = _safe_filename(cropped_image.filename or image_ref.get("filename") or "crop.jpg")
    stored_name = f"crop_{timestamp}_{filename}"
    stored_path = animal_dir / stored_name
    cropped_image.save(stored_path)
    rel_path = str(stored_path.relative_to(UPLOADS_DIR)).replace("\\", "/")

    old_rel = str(image_ref.get("path") or "").strip().lstrip("/")
    if old_rel:
        old_abs = UPLOADS_DIR / old_rel
        try:
            if old_abs.exists() and old_abs.is_file():
                old_abs.unlink()
        except Exception:
            pass

    image_ref["path"] = rel_path
    image_ref["filename"] = filename
    image_ref["updated_at"] = _utcnow_iso()
    image_ref["is_cropped"] = True
    image_ref["ready_for_training"] = False

    item["updated_at"] = _utcnow_iso()
    _save_state(state)
    enriched = dict(item)
    enriched.update(_image_usage_summary(item))
    return {
        **enriched,
        "cropped_image_path": rel_path,
    }


def _guess_filename_from_url(url: str) -> str:
    parsed = urlparse(url)
    name = Path(parsed.path).name
    if not name:
        name = "image.jpg"
    return _safe_filename(name)


def _download_bytes(url: str, timeout_seconds: int = 20) -> bytes:
    req = Request(url, headers={"User-Agent": "animal-face-portal/1.0"})
    with urlopen(req, timeout=timeout_seconds) as response:
        return response.read()


def import_training_images_from_laravel(
    animal_id: int,
    limit: int = 12,
    set_main_if_missing: bool = True,
) -> dict[str, Any]:
    state = _ensure_state_shape(_load_state())
    item = _find_selected_item(state, animal_id)
    if item is None:
        raise ValueError("Animal is not in selected training sidebar list")

    cleaned_limit = max(1, min(int(limit or 12), 50))
    base = str(LARAVEL_GALLERY_BASE_URL).rstrip("/") + "/"
    query = urlencode({"limit": cleaned_limit})
    gallery_url = urljoin(base, f"animals/{int(animal_id)}/gallery?{query}")

    try:
        payload = json.loads(_download_bytes(gallery_url).decode("utf-8"))
    except HTTPError as exc:
        raise ValueError(f"Laravel gallery API returned HTTP {exc.code}") from exc
    except URLError as exc:
        raise ValueError(f"Failed to reach Laravel gallery API: {exc.reason}") from exc
    except Exception as exc:
        raise ValueError(f"Failed to parse Laravel gallery API response: {exc}") from exc

    data = payload.get("data") or {}
    remote_images = data.get("images") or []
    if not isinstance(remote_images, list):
        raise ValueError("Invalid Laravel gallery payload: images must be an array")

    if len(remote_images) == 0:
        raise ValueError("No gallery images found on Laravel side for this animal")

    animal_dir = UPLOADS_DIR / str(animal_id)
    animal_dir.mkdir(parents=True, exist_ok=True)

    existing_names: set[str] = set()
    main = item.get("main_image")
    if isinstance(main, dict):
        existing_names.add(str(main.get("filename") or "").strip().lower())
    for img in item.get("extra_images") or []:
        if isinstance(img, dict):
            existing_names.add(str(img.get("filename") or "").strip().lower())

    imported = 0
    skipped = 0
    failed = 0
    errors: list[str] = []
    extras = item.get("extra_images") or []

    for remote in remote_images:
        if not isinstance(remote, dict):
            continue
        if remote.get("exists") is False:
            skipped += 1
            continue
        remote_url = str(remote.get("url") or "").strip()
        if not remote_url:
            src = str(remote.get("src") or "").strip()
            if src.startswith("http://") or src.startswith("https://"):
                remote_url = src
            elif src:
                remote_url = urljoin(str(base), src.lstrip("/"))

        if not remote_url:
            skipped += 1
            continue

        filename = _safe_filename(str(remote.get("filename") or _guess_filename_from_url(remote_url)))
        if filename.lower() in existing_names:
            skipped += 1
            continue

        try:
            file_bytes = _download_bytes(remote_url)
            if len(file_bytes) == 0:
                skipped += 1
                continue
            timestamp = datetime.now(timezone.utc).strftime("%Y%m%d%H%M%S%f")
            stored_name = f"remote_{timestamp}_{filename}"
            stored_path = animal_dir / stored_name
            stored_path.write_bytes(file_bytes)

            rel_path = str(stored_path.relative_to(UPLOADS_DIR)).replace("\\", "/")
            img_row = {
                "path": rel_path,
                "uploaded_at": _utcnow_iso(),
                "filename": filename,
                "usage_count": 0,
                "last_used_at": None,
                "is_cropped": False,
                "is_clean": False,
                "ready_for_training": False,
                "source": "laravel_gallery",
                "source_url": remote_url,
            }

            if set_main_if_missing and item.get("main_image") is None:
                item["main_image"] = img_row
            else:
                extras.append(img_row)

            existing_names.add(filename.lower())
            imported += 1
        except Exception as exc:
            failed += 1
            errors.append(str(exc))

    item["extra_images"] = extras
    item["updated_at"] = _utcnow_iso()
    _save_state(state)

    enriched_item = dict(item)
    enriched_item.update(_image_usage_summary(item))
    return {
        "animal_id": int(animal_id),
        "imported": imported,
        "skipped": skipped,
        "failed": failed,
        "errors": errors[:3],
        "item": enriched_item,
    }


def training_image_absolute_path(relative_path: str) -> Path:
    cleaned = str(relative_path).strip().lstrip("/")
    resolved = (UPLOADS_DIR / cleaned).resolve()
    base = UPLOADS_DIR.resolve()
    if not str(resolved).startswith(str(base)):
        raise ValueError("Invalid image path")
    return resolved


def _resolve_training_image_path(path_value: Any) -> Path | None:
    """Resolve a training image path to an existing file under uploads or absolute path."""
    raw = str(path_value or "").strip().replace("\\", "/")
    if not raw:
        return None

    candidates: list[Path] = []
    direct = Path(raw)
    if direct.is_absolute():
        candidates.append(direct)
    else:
        cleaned = raw.lstrip("/")
        normalized = cleaned
        for prefix in ("outputs/animal_face/uploads/", "animal_face/uploads/", "uploads/"):
            if normalized.startswith(prefix):
                normalized = normalized[len(prefix):]
                break
        candidates.append(UPLOADS_DIR / normalized)
        candidates.append(Path(cleaned))

    for candidate in candidates:
        try:
            resolved = candidate.resolve()
        except Exception:
            continue
        if resolved.exists() and resolved.is_file():
            return resolved
    return None


def list_training_candidates(
    search: str | None = None,
    farm_id: int | None = None,
    min_events: int = 0,
    limit: int = 100,
) -> list[dict[str, Any]]:
    sql = text(
        """
        SELECT
            a.id,
            a.farm_id,
            a.status,
            a.sex,
            a.dob,
            a.photo,
            a.e_id,
            a.v_id,
            a.created_at,
            COALESCE(ev.event_count, 0) AS event_count,
            ev.last_event_at
        FROM animals a
        LEFT JOIN (
            SELECT animal_id, COUNT(*) AS event_count, MAX(created_at) AS last_event_at
            FROM events
            GROUP BY animal_id
        ) ev ON ev.animal_id = a.id
        WHERE (:farm_id IS NULL OR a.farm_id = :farm_id)
          AND (
            :search = ''
            OR CAST(a.id AS CHAR) LIKE :search_like
            OR COALESCE(a.e_id, '') LIKE :search_like
            OR COALESCE(a.v_id, '') LIKE :search_like
          )
        ORDER BY COALESCE(ev.last_event_at, a.created_at) DESC
        LIMIT :limit
        """
    )

    cleaned_search = (search or "").strip()
    params = {
        "farm_id": farm_id,
        "search": cleaned_search,
        "search_like": f"%{cleaned_search}%",
        "limit": max(1, min(limit, 500)),
    }

    with get_session() as session:
        rows = [dict(row._mapping) for row in session.execute(sql, params).fetchall()]

    candidates: list[dict[str, Any]] = []
    for row in rows:
        event_count = int(row.get("event_count") or 0)
        active_like = str(row.get("status") or "").strip().lower() in {"active", "alive", "healthy", ""}
        eligible = active_like and event_count >= max(0, int(min_events))

        candidates.append(
            {
                "animal_id": int(row["id"]),
                "farm_id": row.get("farm_id"),
                "label": _animal_label(row),
                "status": row.get("status"),
                "photo": row.get("photo"),
                "photo_url": _laravel_photo_url(row.get("photo")),
                "sex": row.get("sex"),
                "dob": row.get("dob"),
                "created_at": row.get("created_at"),
                "last_event_at": row.get("last_event_at"),
                "event_count": event_count,
                "recommended_min_images": 1,
                "eligible_for_training": eligible,
                "eligibility_reason": (
                    "Eligible" if eligible else "Needs active status and minimum event history"
                ),
            }
        )

    return candidates


def create_training_session(payload: dict[str, Any]) -> dict[str, Any]:
    animal_ids = payload.get("animal_ids") or []
    if not isinstance(animal_ids, list) or len(animal_ids) == 0:
        raise ValueError("animal_ids must be a non-empty array")

    try:
        cleaned_ids = sorted({int(x) for x in animal_ids})
    except (TypeError, ValueError):
        raise ValueError("animal_ids must contain only integer values")

    state = _ensure_state_shape(_load_state())

    session_id = f"train-{int(datetime.now(timezone.utc).timestamp())}"
    if "min_images_per_animal" in payload:
        raw_min_images = payload.get("min_images_per_animal")
    elif "minImagesPerAnimal" in payload:
        raw_min_images = payload.get("minImagesPerAnimal")
    else:
        raw_min_images = 1

    try:
        min_images = int(raw_min_images)
    except (TypeError, ValueError):
        raise ValueError("min_images_per_animal must be an integer")

    if min_images < 1:
        raise ValueError("min_images_per_animal must be >= 1")

    row = {
        "session_id": session_id,
        "created_at": _utcnow_iso(),
        "status": "queued",
        "strategy": payload.get("strategy") or "few-shot-replay",
        "min_images_per_animal": min_images,
        "animal_ids": cleaned_ids,
        "animal_count": len(cleaned_ids),
        "notes": payload.get("notes") or "",
    }
    state["training_sessions"].insert(0, row)

    registry = set(int(x) for x in state.get("animal_registry") or [])
    for animal_id in cleaned_ids:
        registry.add(animal_id)
    state["animal_registry"] = sorted(registry)

    state["model"]["status"] = "training_queued"

    selected_items = state.get("selected_training_animals") or []
    selected_map = {
        int(item.get("animal_id")): item
        for item in selected_items
        if item.get("animal_id") is not None
    }
    per_animal_image_counts: dict[int, int] = {}

    for animal_id in cleaned_ids:
        item = selected_map.get(animal_id)
        if not item:
            per_animal_image_counts[animal_id] = 0
            continue
        image_count = 0
        main = item.get("main_image")
        if isinstance(main, dict) and str(main.get("path") or "").strip():
            image_count += 1
        for img in item.get("extra_images") or []:
            if isinstance(img, dict) and str(img.get("path") or "").strip():
                image_count += 1
        per_animal_image_counts[animal_id] = image_count

    # Do not mark usage at queue time. Usage is marked only when training actually runs.
    row["image_usage_marked_count"] = 0
    row["images_count_per_animal"] = per_animal_image_counts
    row["ready_images_used_per_animal"] = per_animal_image_counts
    _save_state(state)
    return row


def complete_training_session(session_id: str) -> dict[str, Any]:
    state = _ensure_state_shape(_load_state())
    sessions = state.get("training_sessions") or []
    target = next((item for item in sessions if item.get("session_id") == session_id), None)
    if target is None:
        raise ValueError(f"Training session not found: {session_id}")

    target["status"] = "training"
    target["training_started_at"] = _utcnow_iso()
    _save_state(state)

    # ── Run real ML training pipeline ─────────────────────────────────────
    pipeline = _get_ml_pipeline()
    portal_animals = state.get("selected_training_animals") or []

    # Build the list of dicts the pipeline expects
    # The pipeline handles path resolution + per-image ready_for_training natively.
    # Just pass the selected_training_animals list directly.
    try:
        training_result = pipeline.train(portal_animals)
    except Exception as exc:  # noqa: BLE001
        target["status"] = "failed"
        target["error"] = str(exc)
        target["completed_at"] = _utcnow_iso()
        _save_state(state)
        raise

    # ── Update portal state with real metrics ────────────────────────────
    target["status"] = "completed"
    target["completed_at"] = _utcnow_iso()
    target["training_result"] = training_result

    model = state["model"]
    model["status"] = "ready"
    model["last_training_at"] = target["completed_at"]

    if training_result.get("success"):
        version = training_result.get("version", "unknown")
        model["version"] = version
        model["detector"] = "quality_gate_v1"
        model["embedder"] = pipeline.extractor.backend if pipeline.extractor else "unknown"
        model["retrieval"] = "cosine_similarity_numpy"
        model["open_set_threshold"] = training_result.get("unknown_threshold", 0.30)
        metrics = training_result.get("metrics", {})
        model["top1_accuracy"] = metrics.get("top1_accuracy")
        model["top5_accuracy"] = metrics.get("top5_accuracy")
        model["auroc"] = metrics.get("auroc")
        model["n_animals"] = training_result.get("n_animals")
        model["n_images"] = training_result.get("n_images")

    # Remove queue items that were explicitly part of this completed session.
    completed_ids = [int(x) for x in (target.get("animal_ids") or []) if x is not None]
    removed_by_ids = _prune_selected_animals_by_ids(state, completed_ids)
    # Also prune any stale items already marked used.
    removed_by_usage = _prune_used_selected_animals(state)
    target["removed_from_pending_queue"] = removed_by_ids + removed_by_usage

    _save_state(state)
    return target


def list_training_sessions(limit: int = 50) -> list[dict[str, Any]]:
    state = _ensure_state_shape(_load_state())
    rows = state.get("training_sessions") or []
    return rows[: max(1, min(limit, 200))]


def _top_registry_candidates(limit: int = 5) -> list[int]:
    state = _ensure_state_shape(_load_state())
    registered = [int(x) for x in (state.get("animal_registry") or [])]
    if registered:
        return registered[:limit]

    candidates = list_training_candidates(limit=limit)
    return [int(row["animal_id"]) for row in candidates]


def enroll_animal(payload: dict[str, Any]) -> dict[str, Any]:
    """Enroll a new animal by adding its images to the embedding store.

    POST /api/animal-face/enroll
    Body: { "animal_id": int, "images": [str|path, ...] }
    Enrolling does NOT retrain — it adds embeddings incrementally.
    """
    animal_id = payload.get("animal_id")
    if animal_id is None:
        raise ValueError("animal_id is required")
    animal_id = int(animal_id)

    images = payload.get("images") or payload.get("image_paths") or []
    if not images:
        raise ValueError("images (list of image paths) is required")

    pipeline = _get_ml_pipeline()
    if not pipeline._is_loaded:
        raise ValueError(
            "Model has not been trained yet. Train first before enrolling."
        )

    # Resolve all paths
    base = UPLOADS_DIR
    resolved_paths: list[str] = []
    for img in images:
        p = Path(str(img))
        if not p.is_absolute() and not str(img).startswith("outputs/"):
            p = base / p
        if p.exists():
            resolved_paths.append(str(p))

    if not resolved_paths:
        raise ValueError(
            "None of the provided image paths could be resolved on disk."
        )

    result = pipeline.enroll(animal_id, resolved_paths)

    state = _ensure_state_shape(_load_state())
    # Ensure animal is in registry
    registry = state.get("animal_registry") or []
    if animal_id not in registry:
        registry.append(animal_id)
        state["animal_registry"] = registry

    enrollment_record = {
        "enrolled_at": _utcnow_iso(),
        "animal_id": animal_id,
        "images_provided": len(images),
        "images_enrolled": len(resolved_paths),
        "result": result,
    }
    state.setdefault("enrollment_log", []).insert(0, enrollment_record)
    _save_state(state)
    return enrollment_record


_animal_info_cache: dict[int, tuple[dict, float]] = {}
_ANIMAL_INFO_TTL = 300  # seconds


def _fetch_animal_info(animal_id: int) -> dict[str, Any]:
    """Fetch animal details from Laravel API with 5-minute in-memory cache."""
    import time
    now = time.time()
    cached = _animal_info_cache.get(animal_id)
    if cached and (now - cached[1]) < _ANIMAL_INFO_TTL:
        return cached[0]

    base = str(LARAVEL_GALLERY_BASE_URL).rstrip("/") + "/"
    url = urljoin(base, f"animals/{animal_id}")
    try:
        raw = _download_bytes(url, timeout_seconds=5).decode("utf-8")
        payload_resp = json.loads(raw)
        data = payload_resp.get("data") or {}
        if isinstance(data, list):
            data = data[0] if data else {}

        # Resolve profile photo URL — match Flutter's Utils.img() pattern:
        # https://u-lits.com/storage/images/{filename}
        photo_raw = str(data.get("photo") or "").strip()
        photo = ""
        if photo_raw:
            if photo_raw.startswith("http://") or photo_raw.startswith("https://"):
                photo = photo_raw
            else:
                resolved = _laravel_photo_url(photo_raw)
                if resolved:
                    photo = resolved

        # Fallback: if Laravel has no profile photo, serve from local training images
        if not photo:
            animal_dir = UPLOADS_DIR / str(animal_id)
            if animal_dir.is_dir():
                for ext in ("jpg", "jpeg", "png", "webp"):
                    hits = sorted(animal_dir.glob(f"*.{ext}"))
                    if hits:
                        rel = f"{animal_id}/{hits[0].name}"
                        api_base = str(PYTHON_API_BASE_URL).rstrip("/")
                        photo = f"{api_base}/api/animal-face/training/files/{rel}"
                        break

        info = {
            "v_id": str(data.get("v_id") or ""),
            "e_id": str(data.get("e_id") or ""),
            "species": str(data.get("species") or data.get("species_id") or ""),
            "breed": str(data.get("breed") or data.get("breed_id") or ""),
            "sex": str(data.get("sex") or ""),
            "farm_text": str(data.get("farm_text") or data.get("farm") or ""),
            "status": str(data.get("status") or ""),
            "photo_url": photo,
        }
        _animal_info_cache[animal_id] = (info, now)
        return info
    except Exception as exc:
        return {"v_id": "", "e_id": "", "species": "", "breed": "", "sex": "", "farm_text": "", "status": "", "photo_url": "", "_fetch_error": str(exc)}


def _enrich_top5(top5: list[dict]) -> list[dict]:
    """Add Laravel animal details to each top5 candidate."""
    enriched = []
    for r in top5:
        aid = r.get("animal_id")
        info = _fetch_animal_info(int(aid)) if aid is not None else {}
        enriched.append({**r, **info})
    return enriched


def detect_animal_face(payload: dict[str, Any]) -> dict[str, Any]:
    """Run real ML inference on an uploaded/specified image."""
    # Resolve image path — accept image_path, image_name, or image_filename
    image_path = str(
        payload.get("image_path")
        or payload.get("image_name")
        or payload.get("image_filename")
        or ""
    ).strip()

    if not image_path:
        raise ValueError("image_path (or image_name/image_filename) is required")

    # Resolve to absolute path if relative
    resolved = Path(image_path)
    if not resolved.is_absolute():
        # If path already starts with outputs/ or uploads/, don't add the prefix
        if not image_path.startswith("outputs/") and not image_path.startswith("/"):
            resolved = UPLOADS_DIR / resolved

    pipeline = _get_ml_pipeline()

    if not pipeline._is_loaded:
        raise ValueError(
            "Model has not been trained yet. "
            "Complete a training session first."
        )

    if not resolved.exists():
        raise ValueError(f"Image file not found: {resolved}")

    # ── Run real ML prediction ─────────────────────────────────────────────
    top_k = int(payload.get("top_k", 5))
    prediction = pipeline.predict(str(resolved), top_k=top_k)

    if "error" in prediction:
        raise ValueError(prediction["error"])

    # ── Build the standard response format ────────────────────────────────
    state = _ensure_state_shape(_load_state())
    model_version = state["model"].get("version", pipeline._version or "unknown")

    top5 = [
        {
            "animal_id": r["animal_id"],
            "score": r["score"],
            "probability": r["probability"],
            "percentage": round(r["probability"] * 100, 2),
            "rank": r["rank"],
            "matched_image": r.get("matched_image"),
        }
        for r in prediction.get("top_results", [])
    ]

    # Enrich top5 with Laravel animal details (v_id, breed, farm, photo_url …)
    top5 = _enrich_top5(top5)

    prediction_id = f"pred-{int(datetime.now(timezone.utc).timestamp())}"
    extractor_backend = "unknown"
    embedding_version = "unknown"
    try:
        extractor_backend = pipeline.extractor.backend if pipeline.extractor else "unknown"
        embedding_version = f"{extractor_backend}-{model_version}"
    except Exception:
        pass

    is_unknown = prediction.get("is_unknown", False)
    top1_prob = top5[0]["probability"] if top5 else 0.0
    if is_unknown or not top5:
        confidence_level = "unknown"
    elif top1_prob >= 0.6:
        confidence_level = "high"
    elif top1_prob >= 0.3:
        confidence_level = "medium"
    else:
        confidence_level = "low"

    record = {
        "prediction_id": prediction_id,
        "captured_at": _utcnow_iso(),
        "image_path": str(resolved),
        "image_name": resolved.name,
        # Full schema as per ideas doc
        "top5": top5,
        "top5_animal_ids": [r["animal_id"] for r in top5],
        "raw_scores": [r["score"] for r in top5],
        "calibrated_percentages": [round(r["probability"] * 100, 2) for r in top5],
        "is_unknown": is_unknown,
        "unknown_threshold": prediction.get("unknown_threshold"),
        "quality_score": prediction.get("quality_score"),
        "confidence_level": confidence_level,
        "model_version": model_version,
        "embedding_version": embedding_version,
        # These are populated later via feedback
        "user_feedback": None,
        "post_review_label": None,
    }

    state["prediction_log"].insert(0, record)
    _save_state(state)

    # Log top-1 confidence to DB for per-animal trend tracking (best-effort)
    try:
        if top5:
            _, log_prediction, _, _ = _confidence_log()
            top1 = top5[0]
            log_prediction(
                animal_id=int(top1["animal_id"]),
                confidence=float(top1["probability"]),
                prediction_id=prediction_id,
            )
    except Exception:
        pass

    # Prometheus metrics (best-effort)
    try:
        from api.metrics import record_prediction as _prom_record
        farm_id = str(payload.get("farm_id") or "unknown")
        _prom_record(farm_id, confidence_level, top1_prob)
    except Exception:
        pass

    return record


def submit_feedback(payload: dict[str, Any]) -> dict[str, Any]:
    prediction_id = payload.get("prediction_id")
    status = str(payload.get("status") or "").strip().lower()
    if not prediction_id:
        raise ValueError("prediction_id is required")
    if status not in {"correct", "wrong", "unknown"}:
        raise ValueError("status must be one of: correct, wrong, unknown")

    state = _ensure_state_shape(_load_state())

    selected_rank = payload.get("selected_rank", payload.get("selectedRank"))
    selected_index = payload.get("selected_index", payload.get("selectedIndex"))
    selected_animal_id = payload.get("selected_animal_id", payload.get("selectedAnimalId"))
    selected_matched_image = payload.get("selected_matched_image", payload.get("selectedMatchedImage"))

    # Find prediction record for this event
    prediction_row: dict[str, Any] | None = None
    for pred in state.get("prediction_log") or []:
        if str(pred.get("prediction_id")) == str(prediction_id):
            prediction_row = pred
            break

    # Query image path fallback (legacy)
    image_path = payload.get("image_path")
    if not image_path and prediction_row:
        image_path = prediction_row.get("image_path")

    # Determine selected candidate from top5 (required for correct/wrong)
    selected_candidate: dict[str, Any] | None = None
    top5 = (prediction_row or {}).get("top5") or []

    require_selection = bool(payload.get("require_selection", payload.get("requireSelection", False)))

    if status in {"correct", "wrong"}:
        if selected_rank is not None:
            try:
                rank = int(selected_rank)
            except (TypeError, ValueError) as exc:
                raise ValueError("selected_rank must be an integer") from exc
            selected_candidate = next((r for r in top5 if int(r.get("rank", -1)) == rank), None)
        elif selected_index is not None:
            try:
                idx = int(selected_index)
            except (TypeError, ValueError) as exc:
                raise ValueError("selected_index must be an integer") from exc
            if 0 <= idx < len(top5):
                selected_candidate = top5[idx]
        elif selected_animal_id is not None:
            try:
                selected_animal_id_int = int(selected_animal_id)
            except (TypeError, ValueError) as exc:
                raise ValueError("selected_animal_id must be an integer") from exc
            matches = [r for r in top5 if int(r.get("animal_id", -1)) == selected_animal_id_int]
            if selected_matched_image:
                selected_candidate = next(
                    (r for r in matches if str(r.get("matched_image") or "") == str(selected_matched_image)),
                    None,
                )
            elif len(matches) == 1:
                selected_candidate = matches[0]

        if require_selection and not selected_candidate:
            raise ValueError(
                "You must select one candidate image from the prediction list before marking feedback as correct or wrong."
            )

    # Feedback label sources
    predicted_animal_id = payload.get("predicted_animal_id")
    if selected_candidate and selected_candidate.get("animal_id") is not None:
        predicted_animal_id = selected_candidate.get("animal_id")
    elif not predicted_animal_id and top5:
        predicted_animal_id = top5[0].get("animal_id")

    correct_animal_id = payload.get("correct_animal_id", payload.get("correctAnimalId"))
    if status == "wrong" and correct_animal_id is None and selected_candidate:
        correct_animal_id = selected_candidate.get("animal_id")

    feedback_image_path = image_path
    if selected_candidate and selected_candidate.get("matched_image"):
        feedback_image_path = selected_candidate.get("matched_image")

    row = {
        "feedback_id": f"fb-{int(datetime.now(timezone.utc).timestamp())}",
        "created_at": _utcnow_iso(),
        "prediction_id": str(prediction_id),
        "status": status,
        "correct_animal_id": correct_animal_id,
        "review_required": bool(payload.get("review_required", status != "correct")),
        "notes": payload.get("notes") or "",
        "selected_rank": selected_candidate.get("rank") if selected_candidate else None,
        "selected_animal_id": selected_candidate.get("animal_id") if selected_candidate else None,
        "selected_matched_image": selected_candidate.get("matched_image") if selected_candidate else None,
        "ml_feedback_result": None,
        "retrain_triggered": False,
    }

    # ── Wire feedback to ML pipeline (continual learning replay buffer) ────
    try:
        pipeline = _get_ml_pipeline()
        if pipeline and pipeline._is_loaded and feedback_image_path:
            pipeline_status = "incorrect" if status == "wrong" else status
            ml_result = pipeline.process_feedback(
                prediction_id=str(prediction_id),
                status=pipeline_status,
                image_path=feedback_image_path,
                predicted_animal_id=predicted_animal_id,
                correct_animal_id=correct_animal_id,
            )
            row["ml_feedback_result"] = ml_result

            # Auto-trigger retrain when enough new samples accumulated or any trigger fires
            try:
                cl = pipeline.continual_learner
                if cl is not None:
                    last_trained = None
                    n_at_last = 0
                    cur_acc = None
                    try:
                        meta = pipeline._metadata or {}
                        last_trained = meta.get("trained_at")
                        n_at_last = meta.get("n_animals", 0)
                        cur_acc = meta.get("top1_accuracy")
                    except Exception:
                        pass

                    n_feedback = len(cl._pending_new)
                    n_now = pipeline.store.n_animals if pipeline.store else 0
                    _trigger, _reasons = cl.should_retrain(
                        last_retrain_at=last_trained,
                        n_feedback_since_last=n_feedback,
                        current_accuracy=cur_acc,
                        n_animals_now=n_now,
                        n_animals_at_last_train=n_at_last,
                    )
                    if _trigger or cl.needs_update():
                        triggered_result = start_retrain_job(source="auto_feedback")
                        row["retrain_triggered"] = triggered_result.get("started", False)
                        row["retrain_reasons"] = _reasons
            except Exception as _retrain_err:  # noqa: BLE001
                row["retrain_error"] = str(_retrain_err)
    except Exception as _ml_err:  # noqa: BLE001
        row["ml_feedback_error"] = str(_ml_err)

    state["feedback_log"].insert(0, row)

    # ── Back-fill prediction record with user feedback + post-review label ─
    for pred in state.get("prediction_log") or []:
        if str(pred.get("prediction_id")) == str(prediction_id):
            pred["user_feedback"] = status
            if correct_animal_id:
                pred["post_review_label"] = correct_animal_id
            elif status == "correct" and pred.get("top5_animal_ids"):
                pred["post_review_label"] = selected_candidate.get("animal_id") if selected_candidate else pred["top5_animal_ids"][0]
            break

    _save_state(state)

    # Update confidence log correctness for this prediction (best-effort)
    try:
        _, _, update_correctness, _ = _confidence_log()
        if status in {"correct", "wrong"}:
            update_correctness(str(prediction_id), status == "correct")
    except Exception:
        pass

    return row


def get_confidence_trend_for_animal(animal_id: int, days: int = 30) -> dict:
    """Return per-animal confidence trend from the DB log."""
    _, _, _, get_trend = _confidence_log()
    return get_trend(animal_id, days=days)


def list_model_versions(limit: int = 20) -> list[dict]:
    """Return model version history from the DB registry."""
    from models.animal_face.model_registry import list_versions
    rows = list_versions(limit=limit)
    # Serialize datetime objects to strings
    result = []
    for r in rows:
        row_dict = {}
        for k, v in r.items():
            row_dict[k] = str(v) if hasattr(v, "isoformat") else v
        result.append(row_dict)
    return result


def activate_model_version(version_uuid: str) -> dict:
    """Activate a specific model version (rollback or re-activate)."""
    from models.animal_face.model_registry import activate_version
    from models.animal_face.pipeline import _MODEL_DIR, _CURRENT_VERSION_FILE
    result = activate_version(version_uuid, _MODEL_DIR, _CURRENT_VERSION_FILE)
    if result["success"]:
        # Reload the pipeline to pick up the new version
        try:
            pipeline = _get_ml_pipeline()
            pipeline._try_load_latest()
        except Exception:
            pass
    return result


def run_drift_check() -> dict:
    """Run MMD+PSI drift check against the training distribution and persist result."""
    try:
        pipeline = _get_ml_pipeline()
        return pipeline.drift_detector.run_drift_check(persist=True)
    except Exception as exc:
        return {"error": str(exc), "drift_detected": False}


def get_drift_trend(days: int = 30) -> dict:
    """Return drift check history from DB."""
    from models.animal_face.drift_detector import get_drift_trend as _get_trend
    return _get_trend(days=days)


def get_model_status() -> dict[str, Any]:
    state = _ensure_state_shape(_load_state())

    # Opportunistic cleanup: if any rows are already marked used, keep pending queue fresh.
    removed_stale = _prune_used_selected_animals(state)
    if removed_stale > 0:
        _save_state(state)

    training_sessions = state.get("training_sessions") or []
    feedback_log = state.get("feedback_log") or []
    prediction_log = state.get("prediction_log") or []
    selected_animals = state.get("selected_training_animals") or []

    feedback_summary = {
        "total": len(feedback_log),
        "correct": sum(1 for row in feedback_log if row.get("status") == "correct"),
        "wrong": sum(1 for row in feedback_log if row.get("status") == "wrong"),
        "unknown": sum(1 for row in feedback_log if row.get("status") == "unknown"),
    }

    # ── Merge real ML pipeline status ─────────────────────────────────────
    pending_feedback_updates = 0
    try:
        pipeline = _get_ml_pipeline()
        ml_status = pipeline.get_status()
        pending_feedback_updates = len(getattr(pipeline.continual_learner, "_pending_new", []) or [])
    except Exception:  # noqa: BLE001
        ml_status = {"is_trained": False}

    # Prefer ML pipeline metrics over portal state model dict
    model_info = dict(state.get("model") or {})
    per_animal_accuracy: list[dict] = []
    disk_animal_count = 0

    # Count animals with images on disk (for status display)
    if UPLOADS_DIR.exists():
        disk_animal_count = sum(
            1 for d in UPLOADS_DIR.iterdir()
            if d.is_dir() and d.name.isdigit() and any(d.iterdir())
        )

    if ml_status.get("is_trained"):
        extractor_backend = ml_status.get("extractor_backend", "ResNet50+PCA")
        metrics = ml_status.get("metrics", {})
        model_info.update({
            "status": "ready",
            "version": ml_status.get("version", model_info.get("version")),
            "n_animals": ml_status.get("n_animals"),
            "n_images": ml_status.get("n_images"),
            "top1_accuracy": metrics.get("top1_accuracy"),
            "top5_accuracy": metrics.get("top5_accuracy"),
            "auroc": metrics.get("auroc"),
            "mrr": metrics.get("mrr"),
            "open_set_threshold": ml_status.get("unknown_threshold"),
            "embedder": extractor_backend,
            "detector": "YOLOv8-nano (ultralytics)",
            "retrieval": "FAISS IndexFlatIP (cosine)" if _FAISS_AVAILABLE_FOR_STATUS() else "numpy dot-product (cosine)",
            "augmentation": "Albumentations (barn-realistic)" if _ALBU_AVAILABLE_FOR_STATUS() else "PIL fallback",
            "experiment_tracking": "MLflow + local JSONL",
            "replay_buffer_size": ml_status.get("replay_buffer_size"),
            "animal_ids": ml_status.get("animal_ids", []),
            "disk_animal_count": disk_animal_count,
        })

        # Build per-animal accuracy from model metadata
        try:
            from models.animal_face.pipeline import get_pipeline as _gp
            _meta = _gp()._metadata or {}
            per_animal_top1 = _meta.get("per_animal_top1") or {}
            for aid, top1 in per_animal_top1.items():
                animal_dir = UPLOADS_DIR / str(aid)
                n_images = sum(1 for p in animal_dir.iterdir() if p.is_file()) if animal_dir.exists() else 0
                per_animal_accuracy.append({
                    "animal_id": int(aid),
                    "top1_accuracy": round(float(top1), 4),
                    "image_count": n_images,
                })
            per_animal_accuracy.sort(key=lambda r: r["top1_accuracy"], reverse=True)
        except Exception:
            pass

    queued_sessions = [
        row for row in training_sessions
        if str(row.get("status") or "").lower() in {"queued", "training"}
    ]
    ready_selected = [
        row for row in selected_animals
        if int((_image_usage_summary(row) or {}).get("total_images") or 0) >= 1
    ]
    review_required_pending = [
        row for row in feedback_log
        if bool(row.get("review_required"))
    ]


    return {
        "model": model_info,
        "ml_status": ml_status,
        "per_animal_accuracy": per_animal_accuracy,
        "retrain_job": get_retrain_job_status(),
        "stats": {
            "registered_animals": len(state.get("animal_registry") or []),
            "training_sessions": len(training_sessions),
            "completed_training_sessions": sum(1 for row in training_sessions if row.get("status") == "completed"),
            "predictions": len(prediction_log),
            "feedback": feedback_summary,
            "disk_animals_with_images": disk_animal_count,
        },
        "queue": {
            "selected_animals": len(selected_animals),
            "selected_animals_ready": len(ready_selected),
            "queued_training_sessions": len(queued_sessions),
            "review_required_feedback": len(review_required_pending),
            "continual_pending_updates": pending_feedback_updates,
        },
        "pending_training_animals": _enrich_selected_animals(selected_animals),
        "recent_training_sessions": training_sessions[:10],
        "recent_predictions": prediction_log[:10],
        "recent_feedback": feedback_log[:20],
    }


# ── New supplementary functions ────────────────────────────────────────────

def list_predictions(limit: int = 50) -> list[dict]:
    """Return the most recent prediction events from portal state."""
    state = _ensure_state_shape(_load_state())
    return (state.get("prediction_log") or [])[:limit]


def list_experiment_runs(limit: int = 20) -> list[dict]:
    """Return recent MLflow / JSONL experiment runs."""
    try:
        from models.animal_face.experiment_tracker import ExperimentTracker
        tracker = ExperimentTracker(STATE_DIR / "experiments")
        return tracker.list_runs(n=limit)
    except Exception:  # noqa: BLE001
        return []


def enroll_animals_from_gallery_stream(
    animal_ids: list[int],
    limit: int = 12,
) -> "Generator[str, None, None]":
    """SSE generator — yields one event per animal then a 'done' summary event."""
    import json as _json
    total = len(animal_ids)

    def _sse(payload: dict) -> str:
        return f"data: {_json.dumps(payload)}\n\n"

    yield _sse({"step": "start", "progress": 0, "total": total,
                "message": f"Starting enrollment for {total} animal{'s' if total != 1 else ''}…"})

    success_count = 0
    total_imported = 0

    for i, animal_id in enumerate(animal_ids):
        try:
            result = _enroll_animal_from_gallery_direct(int(animal_id), int(limit))
        except Exception as exc:  # noqa: BLE001
            result = {"animal_id": animal_id, "success": False, "error": str(exc), "imported": 0}

        ok = result.get("success", False)
        imported = result.get("imported", 0)
        if ok:
            success_count += 1
            total_imported += imported

        yield _sse({
            "step": "animal",
            "progress": i + 1,
            "total": total,
            "animal_id": result.get("animal_id", animal_id),
            "success": ok,
            "imported": imported,
            "error": result.get("error") if not ok else None,
            "message": f"Processed {i + 1}/{total}",
        })

    yield _sse({
        "step": "done",
        "progress": total,
        "total": total,
        "success": success_count,
        "failed": total - success_count,
        "total_imported": total_imported,
        "message": f"{success_count}/{total} animals enrolled · {total_imported} images imported",
    })


def enroll_animals_from_gallery_batch(
    animal_ids: list[int],
    limit: int = 12,
    auto_retrain: bool = False,
) -> dict[str, Any]:
    """Download Laravel gallery images for each animal directly to the uploads dir.

    Does NOT require animals to be in the portal selected list first — it auto-adds
    them.  Suitable for one-tap bulk enroll from the mobile app.

    Returns:
        { results: [...], summary: {total, success, total_imported}, retrain_started: bool }
    """
    results: list[dict[str, Any]] = []
    for aid in animal_ids:
        try:
            result = _enroll_animal_from_gallery_direct(int(aid), int(limit))
        except Exception as exc:  # noqa: BLE001
            result = {"animal_id": aid, "success": False, "error": str(exc), "imported": 0}
        results.append(result)

    total_imported = sum(r.get("imported", 0) for r in results)
    total_success  = sum(1 for r in results if r.get("success"))

    retrain_started = False
    if auto_retrain and total_imported > 0:
        try:
            retrain_result = start_retrain_job(source="gallery_import")
            retrain_started = bool(retrain_result.get("started"))
        except Exception:  # noqa: BLE001
            pass

    return {
        "results": results,
        "summary": {
            "total": len(animal_ids),
            "success": total_success,
            "total_imported": total_imported,
        },
        "retrain_started": retrain_started,
    }


def _enroll_animal_from_gallery_direct(animal_id: int, limit: int = 12) -> dict[str, Any]:
    """Download Laravel gallery images for one animal and register them in the portal.

    Steps:
      1. Call Laravel gallery API to get image URLs
      2. Download each image to outputs/animal_face/uploads/<animal_id>/
      3. Auto-add / update the animal in selected_training_animals portal state
    """
    base = str(LARAVEL_GALLERY_BASE_URL).rstrip("/") + "/"
    gallery_url = urljoin(base, f"animals/{animal_id}/gallery?limit={limit}")

    try:
        payload = json.loads(_download_bytes(gallery_url).decode("utf-8"))
    except Exception as exc:  # noqa: BLE001
        return {"animal_id": animal_id, "success": False,
                "error": f"Gallery fetch failed: {exc}", "imported": 0}

    images = (payload.get("data") or {}).get("images") or []
    if not images:
        return {"animal_id": animal_id, "success": False,
                "error": "No gallery images found for this animal", "imported": 0}

    animal_dir = UPLOADS_DIR / str(animal_id)
    animal_dir.mkdir(parents=True, exist_ok=True)

    imported = 0
    failed = 0
    saved_paths: list[str] = []

    for img in images:
        if not isinstance(img, dict):
            continue
        if img.get("exists") is False:
            continue
        url = str(img.get("url") or "").strip()
        if not url:
            src = str(img.get("src") or "").strip()
            url = urljoin(base, src.lstrip("/")) if src else ""
        if not url:
            continue
        # Laravel gallery sometimes returns /public/storage/... but the correct
        # public path is /storage/... (the public dir is already the web root)
        url = url.replace("/public/storage/", "/storage/")

        filename = _safe_filename(
            str(img.get("filename") or _guess_filename_from_url(url))
        )
        dest = animal_dir / filename
        if dest.exists():
            saved_paths.append(str(dest.relative_to(UPLOADS_DIR)))
            imported += 1
            continue

        try:
            data = _download_bytes(url)
            if data:
                dest.write_bytes(data)
                saved_paths.append(str(dest.relative_to(UPLOADS_DIR)))
                imported += 1
        except Exception:  # noqa: BLE001
            failed += 1

    # Register in portal selected_training_animals so retrain sees it
    if saved_paths:
        _upsert_selected_training_animal(animal_id, saved_paths)

    return {
        "animal_id": animal_id,
        "success": imported > 0,
        "imported": imported,
        "failed": failed,
        "total_images": len(images),
        "paths": saved_paths,
    }


def _upsert_selected_training_animal(animal_id: int, rel_paths: list[str]) -> None:
    """Add or update an animal in selected_training_animals portal state."""
    state = _ensure_state_shape(_load_state())
    selected: list[dict[str, Any]] = state.get("selected_training_animals") or []

    now = _utcnow_iso()
    existing = next((a for a in selected if a.get("animal_id") == animal_id), None)

    def _make_img_row(rel: str) -> dict[str, Any]:
        return {
            "path": rel,
            "uploaded_at": now,
            "filename": Path(rel).name,
            "usage_count": 0,
            "last_used_at": None,
            "is_cropped": False,
            "is_clean": True,
            "ready_for_training": True,
            "source": "laravel_gallery",
        }

    img_rows = [_make_img_row(r) for r in rel_paths]

    if existing is None:
        main = img_rows[0] if img_rows else None
        extras = img_rows[1:] if len(img_rows) > 1 else []
        selected.append({
            "animal_id": animal_id,
            "added_at": now,
            "main_image": main,
            "extra_images": extras,
            "source": "mobile_gallery_import",
        })
    else:
        # Merge new paths, skip duplicates
        existing_names = {
            str((existing.get("main_image") or {}).get("filename") or "")
        }
        for e in existing.get("extra_images") or []:
            existing_names.add(str(e.get("filename") or ""))
        if existing.get("main_image") is None and img_rows:
            existing["main_image"] = img_rows[0]
            img_rows = img_rows[1:]
        for row in img_rows:
            if row["filename"] not in existing_names:
                (existing.setdefault("extra_images", [])).append(row)
                existing_names.add(row["filename"])

    state["selected_training_animals"] = selected
    _save_state(state)


def _discover_portal_animals_from_disk() -> list[dict[str, Any]]:
    """Scan UPLOADS_DIR for numeric animal folders and build a portal_animals list.

    Used as a fallback when selected_training_animals is empty so that
    the Retrain button always works if images exist on disk.
    """
    IMAGE_EXTS = {".jpg", ".jpeg", ".png", ".bmp", ".webp"}
    portal_animals: list[dict[str, Any]] = []
    if not UPLOADS_DIR.exists():
        return portal_animals
    for d in sorted(UPLOADS_DIR.iterdir()):
        if not d.is_dir() or not d.name.isdigit():
            continue
        images = sorted(p for p in d.iterdir() if p.suffix.lower() in IMAGE_EXTS and p.is_file())
        if not images:
            continue
        portal_animals.append({
            "animal_id": int(d.name),
            "main_image": str(images[0]),
            "extra_images": [str(p) for p in images[1:]],
            "is_clean": True,
            "ready_for_training": True,
        })
    return portal_animals


def retrain_now() -> dict:
    """Force a full retrain using selected training animals with uploaded media.

    Falls back to auto-discovering animals from disk when the portal queue is empty.
    """
    pipeline = _get_ml_pipeline()
    state = _ensure_state_shape(_load_state())
    selected_animals = state.get("selected_training_animals") or []

    # Auto-discover from disk when the portal queue is empty
    if not selected_animals:
        disk_animals = _discover_portal_animals_from_disk()
        if not disk_animals:
            raise ValueError(
                "No training data found. Upload images via the portal or copy images "
                "to outputs/animal_face/uploads/<animal_id>/ first."
            )
        # Train directly from disk — skip normalization since paths are already absolute
        result = pipeline.train(disk_animals)
        if "error" in result:
            raise ValueError(result["error"])
        result["source"] = "disk_discovery"
        result["removed_from_pending_queue"] = 0
        return result

    # Keep only animals that have at least one resolvable image path,
    # and normalize paths so pipeline.train can always resolve them.
    usable_animals: list[dict[str, Any]] = []
    for animal in selected_animals:
        main = animal.get("main_image")
        extras = animal.get("extra_images") or []
        records = ([main] if main else []) + list(extras)
        normalized_main = None
        normalized_extras: list[dict[str, Any]] = []

        for rec in records:
            if isinstance(rec, dict):
                img_path = str(rec.get("path") or "").strip()
            else:
                img_path = str(rec or "").strip()
            if not img_path:
                continue

            resolved = _resolve_training_image_path(img_path)
            if not resolved:
                continue

            if isinstance(rec, dict):
                normalized_rec = dict(rec)
                normalized_rec["path"] = str(resolved)
            else:
                normalized_rec = {"path": str(resolved)}

            # Preserve main/extra split where possible.
            if isinstance(main, dict) and rec is main:
                normalized_main = normalized_rec
            elif not isinstance(main, dict) and rec == main:
                normalized_main = normalized_rec
            else:
                normalized_extras.append(normalized_rec)

        if normalized_main or normalized_extras:
            normalized_animal = dict(animal)
            normalized_animal["main_image"] = normalized_main
            normalized_animal["extra_images"] = normalized_extras
            usable_animals.append(normalized_animal)

    if len(usable_animals) < 1:
        raise ValueError(
            "At least 1 animal with valid training images is required for retraining."
        )

    result = pipeline.train(usable_animals)
    if "error" in result:
        raise ValueError(result["error"])

    # Mark images that were part of this retrain pass as "used" in portal state,
    # so model-page pending status reflects training completion.
    used_paths: set[str] = set()
    for animal in usable_animals:
        main = animal.get("main_image")
        extras = animal.get("extra_images") or []
        records = ([main] if main else []) + list(extras)
        for rec in records:
            if isinstance(rec, dict):
                p = str(rec.get("path") or "").strip()
            else:
                p = str(rec or "").strip()
            if not p:
                continue
            resolved = _resolve_training_image_path(p)
            if resolved:
                used_paths.add(str(resolved))

    removed_from_queue = 0
    used_animal_ids: set[int] = {
        int(animal.get("animal_id"))
        for animal in usable_animals
        if animal.get("animal_id") is not None
    }
    if used_paths:
        used_at = _utcnow_iso()
        selected_items = state.get("selected_training_animals") or []

        def _mark_if_used(img: Any) -> None:
            if not isinstance(img, dict):
                return
            p = str(img.get("path") or "").strip()
            if not p:
                return
            resolved = _resolve_training_image_path(p)
            if resolved and str(resolved) in used_paths:
                img["usage_count"] = int(img.get("usage_count") or 0) + 1
                img["last_used_at"] = used_at

        for item in selected_items:
            _mark_if_used(item.get("main_image"))
            for img in item.get("extra_images") or []:
                _mark_if_used(img)
            item["updated_at"] = used_at

        removed_by_ids = _prune_selected_animals_by_ids(state, used_animal_ids)
        removed_by_usage = _prune_used_selected_animals(state)
        removed_from_queue = removed_by_ids + removed_by_usage

        _save_state(state)

    result["removed_from_pending_queue"] = removed_from_queue

    return result


def lookup_animals_by_ids(ids: list[int]) -> dict[int, dict]:
    """Return a dict of animal_id → {label, photo_url, farm_id, status} from DB."""
    if not ids:
        return {}

    placeholders = ",".join(str(int(i)) for i in ids)
    sql = text(
        f"""
        SELECT a.id, a.farm_id, a.status, a.photo, a.e_id, a.v_id
        FROM animals a
        WHERE a.id IN ({placeholders})
        """  # nosec: ids are validated as ints above, no injection risk
    )
    with get_session() as session:
        rows = [dict(row._mapping) for row in session.execute(sql).fetchall()]

    result = {}
    for row in rows:
        aid = int(row["id"])
        result[aid] = {
            "animal_id": aid,
            "label": _animal_label(row),
            "farm_id": row.get("farm_id"),
            "status": row.get("status"),
            "photo_url": _laravel_photo_url(row.get("photo")),
        }
    return result


def _laravel_request_json(
    method: str,
    endpoint: str,
    payload: dict[str, Any] | None = None,
    timeout_seconds: int = 25,
) -> dict[str, Any]:
    base = str(LARAVEL_GALLERY_BASE_URL).rstrip("/") + "/"
    url = urljoin(base, endpoint.lstrip("/"))
    data_bytes = None
    headers = {
        "User-Agent": "animal-face-portal/1.0",
        "Accept": "application/json",
    }
    if payload is not None:
        data_bytes = json.dumps(payload).encode("utf-8")
        headers["Content-Type"] = "application/json"

    req = Request(url, data=data_bytes, headers=headers, method=method.upper())
    try:
        with urlopen(req, timeout=timeout_seconds) as response:
            raw = response.read().decode("utf-8")
        return json.loads(raw) if raw else {}
    except HTTPError as exc:
        detail = ""
        try:
            raw = exc.read().decode("utf-8")
            if raw:
                parsed = json.loads(raw)
                detail = str(parsed.get("message") or parsed.get("error") or "")
        except Exception:
            detail = ""
        msg = detail or f"Laravel API returned HTTP {exc.code}"
        raise ValueError(msg) from exc
    except URLError as exc:
        raise ValueError(f"Failed to reach Laravel API: {exc.reason}") from exc
    except Exception as exc:
        raise ValueError(f"Failed to call Laravel API: {exc}") from exc


def _encode_multipart_form(
    files: list[tuple[str, str, bytes, str]],
    fields: dict[str, Any] | None = None,
) -> tuple[bytes, str]:
    boundary = f"----animalface{uuid.uuid4().hex}"
    body = bytearray()

    if fields:
        for key, value in fields.items():
            body.extend(f"--{boundary}\r\n".encode("utf-8"))
            body.extend(
                f'Content-Disposition: form-data; name="{key}"\r\n\r\n'.encode("utf-8")
            )
            body.extend(str(value).encode("utf-8"))
            body.extend(b"\r\n")

    for field_name, filename, file_bytes, mime_type in files:
        safe_name = _safe_filename(filename)
        body.extend(f"--{boundary}\r\n".encode("utf-8"))
        body.extend(
            (
                f'Content-Disposition: form-data; name="{field_name}"; '
                f'filename="{safe_name}"\r\n'
            ).encode("utf-8")
        )
        body.extend(f"Content-Type: {mime_type}\r\n\r\n".encode("utf-8"))
        body.extend(file_bytes)
        body.extend(b"\r\n")

    body.extend(f"--{boundary}--\r\n".encode("utf-8"))
    return bytes(body), boundary


def _laravel_request_multipart(
    endpoint: str,
    files: list[tuple[str, str, bytes, str]],
    fields: dict[str, Any] | None = None,
    timeout_seconds: int = 45,
) -> dict[str, Any]:
    base = str(LARAVEL_GALLERY_BASE_URL).rstrip("/") + "/"
    url = urljoin(base, endpoint.lstrip("/"))
    body, boundary = _encode_multipart_form(files=files, fields=fields)
    headers = {
        "User-Agent": "animal-face-portal/1.0",
        "Accept": "application/json",
        "Content-Type": f"multipart/form-data; boundary={boundary}",
    }
    req = Request(url, data=body, headers=headers, method="POST")
    try:
        with urlopen(req, timeout=timeout_seconds) as response:
            raw = response.read().decode("utf-8")
        return json.loads(raw) if raw else {}
    except HTTPError as exc:
        detail = ""
        try:
            raw = exc.read().decode("utf-8")
            if raw:
                parsed = json.loads(raw)
                detail = str(parsed.get("message") or parsed.get("error") or "")
        except Exception:
            detail = ""
        if int(exc.code) == 413:
            raise UploadPayloadTooLargeError(detail or "Laravel upload API returned HTTP 413") from exc
        msg = detail or f"Laravel upload API returned HTTP {exc.code}"
        raise ValueError(msg) from exc
    except URLError as exc:
        raise ValueError(f"Failed to reach Laravel upload API: {exc.reason}") from exc
    except Exception as exc:
        raise ValueError(f"Failed to upload to Laravel API: {exc}") from exc


def get_animal_form_options() -> dict[str, Any]:
    status_options = ["Active", "Archived", "Sold", "Dead", "Slaughtered"]
    sex_options = ["Female", "Male", "Unknown"]
    type_options = ["Cattle", "Goat", "Sheep", "Pig", "Other"]

    def _distinct_values(column: str, limit: int = 60) -> list[str]:
        sql = text(
            f"""
            SELECT DISTINCT {column} AS value
            FROM animals
            WHERE {column} IS NOT NULL AND TRIM({column}) <> ''
            ORDER BY {column}
            LIMIT :limit
            """
        )
        with get_session() as session:
            rows = session.execute(sql, {"limit": int(limit)}).fetchall()
        return [str(r._mapping.get("value") or "").strip() for r in rows if str(r._mapping.get("value") or "").strip()]

    distinct_status = _distinct_values("status")
    distinct_type = _distinct_values("type")
    distinct_breed = _distinct_values("breed")
    distinct_color = _distinct_values("color")

    return {
        "status": sorted(set(status_options + distinct_status)),
        "sex": sex_options,
        "type": sorted(set(type_options + distinct_type)),
        "breed": distinct_breed,
        "color": distinct_color,
        "rules": {
            "farm_id_read_only": True,
            "max_text_length": 120,
            "upload_max_file_bytes": int(DEFAULT_LARAVEL_UPLOAD_MAX_FILE_BYTES),
            "upload_batch_bytes": int(DEFAULT_LARAVEL_UPLOAD_BATCH_BYTES),
        },
    }


def get_animal_editor_payload(animal_id: int, gallery_limit: int = 24) -> dict[str, Any]:
    sql = text(
        """
        SELECT
            a.id,
            a.farm_id,
            a.status,
            a.sex,
            a.dob,
            a.e_id,
            a.v_id,
            a.type,
            a.breed,
            a.color,
            a.photo,
            a.created_at,
            a.updated_at
        FROM animals a
        WHERE a.id = :animal_id
        LIMIT 1
        """
    )
    with get_session() as session:
        row = session.execute(sql, {"animal_id": int(animal_id)}).fetchone()

    if row is None:
        raise ValueError("Animal not found")

    data = dict(row._mapping)
    record = {
        "animal_id": int(data.get("id")),
        "label": _animal_label(data),
        "farm_id": data.get("farm_id"),
        "status": data.get("status"),
        "sex": data.get("sex"),
        "dob": str(data.get("dob") or "")[0:10],
        "e_id": data.get("e_id"),
        "v_id": data.get("v_id"),
        "type": data.get("type"),
        "breed": data.get("breed"),
        "color": data.get("color"),
        "photo": data.get("photo"),
        "photo_url": _laravel_photo_url(data.get("photo")),
        "created_at": data.get("created_at"),
        "updated_at": data.get("updated_at"),
    }

    gallery = remote_gallery_list(animal_id=int(animal_id), limit=gallery_limit)

    return {
        "animal": record,
        "gallery": gallery,
        "form_options": get_animal_form_options(),
    }


def update_animal_basic_info(animal_id: int, payload: dict[str, Any]) -> dict[str, Any]:
    allowed_map = {
        "status": "status",
        "sex": "sex",
        "dob": "dob",
        "e_id": "e_id",
        "eId": "e_id",
        "v_id": "v_id",
        "vId": "v_id",
        "type": "type",
        "breed": "breed",
        "color": "color",
    }

    # farm_id is intentionally immutable from this editor endpoint.
    if "farm_id" in payload or "farmId" in payload:
        requested = payload.get("farm_id", payload.get("farmId"))
        if requested not in (None, ""):
            raise ValueError("farm_id cannot be changed from this editor")

    current_sql = text(
        """
        SELECT id, farm_id, status, sex, type, breed
        FROM animals
        WHERE id = :animal_id
        LIMIT 1
        """
    )
    with get_session() as session:
        current_row = session.execute(current_sql, {"animal_id": int(animal_id)}).fetchone()
    if current_row is None:
        raise ValueError("Animal not found")

    updates: dict[str, Any] = {}
    for key, db_key in allowed_map.items():
        if key not in payload:
            continue
        raw = payload.get(key)

        if db_key == "dob":
            value = str(raw or "").strip()
            if value:
                try:
                    normalized = datetime.fromisoformat(value.replace("Z", "")).date().isoformat()
                except Exception:
                    raise ValueError("dob must be a valid date (YYYY-MM-DD)")
                updates[db_key] = normalized
            else:
                updates[db_key] = None
            continue

        value = str(raw or "").strip()
        if len(value) > 120:
            raise ValueError(f"{db_key} is too long")

        if db_key == "sex" and value:
            allowed = {"female", "male", "unknown"}
            if value.lower() not in allowed:
                raise ValueError("sex must be Female, Male, or Unknown")

        updates[db_key] = value or None

    if not updates:
        raise ValueError("No valid fields provided for update")

    assignments = []
    params: dict[str, Any] = {"animal_id": int(animal_id)}
    for idx, (column, value) in enumerate(updates.items()):
        key = f"v_{idx}"
        assignments.append(f"{column} = :{key}")
        params[key] = value

    sql = text(
        f"""
        UPDATE animals
        SET {', '.join(assignments)}, updated_at = NOW()
        WHERE id = :animal_id
        """
    )
    with get_session() as session:
        result = session.execute(sql, params)
        if result.rowcount < 1:
            raise ValueError("Animal not found")
        session.commit()

    return get_animal_editor_payload(animal_id=int(animal_id), gallery_limit=24)


def remote_gallery_list(animal_id: int, limit: int = 24) -> dict[str, Any]:
    safe_limit = max(1, min(int(limit or 24), 100))
    payload = _laravel_request_json(
        method="GET",
        endpoint=f"animals/{int(animal_id)}/gallery?{urlencode({'limit': safe_limit})}",
        payload=None,
    )
    data = payload.get("data") or {}
    images = data.get("images") if isinstance(data, dict) else []
    if not isinstance(images, list):
        images = []
    return {
        "animal_id": int(animal_id),
        "count": int(data.get("count") or len(images)) if isinstance(data, dict) else len(images),
        "images": images,
    }


def remote_gallery_upload(
    animal_id: int,
    uploads: list[FileStorage],
    set_main: bool = False,
    note: str | None = None,
) -> dict[str, Any]:
    def _post_batch(batch_files: list[tuple[str, str, bytes, str]], apply_set_main: bool) -> dict[str, Any]:
        fields: dict[str, Any] = {"set_main": 1 if apply_set_main else 0}
        if note:
            fields["note"] = str(note)
        return _laravel_request_multipart(
            endpoint=f"animals/{int(animal_id)}/gallery/upload",
            files=batch_files,
            fields=fields,
        )

    def _upload_with_split_retry(
        batch_files: list[tuple[str, str, bytes, str]],
        apply_set_main: bool,
    ) -> tuple[int, bool, list[Any]]:
        try:
            payload = _post_batch(batch_files=batch_files, apply_set_main=apply_set_main)
            data = payload.get("data") or {}
            imgs = data.get("images") if isinstance(data, dict) and isinstance(data.get("images"), list) else []
            uploaded_count = int(data.get("uploaded_count") or len(imgs)) if isinstance(data, dict) else len(imgs)
            main_set = bool(data.get("set_main")) if isinstance(data, dict) else False
            return uploaded_count, main_set, imgs
        except UploadPayloadTooLargeError as exc:
            if len(batch_files) <= 1:
                only = batch_files[0]
                size_mb = len(only[2]) / (1024 * 1024)
                raise ValueError(
                    f"File '{only[1]}' ({size_mb:.1f} MB) is too large for Laravel upload limits. "
                    "Reduce image size or increase server limits (upload_max_filesize, post_max_size, client_max_body_size)."
                ) from exc

            mid = max(1, len(batch_files) // 2)
            first = batch_files[:mid]
            second = batch_files[mid:]
            u1, m1, i1 = _upload_with_split_retry(first, apply_set_main=apply_set_main)
            u2, m2, i2 = _upload_with_split_retry(second, apply_set_main=False)
            return u1 + u2, bool(m1 or m2), [*i1, *i2]

    files: list[tuple[str, str, bytes, str]] = []
    rejected_names: list[str] = []
    for idx, file_obj in enumerate(uploads):
        if not file_obj or not file_obj.filename:
            continue
        try:
            file_obj.stream.seek(0)
        except Exception:
            pass
        file_bytes = file_obj.read()
        if not file_bytes:
            continue

        filename = str(file_obj.filename)
        ext = Path(filename).suffix.lstrip(".").lower()
        mime_type = str(file_obj.mimetype or "application/octet-stream").lower()
        guessed = _sniff_image_type(file_bytes)
        guessed_ext = "jpg" if guessed == "jpeg" else guessed

        if ext not in SUPPORTED_TRAINING_IMAGE_EXTENSIONS and mime_type not in SUPPORTED_TRAINING_IMAGE_MIME_TYPES:
            rejected_names.append(filename)
            continue

        if guessed_ext and guessed_ext not in SUPPORTED_TRAINING_IMAGE_EXTENSIONS:
            rejected_names.append(filename)
            continue

        if len(file_bytes) > int(DEFAULT_LARAVEL_UPLOAD_MAX_FILE_BYTES):
            size_mb = len(file_bytes) / (1024 * 1024)
            limit_mb = int(DEFAULT_LARAVEL_UPLOAD_MAX_FILE_BYTES) / (1024 * 1024)
            raise ValueError(
                f"File '{filename}' is {size_mb:.1f} MB, above the Laravel upload limit of {limit_mb:.1f} MB. "
                "Compress or resize the image before uploading."
            )

        files.append((
            f"image_{idx}",
            filename,
            file_bytes,
            mime_type,
        ))

    if rejected_names:
        sample = ", ".join(rejected_names[:4])
        extra = f" (+{len(rejected_names) - 4} more)" if len(rejected_names) > 4 else ""
        raise ValueError(
            "Unsupported file type for training upload: "
            f"{sample}{extra}. Allowed types: JPG, JPEG, PNG, WEBP, BMP."
        )

    if not files:
        raise ValueError("No valid image files were provided")

    # Upload in smaller batches to avoid upstream 413 errors when many files are selected.
    max_batch_bytes = max(1, int(DEFAULT_LARAVEL_UPLOAD_BATCH_BYTES))
    batches: list[list[tuple[str, str, bytes, str]]] = []
    current: list[tuple[str, str, bytes, str]] = []
    current_bytes = 0
    for item in files:
        file_size = len(item[2])
        if current and (current_bytes + file_size) > max_batch_bytes:
            batches.append(current)
            current = []
            current_bytes = 0
        current.append(item)
        current_bytes += file_size
    if current:
        batches.append(current)

    uploaded_count_total = 0
    set_main_applied = False
    merged_images: list[Any] = []
    for idx, batch in enumerate(batches):
        apply_main = bool(set_main) and idx == 0
        uploaded_count, set_main_hit, images = _upload_with_split_retry(batch, apply_set_main=apply_main)
        uploaded_count_total += uploaded_count
        set_main_applied = bool(set_main_applied or set_main_hit)
        merged_images.extend(images)

    return {
        "animal_id": int(animal_id),
        "uploaded_count": int(uploaded_count_total),
        "set_main": bool(set_main_applied),
        "images": merged_images,
    }


def remote_gallery_set_main(
    animal_id: int,
    image_id: int | None = None,
    src: str | None = None,
) -> dict[str, Any]:
    body: dict[str, Any] = {}
    if image_id is not None:
        body["image_id"] = int(image_id)
    if src:
        body["src"] = str(src)
    if not body:
        raise ValueError("Provide image_id or src")

    payload = _laravel_request_json(
        method="POST",
        endpoint=f"animals/{int(animal_id)}/gallery/main",
        payload=body,
    )
    data = payload.get("data") or {}
    return {
        "animal_id": int(animal_id),
        "main_photo": data.get("main_photo"),
        "image": data.get("image"),
    }


def remote_gallery_delete(animal_id: int, image_id: int) -> dict[str, Any]:
    payload = _laravel_request_json(
        method="DELETE",
        endpoint=f"animals/{int(animal_id)}/gallery/{int(image_id)}",
        payload=None,
    )
    data = payload.get("data") or {}
    return {
        "animal_id": int(animal_id),
        "deleted_image_id": int(data.get("deleted_image_id") or int(image_id)),
        "deleted_src": data.get("deleted_src"),
        "main_photo": data.get("main_photo"),
        "remaining_count": int(data.get("remaining_count") or 0),
    }


def detect_animal_face_from_upload(file_storage) -> dict:
    """Save an uploaded file and run detection on it."""
    UPLOADS_DIR.mkdir(parents=True, exist_ok=True)
    from werkzeug.utils import secure_filename as _sf
    filename = _sf(file_storage.filename or "upload.jpg")
    # Add timestamp to avoid collisions
    ts = int(datetime.now(timezone.utc).timestamp() * 1000)
    dest = UPLOADS_DIR / f"detect_{ts}_{filename}"
    file_storage.save(str(dest))
    return detect_animal_face({"image_path": str(dest)})


def enroll_animal_from_upload(animal_id: int, files: list) -> dict:
    """Save uploaded files and enroll them for an animal."""
    animal_dir = UPLOADS_DIR / str(animal_id)
    animal_dir.mkdir(parents=True, exist_ok=True)
    from werkzeug.utils import secure_filename as _sf
    saved_paths = []
    for f in files:
        filename = _sf(f.filename or "upload.jpg")
        ts = int(datetime.now(timezone.utc).timestamp() * 1000)
        dest = animal_dir / f"enroll_{ts}_{filename}"
        f.save(str(dest))
        saved_paths.append(str(dest))
    if not saved_paths:
        raise ValueError("No valid files were uploaded.")
    return enroll_animal({"animal_id": animal_id, "images": saved_paths})

