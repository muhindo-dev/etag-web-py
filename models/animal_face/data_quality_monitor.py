"""Data quality monitoring for the animal-face training pipeline.

Computes per-run quality metrics and logs them to MLflow via the
ExperimentTracker.  Also compares vs the previous run and alerts when
null-feature rate increases by more than the configured threshold.

Metrics logged
--------------
dq_pct_null_features       : fraction of images with zero-norm embeddings (pre-gate)
dq_pct_images_passed_gate  : fraction of images that passed the quality gate
dq_n_farms_with_data       : distinct animals (proxies for farms) that contributed images
dq_data_freshness_days     : days since the most recent image file was last modified
dq_avg_images_per_animal   : mean images per animal before the quality gate
dq_null_feature_delta      : change in pct_null_features vs previous run (+ = worse)
"""
from __future__ import annotations

import datetime
import logging
import os
from pathlib import Path
from typing import TYPE_CHECKING

import numpy as np

if TYPE_CHECKING:
    from models.animal_face.experiment_tracker import ExperimentTracker

logger = logging.getLogger(__name__)

# Alert threshold: if null-feature rate worsens by more than this fraction, log a warning
_NULL_FEATURE_ALERT_THRESHOLD = 0.10


def compute_and_log(
    tracker: "ExperimentTracker",
    paths_by_animal: dict[int, list[str]],
    embeddings: "np.ndarray",
    n_passed: int,
    total_images: int,
) -> dict:
    """Compute data-quality metrics and log them to the active tracker run.

    Parameters
    ----------
    tracker         : active ExperimentTracker (run must already be started)
    paths_by_animal : {animal_id: [image_path, ...]} before quality gate
    embeddings      : (N, D) float32 array of extracted embeddings (post-gate)
    n_passed        : images that passed the quality gate
    total_images    : total images before the quality gate

    Returns
    -------
    dict of computed metric values
    """
    metrics: dict[str, float] = {}

    # ── % null features (zero-norm rows in the embedding matrix) ─────────────
    if len(embeddings) > 0:
        norms = np.linalg.norm(embeddings, axis=1)
        n_null = int(np.sum(norms < 1e-6))
        pct_null = n_null / len(embeddings)
    else:
        pct_null = 1.0
    metrics["dq_pct_null_features"] = round(pct_null, 6)

    # ── % images passed quality gate ──────────────────────────────────────────
    pct_passed = (n_passed / total_images) if total_images > 0 else 0.0
    metrics["dq_pct_images_passed_gate"] = round(pct_passed, 6)

    # ── distinct animals with data ───────────────────────────────────────────
    metrics["dq_n_farms_with_data"] = float(len(paths_by_animal))

    # ── avg images per animal (before gate) ──────────────────────────────────
    counts = [len(v) for v in paths_by_animal.values()]
    avg_per_animal = float(np.mean(counts)) if counts else 0.0
    metrics["dq_avg_images_per_animal"] = round(avg_per_animal, 3)

    # ── data freshness: days since most recent image file was modified ────────
    freshness_days = _compute_freshness_days(paths_by_animal)
    metrics["dq_data_freshness_days"] = round(freshness_days, 2)

    # ── null-feature delta vs previous run ───────────────────────────────────
    prev_null = _get_previous_metric(tracker, "dq_pct_null_features")
    if prev_null is not None:
        delta = round(pct_null - prev_null, 6)
        metrics["dq_null_feature_delta"] = delta
        if delta > _NULL_FEATURE_ALERT_THRESHOLD:
            logger.warning(
                "DATA QUALITY ALERT: null-feature rate increased by %.1f%% "
                "(%.1f%% → %.1f%%). Check image pipeline for corruption.",
                delta * 100, prev_null * 100, pct_null * 100,
            )
    else:
        metrics["dq_null_feature_delta"] = 0.0

    # ── Log everything to the tracker ────────────────────────────────────────
    try:
        tracker.log_metrics(metrics)
    except Exception as exc:
        logger.debug("Data quality metric logging skipped: %s", exc)

    return metrics


# ── Helpers ───────────────────────────────────────────────────────────────────

def _compute_freshness_days(paths_by_animal: dict[int, list[str]]) -> float:
    """Return days since the most recently modified image file."""
    latest_mtime: float | None = None
    for paths in paths_by_animal.values():
        for p in paths:
            try:
                mtime = os.path.getmtime(p)
                if latest_mtime is None or mtime > latest_mtime:
                    latest_mtime = mtime
            except OSError:
                pass
    if latest_mtime is None:
        return 0.0
    now = datetime.datetime.now().timestamp()
    return (now - latest_mtime) / 86400.0


def _get_previous_metric(tracker: "ExperimentTracker", metric: str) -> float | None:
    """Return the most recent finished run's value for `metric`, or None."""
    try:
        runs = tracker.list_runs(n=50)
        for run in runs:
            if run.get("status") == "FINISHED" and metric in run.get("metrics", {}):
                return float(run["metrics"][metric])
    except Exception:
        pass
    return None
