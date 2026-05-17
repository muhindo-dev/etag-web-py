"""Feature validation layer for ML model inputs.

Validates DataFrames from the feature store before they reach models.
Primary: pandera (rich error reporting with column-level details).
Fallback: plain pandas checks (no pandera dependency required).

DB logging: failures written to `feature_validation_log` table so bad data
is traceable per farm_id, column, and failure type.

Usage
-----
    from features.validation import validate_features

    result = validate_features("milk_rolling", df, log_to_db=True)
    if not result.ok:
        logger.warning("Feature validation BLOCKED: %s", result.issues)
"""
from __future__ import annotations

import logging
from dataclasses import dataclass, field
from datetime import datetime, timezone
from typing import Any, Callable

import pandas as pd
import numpy as np
from sqlalchemy import text

logger = logging.getLogger(__name__)

# If > this fraction of rows fail any single check, block training
_BLOCK_THRESHOLD = 0.05
_FAILURE_TABLE = "feature_validation_log"


def _ensure_log_table() -> None:
    """Create feature_validation_log if it doesn't exist."""
    from config.db import get_session
    ddl = text(f"""
        CREATE TABLE IF NOT EXISTS `{_FAILURE_TABLE}` (
          id            BIGINT AUTO_INCREMENT PRIMARY KEY,
          feature_set   VARCHAR(64)  NOT NULL,
          farm_id       INT          NULL,
          row_index     INT          NULL,
          column_name   VARCHAR(128) NOT NULL,
          failure_type  VARCHAR(64)  NOT NULL,
          actual_value  VARCHAR(255) NULL,
          logged_at     DATETIME     NOT NULL,
          INDEX idx_feature_farm (feature_set, farm_id)
        ) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4
    """)
    try:
        with get_session() as session:
            session.execute(ddl)
            session.commit()
    except Exception as exc:
        logger.warning("feature_validation_log table creation failed: %s", exc)


def _log_failures_to_db(feature_set: str, failures: list[dict]) -> None:
    """Write per-row validation failures to the DB log table (capped at 500/run)."""
    if not failures:
        return
    _ensure_log_table()
    from config.db import get_session
    now = datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M:%S")
    sql = text(f"""
        INSERT INTO `{_FAILURE_TABLE}`
          (feature_set, farm_id, row_index, column_name, failure_type, actual_value, logged_at)
        VALUES
          (:feature_set, :farm_id, :row_index, :column_name, :failure_type, :actual_value, :logged_at)
    """)
    try:
        with get_session() as session:
            for f in failures[:500]:
                session.execute(sql, {
                    "feature_set":  feature_set,
                    "farm_id":      f.get("farm_id"),
                    "row_index":    f.get("row_index"),
                    "column_name":  str(f.get("column", ""))[:128],
                    "failure_type": str(f.get("failure_type", ""))[:64],
                    "actual_value": str(f.get("actual_value", ""))[:255],
                    "logged_at":    now,
                })
            session.commit()
    except Exception as exc:
        logger.warning("Failed to persist validation failures: %s", exc)


def _pandera_available() -> bool:
    try:
        import pandera  # noqa
        return True
    except ImportError:
        return False


@dataclass
class ValidationResult:
    feature_set: str
    ok: bool
    issues: list[str] = field(default_factory=list)
    warnings: list[str] = field(default_factory=list)
    stats: dict[str, Any] = field(default_factory=dict)
    rows_checked: int = 0
    rows_failed: int = 0

    def summary(self) -> str:
        status = "PASS" if self.ok else "FAIL"
        return (
            f"[{status}] {self.feature_set} "
            f"({self.rows_checked} rows, {self.rows_failed} failed)"
            + (f" | Issues: {'; '.join(self.issues)}" if self.issues else "")
        )


# ── Schema definitions ────────────────────────────────────────────────────────
# Each schema is a list of (column, check_fn, description) triples.
# check_fn(series) → bool Series (True = valid row)

_GE0 = lambda s: s >= 0          # noqa: E731  non-negative
_BETWEEN_0_1 = lambda s: s.between(0, 1)  # noqa: E731
_POSITIVE = lambda s: s > 0      # noqa: E731

Check = tuple[str, Callable[[pd.Series], "pd.Series[bool]"], str]


def _schema(checks: list[tuple[str, Callable, str]]) -> list[Check]:
    return checks


SCHEMAS: dict[str, list[Check]] = {
    "milk_rolling": _schema([
        ("daily_milk",    _GE0,         "daily_milk must be ≥ 0"),
        ("milk_7d_avg",   _GE0,         "milk_7d_avg must be ≥ 0"),
        ("milk_30d_avg",  _GE0,         "milk_30d_avg must be ≥ 0"),
        ("milk_30d_total",_GE0,         "milk_30d_total must be ≥ 0"),
        ("days_since_last_milking", _GE0, "days_since_last_milking must be ≥ 0"),
    ]),
    "herd_composition": _schema([
        ("total_animals", _GE0,         "total_animals must be ≥ 0"),
        ("cattle_pct",    _BETWEEN_0_1, "cattle_pct must be in [0, 1]") if False else  # pct is 0-100
        ("cattle_pct",    lambda s: s.between(0, 100), "cattle_pct must be 0–100"),
        ("herd_diversity_score", _GE0,  "herd_diversity_score must be ≥ 0"),
    ]),
    "activity": _schema([
        ("active_days",   _GE0,         "active_days must be ≥ 0"),
        ("avg_daily_events", _GE0,      "avg_daily_events must be ≥ 0"),
        ("activity_consistency_score", lambda s: s.between(0, 100),
         "activity_consistency_score must be 0–100"),
        ("inactivity_days", _GE0,       "inactivity_days must be ≥ 0"),
    ]),
    "risk_features": _schema([
        ("drug_diversity_index", _GE0,  "drug_diversity_index must be ≥ 0"),
        ("days_since_last_vaccination", _GE0, "days_since_last_vaccination must be ≥ 0"),
        ("seasonal_disease_index", lambda s: s.between(0, 1) | s.isna(),
         "seasonal_disease_index must be 0–1"),
        ("age_risk_factor", lambda s: s.between(0, 1) | s.isna(),
         "age_risk_factor must be 0–1"),
    ]),
}

# Fix the herd_composition schema — cattle_pct is 0-100, not 0-1
SCHEMAS["herd_composition"] = _schema([
    ("total_animals",       _GE0,                           "total_animals must be ≥ 0"),
    ("cattle_pct",          lambda s: s.between(0, 100),    "cattle_pct must be 0–100"),
    ("herd_diversity_score",_GE0,                           "herd_diversity_score must be ≥ 0"),
])


def _validate_with_pandera(
    feature_set: str,
    df: pd.DataFrame,
    schema: list[Check],
    block_threshold: float,
) -> tuple[ValidationResult, list[dict]]:
    """Run pandera validation; return (result, db_failures_list)."""
    import pandera.pandas as pa  # pandas-specific API (pandera >= 0.20)

    n = len(df)
    columns = {}
    for col, check_fn, description in schema:
        # Convert our lambda checks to pandera Check objects
        columns[col] = pa.Column(
            float,
            checks=pa.Check(check_fn, error=description),
            nullable=True,
            required=False,
            coerce=True,
        )

    pa_schema = pa.DataFrameSchema(columns, strict=False)
    db_failures: list[dict] = []
    fail_counts: dict[str, int] = {}

    try:
        pa_schema.validate(df, lazy=True)
        result = ValidationResult(feature_set=feature_set, ok=True, rows_checked=n)
        result.stats = {"pandera": True, "n_rows": n}
        return result, []
    except pa.errors.SchemaErrors as exc:
        err_df = exc.failure_cases
        failed_indices: set[int] = set()

        for _, row in err_df.iterrows():
            col  = str(row.get("column", ""))
            idx  = row.get("index")
            val  = row.get("failure_case")
            fail_counts[col] = fail_counts.get(col, 0) + 1
            if idx is not None:
                failed_indices.add(int(idx))

            farm_id = None
            if idx is not None and "farm_id" in df.columns:
                try:
                    farm_id = int(df.iloc[int(idx)]["farm_id"])
                except Exception:
                    pass

            db_failures.append({
                "farm_id":      farm_id,
                "row_index":    int(idx) if idx is not None else None,
                "column":       col,
                "failure_type": "pandera_check",
                "actual_value": str(val)[:255],
            })

    failed_rows = len(failed_indices)
    failure_pct = failed_rows / n if n > 0 else 0.0
    result = ValidationResult(feature_set=feature_set, ok=True, rows_checked=n)
    result.rows_failed = failed_rows
    result.stats = {"pandera": True, "n_rows": n, "fail_counts": fail_counts}

    for col, cnt in fail_counts.items():
        pct = cnt / n
        msg = f"Column '{col}': {cnt}/{n} ({pct:.1%}) rows fail pandera check"
        if pct > block_threshold:
            result.issues.append(msg)
        else:
            result.warnings.append(msg)

    if result.issues:
        result.ok = False
    return result, db_failures


def validate_features(
    feature_set: str,
    df: pd.DataFrame,
    block_threshold: float = _BLOCK_THRESHOLD,
    log_to_db: bool = True,
) -> ValidationResult:
    """Validate a feature DataFrame against its registered schema.

    Primary validator: pandera (if installed) — rich per-column error reporting.
    Fallback: plain pandas range/null checks.

    Failures are logged to the `feature_validation_log` DB table when log_to_db=True.

    Parameters
    ----------
    feature_set     : name matching a key in SCHEMAS ('milk_rolling', 'herd_composition',
                      'activity', 'risk_features')
    df              : the DataFrame to validate
    block_threshold : fraction of failing rows above which result.ok = False (default 5%)
    log_to_db       : write per-row failures to feature_validation_log table

    Returns
    -------
    ValidationResult — check `.ok` before passing to model training
    """
    n = len(df)
    result = ValidationResult(feature_set=feature_set, ok=True, rows_checked=n)

    if df.empty:
        result.warnings.append(f"{feature_set}: empty DataFrame")
        return result

    schema = SCHEMAS.get(feature_set)
    if schema is None:
        result.warnings.append(f"No schema registered for feature set '{feature_set}'; skipping validation")
        return result

    db_failures: list[dict] = []

    # ── Primary: pandera ──────────────────────────────────────────────────────
    if _pandera_available():
        try:
            result, db_failures = _validate_with_pandera(feature_set, df, schema, block_threshold)
        except Exception as exc:
            logger.warning("pandera validation error for %s (falling back to manual): %s", feature_set, exc)
            # Fall through to manual below
        else:
            if log_to_db and db_failures:
                _log_failures_to_db(feature_set, db_failures)
            if result.issues:
                logger.warning("feature validation BLOCKED [pandera] %s: %s", feature_set, "; ".join(result.issues))
            elif result.warnings:
                logger.info("feature validation warnings [pandera] %s: %s", feature_set, result.warnings)
            return result

    # ── Fallback: manual pandas ───────────────────────────────────────────────
    fail_counts: dict[str, int] = {}
    nan_counts:  dict[str, int] = {}

    for col, check_fn, description in schema:
        if col not in df.columns:
            result.warnings.append(f"Column '{col}' missing from {feature_set}")
            continue

        series = pd.to_numeric(df[col], errors="coerce")

        n_nan = int(series.isna().sum())
        if n_nan > 0:
            nan_counts[col] = n_nan
            pct = n_nan / n
            msg = f"Column '{col}': {n_nan}/{n} ({pct:.1%}) NaN values"
            if pct > block_threshold:
                result.issues.append(msg)
            else:
                result.warnings.append(msg)

        non_null = series.dropna()
        if non_null.empty:
            continue
        try:
            valid_mask = check_fn(non_null)
            n_fail = int((~valid_mask).sum())
        except Exception as exc:
            result.warnings.append(f"Check failed for '{col}': {exc}")
            continue

        if n_fail > 0:
            fail_counts[col] = n_fail
            pct = n_fail / n
            msg = f"Column '{col}': {n_fail}/{n} ({pct:.1%}) rows fail — {description}"
            if pct > block_threshold:
                result.issues.append(msg)
            else:
                result.warnings.append(msg)

            # Build DB failure records for this column
            fail_indices = non_null.index[~valid_mask]
            for idx in fail_indices:
                farm_id = None
                if "farm_id" in df.columns:
                    try:
                        farm_id = int(df.loc[idx, "farm_id"])
                    except Exception:
                        pass
                db_failures.append({
                    "farm_id":      farm_id,
                    "row_index":    int(idx),
                    "column":       col,
                    "failure_type": "range_check",
                    "actual_value": str(round(float(series.loc[idx]), 4)),
                })

    total_failed = sum(fail_counts.values()) + sum(nan_counts.values())
    result.rows_failed = min(total_failed, n)
    result.stats = {"pandera": False, "nan_counts": nan_counts, "fail_counts": fail_counts, "n_rows": n}

    if result.issues:
        result.ok = False
        logger.warning("feature validation BLOCKED [manual] %s: %s", feature_set, "; ".join(result.issues))
    elif result.warnings:
        logger.info("feature validation warnings [manual] %s: %s", feature_set, result.warnings)

    if log_to_db and db_failures:
        _log_failures_to_db(feature_set, db_failures)

    return result


def validate_all(
    features: dict[str, "Any"],  # dict[str, FeatureStoreResult]
    block_threshold: float = _BLOCK_THRESHOLD,
) -> dict[str, ValidationResult]:
    """Validate all feature sets from build_all_features() output.

    Parameters
    ----------
    features : dict mapping feature_set_name → FeatureStoreResult

    Returns
    -------
    dict mapping feature_set_name → ValidationResult
    """
    results: dict[str, ValidationResult] = {}
    for name, fsr in features.items():
        if not fsr.ok:
            results[name] = ValidationResult(
                feature_set=name, ok=True,
                warnings=[f"Skipped (status={fsr.status}: {fsr.reason})"],
            )
            continue
        results[name] = validate_features(name, fsr.data, block_threshold=block_threshold)
    return results
