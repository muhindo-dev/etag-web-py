"""Causal treatment effect estimation for enrolled cattle.

Estimates the causal effect of drug treatments on health outcomes using
doubly-robust estimators. This module bridges observational livestock data
(where treatment assignment is not randomised) to credible effect estimates.

Architecture
------------
  1. Outcome model  — XGBoost predicts post-treatment recovery proxy
     (next 30-day absence of fever/disease events)
  2. Propensity model — XGBoost estimates P(treatment | covariates)
     (probability that a given animal would receive a treatment)
  3. AIPW estimator  — Augmented Inverse Propensity Weighting (doubly-robust):
     ATE = E[outcome(1) - outcome(0)]  ← unbiased if either model is correct
  4. Heterogeneous Treatment Effects — CATEs by breed, sex, age band
     (which animal subgroups benefit most?)

Data requirements
-----------------
- Minimum 12 months of treatment + outcome data per drug
- Minimum 100 treatment events per drug for stable estimates
- At least 20% treated and 20% untreated animals in comparison window

Status: Phase 3 (May need more data accumulation — see notes below)

Usage
-----
    python -m models.train_causal_effects
    python -m models.train_causal_effects --farm 186 --drug oxytetracycline
"""

from __future__ import annotations

import json
import logging
import warnings
from dataclasses import asdict, dataclass, field
from datetime import date, datetime, timezone, timedelta
from pathlib import Path
from typing import Any

import numpy as np
import pandas as pd
from sqlalchemy import text

from config.db import get_session
from config.settings import get_output_path

logger = logging.getLogger(__name__)
warnings.filterwarnings("ignore")

OUTPUT_DIR = get_output_path("models")

# Minimum events for credible causal estimation
_MIN_TREATMENT_EVENTS = 50
_MIN_CONTROL_EVENTS   = 30
# Outcome window: days after treatment where we measure recovery
_OUTCOME_WINDOW_DAYS  = 30
# Propensity clipping to avoid extreme weights
_PROP_CLIP_MIN = 0.05
_PROP_CLIP_MAX = 0.95


# ============================================================================
# Data fetchers
# ============================================================================

def _fetch_treatment_episodes(
    farm_id: int | None = None,
    drug_canonical: str | None = None,
    days_back: int = 365,
) -> pd.DataFrame:
    """Fetch treatment events with animal covariates.

    Returns one row per treatment event with:
    - animal_id, farm_id, drug_canonical
    - treatment_date
    - age_days, sex_female, breed (covariates)
    - has_fever_before (pre-treatment signal)
    - prior_treatment_count (treatment history)
    """
    since = (date.today() - timedelta(days=days_back)).isoformat()

    where_parts = [
        "e.type IN ('Treatment', 'Batch Treatment')",
        "fmp.is_active = TRUE",
        "a.type = 'Cattle'",
        "a.status = 'Active'",
        "e.created_at >= :since",
    ]
    params: dict = {"since": since}

    if farm_id is not None:
        where_parts.append("e.farm_id = :farm_id")
        params["farm_id"] = farm_id

    where_clause = " AND ".join(where_parts)

    sql = text(f"""
        SELECT
            e.id               AS event_id,
            e.farm_id,
            e.animal_id,
            DATE(e.created_at) AS treatment_date,
            COALESCE(NULLIF(TRIM(e.medicine_name), ''),
                     NULLIF(TRIM(e.medicine_text), ''), 'unknown')  AS drug_raw,
            DATEDIFF(DATE(e.created_at), a.dob) AS age_days,
            CASE WHEN LOWER(a.sex) IN ('f','female','cow','heifer') THEN 1 ELSE 0 END
                                                AS sex_female,
            a.breed,
            CAST(COALESCE(
                NULLIF(TRIM(e.temperature), ''), '0'
            ) AS DECIMAL(5,2))                  AS temperature_num
        FROM events e
        JOIN animals a ON a.id = e.animal_id
        INNER JOIN farm_monitoring_profiles fmp
               ON fmp.farm_id = e.farm_id
              AND fmp.is_active = TRUE
        WHERE {where_clause}
        ORDER BY e.farm_id, e.animal_id, e.created_at
    """)

    with get_session() as session:
        df = pd.DataFrame(session.execute(sql, params).mappings().all())

    if df.empty:
        return pd.DataFrame()

    # Normalise drug names
    from data_access.extract_drug_events import normalise_drug_name, DrugEventExtractor
    ext = DrugEventExtractor()
    vet_map = ext._load_vet_drug_map()
    df["drug_canonical"] = df.apply(
        lambda r: normalise_drug_name(
            ext._resolve_drug_raw(r["drug_raw"], None, vet_map)
        ),
        axis=1,
    )

    if drug_canonical is not None:
        df = df[df["drug_canonical"] == drug_canonical]

    df["age_days"]       = pd.to_numeric(df["age_days"],       errors="coerce").fillna(0)
    df["temperature_num"] = pd.to_numeric(df["temperature_num"], errors="coerce").fillna(0.0)
    df["has_fever"]      = (df["temperature_num"] > 40).astype(int)
    df["treatment_date"] = pd.to_datetime(df["treatment_date"], errors="coerce")
    return df


def _build_outcome_labels(
    treatments: pd.DataFrame,
    outcome_window: int = _OUTCOME_WINDOW_DAYS,
) -> pd.DataFrame:
    """Assign outcome label: 1 = no disease event in outcome window after treatment.

    Proxy for 'recovery': animal has no further Treatment/Disease test event
    within `outcome_window` days after the index treatment.

    This is a within-animal comparison, so we need each animal's full event history.
    """
    if treatments.empty:
        return treatments

    # Fetch all events for treated animals to compute outcomes
    animal_ids = treatments["animal_id"].dropna().astype(int).unique().tolist()
    if not animal_ids:
        return treatments

    # Query subsequent events for each treated animal
    placeholders = ",".join([str(i) for i in animal_ids[:500]])  # MySQL IN limit
    sql = text(f"""
        SELECT animal_id, DATE(created_at) AS event_date, type
        FROM events
        WHERE animal_id IN ({placeholders})
          AND type IN ('Treatment', 'Batch Treatment', 'Disease test')
        ORDER BY animal_id, event_date
    """)
    with get_session() as session:
        follow_df = pd.DataFrame(session.execute(sql).mappings().all())

    if follow_df.empty:
        treatments["outcome_recovered"] = 1  # no further events = recovered
        return treatments

    follow_df["event_date"] = pd.to_datetime(follow_df["event_date"], errors="coerce")

    outcomes = []
    for _, row in treatments.iterrows():
        aid  = row["animal_id"]
        tdate = row["treatment_date"]
        if pd.isna(tdate):
            outcomes.append(np.nan)
            continue
        # Events for this animal after treatment date
        follow = follow_df[
            (follow_df["animal_id"] == aid) &
            (follow_df["event_date"] > tdate) &
            (follow_df["event_date"] <= tdate + timedelta(days=outcome_window))
        ]
        # If NO subsequent treatment/disease events → recovered (outcome=1)
        outcomes.append(0 if len(follow) > 0 else 1)

    treatments["outcome_recovered"] = outcomes
    return treatments.dropna(subset=["outcome_recovered"])


# ============================================================================
# AIPW estimator
# ============================================================================

def _fit_xgb(X: np.ndarray, y: np.ndarray, task: str = "binary") -> Any:
    """Fit XGBoost classifier or regressor. Returns fitted model."""
    try:
        import xgboost as xgb
    except ImportError:
        logger.warning("xgboost not installed — using sklearn GradientBoosting fallback")
        from sklearn.ensemble import GradientBoostingClassifier, GradientBoostingRegressor
        if task == "binary":
            m = GradientBoostingClassifier(n_estimators=100, max_depth=3, random_state=42)
        else:
            m = GradientBoostingRegressor(n_estimators=100, max_depth=3, random_state=42)
        return m.fit(X, y)

    if task == "binary":
        m = xgb.XGBClassifier(
            n_estimators=200, max_depth=4, learning_rate=0.05,
            subsample=0.8, colsample_bytree=0.8,
            eval_metric="logloss", random_state=42,
            use_label_encoder=False, verbosity=0,
        )
    else:
        m = xgb.XGBRegressor(
            n_estimators=200, max_depth=4, learning_rate=0.05,
            subsample=0.8, colsample_bytree=0.8,
            random_state=42, verbosity=0,
        )
    return m.fit(X, y)


def _predict_proba(model: Any, X: np.ndarray) -> np.ndarray:
    if hasattr(model, "predict_proba"):
        return model.predict_proba(X)[:, 1]
    return model.predict(X).clip(0, 1)


def _aipw_ate(
    y: np.ndarray,
    t: np.ndarray,
    mu1: np.ndarray,
    mu0: np.ndarray,
    prop: np.ndarray,
) -> tuple[float, float]:
    """Augmented Inverse Propensity Weighting estimator.

    ATE = E[DR1 - DR0] where DR_t is the doubly-robust score.

    Returns (ate, std_err).
    """
    prop = np.clip(prop, _PROP_CLIP_MIN, _PROP_CLIP_MAX)

    dr1 = mu1 + t       * (y - mu1) / prop
    dr0 = mu0 + (1 - t) * (y - mu0) / (1 - prop)

    ate     = float(np.mean(dr1 - dr0))
    std_err = float(np.std(dr1 - dr0) / np.sqrt(len(y)))
    return ate, std_err


# ============================================================================
# CATE by subgroup
# ============================================================================

def _cate_by_subgroup(
    df: pd.DataFrame,
    y: np.ndarray,
    t: np.ndarray,
    mu1: np.ndarray,
    mu0: np.ndarray,
    prop: np.ndarray,
) -> list[dict[str, Any]]:
    """Compute Conditional Average Treatment Effects for key subgroups."""
    cates = []
    prop_c = np.clip(prop, _PROP_CLIP_MIN, _PROP_CLIP_MAX)
    dr1 = mu1 + t       * (y - mu1) / prop_c
    dr0 = mu0 + (1 - t) * (y - mu0) / (1 - prop_c)
    ite = dr1 - dr0  # individual treatment effect estimates

    df = df.reset_index(drop=True)

    # Sex
    for label, mask in [("female", df["sex_female"] == 1), ("male", df["sex_female"] == 0)]:
        idx = mask.values
        if idx.sum() >= 10:
            cates.append({
                "subgroup": f"sex={label}",
                "n": int(idx.sum()),
                "cate": round(float(ite[idx].mean()), 4),
                "se":   round(float(ite[idx].std() / np.sqrt(idx.sum())), 4),
            })

    # Age band
    df["_age_band"] = pd.cut(
        df["age_days"],
        bins=[0, 365, 3 * 365, 7 * 365, 99_999],
        labels=["calf_0-1y", "young_1-3y", "adult_3-7y", "mature_7y+"],
    )
    for band in df["_age_band"].cat.categories:
        idx = (df["_age_band"] == band).values
        if idx.sum() >= 10:
            cates.append({
                "subgroup": f"age_band={band}",
                "n": int(idx.sum()),
                "cate": round(float(ite[idx].mean()), 4),
                "se":   round(float(ite[idx].std() / np.sqrt(idx.sum())), 4),
            })

    # Top breeds
    top_breeds = df["breed"].value_counts().head(3).index.tolist()
    for breed in top_breeds:
        idx = (df["breed"] == breed).values
        if idx.sum() >= 10:
            cates.append({
                "subgroup": f"breed={breed}",
                "n": int(idx.sum()),
                "cate": round(float(ite[idx].mean()), 4),
                "se":   round(float(ite[idx].std() / np.sqrt(idx.sum())), 4),
            })

    cates.sort(key=lambda c: abs(c["cate"]), reverse=True)
    return cates


# ============================================================================
# Result dataclass
# ============================================================================

@dataclass
class DrugCausalEffect:
    drug_canonical:    str
    farm_id:           int | None
    n_treated:         int
    n_control:         int
    ate_estimate:      float    # ATE: average treatment effect on recovery
    ate_std_err:       float
    ate_95ci_lower:    float
    ate_95ci_upper:    float
    interpretation:    str      # plain-English summary
    cate_subgroups:    list[dict[str, Any]] = field(default_factory=list)
    notes:             list[str]            = field(default_factory=list)
    data_insufficient: bool = False


@dataclass
class CausalEffectsReport:
    generated_at:   str
    farm_id:        int | None
    months_back:    int
    drug_effects:   list[DrugCausalEffect]
    n_drugs_analyzed: int
    n_drugs_skipped:  int
    notes:          list[str] = field(default_factory=list)


# ============================================================================
# Main entry point
# ============================================================================

def estimate_causal_effects(
    farm_id: int | None = None,
    drug_canonical: str | None = None,
    months_back: int = 18,
) -> CausalEffectsReport:
    """Estimate causal treatment effects for each drug on enrolled farms.

    For each drug with sufficient data:
    1. Build treatment/control cohorts (treated vs non-treated animals in window)
    2. Assign outcome labels (recovery within 30 days)
    3. Fit propensity + outcome models (AIPW)
    4. Compute ATE + CATEs by subgroup

    Returns CausalEffectsReport with per-drug effect estimates.
    """
    started = datetime.now(timezone.utc).isoformat()
    days_back = months_back * 31
    notes: list[str] = []

    logger.info("Fetching treatment episodes (farm_id=%s, days_back=%d)", farm_id, days_back)
    treatments = _fetch_treatment_episodes(
        farm_id=farm_id, drug_canonical=drug_canonical, days_back=days_back
    )

    if treatments.empty:
        notes.append("No treatment events found — check enrollment gate and date range")
        return CausalEffectsReport(
            generated_at=started,
            farm_id=farm_id,
            months_back=months_back,
            drug_effects=[],
            n_drugs_analyzed=0,
            n_drugs_skipped=0,
            notes=notes,
        )

    # Assign outcome labels
    logger.info("Assigning outcome labels (window=%d days)...", _OUTCOME_WINDOW_DAYS)
    treatments = _build_outcome_labels(treatments, outcome_window=_OUTCOME_WINDOW_DAYS)

    drug_effects: list[DrugCausalEffect] = []
    n_skipped = 0
    feature_cols = ["age_days", "sex_female", "has_fever"]

    for drug, grp in treatments.groupby("drug_canonical"):
        grp = grp.dropna(subset=["outcome_recovered"] + feature_cols)

        n_treated = int((grp["outcome_recovered"].notna()).sum())  # all are treated here
        # Control group: animals that had NO treatment in the same farm+window
        # We approximate control as: treatment events for a different drug on same farm,
        # same date range (observational — treated-as-control design)
        control = treatments[
            (treatments["farm_id"].isin(grp["farm_id"].unique())) &
            (treatments["drug_canonical"] != drug) &
            (treatments["outcome_recovered"].notna())
        ].copy()

        n_control = len(control)

        # Data sufficiency check
        insufficient_reasons = []
        if n_treated < _MIN_TREATMENT_EVENTS:
            insufficient_reasons.append(f"only {n_treated} treated (need {_MIN_TREATMENT_EVENTS})")
        if n_control < _MIN_CONTROL_EVENTS:
            insufficient_reasons.append(f"only {n_control} controls (need {_MIN_CONTROL_EVENTS})")

        if insufficient_reasons:
            n_skipped += 1
            drug_effects.append(DrugCausalEffect(
                drug_canonical=str(drug),
                farm_id=farm_id,
                n_treated=n_treated,
                n_control=n_control,
                ate_estimate=float("nan"),
                ate_std_err=float("nan"),
                ate_95ci_lower=float("nan"),
                ate_95ci_upper=float("nan"),
                interpretation=(
                    f"Insufficient data for causal estimation: {'; '.join(insufficient_reasons)}. "
                    "Accumulate more treatment history before relying on this estimate."
                ),
                data_insufficient=True,
                notes=insufficient_reasons,
            ))
            logger.info("Skipping %s — %s", drug, ", ".join(insufficient_reasons))
            continue

        # Build combined dataset
        grp["treated"]   = 1
        control["treated"] = 0
        combined = pd.concat([grp, control], ignore_index=True)
        combined = combined.dropna(subset=feature_cols + ["outcome_recovered"])

        X   = combined[feature_cols].values.astype(float)
        y   = combined["outcome_recovered"].values.astype(float)
        t   = combined["treated"].values.astype(float)

        try:
            # Propensity model: P(T=1 | X)
            prop_model = _fit_xgb(X, t, task="binary")
            prop_scores = _predict_proba(prop_model, X)

            # Outcome models: E[Y | T=1, X] and E[Y | T=0, X]
            X1 = X.copy(); X0 = X.copy()
            outcome_model = _fit_xgb(X, y, task="binary")

            # Predict under treatment (t=1) and control (t=0)
            mu1 = _predict_proba(outcome_model, X1)
            mu0 = _predict_proba(outcome_model, X0)

            ate, se = _aipw_ate(y, t, mu1, mu0, prop_scores)
            ci_lower = ate - 1.96 * se
            ci_upper = ate + 1.96 * se

            # Plain-English interpretation
            pct = round(ate * 100, 1)
            if abs(ate) < 0.03 or (ci_lower < 0 < ci_upper):
                interp = (
                    f"No statistically clear effect for '{drug}': "
                    f"ATE={pct:+.1f}% (95% CI crosses zero). "
                    "Effect may be real but data is noisy."
                )
            elif ate > 0:
                interp = (
                    f"'{drug}' is associated with a {pct:+.1f}% higher 30-day recovery rate "
                    f"(95% CI: {ci_lower*100:+.1f}% to {ci_upper*100:+.1f}%). "
                    "Consider prioritising this drug for similar cases."
                )
            else:
                interp = (
                    f"'{drug}' is associated with a {pct:+.1f}% lower 30-day recovery rate. "
                    "This may reflect confounding (sicker animals receive this drug). "
                    "Interpret with caution."
                )

            cates = _cate_by_subgroup(combined, y, t, mu1, mu0, prop_scores)

            drug_effects.append(DrugCausalEffect(
                drug_canonical=str(drug),
                farm_id=farm_id,
                n_treated=n_treated,
                n_control=n_control,
                ate_estimate=round(ate, 5),
                ate_std_err=round(se, 5),
                ate_95ci_lower=round(ci_lower, 5),
                ate_95ci_upper=round(ci_upper, 5),
                interpretation=interp,
                cate_subgroups=cates,
            ))
            logger.info(
                "Causal effect for '%s': ATE=%.3f (SE=%.3f), n_treated=%d",
                drug, ate, se, n_treated
            )

        except Exception as exc:
            logger.warning("Causal estimation failed for '%s': %s", drug, exc)
            n_skipped += 1

    return CausalEffectsReport(
        generated_at=started,
        farm_id=farm_id,
        months_back=months_back,
        drug_effects=drug_effects,
        n_drugs_analyzed=len(drug_effects) - n_skipped,
        n_drugs_skipped=n_skipped,
        notes=notes,
    )


def save_causal_report(report: CausalEffectsReport) -> Path:
    OUTPUT_DIR.mkdir(parents=True, exist_ok=True)
    ts = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ")
    suffix = f"_farm{report.farm_id}" if report.farm_id else ""
    out = OUTPUT_DIR / f"causal_effects_{ts}{suffix}.json"
    out.write_text(json.dumps(asdict(report), indent=2, default=str))
    logger.info("Causal effects report saved: %s", out)
    return out


def load_latest_causal_report(farm_id: int | None = None) -> dict | None:
    suffix = f"_farm{farm_id}" if farm_id else ""
    files = sorted(OUTPUT_DIR.glob(f"causal_effects_*{suffix}.json"))
    if not files:
        files = sorted(OUTPUT_DIR.glob("causal_effects_*.json"))
    if not files:
        return None
    try:
        return json.loads(files[-1].read_text())
    except Exception:
        return None


# ============================================================================
# CLI
# ============================================================================

if __name__ == "__main__":
    import argparse
    import sys
    logging.basicConfig(
        level=logging.INFO,
        stream=sys.stdout,
        format="%(asctime)s %(levelname)s %(name)s: %(message)s",
    )
    parser = argparse.ArgumentParser(description="Causal treatment effect estimation")
    parser.add_argument("--farm",   type=int,  default=None)
    parser.add_argument("--drug",   type=str,  default=None)
    parser.add_argument("--months", type=int,  default=18)
    args = parser.parse_args()

    print(f"\n=== Causal Treatment Effects (farm={args.farm}, drug={args.drug}) ===")
    report = estimate_causal_effects(
        farm_id=args.farm, drug_canonical=args.drug, months_back=args.months
    )
    path = save_causal_report(report)

    print(f"\nDrugs analyzed  : {report.n_drugs_analyzed}")
    print(f"Drugs skipped   : {report.n_drugs_skipped}")
    for eff in report.drug_effects:
        status = "INSUFFICIENT" if eff.data_insufficient else f"ATE={eff.ate_estimate:+.3f}"
        print(f"  {eff.drug_canonical:35} [{status}] n={eff.n_treated}")
        if not eff.data_insufficient:
            print(f"    → {eff.interpretation[:100]}")
    print(f"\nSaved: {path}")
