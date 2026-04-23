"""Reusable statistics and descriptive analysis utilities."""

from __future__ import annotations

import numpy as np
import pandas as pd
from typing import Any


# ============================================================================
# Descriptive Statistics Functions
# ============================================================================

def compute_descriptive_stats(series: pd.Series | list | np.ndarray) -> dict[str, Any]:
    """
    Compute comprehensive descriptive statistics for a numeric series.

    Returns:
        Dictionary with keys: count, mean, median, mode, std, variance, min, max,
        q25, q50, q75, skewness, kurtosis
    """
    if isinstance(series, (list, np.ndarray)):
        series = pd.Series(series)

    # Remove NaN values for calculations
    clean_series = series.dropna()

    if len(clean_series) == 0:
        return {
            "count": 0,
            "mean": None,
            "median": None,
            "mode": None,
            "std": None,
            "variance": None,
            "min": None,
            "max": None,
            "q25": None,
            "q50": None,
            "q75": None,
            "skewness": None,
            "kurtosis": None,
        }

    mode_result = clean_series.mode()
    mode_value = mode_result[0] if len(mode_result) > 0 else None

    return {
        "count": len(clean_series),
        "mean": float(clean_series.mean()),
        "median": float(clean_series.median()),
        "mode": float(mode_value) if mode_value is not None else None,
        "std": float(clean_series.std()),
        "variance": float(clean_series.var()),
        "min": float(clean_series.min()),
        "max": float(clean_series.max()),
        "q25": float(clean_series.quantile(0.25)),
        "q50": float(clean_series.quantile(0.50)),
        "q75": float(clean_series.quantile(0.75)),
        "skewness": float(clean_series.skew()) if len(clean_series) > 2 else None,
        "kurtosis": float(clean_series.kurtosis()) if len(clean_series) > 3 else None,
    }


def compute_percentiles(
    series: pd.Series | list | np.ndarray,
    percentiles: list[float] | None = None,
) -> dict[str, float]:
    """
    Compute specific percentiles for a numeric series.

    Args:
        series: Input data
        percentiles: List of percentiles (0-100). Default: [10, 25, 50, 75, 90, 95, 99]

    Returns:
        Dictionary mapping percentile levels to values (e.g., {"p10": 10.5, "p50": 50.0})
    """
    if percentiles is None:
        percentiles = [10, 25, 50, 75, 90, 95, 99]

    if isinstance(series, (list, np.ndarray)):
        series = pd.Series(series)

    clean_series = series.dropna()
    if len(clean_series) == 0:
        return {}

    result = {}
    for p in percentiles:
        key = f"p{p}"
        result[key] = float(clean_series.quantile(p / 100.0))

    return result


def compute_correlation_matrix(
    dataframe: pd.DataFrame, method: str = "pearson"
) -> dict[str, dict[str, float]]:
    """
    Compute correlation matrix for all numeric columns.

    Args:
        dataframe: Input data (all columns must be numeric)
        method: Correlation method ("pearson", "spearman", "kendall")

    Returns:
        Dictionary of column pairs to correlation coefficients
    """
    if dataframe.shape[1] == 0:
        return {}

    # Compute correlation matrix
    corr_matrix = dataframe.corr(method=method, numeric_only=True)

    # Convert to nested dict
    result = {}
    for col1 in corr_matrix.columns:
        result[col1] = {}
        for col2 in corr_matrix.columns:
            result[col1][col2] = float(corr_matrix.loc[col1, col2])

    return result


# ============================================================================
# Outlier Detection Functions
# ============================================================================

def detect_outliers_iqr(
    series: pd.Series | list | np.ndarray,
    multiplier: float = 1.5,
) -> np.ndarray:
    """
    Detect outliers using Interquartile Range (IQR) method.

    Args:
        series: Input numeric data
        multiplier: IQR multiplier for outlier boundaries (default 1.5)

    Returns:
        Boolean array indicating outliers (True = outlier)
    """
    if isinstance(series, (list, np.ndarray)):
        series = pd.Series(series)

    clean_series = series.dropna()
    if len(clean_series) == 0:
        return np.array([False] * len(series))

    Q1 = clean_series.quantile(0.25)
    Q3 = clean_series.quantile(0.75)
    IQR = Q3 - Q1

    lower_bound = Q1 - multiplier * IQR
    upper_bound = Q3 + multiplier * IQR

    # Create output array matching original series length
    is_outlier = np.full(len(series), False, dtype=bool)
    valid_idx = series.notna()
    is_outlier[valid_idx] = (series[valid_idx] < lower_bound) | (series[valid_idx] > upper_bound)

    return is_outlier


def detect_outliers_zscore(
    series: pd.Series | list | np.ndarray,
    threshold: float = 3.0,
) -> np.ndarray:
    """
    Detect outliers using Z-score method.

    Args:
        series: Input numeric data
        threshold: Z-score threshold for outlier (default 3.0 = 0.27% tails)

    Returns:
        Boolean array indicating outliers (True = outlier)
    """
    if isinstance(series, (list, np.ndarray)):
        series = pd.Series(series)

    clean_series = series.dropna()
    if len(clean_series) == 0:
        return np.array([False] * len(series))

    mean = clean_series.mean()
    std = clean_series.std()

    if std == 0:
        return np.array([False] * len(series))

    # Create output array matching original series length
    is_outlier = np.full(len(series), False, dtype=bool)
    valid_idx = series.notna()
    z_scores = np.abs((series[valid_idx] - mean) / std)
    is_outlier[valid_idx] = z_scores > threshold

    return is_outlier


# ============================================================================
# Aggregation and Grouping Functions
# ============================================================================

def group_and_aggregate(
    dataframe: pd.DataFrame,
    group_by: str | list[str],
    agg_columns: dict[str, str | list[str]],
) -> pd.DataFrame:
    """
    Group dataframe by one or more columns and apply aggregations.

    Args:
        dataframe: Input data
        group_by: Column name(s) to group by
        agg_columns: Dictionary mapping column names to aggregation function(s)
                    (e.g., {"value": "mean", "count": ["min", "max"]})

    Returns:
        Aggregated dataframe
    """
    return dataframe.groupby(group_by, as_index=False).agg(agg_columns)


def rolling_window_stats(
    series: pd.Series,
    window: int,
    operation: str = "mean",
) -> pd.Series:
    """
    Compute rolling window statistics.

    Args:
        series: Input time series
        window: Window size in periods
        operation: Aggregation operation ("mean", "sum", "std", "min", "max")

    Returns:
        Series with rolling statistics
    """
    if operation == "mean":
        return series.rolling(window=window).mean()
    elif operation == "sum":
        return series.rolling(window=window).sum()
    elif operation == "std":
        return series.rolling(window=window).std()
    elif operation == "min":
        return series.rolling(window=window).min()
    elif operation == "max":
        return series.rolling(window=window).max()
    else:
        raise ValueError(f"Unknown operation: {operation}")


# ============================================================================
# Normalization and Scaling Functions
# ============================================================================

def normalize_minmax(
    series: pd.Series | np.ndarray,
    min_val: float = 0.0,
    max_val: float = 1.0,
) -> np.ndarray:
    """
    Min-Max normalization to range [min_val, max_val].

    Args:
        series: Input numeric data
        min_val: Lower bound of output range
        max_val: Upper bound of output range

    Returns:
        Normalized array
    """
    if isinstance(series, pd.Series):
        series = series.values

    series_min = np.nanmin(series)
    series_max = np.nanmax(series)

    if series_max == series_min:
        return np.full_like(series, (min_val + max_val) / 2, dtype=float)

    normalized = (series - series_min) / (series_max - series_min)
    return normalized * (max_val - min_val) + min_val


def standardize_zscore(series: pd.Series | np.ndarray) -> np.ndarray:
    """
    Z-score standardization (mean=0, std=1).

    Args:
        series: Input numeric data

    Returns:
        Standardized array
    """
    if isinstance(series, pd.Series):
        series = series.values

    mean = np.nanmean(series)
    std = np.nanstd(series)

    if std == 0:
        return np.zeros_like(series, dtype=float)

    return (series - mean) / std


# ============================================================================
# Comparison and Trend Functions
# ============================================================================

def percent_change(series: pd.Series | np.ndarray) -> np.ndarray:
    """
    Calculate percent change between consecutive values.

    Args:
        series: Input numeric data

    Returns:
        Array of percent changes (NaN for first element)
    """
    if isinstance(series, pd.Series):
        return series.pct_change().values
    else:
        series = pd.Series(series)
        return series.pct_change().values


def year_over_year_comparison(
    dataframe: pd.DataFrame,
    date_column: str,
    value_column: str,
    group_by: str | None = None,
) -> pd.DataFrame:
    """
    Compute year-over-year comparison for time series data.

    Args:
        dataframe: Input data with datetime column
        date_column: Name of datetime column
        value_column: Name of numeric value column
        group_by: Optional column to group comparisons by

    Returns:
        Dataframe with YoY comparison columns
    """
    df = dataframe.copy()
    df[date_column] = pd.to_datetime(df[date_column])
    df["year"] = df[date_column].dt.year
    df["period"] = df[date_column].dt.to_period("M")  # Month as period

    if group_by:
        result = df.pivot_table(
            index=["period", group_by],
            values=value_column,
            aggfunc="sum",
        ).reset_index()
    else:
        result = df.pivot_table(
            index="period",
            values=value_column,
            aggfunc="sum",
        ).reset_index()

    return result


# ============================================================================
# Summary Report Generation
# ============================================================================

def generate_summary_report(dataframe: pd.DataFrame, include_columns: list[str] | None = None) -> dict:
    """
    Generate comprehensive summary report for dataframe.

    Args:
        dataframe: Input data
        include_columns: Specific columns to include (default: all numeric)

    Returns:
        Dictionary with summary statistics per column
    """
    if include_columns is None:
        include_columns = dataframe.select_dtypes(include=[np.number]).columns.tolist()

    report = {}
    for col in include_columns:
        if col in dataframe.columns:
            report[col] = compute_descriptive_stats(dataframe[col])

    return report
