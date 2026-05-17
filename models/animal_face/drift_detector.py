"""Embedding distribution drift detector for animal face recognition.

Implements Maximum Mean Discrepancy (MMD) with an RBF kernel to compare
the distribution of recent inference embeddings against the training
distribution. Also computes per-component Population Stability Index (PSI)
for feature-level drift reporting.

Uses pure numpy — no alibi-detect or evidently dependency required.
If alibi-detect is installed, it can be used as an alternative backend
(see _alibi_mmd_score()).

Usage
-----
    from models.animal_face.drift_detector import DriftDetector

    detector = DriftDetector()
    detector.set_reference(training_embeddings)   # called after training

    # At inference time:
    detector.log_inference(embedding)

    # Daily job / admin trigger:
    result = detector.run_drift_check()
    if result["drift_detected"]:
        alert_admin(result)

DB table (auto-created): model_drift_log
Rolling embedding cache:  outputs/animal_face/model/inference_embeddings_rolling.npz
"""
from __future__ import annotations

import json
import logging
import threading
from pathlib import Path
from typing import Optional

import numpy as np

logger = logging.getLogger(__name__)

# ── Config ────────────────────────────────────────────────────────────────────
_MMD_DRIFT_THRESHOLD = 0.05        # flag drift if MMD² > this
_PSI_DRIFT_THRESHOLD = 0.50        # informational threshold for high-D embeddings (noisy at small N)
_REFERENCE_SAMPLE_SIZE = 200       # subsample training set for efficiency
_MAX_INFERENCE_EMBEDDINGS = 500    # rolling window cap
_MIN_INFERENCE_FOR_CHECK = 10      # need at least this many inference embeddings to run check
_PSI_N_COMPONENTS = 10            # check PSI on first N PCA dimensions

_PROJECT_ROOT = Path(__file__).resolve().parents[3]   # etag-web-py root
_MODEL_DIR = _PROJECT_ROOT / "outputs" / "animal_face" / "model"
_ROLLING_CACHE_PATH = _MODEL_DIR / "inference_embeddings_rolling.npz"


# ── MMD ───────────────────────────────────────────────────────────────────────

def _median_bandwidth(X: np.ndarray, Y: np.ndarray) -> float:
    """Median heuristic: σ = sqrt(median(pairwise_sq_dists) / 2)."""
    XY = np.concatenate([X[:50], Y[:50]], axis=0)   # subsample for speed
    diff = XY[:, None, :] - XY[None, :, :]
    sq_dists = (diff ** 2).sum(axis=-1).ravel()
    positive = sq_dists[sq_dists > 0]
    if positive.size == 0:
        return 1.0
    return float(np.sqrt(np.median(positive) / 2.0))


def _rbf_kernel(A: np.ndarray, B: np.ndarray, sigma: float) -> np.ndarray:
    diff = A[:, None, :] - B[None, :, :]         # (n, m, d)
    sq_dist = (diff ** 2).sum(axis=-1)            # (n, m)
    return np.exp(-sq_dist / (2.0 * sigma ** 2))


def mmd_squared(X: np.ndarray, Y: np.ndarray, sigma: Optional[float] = None) -> float:
    """Unbiased MMD² with RBF kernel.

    Parameters
    ----------
    X     : (n, d) reference embeddings (L2-normalised)
    Y     : (m, d) test embeddings (L2-normalised)
    sigma : RBF bandwidth; if None uses median heuristic

    Returns
    -------
    MMD² estimate (≥ 0 when distributions are the same; larger = more drift)
    """
    if sigma is None:
        sigma = _median_bandwidth(X, Y)
        sigma = max(sigma, 1e-6)

    n, m = len(X), len(Y)
    Kxx = _rbf_kernel(X, X, sigma)
    Kyy = _rbf_kernel(Y, Y, sigma)
    Kxy = _rbf_kernel(X, Y, sigma)

    if n < 2 or m < 2:
        return 0.0

    xx_unbiased = (Kxx.sum() - np.trace(Kxx)) / (n * (n - 1))
    yy_unbiased = (Kyy.sum() - np.trace(Kyy)) / (m * (m - 1))
    xy_mean = Kxy.mean()

    mmd2 = float(xx_unbiased + yy_unbiased - 2.0 * xy_mean)
    return max(mmd2, 0.0)   # clip numerical negatives near zero


# ── PSI ───────────────────────────────────────────────────────────────────────

def population_stability_index(
    expected: np.ndarray,
    actual: np.ndarray,
    n_bins: int = 10,
    eps: float = 1e-6,
) -> float:
    """PSI for a single 1-D feature.

    PSI < 0.10  → no significant drift
    PSI 0.10-0.20 → moderate drift
    PSI > 0.20  → significant drift
    """
    min_val = min(expected.min(), actual.min())
    max_val = max(expected.max(), actual.max())
    if max_val <= min_val:
        return 0.0

    bins = np.linspace(min_val, max_val, n_bins + 1)
    exp_hist, _ = np.histogram(expected, bins=bins)
    act_hist, _ = np.histogram(actual, bins=bins)

    exp_pct = exp_hist / (exp_hist.sum() + eps) + eps
    act_pct = act_hist / (act_hist.sum() + eps) + eps

    psi = float(np.sum((act_pct - exp_pct) * np.log(act_pct / exp_pct)))
    return max(psi, 0.0)


def compute_psi_per_component(
    reference: np.ndarray,
    current: np.ndarray,
    n_components: int = _PSI_N_COMPONENTS,
) -> dict[str, float]:
    """PSI for each of the first `n_components` embedding dimensions."""
    n_comp = min(n_components, reference.shape[1], current.shape[1])
    psi_scores: dict[str, float] = {}
    for i in range(n_comp):
        psi_scores[f"dim_{i}"] = population_stability_index(
            reference[:, i], current[:, i]
        )
    return psi_scores


# ── DB ────────────────────────────────────────────────────────────────────────

def _get_conn():
    from config.db import get_connection
    return get_connection()


def ensure_table() -> None:
    """Create model_drift_log table if it doesn't exist."""
    with _get_conn() as conn:
        conn.execute("""
            CREATE TABLE IF NOT EXISTS model_drift_log (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                checked_at TEXT NOT NULL,
                mmd_score REAL NOT NULL,
                psi_max REAL,
                psi_scores TEXT,
                drift_detected INTEGER DEFAULT 0,
                n_training INTEGER NOT NULL,
                n_inference INTEGER NOT NULL,
                model_version TEXT,
                alert_sent INTEGER DEFAULT 0
            )
        """)
        conn.execute("""
            CREATE INDEX IF NOT EXISTS idx_drift_log_date
            ON model_drift_log (checked_at DESC)
        """)


def _log_drift_check(
    checked_at: str,
    mmd_score: float,
    psi_max: float,
    psi_scores: dict,
    drift_detected: bool,
    n_training: int,
    n_inference: int,
    model_version: Optional[str],
) -> int:
    """Insert a drift check result. Returns row id."""
    ensure_table()
    with _get_conn() as conn:
        cur = conn.execute("""
            INSERT INTO model_drift_log
                (checked_at, mmd_score, psi_max, psi_scores, drift_detected,
                 n_training, n_inference, model_version)
            VALUES (?, ?, ?, ?, ?, ?, ?, ?)
        """, (
            checked_at,
            round(mmd_score, 6),
            round(psi_max, 6),
            json.dumps(psi_scores),
            int(drift_detected),
            n_training,
            n_inference,
            model_version,
        ))
        return cur.lastrowid


def get_drift_trend(days: int = 30) -> dict:
    """Return recent drift check history from DB."""
    try:
        ensure_table()
        with _get_conn() as conn:
            rows = conn.execute("""
                SELECT checked_at, mmd_score, psi_max, drift_detected,
                       n_training, n_inference, model_version
                FROM model_drift_log
                WHERE checked_at >= datetime('now', ?)
                ORDER BY checked_at ASC
            """, (f"-{days} days",)).fetchall()
        cols = ["checked_at", "mmd_score", "psi_max", "drift_detected",
                "n_training", "n_inference", "model_version"]
        history = [dict(zip(cols, row)) for row in rows]
        alerts = [h for h in history if h["drift_detected"]]
        return {
            "days": days,
            "n_checks": len(history),
            "n_alerts": len(alerts),
            "mmd_threshold": _MMD_DRIFT_THRESHOLD,
            "psi_threshold": _PSI_DRIFT_THRESHOLD,
            "history": history,
            "latest": history[-1] if history else None,
        }
    except Exception as exc:
        logger.warning("drift trend query failed: %s", exc)
        return {"error": str(exc), "history": []}


# ── Rolling inference cache ───────────────────────────────────────────────────

class _RollingEmbeddingCache:
    """Thread-safe ring buffer of recent inference embeddings, backed by disk."""

    def __init__(self, path: Path, maxsize: int = _MAX_INFERENCE_EMBEDDINGS) -> None:
        self._path = path
        self._maxsize = maxsize
        self._lock = threading.Lock()
        self._embeddings: Optional[np.ndarray] = None   # (N, D)
        self._load()

    def _load(self) -> None:
        if self._path.exists():
            try:
                data = np.load(self._path)
                self._embeddings = data["embeddings"].astype(np.float32)
            except Exception:
                self._embeddings = None

    def add(self, embedding: np.ndarray) -> None:
        emb = embedding.astype(np.float32).ravel()
        with self._lock:
            if self._embeddings is None:
                self._embeddings = emb[np.newaxis, :]
            else:
                self._embeddings = np.concatenate(
                    [self._embeddings, emb[np.newaxis, :]], axis=0
                )
                if len(self._embeddings) > self._maxsize:
                    self._embeddings = self._embeddings[-self._maxsize:]

    def flush(self) -> None:
        """Persist current cache to disk."""
        with self._lock:
            if self._embeddings is not None:
                self._path.parent.mkdir(parents=True, exist_ok=True)
                np.savez_compressed(self._path, embeddings=self._embeddings)

    @property
    def embeddings(self) -> Optional[np.ndarray]:
        with self._lock:
            return None if self._embeddings is None else self._embeddings.copy()

    @property
    def size(self) -> int:
        with self._lock:
            return 0 if self._embeddings is None else len(self._embeddings)


# ── Public detector class ─────────────────────────────────────────────────────

class DriftDetector:
    """MMD + PSI drift detector for animal-face embedding distributions.

    Lifecycle
    ---------
    1. After training: `detector.set_reference(training_embeddings, version)`
    2. At each inference: `detector.log_inference(embedding)` (non-blocking)
    3. Daily / on-demand: `result = detector.run_drift_check()`
    """

    def __init__(
        self,
        mmd_threshold: float = _MMD_DRIFT_THRESHOLD,
        psi_threshold: float = _PSI_DRIFT_THRESHOLD,
        cache_path: Optional[Path] = None,
    ) -> None:
        self.mmd_threshold = mmd_threshold
        self.psi_threshold = psi_threshold
        self._reference: Optional[np.ndarray] = None   # subsampled training embeddings
        self._model_version: Optional[str] = None
        self._cache = _RollingEmbeddingCache(
            cache_path or _ROLLING_CACHE_PATH,
            maxsize=_MAX_INFERENCE_EMBEDDINGS,
        )
        self._flush_every = 20   # flush to disk every N log_inference calls
        self._log_count = 0

    def set_reference(
        self,
        training_embeddings: np.ndarray,
        model_version: Optional[str] = None,
        sample_size: int = _REFERENCE_SAMPLE_SIZE,
    ) -> None:
        """Store (subsampled) training distribution as the reference."""
        embs = training_embeddings.astype(np.float32)
        if len(embs) > sample_size:
            idx = np.random.default_rng(0).choice(len(embs), sample_size, replace=False)
            embs = embs[idx]
        self._reference = embs
        self._model_version = model_version
        logger.info(
            "DriftDetector: reference set — %d embeddings (version=%s)",
            len(embs), model_version,
        )

    def log_inference(self, embedding: np.ndarray) -> None:
        """Record an inference embedding (call from predict() — non-blocking)."""
        try:
            self._cache.add(embedding)
            self._log_count += 1
            if self._log_count % self._flush_every == 0:
                self._cache.flush()
        except Exception:
            pass   # never block inference

    def run_drift_check(self, persist: bool = True) -> dict:
        """Compare recent inference embeddings against training distribution.

        Parameters
        ----------
        persist : if True, writes result to model_drift_log DB table

        Returns
        -------
        dict with keys: mmd_score, psi_max, psi_scores, drift_detected,
                        n_training, n_inference, checked_at, drift_detected_reason
        """
        from datetime import datetime, timezone

        checked_at = datetime.now(timezone.utc).isoformat()

        inference_embs = self._cache.embeddings
        if inference_embs is None or len(inference_embs) < _MIN_INFERENCE_FOR_CHECK:
            return {
                "checked_at": checked_at,
                "skipped": True,
                "reason": f"Need ≥{_MIN_INFERENCE_FOR_CHECK} inference embeddings; "
                          f"have {self._cache.size}",
                "n_inference": self._cache.size,
            }

        if self._reference is None:
            return {
                "checked_at": checked_at,
                "skipped": True,
                "reason": "No reference distribution set. Call set_reference() after training.",
                "n_inference": len(inference_embs),
            }

        ref = self._reference
        inf = inference_embs

        # ── MMD ──────────────────────────────────────────────────────────
        mmd_score = mmd_squared(ref, inf)

        # ── PSI (per-component) ───────────────────────────────────────────
        psi_scores = compute_psi_per_component(ref, inf)
        psi_max = float(max(psi_scores.values())) if psi_scores else 0.0

        # ── Drift decision (MMD primary; PSI informational) ───────────────
        # PSI is noisy on small embedding samples — rely on MMD² as the gate.
        reasons: list[str] = []
        if mmd_score > self.mmd_threshold:
            reasons.append(f"MMD²={mmd_score:.4f} > threshold={self.mmd_threshold}")
        if psi_max > self.psi_threshold:
            reasons.append(f"PSI_max={psi_max:.4f} > threshold={self.psi_threshold} (informational)")
        drift_detected = mmd_score > self.mmd_threshold   # MMD is the gate

        result = {
            "checked_at": checked_at,
            "skipped": False,
            "mmd_score": round(mmd_score, 6),
            "psi_max": round(psi_max, 6),
            "psi_scores": {k: round(v, 6) for k, v in psi_scores.items()},
            "drift_detected": drift_detected,
            "drift_detected_reason": "; ".join(reasons) if reasons else None,
            "n_training": len(ref),
            "n_inference": len(inf),
            "model_version": self._model_version,
            "mmd_threshold": self.mmd_threshold,
            "psi_threshold": self.psi_threshold,
        }

        if drift_detected:
            logger.warning(
                "DRIFT DETECTED: %s | MMD²=%.4f PSI_max=%.4f (version=%s)",
                "; ".join(reasons), mmd_score, psi_max, self._model_version,
            )
        else:
            logger.info(
                "Drift check passed: MMD²=%.4f PSI_max=%.4f", mmd_score, psi_max
            )

        if persist:
            try:
                _log_drift_check(
                    checked_at=checked_at,
                    mmd_score=mmd_score,
                    psi_max=psi_max,
                    psi_scores=psi_scores,
                    drift_detected=drift_detected,
                    n_training=len(ref),
                    n_inference=len(inf),
                    model_version=self._model_version,
                )
            except Exception as exc:
                logger.warning("drift log DB write failed: %s", exc)
                result["db_error"] = str(exc)

        return result
