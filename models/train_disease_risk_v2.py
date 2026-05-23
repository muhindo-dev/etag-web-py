"""Disease risk model v2 — supervised XGBoost with SHAP explainability.

Upgrades from the hand-crafted weighted-sum baseline (v1) to a learned
gradient-boosted classifier trained on vet-confirmed disease outcomes.

Training gate: requires ≥50 labeled animals over ≥90 days of collection.
Falls back to proxy-signal scoring (v1) automatically when labels are
insufficient, so this can be deployed immediately and transitions to
supervised mode once vets have logged enough outcomes.

Outputs
-------
outputs/models/disease_risk_v2_<timestamp>.json
    Same schema as v1 output but adds:
      - ``model_type``: "xgboost" | "proxy_fallback"
      - ``per_animal_risk``: list of {animal_id, risk_score, shap_top3}
      - ``feature_importance``: dict of feature_name → mean |SHAP|
      - ``cv_auc_mean``, ``cv_auc_std``: cross-validation AUROC

Usage
-----
    python -m models.train_disease_risk_v2 --days 365
    python -m orchestration.train_disease_risk_v2
"""
from __future__ import annotations

import json
import logging
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

import numpy as np
import pandas as pd
from sqlalchemy import text

from config.db import get_session
from config.settings import get_output_path
from features.label_pipeline import check_label_readiness, get_disease_labels, mark_labels_used
from models.train_disease_risk import run_disease_risk_scoring   # v1 fallback

logger = logging.getLogger(__name__)

OUTPUT_DIR = get_output_path("models")

# ── Feature columns used for XGBoost ────────────────────────────────────────
_FEATURE_COLS = [
    "treatment_rate",
    "fever_rate",
    "abortion_rate",
    "milk_volatility",
    "sick_cases_history",
    "herd_size",
    "vaccination_rate",
    "inactivity_days",
    "drug_diversity_index",
    "days_since_last_vaccination",
    "treatment_acceleration",
    "seasonal_disease_index",
]


def _fetch_animal_features(days_back: int = 365) -> pd.DataFrame:
    """Build per-animal feature matrix from the DB, matching the label pipeline.

    Fixes applied vs. original:
    - a.date_of_birth → a.dob  (actual column name in animals table)
    - a.species       → a.type (actual column name; cattle filtered with = 'Cattle')
    - e.temperature > 40 → CAST(e.temperature AS DECIMAL) > 40  (temperature stored as TEXT)
    - e.drug → e.medicine_name  (e.drug column does not exist)
    - Added enrollment gate JOIN on farm_monitoring_profiles
    - Added cattle-only filter: a.type = 'Cattle'
    - GROUP BY corrected to use actual column names
    """
    from datetime import timedelta, date
    from config.db import get_session

    anchor = date.today()
    since = (anchor - timedelta(days=days_back)).isoformat()

    sql = text("""
        SELECT
            a.id                                AS animal_id,
            a.farm_id,
            a.type                              AS species,
            DATEDIFF(:anchor, a.dob) / 365.25  AS age_years,
            COUNT(e.id)                         AS events_total,
            SUM(CASE WHEN e.type = 'Treatment' THEN 1 ELSE 0 END)       AS treatment_events,
            SUM(CASE WHEN e.type = 'Vaccination' THEN 1 ELSE 0 END)     AS vaccination_events,
            SUM(CASE WHEN CAST(e.temperature AS DECIMAL(5,2)) > 40
                     THEN 1 ELSE 0 END)                                  AS fever_events,
            SUM(CASE WHEN e.type = 'Abortion'  THEN 1 ELSE 0 END)       AS abortion_events,
            AVG(CASE WHEN e.milk IS NOT NULL AND e.milk > 0
                     THEN e.milk END)                                    AS avg_milk,
            STDDEV(CASE WHEN e.milk IS NOT NULL AND e.milk > 0
                        THEN e.milk END)                                 AS std_milk,
            MAX(DATE(e.created_at))                                      AS last_event_date,
            COUNT(DISTINCT e.medicine_name)                              AS drug_diversity_index,
            DATEDIFF(:anchor, MAX(
                CASE WHEN e.type = 'Vaccination' THEN DATE(e.created_at) END
            ))                                                           AS days_since_vax
        FROM animals a
        INNER JOIN farm_monitoring_profiles fmp
               ON fmp.farm_id = a.farm_id
              AND fmp.is_active = TRUE
        LEFT JOIN events e
               ON e.animal_id = a.id
              AND e.created_at >= :since
        WHERE a.type = 'Cattle'
          AND a.status = 'Active'
          AND (fmp.tracking_start_date IS NULL OR a.created_at >= fmp.tracking_start_date)
        GROUP BY a.id, a.farm_id, a.type, a.dob
    """)

    try:
        with get_session() as session:
            df = pd.DataFrame(
                session.execute(sql, {"anchor": anchor.isoformat(), "since": since}).mappings().all()
            )
    except Exception as exc:
        logger.warning("Animal feature fetch failed: %s", exc)
        return pd.DataFrame()

    if df.empty:
        return df

    num_cols = ["events_total", "treatment_events", "vaccination_events", "fever_events",
                "abortion_events", "avg_milk", "std_milk", "drug_diversity_index",
                "days_since_vax", "age_years"]
    for col in num_cols:
        if col in df.columns:
            df[col] = pd.to_numeric(df[col], errors="coerce").fillna(0.0)

    safe_total = df["events_total"].replace(0, 1)
    df["treatment_rate"] = df["treatment_events"] / safe_total
    df["fever_rate"] = df["fever_events"] / safe_total
    df["abortion_rate"] = df["abortion_events"] / safe_total
    df["vaccination_rate"] = df["vaccination_events"] / safe_total

    df["milk_volatility"] = (df["std_milk"] / df["avg_milk"].replace(0, np.nan)).fillna(0.0)
    df["drug_diversity_index"] = df["drug_diversity_index"].clip(upper=20)
    df["days_since_last_vaccination"] = df["days_since_vax"].fillna(365).clip(upper=365)

    # Sick history from sick_animals table
    try:
        sick_sql = text("""
            SELECT animal_id, COUNT(*) AS sick_count
            FROM sick_animals GROUP BY animal_id
        """)
        with get_session() as session:
            sick = pd.DataFrame(session.execute(sick_sql).fetchall(), columns=["animal_id", "sick_count"])
        df = df.merge(sick, on="animal_id", how="left")
        df["sick_cases_history"] = df["sick_count"].fillna(0)
    except Exception:
        df["sick_cases_history"] = 0.0

    # Inactivity
    df["last_event_date"] = pd.to_datetime(df["last_event_date"], errors="coerce")
    df["inactivity_days"] = (
        pd.Timestamp(anchor) - df["last_event_date"]
    ).dt.days.fillna(days_back).clip(lower=0, upper=days_back)

    # Approximate herd size per animal's farm
    df["herd_size"] = 1.0   # placeholder — could join farms.animals_count

    # Seasonal index (0-1, based on month of year — proxy for Uganda rainy season)
    month = datetime.now().month
    # Rainy seasons in Uganda: Mar-May and Oct-Dec — higher disease risk
    seasonal_map = {1:0.3, 2:0.4, 3:0.8, 4:0.9, 5:0.7,
                    6:0.4, 7:0.3, 8:0.4, 9:0.5, 10:0.8, 11:0.9, 12:0.7}
    df["seasonal_disease_index"] = seasonal_map.get(month, 0.5)

    # Treatment acceleration (simplified: treatment_rate as acceleration proxy)
    df["treatment_acceleration"] = df["treatment_rate"]

    # Ensure all feature columns exist
    for col in _FEATURE_COLS:
        if col not in df.columns:
            df[col] = 0.0

    return df


def _train_xgboost(
    features: pd.DataFrame,
    labels: pd.DataFrame,
    n_splits: int = 5,
) -> dict:
    """Train XGBClassifier with TimeSeriesSplit CV and SHAP explainability.

    Returns dict with model, feature_importance, cv_auc_mean, cv_auc_std.
    Raises ImportError if xgboost or sklearn is unavailable.
    """
    from sklearn.model_selection import TimeSeriesSplit, cross_val_score
    from sklearn.preprocessing import StandardScaler
    from sklearn.pipeline import Pipeline
    import xgboost as xgb

    merged = features.merge(labels[["animal_id", "label"]], on="animal_id", how="inner")
    if merged.empty or merged["label"].nunique() < 2:
        raise ValueError("Need both positive and negative labels to train XGBoost")

    X = merged[_FEATURE_COLS].fillna(0.0).astype(float).values
    y = merged["label"].values.astype(int)

    pos_count = int(y.sum())
    neg_count = int((y == 0).sum())
    scale_pos_weight = max(1, neg_count // max(pos_count, 1))

    clf = xgb.XGBClassifier(
        n_estimators=200,
        max_depth=4,
        learning_rate=0.05,
        subsample=0.8,
        colsample_bytree=0.8,
        scale_pos_weight=scale_pos_weight,
        eval_metric="auc",
        early_stopping_rounds=None,   # disabled for CV
        use_label_encoder=False,
        verbosity=0,
        random_state=42,
    )

    tscv = TimeSeriesSplit(n_splits=min(n_splits, max(2, len(X) // 10)))
    try:
        cv_scores = cross_val_score(clf, X, y, cv=tscv, scoring="roc_auc")
    except Exception:
        cv_scores = np.array([0.5])

    clf.fit(X, y)

    # SHAP values
    feature_importance: dict[str, float] = {}
    shap_values_all: np.ndarray | None = None
    try:
        import shap
        explainer = shap.TreeExplainer(clf)
        shap_vals = explainer.shap_values(X)
        mean_abs_shap = np.abs(shap_vals).mean(axis=0)
        feature_importance = {
            col: round(float(mean_abs_shap[i]), 6)
            for i, col in enumerate(_FEATURE_COLS)
        }
        shap_values_all = shap_vals
    except ImportError:
        # No SHAP — use built-in feature_importances_
        fi = clf.feature_importances_
        feature_importance = {col: round(float(fi[i]), 6) for i, col in enumerate(_FEATURE_COLS)}

    return {
        "model": clf,
        "feature_importance": feature_importance,
        "shap_values": shap_values_all,
        "X": X,
        "merged": merged,
        "cv_auc_mean": round(float(cv_scores.mean()), 4),
        "cv_auc_std": round(float(cv_scores.std()), 4),
        "n_pos": pos_count,
        "n_neg": neg_count,
        "scale_pos_weight": scale_pos_weight,
    }


def _shap_top3(shap_row: np.ndarray | None, feature_cols: list[str]) -> list[dict]:
    """Return top 3 SHAP contributors for a single prediction."""
    if shap_row is None:
        return []
    abs_vals = np.abs(shap_row)
    top_idx = np.argsort(abs_vals)[::-1][:3]
    return [
        {
            "feature": feature_cols[i],
            "shap_value": round(float(shap_row[i]), 4),
            "direction": "risk_increasing" if shap_row[i] > 0 else "risk_decreasing",
        }
        for i in top_idx
    ]


def run_disease_risk_v2(days_back: int = 365) -> dict:
    """Main entry point — trains XGBoost if labels are ready, else falls back to v1.

    Returns
    -------
    Output dict saved to disk and returned to caller.
    """
    ts = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ")
    generated_at = datetime.now(timezone.utc).isoformat()

    # Check label readiness
    readiness = check_label_readiness()
    disease_ready = readiness.get("disease", {}).get("ready", False)

    if not disease_ready:
        # Fall back to proxy model
        logger.info("Disease labels not ready — using proxy model v1")
        v1_report = run_disease_risk_scoring(days_back=days_back)
        output = {
            "model_type": "proxy_fallback",
            "model_version": "disease-risk-v1-proxy",
            "generated_at": generated_at,
            "days_analyzed": days_back,
            "label_readiness": readiness.get("disease", {}),
            "farms_scored": v1_report.farms_scored,
            "high_risk_farms": v1_report.high_risk_farms,
            "medium_risk_farms": v1_report.medium_risk_farms,
            "low_risk_farms": v1_report.low_risk_farms,
            "top_risks": [
                {
                    "farm_id": r.farm_id,
                    "risk_score": r.risk_score,
                    "risk_probability": r.risk_probability,
                    "risk_level": r.risk_level,
                }
                for r in v1_report.top_risks
            ],
        }
    else:
        # Supervised XGBoost path
        logger.info("Disease labels ready — training XGBoost v2")
        features = _fetch_animal_features(days_back=days_back)
        labels = get_disease_labels(days_back=days_back)

        if features.empty or labels.empty:
            raise RuntimeError("Could not fetch features or labels for training")

        try:
            train_result = _train_xgboost(features, labels)
        except ImportError as exc:
            raise RuntimeError(
                f"xgboost not installed. Run: pip install xgboost shap. Error: {exc}"
            ) from exc

        clf = train_result["model"]
        merged = train_result["merged"]
        X = train_result["X"]
        shap_vals = train_result["shap_values"]
        fi = train_result["feature_importance"]

        # Score all animals with features (including those without labels for full coverage)
        feat_cols_available = [c for c in _FEATURE_COLS if c in features.columns]
        X_all = features[_FEATURE_COLS].fillna(0.0).astype(float).values
        probs = clf.predict_proba(X_all)[:, 1]

        # SHAP for all animals (if available)
        try:
            import shap
            explainer = shap.TreeExplainer(clf)
            shap_all = explainer.shap_values(X_all)
        except Exception:
            shap_all = None

        per_animal: list[dict] = []
        for i, row in features.iterrows():
            idx = int(i)
            prob = float(probs[idx]) if idx < len(probs) else 0.0
            top3 = _shap_top3(shap_all[idx] if shap_all is not None else None, _FEATURE_COLS)
            risk_level = "high" if prob >= 0.70 else ("medium" if prob >= 0.40 else "low")
            per_animal.append({
                "animal_id": int(row["animal_id"]),
                "farm_id": int(row["farm_id"]),
                "risk_score": round(prob, 4),
                "risk_level": risk_level,
                "shap_top3": top3,
            })

        per_animal.sort(key=lambda x: x["risk_score"], reverse=True)
        high = sum(1 for a in per_animal if a["risk_level"] == "high")
        med = sum(1 for a in per_animal if a["risk_level"] == "medium")
        low = sum(1 for a in per_animal if a["risk_level"] == "low")

        # Mark labels used
        mark_labels_used("disease_outcomes", labels["animal_id"].tolist())

        output = {
            "model_type": "xgboost",
            "model_version": f"disease-risk-v2-{ts}",
            "generated_at": generated_at,
            "days_analyzed": days_back,
            "animals_scored": len(per_animal),
            "high_risk_animals": high,
            "medium_risk_animals": med,
            "low_risk_animals": low,
            "cv_auc_mean": train_result["cv_auc_mean"],
            "cv_auc_std": train_result["cv_auc_std"],
            "n_training_positive": train_result["n_pos"],
            "n_training_negative": train_result["n_neg"],
            "feature_importance": fi,
            "label_readiness": readiness.get("disease", {}),
            "per_animal_risk": per_animal[:500],   # cap output size
        }

    # Save output
    OUTPUT_DIR.mkdir(parents=True, exist_ok=True)
    out_path = OUTPUT_DIR / f"disease_risk_v2_{ts}.json"
    out_path.write_text(json.dumps(output, indent=2, default=str))
    logger.info("Disease risk v2 saved: %s", out_path)
    output["_output_path"] = str(out_path)
    return output


if __name__ == "__main__":
    import argparse, sys
    logging.basicConfig(level=logging.INFO, stream=sys.stdout)
    parser = argparse.ArgumentParser(description="Train disease risk model v2")
    parser.add_argument("--days", type=int, default=365)
    args = parser.parse_args()
    result = run_disease_risk_v2(days_back=args.days)
    print(f"Model type: {result['model_type']}")
    print(f"Output:     {result.get('_output_path', 'N/A')}")
    if result["model_type"] == "xgboost":
        print(f"CV AUC:     {result['cv_auc_mean']:.4f} ± {result['cv_auc_std']:.4f}")
