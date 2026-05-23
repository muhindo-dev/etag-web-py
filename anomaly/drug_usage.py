"""Drug usage anomaly detector for enrolled farms.

Detects unusual drug consumption patterns using Isolation Forest on
monthly per-farm × drug aggregates from treatment events.

Anomalies detected
------------------
1. Sudden usage spikes — a drug used far more than its own historical baseline
2. Unusual drug combinations — farm using multiple drugs simultaneously at
   elevated rates (multivariate IsolationForest across top-N drugs)
3. Procurement mismatches — drug appears in restock requests but consumption
   is abnormally low (potential wastage / diversion signal)
4. New drug introductions — drug appears for the first time in last 30 days
   with quantity far above farm norm

Data source
-----------
Primary: DrugEventExtractor (Treatment / Batch Treatment events)
Secondary: DrugRestockExtractor (formal requests from May 2026)
Gate: farm_monitoring_profiles.is_active = TRUE

Usage
-----
    python -m anomaly.drug_usage
    python -m anomaly.drug_usage --farm 186 --months 24
"""

from __future__ import annotations

import json
import logging
from dataclasses import asdict, dataclass, field
from datetime import date, datetime, timezone, timedelta
from pathlib import Path
from typing import Any

import numpy as np
import pandas as pd
from sklearn.ensemble import IsolationForest
from sklearn.preprocessing import StandardScaler

from anomaly.detector import AnomalySignal
from config.settings import get_output_path

logger = logging.getLogger(__name__)

OUTPUT_DIR = get_output_path("anomalies")

# Minimum monthly rows for a farm×drug pair to be included in IF training
_MIN_MONTHS = 4

# Minimum total treatment events to be considered an active pair
_MIN_EVENTS = 5

# How many months of history to pull by default
_DEFAULT_MONTHS_BACK = 24

# IF contamination: clipped to [0.02, 0.20]
_CONTAMINATION_MIN = 0.02
_CONTAMINATION_MAX = 0.20
_CONTAMINATION_DEFAULT = 0.05

# Spike threshold: a month is a spike if it's > this many σ above the pair mean
_SPIKE_ZSCORE = 2.5

# Procurement mismatch: flag if restock qty > (3 × 90-day trailing usage)
_PROCUREMENT_RATIO_THRESHOLD = 3.0


# ============================================================================
# Data loading
# ============================================================================

def _load_monthly_consumption(months_back: int, farm_id: int | None) -> pd.DataFrame:
    """Return monthly drug consumption from DrugEventExtractor."""
    try:
        from data_access.extract_drug_events import DrugEventExtractor
        ext = DrugEventExtractor()
        days_back = months_back * 31
        return ext.monthly_consumption(days_back=days_back, farm_id=farm_id)
    except Exception as exc:
        logger.error("Failed to load drug consumption: %s", exc)
        return pd.DataFrame()


def _load_restock_requests() -> pd.DataFrame:
    """Return restock request items (graceful if table is absent)."""
    try:
        from data_access.extract_drug_events import DrugRestockExtractor
        return DrugRestockExtractor().fetch_all()
    except Exception as exc:
        logger.warning("Could not load restock data: %s", exc)
        return pd.DataFrame()


# ============================================================================
# Spike detection (per-pair z-score, rule-based)
# ============================================================================

def _detect_spikes(monthly: pd.DataFrame) -> list[AnomalySignal]:
    """Flag months where treatment_count is ≥ _SPIKE_ZSCORE σ above pair mean.

    Rule-based, not ML — fast and interpretable for the single-signal case.
    """
    signals: list[AnomalySignal] = []

    for (farm_id, drug), grp in monthly.groupby(["farm_id", "drug_canonical"]):
        if len(grp) < _MIN_MONTHS:
            continue

        series = grp["treatment_count"].values.astype(float)
        mu = series.mean()
        sigma = series.std()

        if sigma < 0.5:
            continue

        for _, row in grp.iterrows():
            val = float(row["treatment_count"])
            z = (val - mu) / sigma
            if z >= _SPIKE_ZSCORE:
                severity = "high" if z >= 4.0 else "medium"
                signals.append(AnomalySignal(
                    entity_id=int(farm_id),
                    entity_type="farm",
                    anomaly_type="drug_usage_spike",
                    severity=severity,
                    metric_value=round(val, 1),
                    expected_range=(round(max(0, mu - sigma), 1), round(mu + sigma, 1)),
                    detection_method="zscore",
                    reason=(
                        f"Drug '{drug}' usage spike in {row['year_month']}: "
                        f"{val:.0f} treatments (farm avg {mu:.1f}, z={z:.2f})"
                    ),
                    recommended_action=(
                        "Investigate disease outbreak or mass treatment event for "
                        f"'{drug}' on this farm"
                    ),
                    detected_on=row["year_month"] + "-01",
                ))

    return signals


# ============================================================================
# New drug introduction detection
# ============================================================================

def _detect_new_drugs(monthly: pd.DataFrame, months_back: int) -> list[AnomalySignal]:
    """Flag drugs that appear for the first time in the last 2 months.

    Criteria: first ever use in this farm's history AND quantity > 1 treatment.
    These warrant attention because a new drug may indicate an emerging disease.
    """
    signals: list[AnomalySignal] = []

    # "Recent" = last 2 month labels in the dataset
    all_months = sorted(monthly["year_month"].unique())
    if len(all_months) < 3:
        return signals
    recent_cutoff = all_months[-2]  # second-to-last month and later

    for (farm_id, drug), grp in monthly.groupby(["farm_id", "drug_canonical"]):
        grp = grp.sort_values("year_month")
        first_nonzero = grp[grp["treatment_count"] > 0]["year_month"].min()
        if pd.isna(first_nonzero):
            continue
        if first_nonzero < recent_cutoff:
            continue  # drug has older history — not new

        recent_rows = grp[grp["year_month"] >= recent_cutoff]
        total_recent = float(recent_rows["treatment_count"].sum())
        if total_recent < 2:
            continue

        signals.append(AnomalySignal(
            entity_id=int(farm_id),
            entity_type="farm",
            anomaly_type="drug_new_introduction",
            severity="medium",
            metric_value=round(total_recent, 0),
            expected_range=(0.0, 0.0),
            detection_method="rule_based",
            reason=(
                f"New drug '{drug}' introduced on farm {farm_id} "
                f"from {first_nonzero} ({total_recent:.0f} recent treatments)"
            ),
            recommended_action=(
                f"Confirm new drug '{drug}' is intentional and appropriate for "
                "current disease conditions on this farm"
            ),
            detected_on=first_nonzero + "-01",
        ))

    return signals


# ============================================================================
# Procurement mismatch detection
# ============================================================================

def _detect_procurement_mismatches(
    monthly: pd.DataFrame,
    restock: pd.DataFrame,
) -> list[AnomalySignal]:
    """Flag cases where restock qty >> trailing 3-month consumption.

    Only run if restock data is available (from May 2026).
    """
    signals: list[AnomalySignal] = []
    if restock.empty or monthly.empty:
        return signals

    # Aggregate restock by drug_canonical
    if "drug_canonical" not in restock.columns or "qty" not in restock.columns:
        return signals

    restock_agg = (
        restock.groupby("drug_canonical", as_index=False)["qty"]
               .sum()
               .rename(columns={"qty": "restock_qty"})
    )

    # Trailing 3-month consumption per farm × drug
    all_months = sorted(monthly["year_month"].unique())
    if len(all_months) < 3:
        return signals
    recent_3 = all_months[-3:]

    trailing = (
        monthly[monthly["year_month"].isin(recent_3)]
        .groupby(["farm_id", "drug_canonical"], as_index=False)["treatment_count"]
        .sum()
        .rename(columns={"treatment_count": "trailing_3m_usage"})
    )

    merged = trailing.merge(restock_agg, on="drug_canonical", how="inner")
    if merged.empty:
        return signals

    merged["ratio"] = merged["restock_qty"] / merged["trailing_3m_usage"].replace(0, np.nan)
    flagged = merged[merged["ratio"] > _PROCUREMENT_RATIO_THRESHOLD].dropna(subset=["ratio"])

    for _, row in flagged.iterrows():
        drug = row["drug_canonical"]
        ratio = float(row["ratio"])
        restock_qty = float(row["restock_qty"])
        usage = float(row["trailing_3m_usage"])
        severity = "high" if ratio > 6 else "medium"

        signals.append(AnomalySignal(
            entity_id=int(row["farm_id"]),
            entity_type="farm",
            anomaly_type="drug_procurement_mismatch",
            severity=severity,
            metric_value=round(ratio, 2),
            expected_range=(0.0, float(_PROCUREMENT_RATIO_THRESHOLD)),
            detection_method="rule_based",
            reason=(
                f"Drug '{drug}': restock qty {restock_qty:.0f} is "
                f"{ratio:.1f}× the 3-month trailing usage ({usage:.0f} treatments). "
                "Possible over-procurement or stockpiling."
            ),
            recommended_action=(
                f"Review procurement order for '{drug}'. Verify usage records "
                "are complete and quantities are reasonable."
            ),
            detected_on=date.today().isoformat(),
        ))

    return signals


# ============================================================================
# Multivariate Isolation Forest (per farm across top drugs)
# ============================================================================

def _build_farm_drug_matrix(monthly: pd.DataFrame, top_n_drugs: int = 8) -> pd.DataFrame | None:
    """Build a farm × month pivot with top-N drugs as columns.

    Rows: one per (farm_id, year_month).
    Columns: treatment_count for each of the top-N most used drugs across all farms.
    Returns None if insufficient data.
    """
    if monthly.empty:
        return None

    # Pick the globally most used drugs
    drug_totals = monthly.groupby("drug_canonical")["treatment_count"].sum()
    top_drugs = drug_totals.nlargest(top_n_drugs).index.tolist()
    if len(top_drugs) < 2:
        return None

    sub = monthly[monthly["drug_canonical"].isin(top_drugs)]
    pivot = sub.pivot_table(
        index=["farm_id", "year_month"],
        columns="drug_canonical",
        values="treatment_count",
        aggfunc="sum",
        fill_value=0,
    ).reset_index()
    pivot.columns.name = None
    return pivot


def _run_isolation_forest(
    pivot: pd.DataFrame,
    feature_cols: list[str],
    contamination: float,
) -> tuple[pd.DataFrame, list[AnomalySignal]]:
    """Fit IsolationForest on the farm×month drug matrix and return scored signals."""
    signals: list[AnomalySignal] = []

    X_raw = pivot[feature_cols].fillna(0).values
    if X_raw.shape[0] < 10:
        logger.warning("Too few rows (%d) for IF — skipping multivariate drug detection", X_raw.shape[0])
        return pivot, signals

    scaler = StandardScaler()
    X = scaler.fit_transform(X_raw)

    model = IsolationForest(
        n_estimators=200,
        max_samples=min(0.8, max(0.5, 50 / X.shape[0])),
        contamination=contamination,
        random_state=42,
        n_jobs=-1,
    )
    model.fit(X)

    raw_scores = model.score_samples(X)   # negative; more negative = more anomalous
    predictions = model.predict(X)        # -1 = anomaly, 1 = normal

    pivot = pivot.copy()
    pivot["if_score"] = -raw_scores       # invert: higher = more anomalous
    pivot["is_anomaly"] = (predictions == -1).astype(int)

    p75 = float(pivot["if_score"].quantile(0.75))
    p90 = float(pivot["if_score"].quantile(0.90))

    anomalies = pivot[pivot["is_anomaly"] == 1].sort_values("if_score", ascending=False)

    for _, row in anomalies.iterrows():
        score = float(row["if_score"])
        severity = "high" if score >= p90 else ("medium" if score >= p75 else "low")

        # Identify top contributing drugs for this row
        drug_vals = {d: float(row[d]) for d in feature_cols if d in row.index}
        top_drugs = sorted(drug_vals, key=lambda k: drug_vals[k], reverse=True)[:3]
        contrib = "; ".join(f"{d}={drug_vals[d]:.0f}" for d in top_drugs)

        signals.append(AnomalySignal(
            entity_id=int(row["farm_id"]),
            entity_type="farm",
            anomaly_type="drug_multivariate_anomaly",
            severity=severity,
            metric_value=round(score, 4),
            expected_range=(
                round(float(pivot["if_score"].quantile(0.25)), 4),
                round(p75, 4),
            ),
            detection_method="isolation_forest",
            reason=(
                f"Unusual drug usage pattern in {row['year_month']} "
                f"(IF score={score:.3f}): {contrib}"
            ),
            recommended_action=(
                "Investigate unusual drug co-usage pattern — may indicate "
                "unreported disease event or data entry error"
            ),
            detected_on=str(row["year_month"]) + "-01",
        ))

    return pivot, signals


# ============================================================================
# Result dataclass
# ============================================================================

@dataclass
class DrugAnomalyReport:
    generated_at: str
    months_analyzed: int
    farm_id: int | None
    farms_processed: int
    pairs_analyzed: int
    total_signals: int
    high_severity: int
    medium_severity: int
    low_severity: int
    contamination_used: float
    multivariate_drug_cols: list[str]
    signals: list[dict[str, Any]] = field(default_factory=list)
    top_anomalies: list[dict[str, Any]] = field(default_factory=list)


# ============================================================================
# Main entry point
# ============================================================================

def run_drug_anomaly_detection(
    farm_id: int | None = None,
    months_back: int = _DEFAULT_MONTHS_BACK,
) -> DrugAnomalyReport:
    """Run full drug usage anomaly detection pipeline.

    Parameters
    ----------
    farm_id : int | None
        Restrict to one farm, or None for all enrolled farms.
    months_back : int
        How many months of history to load (default 24).

    Returns
    -------
    DrugAnomalyReport with all signals and summary statistics.
    """
    logger.info("Loading monthly drug consumption (farm_id=%s, months_back=%d)", farm_id, months_back)
    monthly = _load_monthly_consumption(months_back, farm_id)

    if monthly.empty:
        logger.warning("No drug consumption data found — returning empty report")
        return DrugAnomalyReport(
            generated_at=datetime.now(timezone.utc).isoformat(),
            months_analyzed=months_back,
            farm_id=farm_id,
            farms_processed=0,
            pairs_analyzed=0,
            total_signals=0,
            high_severity=0,
            medium_severity=0,
            low_severity=0,
            contamination_used=_CONTAMINATION_DEFAULT,
            multivariate_drug_cols=[],
        )

    # Filter pairs with insufficient history
    pair_events = monthly.groupby(["farm_id", "drug_canonical"])["treatment_count"].sum()
    eligible_pairs = pair_events[pair_events >= _MIN_EVENTS].index
    monthly_filtered = monthly.set_index(["farm_id", "drug_canonical"])
    monthly_filtered = monthly_filtered.loc[
        monthly_filtered.index.intersection(eligible_pairs)
    ].reset_index()

    farms_processed = int(monthly_filtered["farm_id"].nunique())
    pairs_analyzed = int(monthly_filtered.groupby(["farm_id", "drug_canonical"]).ngroups)
    logger.info("Farms: %d, drug pairs: %d", farms_processed, pairs_analyzed)

    all_signals: list[AnomalySignal] = []

    # 1. Spike detection
    logger.info("Running spike detection...")
    all_signals.extend(_detect_spikes(monthly_filtered))

    # 2. New drug introduction
    logger.info("Running new drug introduction detection...")
    all_signals.extend(_detect_new_drugs(monthly_filtered, months_back))

    # 3. Procurement mismatch
    logger.info("Loading restock requests for procurement mismatch check...")
    restock = _load_restock_requests()
    all_signals.extend(_detect_procurement_mismatches(monthly_filtered, restock))

    # 4. Multivariate Isolation Forest
    logger.info("Building drug matrix for Isolation Forest...")
    pivot = _build_farm_drug_matrix(monthly_filtered, top_n_drugs=8)
    multivariate_cols: list[str] = []
    if pivot is not None:
        drug_cols = [c for c in pivot.columns if c not in ("farm_id", "year_month")]
        multivariate_cols = drug_cols

        # Estimate contamination from spike signal rate
        total_rows = len(pivot)
        contamination = float(np.clip(
            len(all_signals) / max(total_rows, 1),
            _CONTAMINATION_MIN,
            _CONTAMINATION_MAX,
        ))
        if total_rows < 10:
            contamination = _CONTAMINATION_DEFAULT
        logger.info("IF contamination=%.3f, matrix shape=%s", contamination, pivot.shape)

        _, if_signals = _run_isolation_forest(pivot, drug_cols, contamination)
        all_signals.extend(if_signals)
    else:
        contamination = _CONTAMINATION_DEFAULT

    # Deduplicate by (entity_id, anomaly_type, detected_on) — keep highest severity
    severity_rank = {"high": 3, "medium": 2, "low": 1}
    seen: dict[tuple, AnomalySignal] = {}
    for sig in all_signals:
        key = (sig.entity_id, sig.anomaly_type, sig.detected_on)
        if key not in seen or severity_rank.get(sig.severity, 0) > severity_rank.get(seen[key].severity, 0):
            seen[key] = sig
    deduped = list(seen.values())

    high = sum(1 for s in deduped if s.severity == "high")
    medium = sum(1 for s in deduped if s.severity == "medium")
    low = sum(1 for s in deduped if s.severity == "low")

    logger.info(
        "Drug anomaly detection complete: %d signals (H=%d M=%d L=%d)",
        len(deduped), high, medium, low
    )

    # Top anomalies sorted by severity then score
    def _sort_key(s: AnomalySignal) -> tuple:
        return (-severity_rank.get(s.severity, 0), -(s.metric_value or 0))

    top = sorted(deduped, key=_sort_key)[:50]

    return DrugAnomalyReport(
        generated_at=datetime.now(timezone.utc).isoformat(),
        months_analyzed=months_back,
        farm_id=farm_id,
        farms_processed=farms_processed,
        pairs_analyzed=pairs_analyzed,
        total_signals=len(deduped),
        high_severity=high,
        medium_severity=medium,
        low_severity=low,
        contamination_used=round(contamination, 4),
        multivariate_drug_cols=multivariate_cols,
        signals=[asdict(s) for s in deduped],
        top_anomalies=[asdict(s) for s in top],
    )


def save_drug_anomaly_report(report: DrugAnomalyReport) -> Path:
    """Save report to outputs/anomalies/drug_anomaly_<ts>.json."""
    OUTPUT_DIR.mkdir(parents=True, exist_ok=True)
    ts = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ")
    suffix = f"_farm{report.farm_id}" if report.farm_id else ""
    out = OUTPUT_DIR / f"drug_anomaly_{ts}{suffix}.json"

    payload = {
        "generated_at":           report.generated_at,
        "months_analyzed":        report.months_analyzed,
        "farm_id":                report.farm_id,
        "farms_processed":        report.farms_processed,
        "pairs_analyzed":         report.pairs_analyzed,
        "total_signals":          report.total_signals,
        "high_severity":          report.high_severity,
        "medium_severity":        report.medium_severity,
        "low_severity":           report.low_severity,
        "contamination_used":     report.contamination_used,
        "multivariate_drug_cols": report.multivariate_drug_cols,
        "signals":                report.signals,
        "top_anomalies":          report.top_anomalies,
    }
    out.write_text(json.dumps(payload, indent=2, default=str))
    logger.info("Drug anomaly report saved: %s", out)
    return out


def load_latest_drug_anomaly_report(farm_id: int | None = None) -> dict | None:
    """Load the most recent drug anomaly report from disk (for API use)."""
    suffix = f"_farm{farm_id}" if farm_id else ""
    pattern = f"drug_anomaly_*{suffix}.json"
    files = sorted(OUTPUT_DIR.glob(pattern))
    if not files:
        # Fall back to any drug anomaly report if farm-specific not found
        files = sorted(OUTPUT_DIR.glob("drug_anomaly_*.json"))
    if not files:
        return None
    try:
        return json.loads(files[-1].read_text())
    except Exception:
        return None


# ============================================================================
# CLI smoke test
# ============================================================================

if __name__ == "__main__":
    import argparse
    import sys
    logging.basicConfig(
        level=logging.INFO,
        stream=sys.stdout,
        format="%(asctime)s %(levelname)s %(name)s: %(message)s",
    )

    parser = argparse.ArgumentParser(description="Drug usage anomaly detection")
    parser.add_argument("--farm", type=int, default=None,
                        help="Restrict to one farm (default: all enrolled)")
    parser.add_argument("--months", type=int, default=_DEFAULT_MONTHS_BACK,
                        help="Months of history to analyze (default 24)")
    args = parser.parse_args()

    print(f"\n=== Drug Usage Anomaly Detector — farm={args.farm}, months={args.months} ===")
    report = run_drug_anomaly_detection(farm_id=args.farm, months_back=args.months)

    path = save_drug_anomaly_report(report)

    print(f"\nSummary:")
    print(f"  Farms processed  : {report.farms_processed}")
    print(f"  Drug pairs       : {report.pairs_analyzed}")
    print(f"  Total signals    : {report.total_signals}")
    print(f"  High severity    : {report.high_severity}")
    print(f"  Medium severity  : {report.medium_severity}")
    print(f"  Low severity     : {report.low_severity}")
    print(f"  Contamination    : {report.contamination_used}")
    print(f"  IF drug cols     : {report.multivariate_drug_cols}")
    print(f"  Saved to         : {path}")

    if report.top_anomalies:
        print(f"\nTop anomalies (up to 10):")
        for sig in report.top_anomalies[:10]:
            print(f"  [{sig['severity'].upper():6}] farm={sig['entity_id']} "
                  f"type={sig['anomaly_type']} | {sig['reason'][:90]}")
