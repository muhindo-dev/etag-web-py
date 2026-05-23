"""Mortality & survival analysis for enrolled cattle.

Uses three complementary models:
  1. Kaplan-Meier (lifelines) — non-parametric survival curves per breed cohort
  2. Cox Proportional Hazards (lifelines) — covariate hazard ratios
  3. Random Survival Forest (scikit-survival) — non-parametric, handles interactions

Survival dataset construction
------------------------------
Event = 1 (died) from archived_animals where last_event = 'Mortality' AND type = 'Cattle'
Event = 0 (censored) from animals where status = 'Active' AND type = 'Cattle'
Duration = days from dob to death or observation date

Both sources are enrollment-gated (farm_monitoring_profiles.is_active = TRUE).

Falls back gracefully when lifelines or scikit-survival are not installed.

Usage
-----
    python -m models.train_survival_model
    python -m models.train_survival_model --farm 186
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


# ============================================================================
# Data classes
# ============================================================================

@dataclass
class BreedSurvivalCurve:
    breed: str
    n_animals: int
    n_events: int
    median_survival_days: float | None
    survival_at_365d: float | None    # P(alive at 1 year)
    survival_at_730d: float | None    # P(alive at 2 years)
    survival_at_1825d: float | None   # P(alive at 5 years)


@dataclass
class CoxCovariate:
    feature: str
    hazard_ratio: float
    ci_lower: float
    ci_upper: float
    p_value: float
    interpretation: str


@dataclass
class SurvivalReport:
    generated_at: str
    farm_id: int | None
    model_version: str
    n_animals_total: int
    n_deaths: int
    n_censored: int
    median_follow_up_days: float
    breed_curves: list[BreedSurvivalCurve] = field(default_factory=list)
    cox_covariates: list[CoxCovariate] = field(default_factory=list)
    rsf_concordance_index: float | None = None
    rsf_top_features: list[dict] = field(default_factory=list)
    notes: list[str] = field(default_factory=list)


# ============================================================================
# Data extraction
# ============================================================================

def _db_anchor() -> date:
    with get_session() as session:
        row = session.execute(text("SELECT MAX(DATE(created_at)) FROM events")).fetchone()
        if row and row[0]:
            val = row[0]
            return val if isinstance(val, date) else date.fromisoformat(str(val))
    return date.today()


def _fetch_active_cattle(farm_id: int | None = None) -> pd.DataFrame:
    """Fetch living cattle — these are right-censored observations."""
    where_farm = "AND a.farm_id = :farm_id" if farm_id is not None else ""
    sql = text(f"""
        SELECT
            a.id        AS animal_id,
            a.farm_id,
            a.breed,
            a.sex,
            a.dob,
            a.weight    AS registered_weight,
            0           AS died
        FROM animals a
        INNER JOIN farm_monitoring_profiles fmp
               ON fmp.farm_id = a.farm_id
              AND fmp.is_active = TRUE
        WHERE a.type = 'Cattle'
          AND a.status = 'Active'
          AND a.dob IS NOT NULL
          {where_farm}
    """)
    params = {"farm_id": farm_id} if farm_id else {}
    with get_session() as session:
        return pd.DataFrame(session.execute(sql, params).mappings().all())


def _fetch_dead_cattle(farm_id: int | None = None) -> pd.DataFrame:
    """Fetch deceased cattle from archived_animals — event = 1 (died)."""
    where_farm = "AND aa.farm_id = :farm_id" if farm_id is not None else ""
    sql = text(f"""
        SELECT
            aa.id       AS animal_id,
            aa.farm_id,
            NULL        AS breed,
            NULL        AS sex,
            NULL        AS dob,
            NULL        AS registered_weight,
            1           AS died,
            aa.created_at AS death_date
        FROM archived_animals aa
        INNER JOIN farm_monitoring_profiles fmp
               ON fmp.farm_id = aa.farm_id
              AND fmp.is_active = TRUE
        WHERE aa.last_event = 'Mortality'
          AND aa.type = 'Cattle'
          {where_farm}
    """)
    params = {"farm_id": farm_id} if farm_id else {}
    try:
        with get_session() as session:
            return pd.DataFrame(session.execute(sql, params).mappings().all())
    except Exception as exc:
        logger.warning("Could not fetch archived_animals: %s", exc)
        return pd.DataFrame()


def _fetch_event_covariates(animal_ids: list[int], days_back: int = 365) -> pd.DataFrame:
    """Fetch health event aggregates for Cox PH covariate matrix."""
    if not animal_ids:
        return pd.DataFrame()
    since = (date.today() - timedelta(days=days_back)).isoformat()
    sql = text("""
        SELECT
            animal_id,
            SUM(CASE WHEN type = 'Treatment'   THEN 1 ELSE 0 END) AS treatment_count,
            SUM(CASE WHEN type = 'Vaccination' THEN 1 ELSE 0 END) AS vaccination_count,
            SUM(CASE WHEN CAST(temperature AS DECIMAL(5,2)) > 40
                     THEN 1 ELSE 0 END)                           AS fever_count,
            SUM(CASE WHEN type = 'Milking' AND milk > 0
                     THEN milk ELSE 0 END)                        AS total_milk,
            COUNT(DISTINCT medicine_name)                          AS unique_drugs
        FROM events
        WHERE animal_id IN :ids AND created_at >= :since
        GROUP BY animal_id
    """)
    with get_session() as session:
        df = pd.DataFrame(
            session.execute(sql, {"ids": tuple(animal_ids), "since": since}).mappings().all()
        )
    for col in ["treatment_count", "vaccination_count", "fever_count", "total_milk", "unique_drugs"]:
        if col in df.columns:
            df[col] = pd.to_numeric(df[col], errors="coerce").fillna(0)
    return df


def build_survival_dataset(farm_id: int | None = None, anchor: date | None = None) -> pd.DataFrame:
    """
    Construct the survival dataset combining active (censored) and dead cattle.

    Returns pd.DataFrame with columns:
        animal_id, farm_id, breed, sex, dob, duration_days, died (0/1)
        Plus event covariates: treatment_count, vaccination_count, fever_count, etc.
    """
    if anchor is None:
        anchor = _db_anchor()

    active = _fetch_active_cattle(farm_id=farm_id)
    dead = _fetch_dead_cattle(farm_id=farm_id)

    rows = []

    # Active cattle — censored at anchor date
    if not active.empty:
        active["dob"] = pd.to_datetime(active["dob"], errors="coerce")
        active = active[active["dob"].notna() & (active["dob"] <= pd.Timestamp(anchor))]
        active["duration_days"] = (pd.Timestamp(anchor) - active["dob"]).dt.days
        active = active[active["duration_days"] > 0]
        rows.append(active)

    # Dead cattle — event at death date
    if not dead.empty:
        dead["death_date"] = pd.to_datetime(dead.get("death_date"), errors="coerce")
        dead["dob"] = pd.to_datetime(dead.get("dob"), errors="coerce")
        # Duration: if DOB available, use exact; otherwise use a rough estimate
        dead["duration_days"] = np.where(
            dead["dob"].notna() & (dead["dob"] <= dead["death_date"]),
            (dead["death_date"] - dead["dob"]).dt.days,
            np.nan
        )
        # Drop rows where we can't compute duration
        dead = dead[dead["duration_days"].notna() & (dead["duration_days"] > 0)]
        if not dead.empty:
            rows.append(dead[["animal_id", "farm_id", "breed", "sex", "dob",
                               "registered_weight", "died", "duration_days"]])

    if not rows:
        return pd.DataFrame()

    df = pd.concat(rows, ignore_index=True)

    # Merge event covariates
    animal_ids = df["animal_id"].dropna().astype(int).tolist()
    covariates = _fetch_event_covariates(animal_ids)
    if not covariates.empty:
        df = df.merge(covariates, on="animal_id", how="left")
        for col in ["treatment_count", "vaccination_count", "fever_count", "total_milk", "unique_drugs"]:
            if col in df.columns:
                df[col] = df[col].fillna(0)

    # Encode sex
    df["sex_female"] = (df["sex"].str.strip().str.title() == "Female").astype(int)

    # Registered weight clean
    df["registered_weight"] = pd.to_numeric(df.get("registered_weight"), errors="coerce")
    df["registered_weight"] = df["registered_weight"].where(df["registered_weight"] > 0, other=np.nan)

    logger.info(
        "Survival dataset: %d total (%d events, %d censored), farm_id=%s",
        len(df), int(df["died"].sum()), int((df["died"] == 0).sum()), farm_id
    )
    return df


# ============================================================================
# Model fitting
# ============================================================================

def _fit_kaplan_meier(df: pd.DataFrame) -> list[BreedSurvivalCurve]:
    """Fit Kaplan-Meier curves stratified by breed."""
    try:
        from lifelines import KaplanMeierFitter
    except ImportError:
        logger.warning("lifelines not installed — skipping Kaplan-Meier. Run: pip install lifelines")
        return []

    curves: list[BreedSurvivalCurve] = []
    # Also fit an "All breeds" curve
    breed_groups = {"_all_breeds": df}
    for breed in df["breed"].dropna().unique():
        breed_groups[str(breed)] = df[df["breed"] == breed]

    for breed_label, subset in breed_groups.items():
        if len(subset) < 5:
            continue
        try:
            kmf = KaplanMeierFitter()
            kmf.fit(
                durations=subset["duration_days"],
                event_observed=subset["died"],
                label=breed_label,
            )
            median = kmf.median_survival_time_
            median_val = float(median) if not np.isinf(median) and not np.isnan(median) else None

            def _sf_at(t: int) -> float | None:
                try:
                    val = float(kmf.survival_function_at_times([t]).iloc[0])
                    return round(val, 4) if not np.isnan(val) else None
                except Exception:
                    return None

            curves.append(BreedSurvivalCurve(
                breed=breed_label,
                n_animals=len(subset),
                n_events=int(subset["died"].sum()),
                median_survival_days=median_val,
                survival_at_365d=_sf_at(365),
                survival_at_730d=_sf_at(730),
                survival_at_1825d=_sf_at(1825),
            ))
        except Exception as exc:
            logger.warning("KM fit failed for breed '%s': %s", breed_label, exc)

    return curves


def _fit_cox_ph(df: pd.DataFrame) -> list[CoxCovariate]:
    """Fit Cox Proportional Hazards model and extract hazard ratios."""
    try:
        from lifelines import CoxPHFitter
    except ImportError:
        logger.warning("lifelines not installed — skipping Cox PH")
        return []

    cox_features = [
        c for c in [
            "sex_female", "registered_weight",
            "treatment_count", "vaccination_count", "fever_count", "unique_drugs",
        ]
        if c in df.columns and df[c].notna().sum() > 5
    ]

    if not cox_features:
        return []

    cox_df = df[["duration_days", "died"] + cox_features].dropna()
    if len(cox_df) < 20 or int(cox_df["died"].sum()) < 5:
        logger.info("Insufficient events for Cox PH (need ≥20 rows and ≥5 deaths)")
        return []

    try:
        cph = CoxPHFitter(penalizer=0.1)
        cph.fit(cox_df, duration_col="duration_days", event_col="died", show_progress=False)
        summary = cph.summary

        covariates: list[CoxCovariate] = []
        for feat in cox_features:
            if feat not in summary.index:
                continue
            hr = float(summary.loc[feat, "exp(coef)"])
            ci_lo = float(summary.loc[feat, "exp(coef) lower 95%"])
            ci_hi = float(summary.loc[feat, "exp(coef) upper 95%"])
            p = float(summary.loc[feat, "p"])

            if hr > 1.05:
                interp = f"Higher {feat} is associated with {round((hr-1)*100,1)}% increased mortality hazard"
            elif hr < 0.95:
                interp = f"Higher {feat} is associated with {round((1-hr)*100,1)}% reduced mortality hazard"
            else:
                interp = f"{feat} has minimal effect on mortality hazard (HR ≈ 1)"

            covariates.append(CoxCovariate(
                feature=feat,
                hazard_ratio=round(hr, 4),
                ci_lower=round(ci_lo, 4),
                ci_upper=round(ci_hi, 4),
                p_value=round(p, 4),
                interpretation=interp,
            ))

        covariates.sort(key=lambda x: abs(np.log(x.hazard_ratio)), reverse=True)
        return covariates

    except Exception as exc:
        logger.warning("Cox PH fitting failed: %s", exc)
        return []


def _fit_rsf(df: pd.DataFrame) -> tuple[float | None, list[dict]]:
    """Fit Random Survival Forest and return concordance index + top features."""
    try:
        from sksurv.ensemble import RandomSurvivalForest
        from sksurv.util import Surv
    except ImportError:
        logger.warning("scikit-survival not installed — skipping RSF. Run: pip install scikit-survival")
        return None, []

    feature_cols = [
        c for c in [
            "sex_female", "registered_weight",
            "treatment_count", "vaccination_count", "fever_count", "unique_drugs",
        ]
        if c in df.columns
    ]
    if not feature_cols:
        return None, []

    sub = df[["duration_days", "died"] + feature_cols].dropna()
    if len(sub) < 20 or int(sub["died"].sum()) < 5:
        logger.info("Insufficient data for RSF")
        return None, []

    X = sub[feature_cols].astype(float).values
    y = Surv.from_dataframe("died", "duration_days", sub.astype({"died": bool}))

    try:
        from sklearn.model_selection import train_test_split
        X_train, X_test, y_train, y_test = train_test_split(
            X, y, test_size=0.25, random_state=42
        )
        rsf = RandomSurvivalForest(
            n_estimators=100,
            min_samples_split=5,
            min_samples_leaf=3,
            max_features="sqrt",
            random_state=42,
            n_jobs=-1,
        )
        rsf.fit(X_train, y_train)
        c_index = round(float(rsf.score(X_test, y_test)), 4)

        importances = sorted(
            zip(feature_cols, rsf.feature_importances_),
            key=lambda x: x[1],
            reverse=True,
        )
        top = [{"feature": k, "importance": round(float(v), 6)} for k, v in importances[:5]]
        return c_index, top

    except Exception as exc:
        logger.warning("RSF fitting failed: %s", exc)
        return None, []


# ============================================================================
# Main entry point
# ============================================================================

def train_survival_model(farm_id: int | None = None) -> SurvivalReport:
    """Train the full survival analysis suite for enrolled cattle.

    Parameters
    ----------
    farm_id : int | None
        Restrict to one farm, or None for all enrolled.

    Returns
    -------
    SurvivalReport — saved to outputs/models/ and returned.
    """
    ts = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ")
    generated_at = datetime.now(timezone.utc).isoformat()
    anchor = _db_anchor()

    logger.info("Building survival dataset (farm_id=%s)...", farm_id)
    df = build_survival_dataset(farm_id=farm_id, anchor=anchor)

    notes: list[str] = []

    if df.empty:
        notes.append("No enrolled cattle data found — cannot fit survival models.")
        report = SurvivalReport(
            generated_at=generated_at,
            farm_id=farm_id,
            model_version=f"survival-{ts}",
            n_animals_total=0,
            n_deaths=0,
            n_censored=0,
            median_follow_up_days=0.0,
            notes=notes,
        )
        _save_survival_report(report, ts)
        return report

    n_total = len(df)
    n_deaths = int(df["died"].sum())
    n_censored = n_total - n_deaths
    median_follow_up = float(df["duration_days"].median())

    if n_deaths < 5:
        notes.append(
            f"Only {n_deaths} mortality events found in enrolled cattle. "
            "Survival curves will be unreliable — accumulate more data. "
            "Cox PH and RSF require ≥ 5 events."
        )

    logger.info("Fitting Kaplan-Meier curves...")
    breed_curves = _fit_kaplan_meier(df)

    logger.info("Fitting Cox Proportional Hazards...")
    cox_covariates = _fit_cox_ph(df)

    logger.info("Fitting Random Survival Forest...")
    rsf_c_index, rsf_top_features = _fit_rsf(df)

    if rsf_c_index is not None:
        notes.append(
            f"RSF concordance index: {rsf_c_index:.4f} "
            f"({'good' if rsf_c_index >= 0.70 else 'needs more data'})"
        )

    report = SurvivalReport(
        generated_at=generated_at,
        farm_id=farm_id,
        model_version=f"survival-{ts}",
        n_animals_total=n_total,
        n_deaths=n_deaths,
        n_censored=n_censored,
        median_follow_up_days=round(median_follow_up, 1),
        breed_curves=breed_curves,
        cox_covariates=cox_covariates,
        rsf_concordance_index=rsf_c_index,
        rsf_top_features=rsf_top_features,
        notes=notes,
    )
    _save_survival_report(report, ts)

    logger.info(
        "Survival model done: %d animals, %d deaths, %d breed curves, C-index=%s",
        n_total, n_deaths, len(breed_curves), rsf_c_index
    )
    return report


# ============================================================================
# Persistence
# ============================================================================

def _save_survival_report(report: SurvivalReport, ts: str) -> Path:
    OUTPUT_DIR.mkdir(parents=True, exist_ok=True)
    farm_suffix = f"_farm{report.farm_id}" if report.farm_id else ""
    out_path = OUTPUT_DIR / f"survival_{ts}{farm_suffix}.json"
    out_path.write_text(json.dumps(asdict(report), indent=2, default=str))
    logger.info("Survival report saved: %s", out_path)
    return out_path


def load_latest_survival_report(farm_id: int | None = None) -> dict | None:
    pattern = f"survival_*_farm{farm_id}.json" if farm_id else "survival_*.json"
    files = sorted(OUTPUT_DIR.glob(pattern), reverse=True)
    return json.loads(files[0].read_text()) if files else None


# ============================================================================
# CLI
# ============================================================================

if __name__ == "__main__":
    import argparse, sys
    logging.basicConfig(level=logging.INFO, stream=sys.stdout,
                        format="%(levelname)s %(name)s: %(message)s")

    parser = argparse.ArgumentParser(description="Train survival analysis models for enrolled cattle")
    parser.add_argument("--farm", type=int, default=None)
    args = parser.parse_args()

    report = train_survival_model(farm_id=args.farm)
    print(f"\n=== Survival Analysis Report ===")
    print(f"Version    : {report.model_version}")
    print(f"Animals    : {report.n_animals_total} (deaths={report.n_deaths}, censored={report.n_censored})")
    print(f"Follow-up  : {report.median_follow_up_days:.0f} days median")
    if report.breed_curves:
        print(f"\nBreed curves ({len(report.breed_curves)}):")
        for bc in report.breed_curves[:5]:
            print(f"  {bc.breed:<30} n={bc.n_animals:>4} events={bc.n_events:>3} "
                  f"median={bc.median_survival_days}")
    if report.cox_covariates:
        print(f"\nCox PH hazard ratios (top 5):")
        for c in report.cox_covariates[:5]:
            print(f"  {c.feature:<30} HR={c.hazard_ratio:.3f} [{c.ci_lower:.3f}-{c.ci_upper:.3f}] "
                  f"p={c.p_value:.4f}")
    if report.rsf_concordance_index is not None:
        print(f"\nRSF C-index: {report.rsf_concordance_index:.4f}")
    for note in report.notes:
        print(f"\nNote: {note}")
