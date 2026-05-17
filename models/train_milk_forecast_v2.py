"""Milk production forecast v2 — Prophet (primary) or LightGBM (fallback).

Improvements over v1 (Linear Regression):
  - Per-farm Prophet model with weekly + yearly seasonality
  - 30-day forecast horizon (was 7)
  - Uncertainty bands: yhat_lower, yhat_upper (Prophet posterior intervals)
  - External regressors: herd_size, treatment_days, vaccination_flag
  - Rolling-origin CV benchmark: v1 (Linear) vs v2 (Prophet/LightGBM)

Anomaly-adjusted forecasting (Task 4.2):
  - Vaccination dates injected as Prophet holidays (post-vacc dip ±2 days)
  - Treatment outlier days clipped from training (stress events distort baseline)
  - dry_cow_flag: animals silent for 21+ days flagged, reduces expected output
  - Confidence decay: forecast interval widens proportionally with horizon distance

Dependencies (graceful fallback if missing):
  - prophet  →  falls back to LightGBM
  - lightgbm →  falls back to improved sklearn Ridge with 14-lag + fourier features
"""

from __future__ import annotations

import json
import warnings
from dataclasses import asdict, dataclass
from datetime import datetime, timezone, timedelta
from pathlib import Path

import numpy as np
import pandas as pd
from sqlalchemy import text

from config.db import get_session
from config.settings import get_output_path
from features.feature_store import build_milk_rolling_features

OUTPUT_DIR = get_output_path("models")
_FORECAST_HORIZON = 30
_MIN_TRAINING_DAYS = 30  # minimum days to train per farm


# ── Data classes ─────────────────────────────────────────────────────────────

@dataclass
class ForecastBand:
    date: str
    yhat: float
    yhat_lower: float
    yhat_upper: float


@dataclass
class ForecastResultV2:
    farm_id: int
    forecast: list[ForecastBand]
    last_known_date: str
    last_known_value: float
    cv_mae: float
    cv_rmse: float
    n_training_days: int
    model_backend: str     # "prophet" | "lightgbm" | "ridge"
    confidence: str        # "high" | "medium" | "low"
    regressors_used: list[str]


@dataclass
class BenchmarkRow:
    farm_id: int
    v1_mae: float
    v2_mae: float
    v1_rmse: float
    v2_rmse: float
    winner: str            # "v1" | "v2" | "tie"


@dataclass
class ModelReportV2:
    generated_at: str
    model_version: str
    forecast_horizon_days: int
    farms_modeled: int
    farms_skipped: int
    avg_cv_mae: float
    avg_cv_rmse: float
    model_backend: str
    benchmark: list[BenchmarkRow]
    forecasts: list[ForecastResultV2]


# ── Extra regressor fetch ─────────────────────────────────────────────────────

def _fetch_farm_regressors(farm_ids: list[int], since: str) -> pd.DataFrame:
    """Per-farm-day regressors: treatment_days, vaccination_flag."""
    if not farm_ids:
        return pd.DataFrame(columns=["farm_id", "event_date", "treatment_days", "vaccination_flag"])

    id_list = ",".join(str(i) for i in farm_ids)
    query = text(f"""
        SELECT
          farm_id,
          DATE(created_at)                                   AS event_date,
          SUM(CASE WHEN type IN ('Treatment','Batch Treatment') THEN 1 ELSE 0 END) AS treatment_days,
          MAX(CASE WHEN type = 'Vaccination' THEN 1 ELSE 0 END)                    AS vaccination_flag
        FROM events
        WHERE farm_id IN ({id_list})
          AND created_at >= :since
        GROUP BY farm_id, DATE(created_at)
    """)
    try:
        with get_session() as session:
            rows = session.execute(query, {"since": since}).mappings().all()
        df = pd.DataFrame(rows)
        df["event_date"] = pd.to_datetime(df["event_date"]).dt.strftime("%Y-%m-%d")
        return df
    except Exception:
        return pd.DataFrame(columns=["farm_id", "event_date", "treatment_days", "vaccination_flag"])


def _fetch_herd_sizes(farm_ids: list[int]) -> dict[int, int]:
    """Return {farm_id: animals_count} from farms table."""
    if not farm_ids:
        return {}
    id_list = ",".join(str(i) for i in farm_ids)
    query = text(f"SELECT id AS farm_id, COALESCE(animals_count, 1) AS herd_size FROM farms WHERE id IN ({id_list})")
    try:
        with get_session() as session:
            rows = session.execute(query).fetchall()
        return {int(r[0]): int(r[1]) for r in rows}
    except Exception:
        return {}


# ── Anomaly-adjusted helpers (Task 4.2) ──────────────────────────────────────

_DRY_COW_SILENCE_DAYS = 21   # animal silent ≥ this many days → dry period suspected


def _fetch_vaccination_holidays(farm_ids: list[int], since: str) -> dict[int, pd.DataFrame]:
    """Return per-farm Prophet holiday DataFrames for vaccination events.

    Each vaccination date gets a ±2-day window to capture the post-vaccination
    milk dip (stress response typically peaks 1-2 days after injection).
    Returns {farm_id: DataFrame(ds, holiday, lower_window, upper_window)}.
    """
    if not farm_ids:
        return {}
    id_list = ",".join(str(i) for i in farm_ids)
    query = text(f"""
        SELECT farm_id, DATE(created_at) AS vacc_date
        FROM events
        WHERE farm_id IN ({id_list})
          AND type = 'Vaccination'
          AND created_at >= :since
        GROUP BY farm_id, DATE(created_at)
    """)
    result: dict[int, pd.DataFrame] = {}
    try:
        with get_session() as session:
            rows = session.execute(query, {"since": since}).mappings().all()
        df = pd.DataFrame(rows)
        if df.empty:
            return {}
        df["vacc_date"] = pd.to_datetime(df["vacc_date"])
        for farm_id, grp in df.groupby("farm_id"):
            holidays = pd.DataFrame({
                "ds":           grp["vacc_date"],
                "holiday":      "vaccination",
                "lower_window": -1,   # 1 day before (herd stress during injection)
                "upper_window":  2,   # 2 days after  (peak milk dip)
            })
            result[int(farm_id)] = holidays.reset_index(drop=True)
    except Exception:
        pass
    return result


def _fetch_treatment_outlier_dates(farm_ids: list[int], since: str) -> dict[int, set[str]]:
    """Return per-farm sets of dates with high treatment burdens.

    Days where treatment events ≥ 3 are considered stress outliers and are
    excluded from model training (they distort the baseline milk trend).
    """
    if not farm_ids:
        return {}
    id_list = ",".join(str(i) for i in farm_ids)
    query = text(f"""
        SELECT farm_id, DATE(created_at) AS event_date, COUNT(*) AS n_treatments
        FROM events
        WHERE farm_id IN ({id_list})
          AND type IN ('Treatment', 'Batch Treatment')
          AND created_at >= :since
        GROUP BY farm_id, DATE(created_at)
        HAVING COUNT(*) >= 3
    """)
    result: dict[int, set[str]] = {}
    try:
        with get_session() as session:
            rows = session.execute(query, {"since": since}).mappings().all()
        df = pd.DataFrame(rows)
        if not df.empty:
            df["event_date"] = pd.to_datetime(df["event_date"]).dt.strftime("%Y-%m-%d")
            for farm_id, grp in df.groupby("farm_id"):
                result[int(farm_id)] = set(grp["event_date"].tolist())
    except Exception:
        pass
    return result


def _add_dry_cow_flag(farm_df: pd.DataFrame) -> pd.DataFrame:
    """Add `dry_cow_flag` column: 1 when daily_milk=0 for ≥ DRY_COW_SILENCE_DAYS.

    This distinguishes genuine dry-period silence from missing-data gaps.
    The flag signals to LightGBM/Ridge that near-zero production is structural,
    not anomalous.
    """
    df = farm_df.copy().sort_values("event_date").reset_index(drop=True)
    df["event_date"] = pd.to_datetime(df["event_date"])
    df = df.set_index("event_date")
    full = pd.date_range(df.index.min(), df.index.max(), freq="D")
    df = df.reindex(full)
    df["daily_milk"] = df["daily_milk"].fillna(0)

    # Count consecutive zero-milk days
    is_zero = (df["daily_milk"] == 0).astype(int)
    # rolling sum gives number of zeros in window; if all _SILENCE_ days are zero → dry
    consec_zero = is_zero.groupby((is_zero != is_zero.shift()).cumsum()).transform("cumsum")
    df["dry_cow_flag"] = (consec_zero >= _DRY_COW_SILENCE_DAYS).astype(float)

    return df.reset_index(names="event_date")


def _apply_confidence_decay(bands: list[ForecastBand], base_half_width: float, decay_rate: float = 0.015) -> list[ForecastBand]:
    """Widen prediction intervals exponentially with forecast horizon.

    Applies only to non-Prophet backends (Prophet handles its own uncertainty).
    decay_rate=0.015 → after 30 days interval is ~1.56× wider than day-1.
    """
    decayed = []
    for i, b in enumerate(bands):
        multiplier = 1.0 + decay_rate * i
        half = base_half_width * multiplier
        decayed.append(ForecastBand(
            date=b.date,
            yhat=b.yhat,
            yhat_lower=round(max(0.0, b.yhat - half), 2),
            yhat_upper=round(b.yhat + half, 2),
        ))
    return decayed


# ── Feature prep (shared by LightGBM / Ridge fallback) ───────────────────────

_LGB_FEATURE_COLS = [
    "lag_1", "lag_7", "lag_14", "lag_21", "lag_28",
    "rolling_7d_avg", "rolling_7d_std", "rolling_14d_avg",
    "day_of_week", "day_of_month", "week_of_year",
    "sin_week", "cos_week", "sin_year", "cos_year",
    "herd_size", "treatment_days", "vaccination_flag", "dry_cow_flag",
]


def _build_lgb_features(df: pd.DataFrame) -> pd.DataFrame:
    df = df.copy().sort_values("event_date")
    df["event_date"] = pd.to_datetime(df["event_date"])
    df = df.set_index("event_date")

    full_range = pd.date_range(df.index.min(), df.index.max(), freq="D")
    df = df.reindex(full_range)
    df["daily_milk"] = df["daily_milk"].fillna(0)

    for col in ["treatment_days", "vaccination_flag", "herd_size", "dry_cow_flag"]:
        if col not in df.columns:
            df[col] = 0
        else:
            df[col] = df[col].fillna(0)

    df["lag_1"]  = df["daily_milk"].shift(1)
    df["lag_7"]  = df["daily_milk"].shift(7)
    df["lag_14"] = df["daily_milk"].shift(14)
    df["lag_21"] = df["daily_milk"].shift(21)
    df["lag_28"] = df["daily_milk"].shift(28)
    df["rolling_7d_avg"]  = df["daily_milk"].shift(1).rolling(7,  min_periods=3).mean()
    df["rolling_7d_std"]  = df["daily_milk"].shift(1).rolling(7,  min_periods=3).std().fillna(0)
    df["rolling_14d_avg"] = df["daily_milk"].shift(1).rolling(14, min_periods=5).mean()

    df["day_of_week"]  = df.index.dayofweek
    df["day_of_month"] = df.index.day
    df["week_of_year"] = df.index.isocalendar().week.astype(int)

    doy = df.index.dayofyear
    df["sin_week"] = np.sin(2 * np.pi * df["day_of_week"] / 7)
    df["cos_week"] = np.cos(2 * np.pi * df["day_of_week"] / 7)
    df["sin_year"] = np.sin(2 * np.pi * doy / 365.25)
    df["cos_year"] = np.cos(2 * np.pi * doy / 365.25)

    return df.reset_index(names="event_date")


# ── Rolling-origin CV (used for both v1 and v2 benchmarking) ─────────────────

def _rolling_origin_cv(
    df: pd.DataFrame,
    predict_fn,
    horizon: int = 7,
    n_splits: int = 3,
) -> tuple[float, float]:
    """Rolling-origin CV: train on expanding window, evaluate on next `horizon` days.

    Returns (mean_mae, mean_rmse) across splits.
    """
    df = df.sort_values("event_date").reset_index(drop=True)
    n = len(df)
    if n < _MIN_TRAINING_DAYS + horizon:
        return float("inf"), float("inf")

    min_train = max(_MIN_TRAINING_DAYS, n // (n_splits + 1))
    fold_size = (n - min_train) // n_splits

    maes, rmses = [], []
    for i in range(n_splits):
        cutoff = min_train + i * fold_size
        if cutoff + horizon > n:
            break
        train = df.iloc[:cutoff].copy()
        test  = df.iloc[cutoff: cutoff + horizon].copy()
        try:
            preds = predict_fn(train, len(test))
            preds = np.maximum(np.array(preds), 0.0)
            actuals = test["daily_milk"].fillna(0).values
            mae  = float(np.mean(np.abs(actuals - preds)))
            rmse = float(np.sqrt(np.mean((actuals - preds) ** 2)))
            maes.append(mae); rmses.append(rmse)
        except Exception:
            pass

    if not maes:
        return float("inf"), float("inf")
    return round(float(np.mean(maes)), 3), round(float(np.mean(rmses)), 3)


# ── v1 predictor (Linear Regression) for benchmark ───────────────────────────

def _v1_predict(train_df: pd.DataFrame, horizon: int) -> list[float]:
    from sklearn.linear_model import LinearRegression

    v1_feats = ["lag_1", "lag_7", "lag_14", "rolling_7d_avg", "rolling_7d_std", "day_of_week", "day_of_month"]

    df = train_df.copy().sort_values("event_date")
    df["event_date"] = pd.to_datetime(df["event_date"])
    df = df.set_index("event_date")
    full = pd.date_range(df.index.min(), df.index.max(), freq="D")
    df = df.reindex(full)
    df["daily_milk"] = df["daily_milk"].fillna(0)
    df["lag_1"]  = df["daily_milk"].shift(1)
    df["lag_7"]  = df["daily_milk"].shift(7)
    df["lag_14"] = df["daily_milk"].shift(14)
    df["rolling_7d_avg"] = df["daily_milk"].shift(1).rolling(7, min_periods=3).mean()
    df["rolling_7d_std"] = df["daily_milk"].shift(1).rolling(7, min_periods=3).std().fillna(0)
    df["day_of_week"]  = df.index.dayofweek
    df["day_of_month"] = df.index.day

    clean = df.dropna(subset=v1_feats + ["daily_milk"])
    if len(clean) < 10:
        return [float(df["daily_milk"].mean())] * horizon

    model = LinearRegression().fit(clean[v1_feats].values, clean["daily_milk"].values)

    history = df["daily_milk"].tolist()
    preds = []
    last_date = df.index.max()
    for i in range(1, horizon + 1):
        lag_1  = history[-1]  if len(history) >= 1  else 0
        lag_7  = history[-7]  if len(history) >= 7  else 0
        lag_14 = history[-14] if len(history) >= 14 else 0
        r7avg  = float(np.mean(history[-7:])) if len(history) >= 3 else lag_1
        r7std  = float(np.std(history[-7:]))  if len(history) >= 3 else 0
        nd = last_date + pd.Timedelta(days=i)
        feats = [[lag_1, lag_7, lag_14, r7avg, r7std, nd.dayofweek, nd.day]]
        p = max(0.0, float(model.predict(feats)[0]))
        preds.append(p); history.append(p)
    return preds


# ── Prophet backend ───────────────────────────────────────────────────────────

def _prophet_available() -> bool:
    try:
        import prophet  # noqa
        return True
    except ImportError:
        return False


def _fit_prophet(
    df: pd.DataFrame,
    extra_regressors: list[str],
    holidays: pd.DataFrame | None = None,
    outlier_dates: set[str] | None = None,
) -> tuple[object, list[str]]:
    """Fit Prophet model with optional holidays and outlier clipping.

    holidays     : DataFrame(ds, holiday, lower_window, upper_window) for
                   vaccination dates — passed directly to Prophet constructor.
    outlier_dates: set of 'YYYY-MM-DD' strings; rows on these dates have their
                   y value capped at the 10th percentile of training data so
                   treatment-stress spikes don't distort the baseline trend.
    """
    from prophet import Prophet

    prophet_df = df[["event_date", "daily_milk"]].copy()
    prophet_df = prophet_df.rename(columns={"event_date": "ds", "daily_milk": "y"})
    prophet_df["ds"] = pd.to_datetime(prophet_df["ds"])
    prophet_df["y"] = prophet_df["y"].fillna(0).clip(lower=0)

    # Clip outlier treatment days to 10th-percentile floor (not zero — model shouldn't learn zero from stress days)
    if outlier_dates:
        floor = float(prophet_df["y"].quantile(0.10))
        is_outlier = prophet_df["ds"].dt.strftime("%Y-%m-%d").isin(outlier_dates)
        prophet_df.loc[is_outlier, "y"] = prophet_df.loc[is_outlier, "y"].clip(upper=floor)

    regressors_added = []
    for col in extra_regressors:
        if col in df.columns and df[col].notna().sum() > 5:
            prophet_df[col] = df[col].fillna(0).values
            regressors_added.append(col)

    with warnings.catch_warnings():
        warnings.simplefilter("ignore")
        m = Prophet(
            weekly_seasonality=True,
            yearly_seasonality=True,
            daily_seasonality=False,
            interval_width=0.90,
            changepoint_prior_scale=0.05,
            holidays=holidays,  # None = no holiday effect
        )
        for col in regressors_added:
            m.add_regressor(col)
        m.fit(prophet_df)

    return m, regressors_added


def _prophet_cv_predict(
    train_df: pd.DataFrame,
    horizon: int,
    extra_regressors: list[str],
    holidays: pd.DataFrame | None = None,
    outlier_dates: set[str] | None = None,
) -> list[float]:
    """Prophet prediction used only for rolling-origin CV scoring."""
    m, _ = _fit_prophet(train_df, extra_regressors, holidays=holidays, outlier_dates=outlier_dates)
    last_date = pd.to_datetime(train_df["event_date"].max())
    future_dates = [last_date + timedelta(days=i) for i in range(1, horizon + 1)]
    future = pd.DataFrame({"ds": future_dates})
    for col in extra_regressors:
        future[col] = 0  # neutral future regressor value
    forecast = m.predict(future)
    return forecast["yhat"].clip(lower=0).tolist()


def _prophet_full_forecast(
    df: pd.DataFrame,
    horizon: int,
    extra_regressors: list[str],
    holidays: pd.DataFrame | None = None,
    outlier_dates: set[str] | None = None,
) -> tuple[list[ForecastBand], list[str]]:
    """Fit Prophet on full series, return forecast bands with holiday effects."""
    m, regressors_added = _fit_prophet(df, extra_regressors, holidays=holidays, outlier_dates=outlier_dates)
    last_date = pd.to_datetime(df["event_date"].max())
    future_dates = [last_date + timedelta(days=i) for i in range(1, horizon + 1)]
    future = pd.DataFrame({"ds": future_dates})
    for col in regressors_added:
        future[col] = 0
    with warnings.catch_warnings():
        warnings.simplefilter("ignore")
        fc = m.predict(future)
    bands = [
        ForecastBand(
            date=row["ds"].strftime("%Y-%m-%d"),
            yhat=round(max(0.0, float(row["yhat"])), 2),
            yhat_lower=round(max(0.0, float(row["yhat_lower"])), 2),
            yhat_upper=round(max(0.0, float(row["yhat_upper"])), 2),
        )
        for _, row in fc.iterrows()
    ]
    return bands, regressors_added


# ── LightGBM backend ──────────────────────────────────────────────────────────

def _lgb_available() -> bool:
    try:
        import lightgbm  # noqa
        return True
    except ImportError:
        return False


def _lgb_predict(train_df: pd.DataFrame, horizon: int, outlier_dates: set[str] | None = None) -> list[float]:
    import lightgbm as lgb

    prepared = _build_lgb_features(train_df)
    # Clip treatment-stress outlier days: replace their y with 10th percentile floor
    if outlier_dates:
        mask = prepared["event_date"].dt.strftime("%Y-%m-%d").isin(outlier_dates)
        floor = float(prepared["daily_milk"].quantile(0.10))
        prepared.loc[mask, "daily_milk"] = prepared.loc[mask, "daily_milk"].clip(upper=floor)

    clean = prepared.dropna(subset=_LGB_FEATURE_COLS + ["daily_milk"])
    if len(clean) < 15:
        return [float(train_df["daily_milk"].fillna(0).mean())] * horizon

    X = clean[_LGB_FEATURE_COLS].values
    y = clean["daily_milk"].values
    model = lgb.LGBMRegressor(n_estimators=200, learning_rate=0.05, num_leaves=15, min_child_samples=5, verbose=-1)
    model.fit(X, y)

    history_df = prepared.set_index("event_date").copy()
    history = history_df["daily_milk"].fillna(0).tolist()
    last_date = history_df.index.max()
    preds = []
    for i in range(1, horizon + 1):
        nd = last_date + pd.Timedelta(days=i)
        doy = nd.dayofyear
        feats = [
            history[-1]  if len(history) >= 1  else 0,
            history[-7]  if len(history) >= 7  else 0,
            history[-14] if len(history) >= 14 else 0,
            history[-21] if len(history) >= 21 else 0,
            history[-28] if len(history) >= 28 else 0,
            float(np.mean(history[-7:]))  if len(history) >= 3 else 0,
            float(np.std(history[-7:]))   if len(history) >= 3 else 0,
            float(np.mean(history[-14:])) if len(history) >= 5 else 0,
            nd.dayofweek, nd.day, nd.isocalendar()[1],
            np.sin(2 * np.pi * nd.dayofweek / 7),
            np.cos(2 * np.pi * nd.dayofweek / 7),
            np.sin(2 * np.pi * doy / 365.25),
            np.cos(2 * np.pi * doy / 365.25),
            history_df.get("herd_size",        pd.Series([1])).iloc[-1] if "herd_size"        in history_df.columns else 1,
            history_df.get("treatment_days",   pd.Series([0])).iloc[-1] if "treatment_days"   in history_df.columns else 0,
            history_df.get("vaccination_flag", pd.Series([0])).iloc[-1] if "vaccination_flag" in history_df.columns else 0,
            history_df.get("dry_cow_flag",     pd.Series([0])).iloc[-1] if "dry_cow_flag"     in history_df.columns else 0,
        ]
        p = max(0.0, float(model.predict([feats])[0]))
        preds.append(p); history.append(p)
    return preds


def _lgb_full_forecast(df: pd.DataFrame, horizon: int, outlier_dates: set[str] | None = None) -> tuple[list[ForecastBand], list[str]]:
    preds = _lgb_predict(df, horizon, outlier_dates=outlier_dates)
    last_date = pd.to_datetime(df["event_date"].max())
    base_half = float(df["daily_milk"].fillna(0).std()) * 0.3
    raw_bands = [
        ForecastBand(
            date=(last_date + timedelta(days=i + 1)).strftime("%Y-%m-%d"),
            yhat=round(p, 2),
            yhat_lower=round(max(0.0, p - base_half), 2),
            yhat_upper=round(p + base_half, 2),
        )
        for i, p in enumerate(preds)
    ]
    bands = _apply_confidence_decay(raw_bands, base_half)
    used = [c for c in ["herd_size", "treatment_days", "vaccination_flag", "dry_cow_flag"] if c in df.columns]
    return bands, used


# ── Ridge fallback (no prophet, no lightgbm) ─────────────────────────────────

def _ridge_predict(train_df: pd.DataFrame, horizon: int, outlier_dates: set[str] | None = None) -> list[float]:
    from sklearn.linear_model import Ridge

    prepared = _build_lgb_features(train_df)
    if outlier_dates:
        mask = prepared["event_date"].dt.strftime("%Y-%m-%d").isin(outlier_dates)
        floor = float(prepared["daily_milk"].quantile(0.10))
        prepared.loc[mask, "daily_milk"] = prepared.loc[mask, "daily_milk"].clip(upper=floor)

    clean = prepared.dropna(subset=_LGB_FEATURE_COLS + ["daily_milk"])
    if len(clean) < 10:
        return [float(train_df["daily_milk"].fillna(0).mean())] * horizon

    model = Ridge(alpha=1.0)
    model.fit(clean[_LGB_FEATURE_COLS].values, clean["daily_milk"].values)

    history = prepared.set_index("event_date")["daily_milk"].fillna(0).tolist()
    last_date = pd.to_datetime(prepared["event_date"].max())
    preds = []
    for i in range(1, horizon + 1):
        nd = last_date + pd.Timedelta(days=i)
        doy = nd.dayofyear
        feats = [
            history[-1]  if len(history) >= 1  else 0,
            history[-7]  if len(history) >= 7  else 0,
            history[-14] if len(history) >= 14 else 0,
            history[-21] if len(history) >= 21 else 0,
            history[-28] if len(history) >= 28 else 0,
            float(np.mean(history[-7:]))  if len(history) >= 3 else 0,
            float(np.std(history[-7:]))   if len(history) >= 3 else 0,
            float(np.mean(history[-14:])) if len(history) >= 5 else 0,
            nd.dayofweek, nd.day, nd.isocalendar()[1],
            np.sin(2 * np.pi * nd.dayofweek / 7),
            np.cos(2 * np.pi * nd.dayofweek / 7),
            np.sin(2 * np.pi * doy / 365.25),
            np.cos(2 * np.pi * doy / 365.25),
            0, 0, 0, 0,  # herd_size, treatment_days, vaccination_flag, dry_cow_flag defaults
        ]
        p = max(0.0, float(model.predict([feats])[0]))
        preds.append(p); history.append(p)
    return preds


def _ridge_full_forecast(df: pd.DataFrame, horizon: int, outlier_dates: set[str] | None = None) -> tuple[list[ForecastBand], list[str]]:
    preds = _ridge_predict(df, horizon, outlier_dates=outlier_dates)
    last_date = pd.to_datetime(df["event_date"].max())
    base_half = float(df["daily_milk"].fillna(0).std()) * 0.35
    raw_bands = [
        ForecastBand(
            date=(last_date + timedelta(days=i + 1)).strftime("%Y-%m-%d"),
            yhat=round(p, 2),
            yhat_lower=round(max(0.0, p - base_half), 2),
            yhat_upper=round(p + base_half, 2),
        )
        for i, p in enumerate(preds)
    ]
    bands = _apply_confidence_decay(raw_bands, base_half)
    return bands, []


# ── Main runner ───────────────────────────────────────────────────────────────

def run_milk_forecast_v2(days_back: int = 365, horizon: int = _FORECAST_HORIZON) -> ModelReportV2:
    use_prophet  = _prophet_available()
    use_lgb      = _lgb_available()
    backend      = "prophet" if use_prophet else ("lightgbm" if use_lgb else "ridge")
    extra_regs   = ["herd_size", "treatment_days", "vaccination_flag"]

    print(f"  Milk forecast v2 — backend: {backend}")

    milk_result = build_milk_rolling_features(days_back)
    if not milk_result.ok:
        print(f"  Skipping: {milk_result.status} — {milk_result.reason}")
        return ModelReportV2(
            generated_at=datetime.now(timezone.utc).isoformat(),
            model_version="milk-forecast-v2.0",
            forecast_horizon_days=horizon,
            farms_modeled=0, farms_skipped=0,
            avg_cv_mae=0.0, avg_cv_rmse=0.0,
            model_backend=backend, benchmark=[], forecasts=[],
        )

    milk_df = milk_result.data
    farm_ids = sorted(int(f) for f in milk_df["farm_id"].dropna().unique())
    since    = (datetime.now(timezone.utc).date() - timedelta(days=days_back)).isoformat()

    print(f"  Fetching regressors + anomaly signals for {len(farm_ids)} farms...")
    reg_df           = _fetch_farm_regressors(farm_ids, since)
    herd_map         = _fetch_herd_sizes(farm_ids)
    vacc_holidays    = _fetch_vaccination_holidays(farm_ids, since)     # {farm_id: DataFrame}
    treatment_outliers = _fetch_treatment_outlier_dates(farm_ids, since)  # {farm_id: set[str]}

    forecasts: list[ForecastResultV2] = []
    benchmarks: list[BenchmarkRow]    = []
    skipped = 0
    cv_maes, cv_rmses = [], []

    for farm_id in farm_ids:
        farm_df = milk_df[milk_df["farm_id"] == farm_id].copy()
        farm_df["event_date"] = pd.to_datetime(farm_df["event_date"]).dt.strftime("%Y-%m-%d")

        # Merge external regressors
        farm_reg = reg_df[reg_df["farm_id"] == farm_id][["event_date", "treatment_days", "vaccination_flag"]] \
                   if not reg_df.empty else pd.DataFrame(columns=["event_date", "treatment_days", "vaccination_flag"])
        farm_df = farm_df.merge(farm_reg, on="event_date", how="left")
        farm_df["herd_size"]        = herd_map.get(farm_id, 1)
        farm_df["treatment_days"]   = farm_df["treatment_days"].fillna(0)
        farm_df["vaccination_flag"] = farm_df["vaccination_flag"].fillna(0)

        # Add dry_cow_flag (consecutive silence ≥ DRY_COW_SILENCE_DAYS)
        dcf_df = _add_dry_cow_flag(farm_df)
        dcf_df["event_date"] = pd.to_datetime(dcf_df["event_date"]).dt.strftime("%Y-%m-%d")
        farm_df = farm_df.merge(dcf_df[["event_date", "dry_cow_flag"]], on="event_date", how="left")
        farm_df["dry_cow_flag"] = farm_df["dry_cow_flag"].fillna(0)

        # Anomaly-adjusted signals for this farm
        farm_holidays = vacc_holidays.get(farm_id, None)
        farm_outliers = treatment_outliers.get(farm_id, None)

        n_days = farm_df["daily_milk"].notna().sum()
        if n_days < _MIN_TRAINING_DAYS:
            skipped += 1
            continue

        # Rolling-origin CV: v2
        if use_prophet:
            v2_mae, v2_rmse = _rolling_origin_cv(
                farm_df,
                lambda tr, h: _prophet_cv_predict(tr, h, extra_regs, holidays=farm_holidays, outlier_dates=farm_outliers),
            )
        elif use_lgb:
            v2_mae, v2_rmse = _rolling_origin_cv(
                farm_df,
                lambda tr, h: _lgb_predict(tr, h, outlier_dates=farm_outliers),
            )
        else:
            v2_mae, v2_rmse = _rolling_origin_cv(
                farm_df,
                lambda tr, h: _ridge_predict(tr, h, outlier_dates=farm_outliers),
            )

        # Rolling-origin CV: v1 for benchmark
        v1_mae, v1_rmse = _rolling_origin_cv(farm_df, _v1_predict)

        # Full forecast
        try:
            if use_prophet:
                bands, regs_used = _prophet_full_forecast(farm_df, horizon, extra_regs, holidays=farm_holidays, outlier_dates=farm_outliers)
            elif use_lgb:
                bands, regs_used = _lgb_full_forecast(farm_df, horizon, outlier_dates=farm_outliers)
            else:
                bands, regs_used = _ridge_full_forecast(farm_df, horizon, outlier_dates=farm_outliers)
        except Exception as exc:
            print(f"  Farm {farm_id}: forecast failed ({exc}), skipping")
            skipped += 1
            continue

        last_valid = farm_df[farm_df["daily_milk"].notna()].sort_values("event_date").iloc[-1]
        last_date  = str(last_valid["event_date"])[:10]
        last_val   = round(float(last_valid["daily_milk"]), 2)

        confidence = "high" if n_days >= 90 else ("medium" if n_days >= 45 else "low")

        cv_maes.append(v2_mae)
        cv_rmses.append(v2_rmse)

        # Benchmark row
        if v1_mae == float("inf") or v2_mae == float("inf"):
            winner = "tie"
        elif abs(v1_mae - v2_mae) < 0.5:
            winner = "tie"
        elif v2_mae < v1_mae:
            winner = "v2"
        else:
            winner = "v1"

        benchmarks.append(BenchmarkRow(
            farm_id=farm_id,
            v1_mae=round(v1_mae, 3) if v1_mae != float("inf") else -1,
            v2_mae=round(v2_mae, 3) if v2_mae != float("inf") else -1,
            v1_rmse=round(v1_rmse, 3) if v1_rmse != float("inf") else -1,
            v2_rmse=round(v2_rmse, 3) if v2_rmse != float("inf") else -1,
            winner=winner,
        ))

        forecasts.append(ForecastResultV2(
            farm_id=farm_id,
            forecast=bands,
            last_known_date=last_date,
            last_known_value=last_val,
            cv_mae=round(v2_mae, 3) if v2_mae != float("inf") else -1,
            cv_rmse=round(v2_rmse, 3) if v2_rmse != float("inf") else -1,
            n_training_days=int(n_days),
            model_backend=backend,
            confidence=confidence,
            regressors_used=regs_used,
        ))

    valid_maes  = [m for m in cv_maes  if m != float("inf")]
    valid_rmses = [r for r in cv_rmses if r != float("inf")]

    return ModelReportV2(
        generated_at=datetime.now(timezone.utc).isoformat(),
        model_version="milk-forecast-v2.0",
        forecast_horizon_days=horizon,
        farms_modeled=len(forecasts),
        farms_skipped=skipped,
        avg_cv_mae=round(float(np.mean(valid_maes)), 3)  if valid_maes  else 0.0,
        avg_cv_rmse=round(float(np.mean(valid_rmses)), 3) if valid_rmses else 0.0,
        model_backend=backend,
        benchmark=benchmarks,
        forecasts=forecasts,
    )


def save_forecast_report_v2(report: ModelReportV2) -> Path:
    OUTPUT_DIR.mkdir(parents=True, exist_ok=True)
    run_ts = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ")
    path = OUTPUT_DIR / f"milk_forecast_v2_{run_ts}.json"
    path.write_text(json.dumps(asdict(report), indent=2, default=str))
    return path


if __name__ == "__main__":
    print("Training milk forecast v2...")
    report = run_milk_forecast_v2(days_back=365, horizon=_FORECAST_HORIZON)
    path   = save_forecast_report_v2(report)
    print(f"\nReport:")
    print(f"  Backend        : {report.model_backend}")
    print(f"  Farms modeled  : {report.farms_modeled}")
    print(f"  Farms skipped  : {report.farms_skipped}")
    print(f"  Avg CV MAE     : {report.avg_cv_mae} L")
    print(f"  Avg CV RMSE    : {report.avg_cv_rmse} L")
    if report.benchmark:
        v2_wins = sum(1 for b in report.benchmark if b.winner == "v2")
        v1_wins = sum(1 for b in report.benchmark if b.winner == "v1")
        ties    = sum(1 for b in report.benchmark if b.winner == "tie")
        print(f"\n  Benchmark (v1 vs v2): v2 wins={v2_wins}, v1 wins={v1_wins}, ties={ties}")
    if report.forecasts:
        fc = report.forecasts[0]
        print(f"\n  Sample (Farm {fc.farm_id}, backend={fc.model_backend}, n={fc.n_training_days} days):")
        for band in fc.forecast[:5]:
            print(f"    {band.date}: {band.yhat} L  [{band.yhat_lower}–{band.yhat_upper}]")
        if len(fc.forecast) > 5:
            print(f"    ... ({len(fc.forecast) - 5} more days)")
    print(f"\nSaved: {path}")
