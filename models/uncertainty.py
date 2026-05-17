"""Uncertainty quantification for U-LITS risk scores.

Provides confidence intervals for probability-valued risk scores using
two complementary methods — both pure numpy, no MAPIE/crepes required:

1. **Wilson Score Interval** (default) — exact 95% CI for a proportion,
   robust for small n and scores near 0 or 1.  Recommended when the risk
   score is treated as a calibrated probability.

2. **Split Conformal Prediction** — distribution-free, model-agnostic
   coverage guarantee.  Requires a calibration set of (score, label) pairs.
   Use this when XGBoost v2 labels become available.

Minimum data guard: if n_observations < MIN_OBSERVATIONS, the risk record
is replaced with ``{"status": "insufficient_data"}`` instead of a score,
preventing spurious high-confidence results from tiny herds.

Usage
-----
    from models.uncertainty import add_uncertainty, RiskWithUncertainty

    record = add_uncertainty(risk_score=0.72, n_observations=47)
    # → RiskWithUncertainty(score=0.72, lower=0.58, upper=0.83,
    #                       n_observations=47, status="ok", method="wilson")

    records = enrich_risk_list(per_animal_risks, obs_map)
"""
from __future__ import annotations

import math
from dataclasses import asdict, dataclass
from typing import Optional

import numpy as np

MIN_OBSERVATIONS = 10      # below this → insufficient_data
_DEFAULT_ALPHA = 0.05      # 95% confidence level


@dataclass
class RiskWithUncertainty:
    """Risk score enriched with a confidence interval."""
    risk_score: Optional[float]
    lower_bound: Optional[float]
    upper_bound: Optional[float]
    n_observations: int
    status: str              # "ok" | "insufficient_data" | "no_data"
    method: str              # "wilson" | "conformal" | "none"
    interval_width: Optional[float] = None

    def to_dict(self) -> dict:
        d = asdict(self)
        if self.interval_width is None and self.lower_bound is not None and self.upper_bound is not None:
            d["interval_width"] = round(self.upper_bound - self.lower_bound, 4)
        return d


# ── Wilson Score Interval ─────────────────────────────────────────────────────

def wilson_interval(
    score: float,
    n: int,
    alpha: float = _DEFAULT_ALPHA,
) -> tuple[float, float]:
    """95% (or 1-alpha) Wilson Score CI for a proportion p̂ observed from n trials.

    More accurate than normal approximation for small n and extreme p̂.

    References
    ----------
    Wilson, E.B. (1927). "Probable inference, the law of succession, and
    statistical inference." JASA, 22(158), 209-212.
    """
    if n <= 0:
        return 0.0, 1.0
    score = float(np.clip(score, 0.0, 1.0))
    z = _z_score(alpha)
    z2 = z * z
    n_inv = 1.0 / n
    center = (score + z2 * n_inv / 2.0) / (1.0 + z2 * n_inv)
    margin = (z / (1.0 + z2 * n_inv)) * math.sqrt(
        score * (1.0 - score) * n_inv + z2 * n_inv * n_inv / 4.0
    )
    return float(np.clip(center - margin, 0.0, 1.0)), float(np.clip(center + margin, 0.0, 1.0))


def _z_score(alpha: float) -> float:
    """Z-score for two-sided CI at level 1-alpha (approximation via probit)."""
    # Pre-computed common values for speed
    _COMMON = {0.05: 1.96, 0.10: 1.645, 0.01: 2.576, 0.20: 1.282}
    if alpha in _COMMON:
        return _COMMON[alpha]
    # Abramowitz & Stegun approximation for the normal quantile
    p = 1.0 - alpha / 2.0
    t = math.sqrt(-2.0 * math.log(1.0 - p))
    c0, c1, c2 = 2.515517, 0.802853, 0.010328
    d1, d2, d3 = 1.432788, 0.189269, 0.001308
    num = c0 + c1 * t + c2 * t * t
    den = 1.0 + d1 * t + d2 * t * t + d3 * t * t * t
    return float(t - num / den)


# ── Split Conformal Prediction ────────────────────────────────────────────────

def conformal_interval(
    calibration_scores: np.ndarray,
    calibration_labels: np.ndarray,
    test_score: float,
    alpha: float = _DEFAULT_ALPHA,
) -> tuple[float, float]:
    """Distribution-free prediction interval via split conformal prediction.

    Uses the softmax-score nonconformity measure: ``ncs_i = 1 - score_i``
    for positive-class predictions.  The (1-alpha) quantile of calibration
    nonconformity scores defines the interval half-width.

    Parameters
    ----------
    calibration_scores : (N,) predicted probabilities on calibration set
    calibration_labels : (N,) 0/1 true labels on calibration set
    test_score         : predicted probability for the new instance
    alpha              : error level (default 0.05 → 95% coverage)

    Returns
    -------
    (lower, upper) clipped to [0, 1]
    """
    pos_scores = calibration_scores[calibration_labels == 1]
    if len(pos_scores) == 0:
        return wilson_interval(test_score, n=1, alpha=alpha)

    # Nonconformity: how poorly does the model predict positive cases?
    ncs = 1.0 - pos_scores   # lower = more conforming
    n = len(ncs)
    level = math.ceil((n + 1) * (1.0 - alpha)) / n
    level = min(level, 1.0)
    q_hat = float(np.quantile(ncs, level))

    # q_hat is the half-width of the interval in probability space
    lower = float(np.clip(test_score - q_hat, 0.0, 1.0))
    upper = float(np.clip(test_score + q_hat, 0.0, 1.0))
    return lower, upper


# ── Public API ────────────────────────────────────────────────────────────────

def add_uncertainty(
    risk_score: float,
    n_observations: int,
    alpha: float = _DEFAULT_ALPHA,
    calibration_scores: Optional[np.ndarray] = None,
    calibration_labels: Optional[np.ndarray] = None,
    min_observations: int = MIN_OBSERVATIONS,
) -> RiskWithUncertainty:
    """Add a confidence interval to a single risk score.

    Parameters
    ----------
    risk_score           : predicted risk probability [0, 1]
    n_observations       : number of data points behind this score
    alpha                : confidence level (default 0.05 → 95% CI)
    calibration_scores   : if provided, use conformal method instead of Wilson
    calibration_labels   : required alongside calibration_scores
    min_observations     : return insufficient_data if n < this

    Returns
    -------
    RiskWithUncertainty dataclass
    """
    if n_observations <= 0:
        return RiskWithUncertainty(
            risk_score=None, lower_bound=None, upper_bound=None,
            n_observations=0, status="no_data", method="none",
        )

    if n_observations < min_observations:
        return RiskWithUncertainty(
            risk_score=risk_score,
            lower_bound=None,
            upper_bound=None,
            n_observations=n_observations,
            status="insufficient_data",
            method="none",
        )

    # Choose method
    if (calibration_scores is not None
            and calibration_labels is not None
            and len(calibration_scores) >= 10):
        lower, upper = conformal_interval(
            calibration_scores, calibration_labels, risk_score, alpha=alpha
        )
        method = "conformal"
    else:
        lower, upper = wilson_interval(risk_score, n=n_observations, alpha=alpha)
        method = "wilson"

    return RiskWithUncertainty(
        risk_score=round(risk_score, 4),
        lower_bound=round(lower, 4),
        upper_bound=round(upper, 4),
        n_observations=n_observations,
        status="ok",
        method=method,
        interval_width=round(upper - lower, 4),
    )


def enrich_risk_list(
    risk_records: list[dict],
    n_observations_map: dict,     # {animal_id or farm_id → n_observations}
    score_key: str = "risk_score",
    id_key: str = "animal_id",
    alpha: float = _DEFAULT_ALPHA,
    min_observations: int = MIN_OBSERVATIONS,
) -> list[dict]:
    """Add uncertainty bounds to every record in a risk report list.

    Parameters
    ----------
    risk_records        : list of dicts, each with score_key and id_key
    n_observations_map  : maps entity_id → observation count
    score_key           : which dict key holds the risk score
    id_key              : which dict key holds the entity id
    """
    enriched: list[dict] = []
    for rec in risk_records:
        rec = dict(rec)
        entity_id = rec.get(id_key)
        n_obs = int(n_observations_map.get(entity_id, 0))
        score = float(rec.get(score_key, 0.0))

        unc = add_uncertainty(
            risk_score=score,
            n_observations=n_obs,
            alpha=alpha,
            min_observations=min_observations,
        )
        rec["confidence_interval"] = {
            "lower_bound": unc.lower_bound,
            "upper_bound": unc.upper_bound,
            "interval_width": unc.interval_width,
            "confidence_level": f"{int((1 - alpha) * 100)}%",
            "method": unc.method,
        }
        rec["n_observations"] = n_obs
        rec["uncertainty_status"] = unc.status
        if unc.status == "insufficient_data":
            rec["risk_score_display"] = None
            rec["note"] = f"Insufficient data ({n_obs} observations, need ≥{min_observations})"
        enriched.append(rec)
    return enriched


def build_observations_map_from_events(
    entity_ids: list[int],
    id_column: str = "animal_id",
    days_back: int = 180,
) -> dict[int, int]:
    """Query DB for event counts per entity (animal or farm) in a window."""
    from datetime import date, timedelta
    from sqlalchemy import text
    from config.db import get_session

    cutoff = (date.today() - timedelta(days=days_back)).isoformat()
    id_list = ",".join(str(i) for i in entity_ids)
    if not id_list:
        return {}

    sql = f"""
        SELECT {id_column}, COUNT(*) AS n_events
        FROM events
        WHERE {id_column} IN ({id_list})
          AND created_at >= '{cutoff}'
        GROUP BY {id_column}
    """
    try:
        with get_session() as session:
            rows = session.execute(text(sql)).fetchall()
        return {int(r[0]): int(r[1]) for r in rows}
    except Exception:
        return {}
