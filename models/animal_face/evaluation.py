"""Model evaluation: top-k accuracy, AUROC, calibration quality, forgetting score.

Metrics
-------
top_1_accuracy   : fraction of LOO-CV queries where rank-1 == true animal
top_5_accuracy   : fraction of LOO-CV queries where true animal in top-5
mean_reciprocal_rank (MRR) : mean of 1/rank for each query
auroc            : area under ROC curve for unknown-detection (same vs diff)
per_animal_top1  : top-1 accuracy broken down by animal
forgetting_score : average drop in per-animal top-1 after a model update

All computed on the ORIGINAL (non-augmented) training images via
leave-one-out cross-validation (LOO-CV), which is appropriate for
small datasets where a dedicated held-out split would be wasteful.
"""
from __future__ import annotations

from dataclasses import dataclass, field
from typing import Optional

import numpy as np


@dataclass
class EvaluationMetrics:
    top1_accuracy: float
    top5_accuracy: float
    mean_reciprocal_rank: float
    auroc: float
    n_queries: int
    per_animal_top1: dict[int, float] = field(default_factory=dict)
    calibration_ece: float = 0.0   # expected calibration error (lower = better)
    details: dict = field(default_factory=dict)

    def to_dict(self) -> dict:
        return {
            "top1_accuracy": round(self.top1_accuracy, 4),
            "top5_accuracy": round(self.top5_accuracy, 4),
            "mean_reciprocal_rank": round(self.mean_reciprocal_rank, 4),
            "auroc": round(self.auroc, 4),
            "n_queries": self.n_queries,
            "calibration_ece": round(self.calibration_ece, 4),
            "per_animal_top1": {str(k): round(v, 4) for k, v in self.per_animal_top1.items()},
        }

    def summary_str(self) -> str:
        lines = [
            f"  Top-1 accuracy : {self.top1_accuracy:.1%}",
            f"  Top-5 accuracy : {self.top5_accuracy:.1%}",
            f"  MRR            : {self.mean_reciprocal_rank:.4f}",
            f"  AUROC (open-set): {self.auroc:.4f}",
            f"  ECE (calib.)   : {self.calibration_ece:.4f}",
            f"  Queries        : {self.n_queries}",
        ]
        for aid, acc in sorted(self.per_animal_top1.items()):
            lines.append(f"    animal {aid}: {acc:.1%}")
        return "\n".join(lines)


def leave_one_out_evaluate(
    embeddings: np.ndarray,
    labels: np.ndarray,
    image_paths: list[str],
    top_k: int = 5,
) -> tuple[EvaluationMetrics, np.ndarray, np.ndarray]:
    """Run leave-one-out cross-validation retrieval evaluation.

    For each image i, exclude i from the gallery and retrieve against
    all remaining images, then check if the correct animal is in top-k.

    Parameters
    ----------
    embeddings  : (N, D) float32 L2-normalised
    labels      : (N,) int animal_ids
    image_paths : (N,) list of image file paths
    top_k       : k for top-k accuracy

    Returns
    -------
    metrics         : EvaluationMetrics
    all_scores      : (N,) top-1 scores for all queries (used by calibrator)
    all_is_correct  : (N,) binary: 1 if rank-1 was correct animal
    """
    N = embeddings.shape[0]
    unique_animals = sorted(set(labels.tolist()))
    n_animals = len(unique_animals)

    top1_correct = 0
    top5_correct = 0
    reciprocal_ranks: list[float] = []
    per_animal_top1: dict[int, list[int]] = {a: [] for a in unique_animals}

    # For calibration: collect (score, is_same) pairs
    calib_scores: list[float] = []
    calib_labels: list[int] = []

    # For AUROC: same-animal vs different-animal top-1 scores
    same_scores: list[float] = []
    diff_scores: list[float] = []

    # All top-1 scores for threshold calibration
    all_top1_scores = np.zeros(N, dtype=np.float32)
    all_top1_correct = np.zeros(N, dtype=np.int32)

    sim_matrix = embeddings @ embeddings.T   # (N, N) — precompute

    for i in range(N):
        query_label = labels[i]
        scores = sim_matrix[i].copy()
        scores[i] = -1.0  # exclude self

        # Aggregate per animal (max pooling)
        animal_max: dict[int, float] = {}
        for aid in unique_animals:
            mask = labels == aid
            if aid == query_label:
                # Don't count self
                mask_copy = mask.copy()
                mask_copy[i] = False
                if not mask_copy.any():
                    continue
                animal_max[aid] = float(scores[mask_copy].max())
            else:
                if not mask.any():
                    continue
                animal_max[aid] = float(scores[mask].max())

        # Collect all (score, is_same) pairs for calibration
        for aid, sc in animal_max.items():
            calib_scores.append(sc)
            calib_labels.append(1 if aid == query_label else 0)
            if aid == query_label:
                same_scores.append(sc)
            else:
                diff_scores.append(sc)

        # Sort animals by score
        ranked = sorted(animal_max.items(), key=lambda x: x[1], reverse=True)
        top_k_aids = [aid for aid, _ in ranked[:top_k]]
        rank1_aid = ranked[0][0] if ranked else -1
        rank1_score = ranked[0][1] if ranked else 0.0

        all_top1_scores[i] = rank1_score
        all_top1_correct[i] = int(rank1_aid == query_label)

        # Find rank of true animal
        true_rank = None
        for r, (aid, _) in enumerate(ranked, start=1):
            if aid == query_label:
                true_rank = r
                break

        is_top1 = rank1_aid == query_label
        is_top5 = query_label in top_k_aids

        if is_top1:
            top1_correct += 1
        if is_top5:
            top5_correct += 1

        mrr_contrib = 1.0 / true_rank if true_rank else 0.0
        reciprocal_ranks.append(mrr_contrib)
        per_animal_top1[query_label].append(int(is_top1))

    # ── Aggregate metrics ─────────────────────────────────────────────────
    top1_acc = top1_correct / N
    top5_acc = top5_correct / N
    mrr = float(np.mean(reciprocal_ranks))

    per_animal_acc = {
        aid: float(np.mean(vals)) if vals else 0.0
        for aid, vals in per_animal_top1.items()
    }

    auroc = _compute_auroc(
        np.array(same_scores, dtype=np.float32),
        np.array(diff_scores, dtype=np.float32),
    )

    metrics = EvaluationMetrics(
        top1_accuracy=top1_acc,
        top5_accuracy=top5_acc,
        mean_reciprocal_rank=mrr,
        auroc=auroc,
        n_queries=N,
        per_animal_top1=per_animal_acc,
    )

    return metrics, all_top1_scores, all_top1_correct.astype(np.float32)


def compute_forgetting_score(
    old_metrics: EvaluationMetrics,
    new_metrics: EvaluationMetrics,
    animal_ids: Optional[list[int]] = None,
) -> float:
    """Compute the average per-animal top-1 accuracy drop after update.

    A forgetting score close to 0 means the model retained knowledge of
    previously-seen animals after the continual update.  Negative values
    indicate that old animals actually improved (backward transfer).

    Parameters
    ----------
    old_metrics : metrics before the update
    new_metrics : metrics after the update
    animal_ids  : restrict comparison to these animals (e.g., the "old" animals).
                  If None, compare all animals present in both metric sets.
    """
    old_pa = old_metrics.per_animal_top1
    new_pa = new_metrics.per_animal_top1

    if animal_ids is None:
        animal_ids = sorted(set(old_pa.keys()) & set(new_pa.keys()))

    drops: list[float] = []
    for aid in animal_ids:
        if aid in old_pa and aid in new_pa:
            drops.append(old_pa[aid] - new_pa[aid])

    return float(np.mean(drops)) if drops else 0.0


def compute_calibration_ece(
    scores: np.ndarray,
    is_correct: np.ndarray,
    n_bins: int = 10,
) -> float:
    """Expected Calibration Error (ECE).

    Lower ECE = better-calibrated model.
    ECE = Σ_b (|B_b| / N) * |accuracy(B_b) - confidence(B_b)|

    Parameters
    ----------
    scores     : (M,) calibrated probability estimates
    is_correct : (M,) binary ground truth (1 = correct, 0 = wrong)
    n_bins     : number of equal-width bins
    """
    scores = np.array(scores, dtype=np.float64)
    is_correct = np.array(is_correct, dtype=np.float64)
    N = len(scores)
    if N == 0:
        return 0.0

    bins = np.linspace(0.0, 1.0, n_bins + 1)
    ece = 0.0

    for lo, hi in zip(bins[:-1], bins[1:]):
        mask = (scores >= lo) & (scores < hi)
        if not mask.any():
            continue
        acc = float(is_correct[mask].mean())
        conf = float(scores[mask].mean())
        ece += (mask.sum() / N) * abs(acc - conf)

    return float(ece)


@dataclass
class HardNegativePair:
    """A pair of different-animal images with unexpectedly high cosine similarity."""
    anchor_animal_id: int
    negative_animal_id: int
    anchor_image_path: str
    negative_image_path: str
    similarity_score: float

    def to_dict(self) -> dict:
        return {
            "anchor_animal_id": self.anchor_animal_id,
            "negative_animal_id": self.negative_animal_id,
            "anchor_image_path": self.anchor_image_path,
            "negative_image_path": self.negative_image_path,
            "similarity_score": round(self.similarity_score, 4),
        }


def find_hard_negatives(
    embeddings: np.ndarray,
    labels: np.ndarray,
    image_paths: list[str],
    similarity_threshold: float = 0.60,
    max_per_anchor: int = 5,
) -> list["HardNegativePair"]:
    """Find cross-animal image pairs with cosine similarity above threshold.

    These are the hardest cases for the retrieval model — images of different
    animals that look more similar than the model's discrimination target.

    Parameters
    ----------
    embeddings           : (N, D) L2-normalised embeddings
    labels               : (N,) animal_id per image
    image_paths          : (N,) file path per image
    similarity_threshold : pairs with score >= this are "hard" (default: 0.60)
    max_per_anchor       : cap per anchor image to prevent one animal dominating output

    Returns
    -------
    List of HardNegativePair sorted descending by similarity_score
    """
    N = embeddings.shape[0]
    sim_matrix = embeddings @ embeddings.T   # (N, N) cosine similarity

    pairs: list[HardNegativePair] = []
    per_anchor_count: dict[int, int] = {}

    for i in range(N):
        anchor_aid = int(labels[i])
        if per_anchor_count.get(i, 0) >= max_per_anchor:
            continue
        for j in range(i + 1, N):
            neg_aid = int(labels[j])
            if neg_aid == anchor_aid:
                continue
            score = float(sim_matrix[i, j])
            if score >= similarity_threshold:
                if per_anchor_count.get(i, 0) < max_per_anchor:
                    pairs.append(HardNegativePair(
                        anchor_animal_id=anchor_aid,
                        negative_animal_id=neg_aid,
                        anchor_image_path=image_paths[i],
                        negative_image_path=image_paths[j],
                        similarity_score=score,
                    ))
                    per_anchor_count[i] = per_anchor_count.get(i, 0) + 1

    pairs.sort(key=lambda p: p.similarity_score, reverse=True)
    return pairs


def _compute_auroc(
    same_animal_scores: np.ndarray,
    diff_animal_scores: np.ndarray,
) -> float:
    """Non-parametric AUROC for open-set detection.

    same_animal_scores  : positive class (same animal — should score high)
    diff_animal_scores  : negative class (different animal — should score low)
    """
    if same_animal_scores.size == 0 or diff_animal_scores.size == 0:
        return 0.5

    # Wilcoxon-Mann-Whitney statistic = AUROC
    n_pos = same_animal_scores.size
    n_neg = diff_animal_scores.size

    all_scores = np.concatenate([same_animal_scores, diff_animal_scores])
    all_labels = np.concatenate([
        np.ones(n_pos, dtype=np.int32),
        np.zeros(n_neg, dtype=np.int32),
    ])

    sorted_idx = np.argsort(all_scores)[::-1]
    sorted_labels = all_labels[sorted_idx]

    tp = 0
    auc = 0.0
    total_pos = n_pos

    for label in sorted_labels:
        if label == 1:
            tp += 1
        else:
            auc += tp

    auc /= n_pos * n_neg
    return float(np.clip(auc, 0.0, 1.0))
