"""Milk production baseline forecast model (Linear Regression + 7-day ahead)."""

from __future__ import annotations

import json
from dataclasses import dataclass, asdict
from pathlib import Path
from datetime import datetime, timezone

import numpy as np
import pandas as pd
from sklearn.linear_model import LinearRegression
from sklearn.metrics import mean_absolute_error, mean_squared_error
from sklearn.model_selection import TimeSeriesSplit

from features.feature_store import build_milk_rolling_features
from config.settings import get_output_path


OUTPUT_DIR = get_output_path("models")


# ============================================================================
# Data Classes
# ============================================================================

@dataclass
class ForecastResult:
    """7-day ahead milk forecast for one farm."""
    farm_id: int
    forecast_dates: list[str]
    forecast_values: list[float]         # predicted litres per day
    last_known_date: str
    last_known_value: float
    model_mae: float
    model_rmse: float
    confidence: str                      # 'high' | 'medium' | 'low' (based on training data)


@dataclass
class ModelReport:
    """Summary of the full forecast training run."""
    generated_at: str
    farms_modeled: int
    farms_skipped: int
    avg_mae: float
    avg_rmse: float
    forecast_horizon_days: int
    forecasts: list[ForecastResult]


# ============================================================================
# Feature Engineering
# ============================================================================

def _prepare_farm_features(df: pd.DataFrame) -> pd.DataFrame:
    """
    Prepare time-series features for a single farm's milk series.

    Features: lag_1, lag_7, lag_14, rolling_7d_avg, rolling_7d_std, day_of_week, day_of_month
    """
    df = df.copy().sort_values("event_date")
    df["event_date"] = pd.to_datetime(df["event_date"])
    df = df.set_index("event_date")

    # Reindex to fill date gaps with NaN
    full_range = pd.date_range(df.index.min(), df.index.max(), freq="D")
    df = df.reindex(full_range)
    df["daily_milk"] = df["daily_milk"].fillna(0)

    # Time features
    df["day_of_week"] = df.index.dayofweek
    df["day_of_month"] = df.index.day

    # Lag features
    df["lag_1"] = df["daily_milk"].shift(1)
    df["lag_7"] = df["daily_milk"].shift(7)
    df["lag_14"] = df["daily_milk"].shift(14)

    # Rolling stats
    df["rolling_7d_avg"] = df["daily_milk"].shift(1).rolling(7, min_periods=3).mean()
    df["rolling_7d_std"] = df["daily_milk"].shift(1).rolling(7, min_periods=3).std().fillna(0)

    return df.reset_index(names="event_date")


FEATURE_COLS = ["lag_1", "lag_7", "lag_14", "rolling_7d_avg", "rolling_7d_std", "day_of_week", "day_of_month"]


def _train_farm_model(df: pd.DataFrame) -> tuple[LinearRegression | None, float, float]:
    """Train Linear Regression with TimeSeriesSplit CV. Returns model, MAE, RMSE."""
    df_clean = df.dropna(subset=FEATURE_COLS + ["daily_milk"])
    if len(df_clean) < 20:
        return None, float("inf"), float("inf")

    X = df_clean[FEATURE_COLS].values
    y = df_clean["daily_milk"].values

    tscv = TimeSeriesSplit(n_splits=3)
    maes, rmses = [], []

    for train_idx, val_idx in tscv.split(X):
        model = LinearRegression()
        model.fit(X[train_idx], y[train_idx])
        preds = model.predict(X[val_idx])
        preds = np.maximum(preds, 0)  # no negative milk
        maes.append(mean_absolute_error(y[val_idx], preds))
        rmses.append(mean_squared_error(y[val_idx], preds) ** 0.5)

    # Final model on all data
    final_model = LinearRegression()
    final_model.fit(X, y)

    return final_model, round(float(np.mean(maes)), 2), round(float(np.mean(rmses)), 2)


def _generate_forecast(
    model: LinearRegression,
    df: pd.DataFrame,
    horizon: int = 7,
) -> tuple[list[str], list[float]]:
    """
    Iteratively forecast `horizon` days ahead using the fitted model.
    Uses last known row as seed, appending each prediction as next lag.
    """
    df = df.sort_values("event_date").set_index("event_date")
    full_range = pd.date_range(df.index.min(), df.index.max(), freq="D")
    df = df.reindex(full_range)
    df["daily_milk"] = df["daily_milk"].fillna(0)

    last_date = df.index.max()
    history = df["daily_milk"].values.tolist()

    forecast_dates = []
    forecast_values = []

    for i in range(1, horizon + 1):
        next_date = last_date + pd.Timedelta(days=i)
        forecast_dates.append(next_date.strftime("%Y-%m-%d"))

        lag_1 = history[-1] if len(history) >= 1 else 0
        lag_7 = history[-7] if len(history) >= 7 else 0
        lag_14 = history[-14] if len(history) >= 14 else 0
        rolling_7d = np.mean(history[-7:]) if len(history) >= 3 else lag_1
        rolling_std = float(np.std(history[-7:])) if len(history) >= 3 else 0.0
        dow = next_date.dayofweek
        dom = next_date.day

        features = [[lag_1, lag_7, lag_14, rolling_7d, rolling_std, dow, dom]]
        pred = max(0.0, float(model.predict(features)[0]))
        forecast_values.append(round(pred, 2))
        history.append(pred)

    return forecast_dates, forecast_values


# ============================================================================
# Main Training Runner
# ============================================================================

def run_milk_forecast(days_back: int = 365, horizon: int = 7) -> ModelReport:
    """
    Train per-farm milk forecast models and generate `horizon`-day forecasts.

    Args:
        days_back: Training window in days
        horizon: Forecast horizon in days (default: 7)
    """
    print(f"  Loading milk rolling features ({days_back} days)...")
    milk_result = build_milk_rolling_features(days_back)

    if not milk_result.ok:
        print(f"  Skipping milk forecast: {milk_result.status} — {milk_result.reason}")
        return ModelReport(
            generated_at=datetime.now(timezone.utc).isoformat(),
            farms_modeled=0, farms_skipped=0,
            avg_mae=0.0, avg_rmse=0.0,
            forecast_horizon_days=horizon, forecasts=[],
        )

    milk_df = milk_result.data
    forecasts: list[ForecastResult] = []
    skipped = 0
    maes, rmses = [], []

    farm_ids = milk_df["farm_id"].dropna().unique()
    print(f"  Training models for {len(farm_ids)} farms...")

    for farm_id in farm_ids:
        farm_df = milk_df[milk_df["farm_id"] == farm_id].copy()
        prepared = _prepare_farm_features(farm_df)

        model, mae, rmse = _train_farm_model(prepared)
        if model is None:
            skipped += 1
            continue

        last_row = prepared.dropna(subset=["daily_milk"]).iloc[-1]
        last_date = str(last_row["event_date"])[:10]
        last_value = round(float(last_row["daily_milk"]), 2)

        forecast_dates, forecast_values = _generate_forecast(model, farm_df, horizon)

        # Confidence based on training data size
        n = len(prepared.dropna(subset=FEATURE_COLS))
        confidence = "high" if n >= 60 else ("medium" if n >= 30 else "low")

        maes.append(mae)
        rmses.append(rmse)
        forecasts.append(ForecastResult(
            farm_id=int(farm_id),
            forecast_dates=forecast_dates,
            forecast_values=forecast_values,
            last_known_date=last_date,
            last_known_value=last_value,
            model_mae=mae,
            model_rmse=rmse,
            confidence=confidence,
        ))

    return ModelReport(
        generated_at=datetime.now(timezone.utc).isoformat(),
        farms_modeled=len(forecasts),
        farms_skipped=skipped,
        avg_mae=round(float(np.mean(maes)), 2) if maes else 0.0,
        avg_rmse=round(float(np.mean(rmses)), 2) if rmses else 0.0,
        forecast_horizon_days=horizon,
        forecasts=forecasts,
    )


def save_forecast_report(report: ModelReport) -> Path:
    OUTPUT_DIR.mkdir(parents=True, exist_ok=True)
    run_ts = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ")
    out_path = OUTPUT_DIR / f"milk_forecast_{run_ts}.json"
    out_path.write_text(json.dumps(asdict(report), indent=2, default=str))
    return out_path


if __name__ == "__main__":
    print("Training milk forecast models...")
    report = run_milk_forecast(days_back=365, horizon=7)
    path = save_forecast_report(report)
    print(f"\nForecast Report:")
    print(f"  Farms modeled : {report.farms_modeled}")
    print(f"  Farms skipped : {report.farms_skipped}")
    print(f"  Avg MAE       : {report.avg_mae} L")
    print(f"  Avg RMSE      : {report.avg_rmse} L")
    if report.forecasts:
        fc = report.forecasts[0]
        print(f"\n  Sample (Farm {fc.farm_id}, confidence={fc.confidence}):")
        for d, v in zip(fc.forecast_dates, fc.forecast_values):
            print(f"    {d}: {v} L")
    print(f"\nSaved: {path}")
