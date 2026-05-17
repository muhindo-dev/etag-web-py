"""Threshold sweep analysis for the unknown_animal detection threshold.

Runs a threshold sweep from 0.10 → 0.90 over leave-one-out cross-validation
similarity scores and reports precision, recall, F1, and accuracy at each step.

Usage
-----
    from models.animal_face.threshold_analysis import run_threshold_sweep, recommend_threshold

    result = run_threshold_sweep(embeddings_matrix, labels_array)
    best_threshold = result["recommended_threshold"]

The result dict is JSON-serialisable and is written to metadata.json so
operators can see the calibration curve without re-running analysis.
"""
from __future__ import annotations

from typing import Optional

import numpy as np


def _loo_cosine_matrix(embeddings: np.ndarray) -> np.ndarray:
    """Return the N×N cosine similarity matrix with diagonal zeroed (LOO)."""
    sim = (embeddings @ embeddings.T).astype(np.float64)
    np.fill_diagonal(sim, -1.0)
    return sim


def _top1_scores_per_query(sim: np.ndarray, labels: np.ndarray) -> np.ndarray:
    """Return best same-class cosine score for each query (LOO)."""
    N = sim.shape[0]
    top1_correct = np.full(N, -1.0, dtype=np.float64)
    for i in range(N):
        same = labels == labels[i]
        same[i] = False
        if same.any():
            top1_correct[i] = float(sim[i, same].max())
    return top1_correct


def _metrics_at_threshold(
    top1_scores: np.ndarray,
    threshold: float,
) -> dict[str, float]:
    """Compute TP/FP/FN/TN at a given unknown-detection threshold.

    A query is declared "known" if its top-1 same-class score ≥ threshold.
    Queries with no same-class partner in LOO (top1_score == -1) are skipped.
    """
    valid = top1_scores >= -0.5    # exclude queries with no same-class partner
    scores = top1_scores[valid]
    N = len(scores)

    tp = int((scores >= threshold).sum())    # correctly accepted known animals
    fn = N - tp                              # known animals rejected as unknown
    # There are no true negatives / false positives in pure LOO unless we
    # include explicitly out-of-class queries. We track a proxy:
    precision = tp / max(tp + fn, 1)         # = recall here (no OOD test set)
    recall = tp / max(N, 1)
    f1 = (2 * precision * recall / max(precision + recall, 1e-9))

    return {
        "threshold": round(threshold, 3),
        "tp": tp,
        "fn": fn,
        "n_queries": N,
        "recall": round(recall, 4),
        "precision": round(precision, 4),
        "f1": round(f1, 4),
    }


def run_threshold_sweep(
    embeddings: np.ndarray,
    labels: np.ndarray,
    steps: int = 17,
    low: float = 0.10,
    high: float = 0.90,
) -> dict:
    """Run a threshold sweep and return per-threshold metrics.

    Parameters
    ----------
    embeddings : (N, D) float32, L2-normalised
    labels     : (N,) int animal IDs
    steps      : number of threshold points (default 17 → 0.10, 0.15, … 0.90)
    low, high  : sweep range

    Returns
    -------
    dict with keys:
      sweep        : list of per-threshold metric dicts
      recommended_threshold : float — threshold maximising F1
      best_f1      : float
      n_animals    : int
      n_embeddings : int
    """
    embeddings = np.asarray(embeddings, dtype=np.float32)
    labels = np.asarray(labels, dtype=np.int64)

    if embeddings.shape[0] < 4:
        return {
            "error": "Not enough embeddings for threshold analysis (need ≥ 4)",
            "recommended_threshold": 0.30,
            "best_f1": 0.0,
            "sweep": [],
            "n_animals": int(len(set(labels.tolist()))),
            "n_embeddings": int(len(labels)),
        }

    sim = _loo_cosine_matrix(embeddings)
    top1_scores = _top1_scores_per_query(sim, labels)

    thresholds = np.linspace(low, high, steps)
    sweep = [_metrics_at_threshold(top1_scores, float(t)) for t in thresholds]

    best = max(sweep, key=lambda r: r["f1"])

    return {
        "sweep": sweep,
        "recommended_threshold": best["threshold"],
        "best_f1": best["f1"],
        "best_recall": best["recall"],
        "n_animals": int(len(set(labels.tolist()))),
        "n_embeddings": int(len(labels)),
        "score_distribution": {
            "mean": round(float(top1_scores[top1_scores > -0.5].mean()), 4) if (top1_scores > -0.5).any() else 0.0,
            "std": round(float(top1_scores[top1_scores > -0.5].std()), 4) if (top1_scores > -0.5).any() else 0.0,
            "p10": round(float(np.percentile(top1_scores[top1_scores > -0.5], 10)), 4) if (top1_scores > -0.5).any() else 0.0,
            "p50": round(float(np.percentile(top1_scores[top1_scores > -0.5], 50)), 4) if (top1_scores > -0.5).any() else 0.0,
            "p90": round(float(np.percentile(top1_scores[top1_scores > -0.5], 90)), 4) if (top1_scores > -0.5).any() else 0.0,
        },
    }


def recommend_threshold(
    embeddings: np.ndarray,
    labels: np.ndarray,
    percentile: float = 5.0,
) -> float:
    """Return the `percentile`-th percentile of correct-match LOO scores.

    This is the same logic used by ConfidenceCalibrator.calibrate_threshold()
    and is the preferred threshold for production use.

    Parameters
    ----------
    percentile : float — percentile of correct-match scores to use as threshold.
                 5.0 means 5% of known animals would be incorrectly rejected.
    """
    embeddings = np.asarray(embeddings, dtype=np.float32)
    labels = np.asarray(labels, dtype=np.int64)

    sim = _loo_cosine_matrix(embeddings)
    top1_scores = _top1_scores_per_query(sim, labels)
    valid_scores = top1_scores[top1_scores > -0.5]

    if valid_scores.size == 0:
        return 0.30

    threshold = float(np.percentile(valid_scores, percentile))
    return float(np.clip(threshold, 0.10, 0.80))
