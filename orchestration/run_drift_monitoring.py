"""Weekly model drift monitoring report.

Detects data drift and concept drift in ML model inputs by comparing the
current week's feature distribution against a reference window (prior 8 weeks).

Detection methods
-----------------
1. Evidently (preferred) — full suite of statistical tests (KS, PSI, etc.)
   if the `evidently` package is installed.
2. Built-in fallback  — PSI (Population Stability Index) + KS test using
   only scipy + pandas (no extra packages required).

Models monitored
----------------
- Drug demand features  (features/drug_demand_features.py)
- Cattle health features (features/cattle_features.py)
- Spatial features      (features/spatial_features.py)

Output
------
- outputs/drift/drift_report_<ts>.json  — machine-readable
- outputs/drift/drift_report_<ts>.html  — Evidently HTML (if available)
  Served via GET /api/ai/drift-report

Scheduling
----------
Run weekly via the nightly scheduler:
    python -m orchestration.run_drift_monitoring

Usage
-----
    python -m orchestration.run_drift_monitoring
    python -m orchestration.run_drift_monitoring --farm 186
"""

from __future__ import annotations

import json
import logging
import sys
from datetime import date, datetime, timezone, timedelta
from pathlib import Path
from typing import Any

import numpy as np
import pandas as pd

from config.settings import get_output_path

logger = logging.getLogger(__name__)

OUTPUT_DIR = get_output_path("drift")

# PSI thresholds: <0.1 no change, 0.1–0.2 moderate, >0.2 significant
_PSI_WARN  = 0.10
_PSI_ALERT = 0.20

# KS p-value below which we flag drift
_KS_PVALUE_THRESHOLD = 0.05

# Reference window: 8 weeks back; current window: last 7 days
_REFERENCE_WEEKS = 8
_CURRENT_DAYS    = 7


# ============================================================================
# PSI / KS fallback (no external packages needed)
# ============================================================================

def _psi(reference: pd.Series, current: pd.Series, n_bins: int = 10) -> float:
    """Population Stability Index between reference and current distributions."""
    combined = pd.concat([reference.dropna(), current.dropna()])
    if len(combined) < 2 * n_bins or combined.std() == 0:
        return 0.0

    bins = np.histogram_bin_edges(combined, bins=n_bins)
    ref_hist, _ = np.histogram(reference.dropna(), bins=bins)
    cur_hist, _ = np.histogram(current.dropna(), bins=bins)

    ref_pct = (ref_hist + 0.0001) / (len(reference.dropna()) + 0.0001 * n_bins)
    cur_pct = (cur_hist + 0.0001) / (len(current.dropna()) + 0.0001 * n_bins)

    psi = float(np.sum((cur_pct - ref_pct) * np.log(cur_pct / ref_pct)))
    return round(abs(psi), 4)


def _ks_statistic(reference: pd.Series, current: pd.Series) -> tuple[float, float]:
    """KS test between two distributions. Returns (statistic, p_value)."""
    try:
        from scipy.stats import ks_2samp
        ref = reference.dropna().values
        cur = current.dropna().values
        if len(ref) < 5 or len(cur) < 5:
            return 0.0, 1.0
        stat, pval = ks_2samp(ref, cur)
        return round(float(stat), 4), round(float(pval), 4)
    except Exception:
        return 0.0, 1.0


def _drift_level(psi: float, ks_pval: float) -> str:
    """Map PSI + KS p-value to a drift level string."""
    if psi >= _PSI_ALERT or ks_pval < _KS_PVALUE_THRESHOLD:
        return "significant"
    if psi >= _PSI_WARN:
        return "moderate"
    return "none"


# ============================================================================
# Feature loader helpers
# ============================================================================

def _load_drug_features(farm_id: int | None = None) -> pd.DataFrame:
    try:
        from features.drug_demand_features import build_drug_demand_features
        return build_drug_demand_features(
            farm_id=farm_id,
            months_back=(_REFERENCE_WEEKS + 2),
        )
    except Exception as exc:
        logger.warning("Could not load drug demand features: %s", exc)
        return pd.DataFrame()


def _load_cattle_features(farm_id: int | None = None) -> pd.DataFrame:
    try:
        from features.cattle_features import build_cattle_feature_matrix
        return build_cattle_feature_matrix(farm_id=farm_id)
    except Exception as exc:
        logger.warning("Could not load cattle features: %s", exc)
        return pd.DataFrame()


def _load_spatial_features(farm_id: int | None = None) -> pd.DataFrame:
    try:
        from features.spatial_features import build_spatial_features
        return build_spatial_features(farm_id=farm_id, days_back=90)
    except Exception as exc:
        logger.warning("Could not load spatial features: %s", exc)
        return pd.DataFrame()


# ============================================================================
# Core drift analyser
# ============================================================================

def _analyse_drift_for_dataset(
    df: pd.DataFrame,
    date_col: str,
    feature_cols: list[str],
    dataset_name: str,
    reference_cutoff: date,
    current_cutoff: date,
) -> list[dict[str, Any]]:
    """Compute per-feature drift stats between reference and current windows.

    Returns list of feature-level drift records.
    """
    results = []
    if df.empty or date_col not in df.columns:
        return results

    df[date_col] = pd.to_datetime(df[date_col], errors="coerce")
    ref_df = df[df[date_col] < pd.Timestamp(reference_cutoff)]
    cur_df = df[df[date_col] >= pd.Timestamp(current_cutoff)]

    if ref_df.empty or cur_df.empty:
        logger.info(
            "%s: not enough data for drift comparison (ref=%d cur=%d)",
            dataset_name, len(ref_df), len(cur_df)
        )
        return results

    for feat in feature_cols:
        if feat not in df.columns:
            continue
        psi_val = _psi(ref_df[feat], cur_df[feat])
        ks_stat, ks_pval = _ks_statistic(ref_df[feat], cur_df[feat])
        level   = _drift_level(psi_val, ks_pval)

        results.append({
            "dataset":    dataset_name,
            "feature":    feat,
            "psi":        psi_val,
            "ks_stat":    ks_stat,
            "ks_pval":    ks_pval,
            "drift_level": level,
            "ref_mean":   round(float(ref_df[feat].mean()), 4) if not ref_df[feat].isna().all() else None,
            "cur_mean":   round(float(cur_df[feat].mean()), 4) if not cur_df[feat].isna().all() else None,
            "ref_n":      len(ref_df),
            "cur_n":      len(cur_df),
        })

    return results


# ============================================================================
# Evidently integration (optional)
# ============================================================================

def _run_evidently_report(
    reference_df: pd.DataFrame,
    current_df: pd.DataFrame,
    feature_cols: list[str],
    output_path: Path,
) -> bool:
    """Run Evidently DataDriftReport and save HTML. Returns True if succeeded."""
    try:
        from evidently.report import Report
        from evidently.metric_preset import DataDriftPreset
    except ImportError:
        return False

    try:
        ref = reference_df[feature_cols].dropna()
        cur = current_df[feature_cols].dropna()
        if ref.empty or cur.empty:
            return False

        report = Report(metrics=[DataDriftPreset()])
        report.run(reference_data=ref, current_data=cur)
        html_path = output_path.with_suffix(".html")
        report.save_html(str(html_path))
        logger.info("Evidently report saved: %s", html_path)
        return True
    except Exception as exc:
        logger.warning("Evidently report generation failed: %s", exc)
        return False


# ============================================================================
# Main orchestration
# ============================================================================

def run_drift_monitoring(farm_id: int | None = None) -> dict[str, Any]:
    """Run weekly drift monitoring for all ML feature sets.

    Parameters
    ----------
    farm_id : int | None
        Restrict to one farm, or None for all enrolled farms.

    Returns
    -------
    dict — summary with per-feature drift stats and overall alert level.
    """
    today    = date.today()
    ref_cutoff = today - timedelta(weeks=_REFERENCE_WEEKS)
    cur_cutoff = today - timedelta(days=_CURRENT_DAYS)

    all_feature_records: list[dict[str, Any]] = []
    evidently_used = False
    notes: list[str] = []

    # ── Drug demand features ─────────────────────────────────────────────────
    drug_df = _load_drug_features(farm_id)
    if not drug_df.empty and "year_month" in drug_df.columns:
        from features.drug_demand_features import get_feature_cols
        drug_feat_cols = [c for c in get_feature_cols() if c in drug_df.columns]

        # Convert year_month string to datetime for slicing
        drug_df["_dt"] = pd.to_datetime(drug_df["year_month"] + "-01", errors="coerce")
        records = _analyse_drift_for_dataset(
            drug_df, "_dt", drug_feat_cols,
            "drug_demand", ref_cutoff, cur_cutoff,
        )
        all_feature_records.extend(records)

        # Evidently on drug features
        ref_drug = drug_df[drug_df["_dt"] < pd.Timestamp(ref_cutoff)]
        cur_drug = drug_df[drug_df["_dt"] >= pd.Timestamp(cur_cutoff)]
        if not ref_drug.empty and not cur_drug.empty:
            ts = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ")
            ev_path = OUTPUT_DIR / f"evidently_drug_{ts}.html"
            evidently_used = _run_evidently_report(ref_drug, cur_drug, drug_feat_cols, ev_path)

    # ── Cattle features ──────────────────────────────────────────────────────
    cattle_df = _load_cattle_features(farm_id)
    if not cattle_df.empty:
        cattle_num_cols = cattle_df.select_dtypes(include=[np.number]).columns.tolist()
        # Add a proxy date column from days_since_last_event if available
        if "days_since_last_event" in cattle_df.columns:
            cattle_df["_dt"] = pd.Timestamp(today) - pd.to_timedelta(
                cattle_df["days_since_last_event"].fillna(999), unit="D"
            )
            records = _analyse_drift_for_dataset(
                cattle_df, "_dt", cattle_num_cols[:15],
                "cattle_health", ref_cutoff, cur_cutoff,
            )
            all_feature_records.extend(records)
        else:
            notes.append("cattle_health: no date column available for drift windowing")

    # ── Spatial features ────────────────────────────────────────────────────
    spatial_df = _load_spatial_features(farm_id)
    if not spatial_df.empty:
        from features.spatial_features import get_spatial_feature_cols
        spatial_cols = get_spatial_feature_cols()
        # Spatial features are point-in-time; compare against stored baseline if exists
        baseline_path = OUTPUT_DIR / "spatial_baseline.parquet"
        if baseline_path.exists():
            try:
                baseline = pd.read_parquet(baseline_path)
                for feat in spatial_cols:
                    if feat not in spatial_df.columns or feat not in baseline.columns:
                        continue
                    psi_val = _psi(baseline[feat], spatial_df[feat])
                    ks_stat, ks_pval = _ks_statistic(baseline[feat], spatial_df[feat])
                    all_feature_records.append({
                        "dataset":     "spatial",
                        "feature":     feat,
                        "psi":         psi_val,
                        "ks_stat":     ks_stat,
                        "ks_pval":     ks_pval,
                        "drift_level": _drift_level(psi_val, ks_pval),
                        "ref_mean":    round(float(baseline[feat].mean()), 4),
                        "cur_mean":    round(float(spatial_df[feat].mean()), 4),
                        "ref_n":       len(baseline),
                        "cur_n":       len(spatial_df),
                    })
            except Exception as exc:
                notes.append(f"spatial baseline load failed: {exc}")
        else:
            # Save current as baseline for next week's comparison
            OUTPUT_DIR.mkdir(parents=True, exist_ok=True)
            try:
                spatial_df[spatial_cols].to_parquet(baseline_path, index=False)
                notes.append("spatial: no prior baseline — current snapshot saved as reference")
            except Exception:
                notes.append("spatial: could not save baseline (install pyarrow)")

    # ── Summary ──────────────────────────────────────────────────────────────
    significant = [r for r in all_feature_records if r["drift_level"] == "significant"]
    moderate    = [r for r in all_feature_records if r["drift_level"] == "moderate"]

    overall_level = "none"
    if significant:
        overall_level = "significant" if len(significant) > 2 else "moderate"
    elif moderate:
        overall_level = "moderate"

    report = {
        "generated_at":         datetime.now(timezone.utc).isoformat(),
        "farm_id":              farm_id,
        "reference_window_start": str(ref_cutoff),
        "current_window_start":   str(cur_cutoff),
        "reference_weeks":      _REFERENCE_WEEKS,
        "current_days":         _CURRENT_DAYS,
        "overall_drift_level":  overall_level,
        "features_analyzed":    len(all_feature_records),
        "significant_drifts":   len(significant),
        "moderate_drifts":      len(moderate),
        "evidently_used":       evidently_used,
        "notes":                notes,
        "feature_drift":        all_feature_records,
        "top_drifting_features": sorted(
            [r for r in all_feature_records if r["drift_level"] != "none"],
            key=lambda r: r["psi"],
            reverse=True,
        )[:10],
    }

    # Save JSON report
    OUTPUT_DIR.mkdir(parents=True, exist_ok=True)
    ts = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ")
    out = OUTPUT_DIR / f"drift_report_{ts}.json"
    out.write_text(json.dumps(report, indent=2, default=str))
    logger.info(
        "Drift monitoring done: %d features, %d significant, level=%s, saved=%s",
        len(all_feature_records), len(significant), overall_level, out.name
    )
    report["_saved_path"] = str(out)
    return report


def load_latest_drift_report() -> dict | None:
    """Load most recent drift report from disk (for API)."""
    files = sorted(OUTPUT_DIR.glob("drift_report_*.json"))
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
    logging.basicConfig(
        level=logging.INFO,
        stream=sys.stdout,
        format="%(asctime)s %(levelname)s %(name)s: %(message)s",
    )
    parser = argparse.ArgumentParser(description="Weekly ML drift monitoring")
    parser.add_argument("--farm", type=int, default=None)
    args = parser.parse_args()

    print(f"\n=== Drift Monitoring (farm={args.farm}) ===")
    result = run_drift_monitoring(farm_id=args.farm)

    print(f"\nOverall drift level   : {result['overall_drift_level'].upper()}")
    print(f"Features analyzed     : {result['features_analyzed']}")
    print(f"Significant drifts    : {result['significant_drifts']}")
    print(f"Moderate drifts       : {result['moderate_drifts']}")
    print(f"Evidently used        : {result['evidently_used']}")

    if result["top_drifting_features"]:
        print("\nTop drifting features:")
        for r in result["top_drifting_features"][:8]:
            print(f"  [{r['drift_level']:11}] {r['dataset']:15} {r['feature']:35} PSI={r['psi']:.3f}")

    if result["notes"]:
        print("\nNotes:")
        for n in result["notes"]:
            print(f"  • {n}")

    print(f"\nSaved: {result.get('_saved_path')}")
