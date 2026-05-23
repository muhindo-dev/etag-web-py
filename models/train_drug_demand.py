"""Drug demand forecasting model — LightGBM per farm × drug pair.

Predicts the number of treatment events (and total quantity) for each
drug on each enrolled farm for the next 1, 3, and 6 months.

Architecture
------------
- One LightGBM model per farm × drug pair (personalised — farm usage patterns
  vary significantly; a global model loses too much precision)
- TimeSeriesSplit cross-validation (no data leakage)
- Newsvendor-style safety-stock calculation for order quantity recommendation
- MLflow experiment tracking (reuses existing SQLite backend)
- Falls back to rolling-average when data is too sparse for LGBM

Training gate
-------------
Only farms in farm_monitoring_profiles (is_active=TRUE) are processed.
Pairs with < 6 months of history are skipped (rolling average used instead).

Usage
-----
    python -m models.train_drug_demand               # all enrolled farms
    python -m models.train_drug_demand --farm 186    # single farm
    python -m models.train_drug_demand --farm 186 --months 36
"""

from __future__ import annotations

import json
import logging
import warnings
from dataclasses import asdict, dataclass, field
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

import numpy as np
import pandas as pd
from scipy.stats import norm
from sklearn.metrics import mean_absolute_error, mean_squared_error
from sklearn.model_selection import TimeSeriesSplit

from config.settings import get_output_path
from features.drug_demand_features import (
    build_drug_demand_features,
    get_feature_cols,
)

logger = logging.getLogger(__name__)
warnings.filterwarnings("ignore", category=UserWarning)

OUTPUT_DIR = get_output_path("models")
FEATURE_COLS = get_feature_cols()

# Minimum months of non-zero usage to attempt LGBM training for a pair
MIN_MONTHS_FOR_LGBM = 6
# Service level for Newsvendor order quantity (85% probability of not stocking out)
DEFAULT_SERVICE_LEVEL = 0.85


# ============================================================================
# Data classes
# ============================================================================

@dataclass
class DrugForecast:
    farm_id: int
    drug_canonical: str
    forecast_1m: float        # predicted treatment events next 1 month
    forecast_3m: float        # next 3 months
    forecast_6m: float        # next 6 months
    forecast_qty_1m: float    # total quantity next 1 month
    forecast_qty_3m: float    # next 3 months
    forecast_qty_6m: float    # next 6 months
    recommended_order_qty: float  # Newsvendor optimal order for 30 days
    order_qty_lower: float    # 80% CI lower bound
    order_qty_upper: float    # 80% CI upper bound
    confidence_level: str     # 'high' | 'medium' | 'low' | 'fallback'
    model_type: str           # 'lgbm' | 'rolling_avg'
    mae_cv: float
    rmse_cv: float
    top_features: list[dict]  # top feature importances
    months_of_history: int
    last_use_month: str


@dataclass
class DrugDemandReport:
    generated_at: str
    farm_id: int | None
    farms_processed: int
    pairs_trained: int
    pairs_skipped_sparse: int
    pairs_fallback: int
    model_version: str
    forecasts: list[DrugForecast] = field(default_factory=list)


# ============================================================================
# Model training per pair
# ============================================================================

def _train_lgbm_for_pair(
    df_pair: pd.DataFrame,
    target_col: str = "treatment_count",
    n_splits: int = 3,
) -> dict[str, Any]:
    """
    Train a LightGBM model for one farm × drug time series.

    Returns dict with: model, mae_cv, rmse_cv, top_features, trained_on_rows
    """
    import lightgbm as lgb

    df_pair = df_pair.sort_values("year_month").reset_index(drop=True)

    # Only use feature cols that actually exist in this df
    available_features = [c for c in FEATURE_COLS if c in df_pair.columns]

    X = df_pair[available_features].fillna(0).astype(float).values
    y = df_pair[target_col].fillna(0).astype(float).values

    if len(X) < MIN_MONTHS_FOR_LGBM:
        raise ValueError(f"Too few months ({len(X)}) for LGBM training (need {MIN_MONTHS_FOR_LGBM})")

    n_actual_splits = min(n_splits, max(2, len(X) // 3))
    tscv = TimeSeriesSplit(n_splits=n_actual_splits)
    maes, rmses = [], []

    for train_idx, val_idx in tscv.split(X):
        if len(train_idx) < 3 or len(val_idx) < 1:
            continue
        model_cv = lgb.LGBMRegressor(
            n_estimators=100,
            max_depth=4,
            learning_rate=0.1,
            num_leaves=15,
            min_child_samples=3,
            subsample=0.8,
            colsample_bytree=0.8,
            reg_alpha=0.1,
            reg_lambda=0.1,
            verbose=-1,
            random_state=42,
        )
        model_cv.fit(X[train_idx], y[train_idx])
        preds = np.maximum(model_cv.predict(X[val_idx]), 0)
        maes.append(mean_absolute_error(y[val_idx], preds))
        rmses.append(mean_squared_error(y[val_idx], preds) ** 0.5)

    # Final model on all data
    final_model = lgb.LGBMRegressor(
        n_estimators=200,
        max_depth=4,
        learning_rate=0.05,
        num_leaves=15,
        min_child_samples=3,
        subsample=0.8,
        colsample_bytree=0.8,
        reg_alpha=0.1,
        reg_lambda=0.1,
        verbose=-1,
        random_state=42,
    )
    final_model.fit(X, y)

    # Top feature importances
    importances = dict(zip(available_features, final_model.feature_importances_))
    top_features = sorted(importances.items(), key=lambda x: x[1], reverse=True)[:5]
    top_features_list = [{"feature": k, "importance": round(float(v), 4)} for k, v in top_features]

    return {
        "model": final_model,
        "available_features": available_features,
        "mae_cv": round(float(np.mean(maes)) if maes else 0.0, 4),
        "rmse_cv": round(float(np.mean(rmses)) if rmses else 0.0, 4),
        "top_features": top_features_list,
        "trained_on_rows": len(X),
    }


def _rolling_average_fallback(
    df_pair: pd.DataFrame,
    target_col: str = "treatment_count",
    window: int = 3,
) -> dict[str, float]:
    """Simple rolling average fallback when data is too sparse for LGBM."""
    recent = df_pair.sort_values("year_month").tail(window)
    avg = float(recent[target_col].mean()) if not recent.empty else 0.0
    std = float(recent[target_col].std()) if len(recent) > 1 else avg * 0.3
    return {"forecast": max(avg, 0.0), "std": std}


def _forecast_next_months(
    model: Any,
    df_pair: pd.DataFrame,
    available_features: list[str],
    horizons: list[int] = [1, 3, 6],
) -> dict[int, float]:
    """
    Generate iterative multi-step forecasts by rolling the time-series forward.
    For each horizon month, uses the last known row shifted one period ahead.
    """
    df = df_pair.sort_values("year_month").copy()
    last_row = df.iloc[-1].copy()

    forecasts: dict[int, float] = {}
    rolling_history = list(df["treatment_count"].fillna(0).values)

    for h in range(1, max(horizons) + 1):
        # Update lag features from rolling history
        updated = last_row.copy()
        for lag in [1, 2, 3, 6, 12]:
            col = f"treatment_count_lag_{lag}m"
            if col in updated.index:
                idx = -(lag)
                updated[col] = rolling_history[idx] if len(rolling_history) >= abs(idx) else 0.0

        # Update rolling averages
        for w in [3, 6, 12]:
            mean_col = f"treatment_count_roll_mean_{w}m"
            if mean_col in updated.index:
                window_vals = rolling_history[-w:] if len(rolling_history) >= w else rolling_history
                updated[mean_col] = float(np.mean(window_vals)) if window_vals else 0.0

        # Month advances by h
        import calendar
        from datetime import date
        try:
            base_month = int(str(df["year_month"].iloc[-1]).split("-")[1])
            base_year = int(str(df["year_month"].iloc[-1]).split("-")[0])
            # advance h months
            total_months = base_year * 12 + base_month - 1 + h
            new_year, new_month = divmod(total_months, 12)
            new_month += 1
            if "month" in updated.index:
                updated["month"] = new_month
            if "month_sin" in updated.index:
                updated["month_sin"] = float(np.sin(2 * np.pi * new_month / 12))
            if "month_cos" in updated.index:
                updated["month_cos"] = float(np.cos(2 * np.pi * new_month / 12))
            if "rainy_season" in updated.index:
                updated["rainy_season"] = int(new_month in {3, 4, 5, 10, 11})
        except Exception:
            pass

        X_pred = np.array([[updated.get(c, 0.0) for c in available_features]])
        pred = max(0.0, float(model.predict(X_pred)[0]))

        rolling_history.append(pred)
        if h in horizons:
            forecasts[h] = round(pred, 2)

    return forecasts


def _newsvendor_order_qty(
    mean_demand: float,
    std_demand: float,
    service_level: float = DEFAULT_SERVICE_LEVEL,
) -> tuple[float, float, float]:
    """
    Newsvendor model: compute optimal order quantity given a demand distribution.

    Returns (recommended_qty, lower_80_ci, upper_80_ci)
    """
    if std_demand <= 0:
        std_demand = mean_demand * 0.25  # assume 25% CV if no std available

    z_optimal = norm.ppf(service_level)
    recommended = max(0.0, mean_demand + z_optimal * std_demand)
    lower = max(0.0, mean_demand - 1.28 * std_demand)   # 80% CI lower
    upper = mean_demand + 1.28 * std_demand              # 80% CI upper
    return round(recommended, 1), round(lower, 1), round(upper, 1)


# ============================================================================
# Main training function
# ============================================================================

def train_drug_demand(
    farm_id: int | None = None,
    months_back: int = 30,
) -> DrugDemandReport:
    """
    Train drug demand forecasting models for all enrolled farms (or one farm).

    Parameters
    ----------
    farm_id : int | None
        If set, process only this farm.
    months_back : int
        How many months of history to use for training.

    Returns
    -------
    DrugDemandReport — summary + list of DrugForecast per farm × drug pair.
    """
    ts = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ")
    generated_at = datetime.now(timezone.utc).isoformat()

    logger.info("Building drug demand features (farm_id=%s, months_back=%s)...", farm_id, months_back)
    features_df = build_drug_demand_features(farm_id=farm_id, months_back=months_back)

    if features_df.empty:
        logger.warning("No drug demand features available — cannot train models.")
        report = DrugDemandReport(
            generated_at=generated_at,
            farm_id=farm_id,
            farms_processed=0,
            pairs_trained=0,
            pairs_skipped_sparse=0,
            pairs_fallback=0,
            model_version=f"drug-demand-lgbm-{ts}",
        )
        _save_report(report, ts)
        return report

    pairs = features_df.groupby(["farm_id", "drug_canonical"])
    farms_seen: set[int] = set()
    pairs_trained = pairs_skipped = pairs_fallback = 0
    all_forecasts: list[DrugForecast] = []

    # MLflow tracking
    try:
        import mlflow
        mlflow.set_experiment("drug_demand_forecasting")
        run_ctx = mlflow.start_run(run_name=f"drug_demand_{ts}")
    except Exception:
        run_ctx = None

    try:
        for (fid, drug), df_pair in pairs:
            farms_seen.add(int(fid))
            nonzero_months = int((df_pair["treatment_count"] > 0).sum())
            last_use = str(df_pair[df_pair["treatment_count"] > 0]["year_month"].max() or "N/A")

            if nonzero_months < 3:
                pairs_skipped += 1
                logger.debug("Skipping %s@farm%s — only %d non-zero months", drug, fid, nonzero_months)
                continue

            try:
                if nonzero_months >= MIN_MONTHS_FOR_LGBM:
                    # LGBM path
                    result = _train_lgbm_for_pair(df_pair, target_col="treatment_count")
                    result_qty = _train_lgbm_for_pair(df_pair, target_col="total_qty")
                    model = result["model"]
                    avail_feats = result["available_features"]

                    fc_count = _forecast_next_months(model, df_pair, avail_feats, horizons=[1, 3, 6])
                    fc_qty = _forecast_next_months(result_qty["model"], df_pair, avail_feats, horizons=[1, 3, 6])

                    # Compute std from recent 3m for newsvendor
                    recent = df_pair.sort_values("year_month").tail(3)
                    demand_std = float(recent["total_qty"].std()) if len(recent) > 1 else fc_qty.get(1, 0) * 0.3

                    rec_qty, qty_lower, qty_upper = _newsvendor_order_qty(
                        mean_demand=fc_qty.get(1, 0),
                        std_demand=demand_std,
                    )
                    confidence = "high" if nonzero_months >= 12 else ("medium" if nonzero_months >= 6 else "low")
                    model_type = "lgbm"
                    mae_cv = result["mae_cv"]
                    rmse_cv = result["rmse_cv"]
                    top_features = result["top_features"]
                    pairs_trained += 1

                else:
                    # Rolling average fallback
                    fb = _rolling_average_fallback(df_pair, target_col="treatment_count")
                    fb_qty = _rolling_average_fallback(df_pair, target_col="total_qty")
                    fc_count = {1: fb["forecast"], 3: fb["forecast"] * 3, 6: fb["forecast"] * 6}
                    fc_qty = {1: fb_qty["forecast"], 3: fb_qty["forecast"] * 3, 6: fb_qty["forecast"] * 6}
                    rec_qty, qty_lower, qty_upper = _newsvendor_order_qty(
                        fb_qty["forecast"], fb_qty["std"]
                    )
                    confidence = "low"
                    model_type = "rolling_avg"
                    mae_cv = rmse_cv = 0.0
                    top_features = []
                    pairs_fallback += 1

                forecast = DrugForecast(
                    farm_id=int(fid),
                    drug_canonical=str(drug),
                    forecast_1m=fc_count.get(1, 0.0),
                    forecast_3m=fc_count.get(3, 0.0),
                    forecast_6m=fc_count.get(6, 0.0),
                    forecast_qty_1m=fc_qty.get(1, 0.0),
                    forecast_qty_3m=fc_qty.get(3, 0.0),
                    forecast_qty_6m=fc_qty.get(6, 0.0),
                    recommended_order_qty=rec_qty,
                    order_qty_lower=qty_lower,
                    order_qty_upper=qty_upper,
                    confidence_level=confidence,
                    model_type=model_type,
                    mae_cv=mae_cv,
                    rmse_cv=rmse_cv,
                    top_features=top_features,
                    months_of_history=nonzero_months,
                    last_use_month=last_use,
                )
                all_forecasts.append(forecast)

            except Exception as exc:
                logger.warning("Failed to train %s@farm%s: %s", drug, fid, exc)
                pairs_skipped += 1

    finally:
        if run_ctx is not None:
            try:
                import mlflow
                mlflow.log_param("farm_id", farm_id)
                mlflow.log_param("months_back", months_back)
                mlflow.log_metric("pairs_trained", pairs_trained)
                mlflow.log_metric("pairs_skipped", pairs_skipped)
                mlflow.log_metric("farms_processed", len(farms_seen))
                mlflow.end_run()
            except Exception:
                pass

    report = DrugDemandReport(
        generated_at=generated_at,
        farm_id=farm_id,
        farms_processed=len(farms_seen),
        pairs_trained=pairs_trained,
        pairs_skipped_sparse=pairs_skipped,
        pairs_fallback=pairs_fallback,
        model_version=f"drug-demand-lgbm-{ts}",
        forecasts=all_forecasts,
    )
    _save_report(report, ts)
    logger.info(
        "Drug demand training complete: %d farms, %d pairs trained, %d skipped, %d fallback",
        len(farms_seen), pairs_trained, pairs_skipped, pairs_fallback,
    )
    return report


# ============================================================================
# Get recommendations for a specific farm (inference time)
# ============================================================================

def get_drug_recommendations(farm_id: int, months_back: int = 30) -> list[dict]:
    """
    Run training + inference for a specific farm and return ranked recommendations.

    Returns list of recommendation dicts sorted by recommended_order_qty DESC
    (most urgent restock first).
    """
    report = train_drug_demand(farm_id=farm_id, months_back=months_back)
    recs = []
    for fc in report.forecasts:
        recs.append({
            "drug_canonical": fc.drug_canonical,
            "forecast_1m_events": fc.forecast_1m,
            "forecast_3m_events": fc.forecast_3m,
            "recommended_order_qty": fc.recommended_order_qty,
            "order_qty_lower": fc.order_qty_lower,
            "order_qty_upper": fc.order_qty_upper,
            "confidence_level": fc.confidence_level,
            "model_type": fc.model_type,
            "mae_cv": fc.mae_cv,
            "top_features": fc.top_features,
            "months_of_history": fc.months_of_history,
            "last_use_month": fc.last_use_month,
        })
    return sorted(recs, key=lambda x: x["recommended_order_qty"], reverse=True)


# ============================================================================
# Save/load
# ============================================================================

def _save_report(report: DrugDemandReport, ts: str) -> Path:
    OUTPUT_DIR.mkdir(parents=True, exist_ok=True)
    farm_suffix = f"_farm{report.farm_id}" if report.farm_id else ""
    out_path = OUTPUT_DIR / f"drug_demand_{ts}{farm_suffix}.json"
    data = asdict(report)
    out_path.write_text(json.dumps(data, indent=2, default=str))
    logger.info("Drug demand report saved: %s", out_path)
    return out_path


def load_latest_report(farm_id: int | None = None) -> dict | None:
    """Load the most recent drug demand report from disk."""
    pattern = f"drug_demand_*_farm{farm_id}.json" if farm_id else "drug_demand_*.json"
    files = sorted(OUTPUT_DIR.glob(pattern), reverse=True)
    if not files:
        return None
    return json.loads(files[0].read_text())


# ============================================================================
# Optuna hyperparameter optimisation (Phase 3)
# ============================================================================

def optimize_hyperparams(
    farm_id: int,
    drug_canonical: str,
    months_back: int = 30,
    n_trials: int = 50,
    timeout_seconds: int = 120,
) -> dict[str, Any]:
    """Use Optuna to find optimal LightGBM hyperparameters for a specific farm×drug pair.

    Runs a TPE-sampled search over LightGBM params, evaluated via TimeSeriesSplit
    MAE. The optimal params are returned and can be passed back to _train_lgbm_for_pair
    via a future `custom_params` argument.

    Parameters
    ----------
    farm_id       : int   — target farm
    drug_canonical : str  — target drug (canonical name)
    n_trials      : int   — Optuna trials (default 50)
    timeout_seconds : int — wall-clock limit (default 120 s)

    Returns
    -------
    dict  — best hyperparameters found, or default params if Optuna unavailable.
    """
    try:
        import optuna
        import lightgbm as lgb
        optuna.logging.set_verbosity(optuna.logging.WARNING)
    except ImportError as exc:
        logger.warning("Optuna or LightGBM not installed (%s) — returning default params", exc)
        return _default_lgbm_params()

    features = build_drug_demand_features(farm_id=farm_id, months_back=months_back)
    if features.empty:
        return _default_lgbm_params()

    mask = (features["farm_id"] == farm_id) & (features["drug_canonical"] == drug_canonical)
    df_pair = features[mask].sort_values("year_month").reset_index(drop=True)

    if len(df_pair) < MIN_MONTHS_FOR_LGBM:
        logger.warning("Too few months for Optuna tuning (%d) — returning defaults", len(df_pair))
        return _default_lgbm_params()

    available_features = [c for c in FEATURE_COLS if c in df_pair.columns]
    X = df_pair[available_features].fillna(0).astype(float).values
    y = df_pair["treatment_count"].fillna(0).astype(float).values

    n_splits = min(3, max(2, len(X) // 4))
    tscv = TimeSeriesSplit(n_splits=n_splits)

    def objective(trial: "optuna.Trial") -> float:  # noqa: F821
        params = {
            "n_estimators":      trial.suggest_int("n_estimators", 50, 400),
            "max_depth":         trial.suggest_int("max_depth", 2, 6),
            "num_leaves":        trial.suggest_int("num_leaves", 8, 63),
            "learning_rate":     trial.suggest_float("learning_rate", 0.01, 0.2, log=True),
            "min_child_samples": trial.suggest_int("min_child_samples", 2, 10),
            "subsample":         trial.suggest_float("subsample", 0.5, 1.0),
            "colsample_bytree":  trial.suggest_float("colsample_bytree", 0.5, 1.0),
            "reg_alpha":         trial.suggest_float("reg_alpha", 1e-4, 1.0, log=True),
            "reg_lambda":        trial.suggest_float("reg_lambda", 1e-4, 1.0, log=True),
            "verbose": -1,
            "random_state": 42,
        }
        maes = []
        for train_idx, val_idx in tscv.split(X):
            if len(train_idx) < 3:
                continue
            m = lgb.LGBMRegressor(**params)
            m.fit(X[train_idx], y[train_idx])
            preds = np.maximum(m.predict(X[val_idx]), 0)
            maes.append(float(np.mean(np.abs(preds - y[val_idx]))))
        return float(np.mean(maes)) if maes else float("inf")

    study = optuna.create_study(direction="minimize", sampler=optuna.samplers.TPESampler(seed=42))
    study.optimize(objective, n_trials=n_trials, timeout=timeout_seconds, show_progress_bar=False)

    best = study.best_params
    best["verbose"]       = -1
    best["random_state"]  = 42
    logger.info(
        "Optuna: best MAE=%.3f for %s@farm%d after %d trials: %s",
        study.best_value, drug_canonical, farm_id, len(study.trials), best,
    )

    # Save result to disk
    OUTPUT_DIR.mkdir(parents=True, exist_ok=True)
    ts = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ")
    out = OUTPUT_DIR / f"optuna_drug_demand_{ts}_farm{farm_id}_{drug_canonical}.json"
    out.write_text(json.dumps({
        "farm_id":         farm_id,
        "drug_canonical":  drug_canonical,
        "best_value_mae":  round(study.best_value, 4),
        "best_params":     best,
        "n_trials":        len(study.trials),
        "generated_at":    ts,
    }, indent=2))
    return best


def _default_lgbm_params() -> dict[str, Any]:
    """Return the hard-coded default LightGBM params used in _train_lgbm_for_pair."""
    return {
        "n_estimators": 100,
        "max_depth": 4,
        "learning_rate": 0.1,
        "num_leaves": 15,
        "min_child_samples": 3,
        "subsample": 0.8,
        "colsample_bytree": 0.8,
        "reg_alpha": 0.1,
        "reg_lambda": 0.1,
        "verbose": -1,
        "random_state": 42,
    }


# ============================================================================
# CLI
# ============================================================================

if __name__ == "__main__":
    import argparse, sys
    logging.basicConfig(level=logging.INFO, stream=sys.stdout,
                        format="%(levelname)s %(name)s: %(message)s")

    parser = argparse.ArgumentParser(description="Train drug demand forecasting models")
    parser.add_argument("--farm", type=int, default=None, help="Farm ID (default: all enrolled)")
    parser.add_argument("--months", type=int, default=30, help="Months of history to use")
    args = parser.parse_args()

    report = train_drug_demand(farm_id=args.farm, months_back=args.months)
    print(f"\n=== Drug Demand Report ===")
    print(f"Version      : {report.model_version}")
    print(f"Generated    : {report.generated_at}")
    print(f"Farms        : {report.farms_processed}")
    print(f"Pairs trained: {report.pairs_trained}")
    print(f"Fallback     : {report.pairs_fallback}")
    print(f"Skipped      : {report.pairs_skipped_sparse}")
    if report.forecasts:
        print(f"\nTop forecasts by recommended order qty:")
        top = sorted(report.forecasts, key=lambda x: x.recommended_order_qty, reverse=True)[:5]
        for fc in top:
            print(f"  Farm {fc.farm_id} | {fc.drug_canonical:<30} | "
                  f"rec_qty={fc.recommended_order_qty:>6.1f} | "
                  f"conf={fc.confidence_level:<6} | "
                  f"model={fc.model_type}")
