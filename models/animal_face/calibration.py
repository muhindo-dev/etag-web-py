"""Confidence calibration using Platt scaling (Logistic Regression).

Purpose
-------
Raw cosine similarity scores from the retrieval step are not
probabilities.  Platt scaling fits a 1-D logistic regression on
validation (score, is_correct) pairs from leave-one-out CV, mapping
raw scores → calibrated probabilities.

Unknown-threshold calibration
------------------------------
The threshold below which a match is declared "unknown_animal" is
set at the `unknown_percentile`-th percentile of the distribution of
TOP-1 scores for CORRECT queries in the LOO-CV set.  A query whose
best score is below this threshold is likely a novel animal not seen
during training.

Torch upgrade note
------------------
This module is backbone-agnostic — calibration input/output are
plain numpy arrays regardless of whether torch or numpy features
are used upstream.
"""
from __future__ import annotations

import pickle
from pathlib import Path
from typing import Optional

import numpy as np
from sklearn.linear_model import LogisticRegression
from sklearn.preprocessing import label_binarize


class ConfidenceCalibrator:
    """Platt-scale calibrator: raw cosine score → calibrated probability.

    Fitting
    -------
    Call `fit(scores, is_correct)` with arrays of raw cosine scores
    and binary correctness labels (1 = correct animal, 0 = wrong).

    These are typically derived from the LOO-CV evaluation pass:
    for every (query_image, retrieved_animal) pair, record
      - score  = cosine similarity
      - label  = int(retrieved_animal == query_animal)

    Threshold
    ---------
    `unknown_threshold` is computed separately via `calibrate_threshold()`.
    """

    def __init__(self, unknown_percentile: float = 5.0) -> None:
        self.unknown_percentile = unknown_percentile
        self._lr: Optional[LogisticRegression] = None
        self.unknown_threshold: float = 0.30   # default; overwritten after fit
        self.is_fitted: bool = False

    # ── Fitting ───────────────────────────────────────────────────────────

    def fit(
        self,
        scores: np.ndarray,
        is_correct: np.ndarray,
        correct_top1_scores: Optional[np.ndarray] = None,
    ) -> "ConfidenceCalibrator":
        """Fit Platt scaling logistic regression.

        Parameters
        ----------
        scores              : (M,) float array of raw cosine scores
        is_correct          : (M,) binary int array (1=correct, 0=wrong)
        correct_top1_scores : (K,) scores for correct-class top-1 retrievals
                              used to calibrate the unknown threshold.
                              If None, computed from scores[is_correct==1].
        """
        scores = np.array(scores, dtype=np.float64).reshape(-1, 1)
        is_correct = np.array(is_correct, dtype=int)

        # Need at least one positive and one negative example
        if is_correct.sum() < 1 or (1 - is_correct).sum() < 1:
            # Fallback: trivial calibrator that returns 0.5 always
            self._lr = None
            self.is_fitted = True
            self.unknown_threshold = 0.30
            return self

        lr = LogisticRegression(
            solver="lbfgs",
            max_iter=1000,
            class_weight="balanced",
            random_state=42,
        )
        lr.fit(scores, is_correct)
        self._lr = lr

        # Calibrate unknown threshold
        if correct_top1_scores is None:
            correct_top1_scores = scores[is_correct == 1, 0]
        self.calibrate_threshold(correct_top1_scores)

        self.is_fitted = True
        return self

    def calibrate_threshold(self, correct_top1_scores: np.ndarray) -> float:
        """Set unknown_threshold to the `unknown_percentile` percentile of
        correct top-1 score distribution.

        A query scoring below this is treated as "unknown_animal".
        """
        scores = np.array(correct_top1_scores, dtype=np.float64)
        if scores.size == 0:
            self.unknown_threshold = 0.30
            return self.unknown_threshold

        threshold = float(np.percentile(scores, self.unknown_percentile))
        # Clamp to a sensible range
        self.unknown_threshold = float(np.clip(threshold, 0.10, 0.80))
        return self.unknown_threshold

    # ── Inference ─────────────────────────────────────────────────────────

    def transform(self, scores: np.ndarray) -> np.ndarray:
        """Map raw cosine scores → calibrated probabilities.

        Parameters
        ----------
        scores : (M,) float array of raw cosine scores

        Returns
        -------
        probabilities : (M,) float array in [0, 1]
        """
        if not self.is_fitted:
            raise RuntimeError("Calibrator is not fitted. Call fit() first.")

        scores = np.array(scores, dtype=np.float64).reshape(-1, 1)

        if self._lr is None:
            # Fallback: sigmoid of raw score (crude but functional)
            return (1.0 / (1.0 + np.exp(-scores))).ravel()

        return self._lr.predict_proba(scores)[:, 1]

    def transform_single(self, score: float) -> float:
        return float(self.transform(np.array([score]))[0])

    # ── Persist ───────────────────────────────────────────────────────────

    def save(self, path: str | Path) -> None:
        Path(path).parent.mkdir(parents=True, exist_ok=True)
        state = {
            "lr": self._lr,
            "unknown_threshold": self.unknown_threshold,
            "unknown_percentile": self.unknown_percentile,
            "is_fitted": self.is_fitted,
        }
        with open(path, "wb") as f:
            pickle.dump(state, f, protocol=pickle.HIGHEST_PROTOCOL)

    def load(self, path: str | Path) -> "ConfidenceCalibrator":
        with open(path, "rb") as f:
            state = pickle.load(f)
        self._lr = state["lr"]
        self.unknown_threshold = state["unknown_threshold"]
        self.unknown_percentile = state.get("unknown_percentile", 5.0)
        self.is_fitted = state["is_fitted"]
        return self

    @classmethod
    def from_file(cls, path: str | Path) -> "ConfidenceCalibrator":
        c = cls.__new__(cls)
        c._lr = None
        c.unknown_threshold = 0.30
        c.unknown_percentile = 5.0
        c.is_fitted = False
        return c.load(path)

    def __repr__(self) -> str:
        return (
            f"ConfidenceCalibrator(fitted={self.is_fitted}, "
            f"threshold={self.unknown_threshold:.3f})"
        )
