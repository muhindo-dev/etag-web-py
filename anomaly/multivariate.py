"""Multivariate anomaly detection — HBOS, COPOD, stumpy matrix profile.

Three complementary detectors with a unified interface:

1. **HBOS** (Histogram-based Outlier Score, pyod) — fast, non-parametric,
   handles high-dimensional data. Best for detecting marginal outliers across
   multiple features simultaneously. Falls back to LocalOutlierFactor if pyod missing.

2. **COPOD** (Copula-based Outlier Detection, pyod) — captures multivariate
   dependence structure; ideal for correlated farm signals (milk + treatment +
   weight). Falls back to EllipticEnvelope if pyod missing.

3. **Matrix Profile** (stumpy.stump) — converts the milk time series into a
   similarity profile; anomalous subsequences have a high matrix-profile value
   (no similar neighbors). Quantitatively separates recurring motifs (normal
   weekly cycles) from isolated anomalous windows. Falls back to z-score if
   stumpy missing.

Ensemble: a point flagged by ≥ 2 detectors is elevated to 'high' severity.
"""

from __future__ import annotations

import json
import logging
from dataclasses import asdict, dataclass
from datetime import date, datetime, timezone, timedelta
from pathlib import Path
from typing import Any

import numpy as np
import pandas as pd
from sklearn.preprocessing import StandardScaler
from sqlalchemy import text

from config.db import get_session
from config.settings import get_output_path
from anomaly.detector import AnomalySignal
from anomaly.isolation_forest_detector import _fetch_farm_daily_features, _anchor_date

logger = logging.getLogger(__name__)

OUTPUT_DIR = get_output_path("anomalies")

_HBOS_CONTAMINATION   = 0.05
_COPOD_CONTAMINATION  = 0.05
_MP_ANOMALY_QUANTILE  = 0.95     # top 5% of matrix profile → anomalous
_ENSEMBLE_MIN_VOTES   = 2        # flags from ≥ N detectors → high severity


# ── Availability checks ───────────────────────────────────────────────────────

def _pyod_available() -> bool:
    try:
        import pyod  # noqa
        return True
    except ImportError:
        return False


def _stumpy_available() -> bool:
    try:
        import stumpy  # noqa
        return True
    except ImportError:
        return False


# ── Feature matrix builder ────────────────────────────────────────────────────

_FEATURE_COLS = [
    "daily_milk", "treatment_count", "batch_treatment_count",
    "event_count", "milk_z", "treatment_burst_3d",
    "milk_drop_7d", "event_acceleration",
]


def _build_feature_matrix(df: pd.DataFrame) -> tuple[np.ndarray, list[str]]:
    """Return (X_scaled, feature_cols) for the full dataset."""
    available = [c for c in _FEATURE_COLS if c in df.columns]
    X = df[available].fillna(0).values
    scaler = StandardScaler()
    return scaler.fit_transform(X), available


# ── HBOS detector ─────────────────────────────────────────────────────────────

def _run_hbos(X: np.ndarray, contamination: float) -> np.ndarray:
    """Return anomaly scores (higher = more anomalous). Shape (N,)."""
    if _pyod_available():
        from pyod.models.hbos import HBOS
        m = HBOS(contamination=contamination)
        m.fit(X)
        return m.decision_scores_  # positive, higher = anomalous
    else:
        # Fallback: LocalOutlierFactor (inverted score so higher = anomalous)
        from sklearn.neighbors import LocalOutlierFactor
        m = LocalOutlierFactor(contamination=contamination, novelty=False)
        m.fit(X)
        return -m.negative_outlier_factor_


def _hbos_flag(X: np.ndarray, contamination: float) -> np.ndarray:
    """Return binary flag array (1 = anomalous)."""
    scores = _run_hbos(X, contamination)
    threshold = np.quantile(scores, 1.0 - contamination)
    return (scores >= threshold).astype(int), scores


# ── COPOD detector ────────────────────────────────────────────────────────────

def _run_copod(X: np.ndarray, contamination: float) -> tuple[np.ndarray, np.ndarray]:
    """Return (flags, scores)."""
    if _pyod_available():
        from pyod.models.copod import COPOD
        m = COPOD(contamination=contamination)
        m.fit(X)
        scores = m.decision_scores_
    else:
        # Fallback: EllipticEnvelope (Mahalanobis distance-based)
        try:
            from sklearn.covariance import EllipticEnvelope
            m = EllipticEnvelope(contamination=contamination, random_state=42)
            m.fit(X)
            scores = -m.score_samples(X)
        except Exception:
            from sklearn.svm import OneClassSVM
            m = OneClassSVM(nu=contamination)
            m.fit(X)
            scores = -m.score_samples(X)

    threshold = np.quantile(scores, 1.0 - contamination)
    flags = (scores >= threshold).astype(int)
    return flags, scores


# ── Matrix Profile (stumpy) ───────────────────────────────────────────────────

_MP_WINDOW_SIZE = 7   # 7-day subsequence window (matches weekly milk cycle)


def _run_matrix_profile(
    milk_series: pd.Series,
) -> tuple[np.ndarray, np.ndarray]:
    """Compute matrix profile on the daily milk series.

    Returns (mp_scores, is_anomaly) aligned to milk_series index.
    Subsequences with MP value > 95th percentile are anomalous.
    mp_scores is NaN for the last (window-1) points (no valid MP value).
    """
    y = milk_series.fillna(0).values.astype(np.float64)
    n = len(y)

    if _stumpy_available() and n >= _MP_WINDOW_SIZE * 2:
        import stumpy
        import warnings
        with warnings.catch_warnings():
            warnings.simplefilter("ignore")
            mp = stumpy.stump(y, m=_MP_WINDOW_SIZE)
        mp_vals = mp[:, 0].astype(float)  # matrix profile distances
        # Pad tail with NaN (no MP value for last window-1 points)
        full_mp = np.full(n, np.nan)
        full_mp[:len(mp_vals)] = mp_vals
    else:
        # Fallback: z-score magnitude as proxy for subsequence anomaly score
        rolling_mean = pd.Series(y).rolling(_MP_WINDOW_SIZE, min_periods=3).mean().values
        rolling_std  = pd.Series(y).rolling(_MP_WINDOW_SIZE, min_periods=3).std().values
        with np.errstate(divide="ignore", invalid="ignore"):
            full_mp = np.where(rolling_std > 0, np.abs(y - rolling_mean) / rolling_std, 0.0)

    # Threshold at 95th percentile (ignore NaN)
    valid = full_mp[~np.isnan(full_mp)]
    threshold = float(np.quantile(valid, _MP_ANOMALY_QUANTILE)) if len(valid) > 0 else float("inf")
    is_anomaly = np.where(np.isnan(full_mp), 0, (full_mp >= threshold).astype(int))

    return full_mp, is_anomaly


# ── Ensemble ──────────────────────────────────────────────────────────────────

@dataclass
class MultivariateResult:
    generated_at: str
    days_analyzed: int
    farms_processed: int
    pyod_available: bool
    stumpy_available: bool
    detectors_run: list[str]
    signals: list[AnomalySignal]
    top_anomalies: list[dict[str, Any]]
    summary: dict[str, Any]


def run_multivariate_detection(
    days_back: int = 180,
    top_n: int = 50,
) -> MultivariateResult:
    """Run HBOS + COPOD + Matrix Profile ensemble; combine into AnomalySignal list."""
    logger.info("Fetching farm daily features...")
    df = _fetch_farm_daily_features(days_back)

    if df.empty or len(df) < 20:
        return MultivariateResult(
            generated_at=datetime.now(timezone.utc).isoformat(),
            days_analyzed=days_back,
            farms_processed=0,
            pyod_available=_pyod_available(),
            stumpy_available=_stumpy_available(),
            detectors_run=[],
            signals=[], top_anomalies=[],
            summary={"total_anomalies": 0},
        )

    X, feature_cols = _build_feature_matrix(df)
    logger.info(
        "Feature matrix: %d rows × %d features | pyod=%s, stumpy=%s",
        X.shape[0], X.shape[1],
        "yes" if _pyod_available() else "no(LOF fallback)",
        "yes" if _stumpy_available() else "no(zscore fallback)",
    )

    # ── HBOS / LOF ──────────────────────────────────────────────────────────
    hbos_flags, hbos_scores = _hbos_flag(X, _HBOS_CONTAMINATION)
    df["hbos_score"] = hbos_scores
    df["hbos_flag"]  = hbos_flags

    # ── COPOD / EllipticEnvelope ─────────────────────────────────────────────
    copod_flags, copod_scores = _run_copod(X, _COPOD_CONTAMINATION)
    df["copod_score"] = copod_scores
    df["copod_flag"]  = copod_flags

    # ── Matrix Profile (per farm, on milk series) ────────────────────────────
    mp_scores_all  = np.full(len(df), np.nan)
    mp_flags_all   = np.zeros(len(df), dtype=int)

    for farm_id, grp in df.groupby("farm_id"):
        idx = grp.index
        mp_scores, mp_flags = _run_matrix_profile(grp["daily_milk"])
        mp_scores_all[idx]  = mp_scores
        mp_flags_all[idx]   = mp_flags

    df["mp_score"] = mp_scores_all
    df["mp_flag"]  = mp_flags_all

    # ── Ensemble vote ────────────────────────────────────────────────────────
    df["vote_count"] = df["hbos_flag"] + df["copod_flag"] + df["mp_flag"]
    df["is_ensemble_anomaly"] = (df["vote_count"] >= 1).astype(int)

    # Normalise scores to [0,1] for a combined anomaly score
    def _norm(s: pd.Series) -> pd.Series:
        lo, hi = s.min(), s.max()
        return (s - lo) / (hi - lo) if hi > lo else pd.Series(np.zeros(len(s)), index=s.index)

    df["combined_score"] = (
        _norm(df["hbos_score"]) +
        _norm(df["copod_score"]) +
        _norm(df["mp_score"].fillna(0))
    ) / 3.0

    # Build signals
    signals: list[AnomalySignal] = []
    anomaly_df = df[df["is_ensemble_anomaly"] == 1].sort_values("combined_score", ascending=False)
    p90 = float(df["combined_score"].quantile(0.90))
    p75 = float(df["combined_score"].quantile(0.75))

    for _, row in anomaly_df.iterrows():
        votes = int(row["vote_count"])
        score = float(row["combined_score"])

        if votes >= _ENSEMBLE_MIN_VOTES:
            severity = "high"
        elif score >= p90:
            severity = "high"
        elif score >= p75:
            severity = "medium"
        else:
            severity = "low"

        detectors_flagged = []
        if row["hbos_flag"]:  detectors_flagged.append("HBOS")
        if row["copod_flag"]: detectors_flagged.append("COPOD")
        if row["mp_flag"]:    detectors_flagged.append("MatrixProfile")

        reason = (
            f"Flagged by {'+'.join(detectors_flagged)} "
            f"(votes={votes}, combined_score={score:.3f})"
        )
        signals.append(AnomalySignal(
            entity_id=int(row["farm_id"]),
            entity_type="farm",
            anomaly_type="multivariate_ensemble",
            severity=severity,
            metric_value=round(score, 4),
            expected_range=(0.0, round(float(df["combined_score"].quantile(0.75)), 4)),
            detection_method="hbos+copod+matrix_profile",
            reason=reason,
            recommended_action=(
                "Immediate investigation required — multiple detectors agree"
                if severity == "high" else "Monitor for 72 hours"
            ),
            detected_on=row["event_date"].strftime("%Y-%m-%d"),
        ))

    top_anomalies = [
        {
            "farm_id":        int(r["farm_id"]),
            "event_date":     r["event_date"].strftime("%Y-%m-%d"),
            "combined_score": round(float(r["combined_score"]), 4),
            "vote_count":     int(r["vote_count"]),
            "hbos_score":     round(float(r["hbos_score"]), 4),
            "copod_score":    round(float(r["copod_score"]), 4),
            "mp_score":       round(float(r["mp_score"]), 4) if not np.isnan(r["mp_score"]) else None,
            "detectors":      [d for d in ["HBOS", "COPOD", "MatrixProfile"]
                               if r[d.lower().replace("matrixprofile", "mp") + "_flag"]],
        }
        for _, r in anomaly_df.head(top_n).iterrows()
    ]

    severity_counts = {"high": 0, "medium": 0, "low": 0}
    for s in signals:
        severity_counts[s.severity] = severity_counts.get(s.severity, 0) + 1

    farms_processed = int(df["farm_id"].nunique())
    logger.info(
        "Farms: %d, anomalies: %d (high=%d, medium=%d, low=%d)",
        farms_processed, len(signals),
        severity_counts["high"], severity_counts["medium"], severity_counts["low"],
    )

    detectors_run = [
        "HBOS" if _pyod_available() else "LOF",
        "COPOD" if _pyod_available() else "EllipticEnvelope",
        "MatrixProfile" if _stumpy_available() else "ZScore",
    ]

    return MultivariateResult(
        generated_at=datetime.now(timezone.utc).isoformat(),
        days_analyzed=days_back,
        farms_processed=farms_processed,
        pyod_available=_pyod_available(),
        stumpy_available=_stumpy_available(),
        detectors_run=detectors_run,
        signals=signals,
        top_anomalies=top_anomalies,
        summary={
            "total_anomalies": len(signals),
            **severity_counts,
            "multi_detector_anomalies": int((df["vote_count"] >= _ENSEMBLE_MIN_VOTES).sum()),
        },
    )


def save_multivariate_result(result: MultivariateResult) -> Path:
    OUTPUT_DIR.mkdir(parents=True, exist_ok=True)
    run_ts = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ")
    out = OUTPUT_DIR / f"multivariate_anomaly_{run_ts}.json"
    payload = asdict(result)
    payload["signals"] = [asdict(s) for s in result.signals]
    out.write_text(json.dumps(payload, indent=2, default=str))
    return out


if __name__ == "__main__":
    print("Running multivariate anomaly detection (HBOS + COPOD + Matrix Profile)...")
    result = run_multivariate_detection(days_back=180)
    path   = save_multivariate_result(result)
    print(f"\nResult:")
    print(f"  Detectors run  : {result.detectors_run}")
    print(f"  Farms processed: {result.farms_processed}")
    print(f"  Anomalies      : {result.summary}")
    if result.top_anomalies:
        t = result.top_anomalies[0]
        print(f"  Top anomaly    : farm={t['farm_id']} {t['event_date']} "
              f"score={t['combined_score']} detectors={t['detectors']}")
    print(f"  Saved: {path}")
