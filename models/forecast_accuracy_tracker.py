"""Milk forecast accuracy tracker — compares past forecasts vs actuals.

Creates and maintains the `milk_forecast_accuracy_log` table:
  farm_id, forecast_run_ts, forecast_date, forecasted_value,
  actual_value, abs_error, pct_error, evaluated_at

Daily job:
  - Loads newest v2 forecast file
  - Joins each forecast_date against actual milking events
  - Computes MAPE per farm, writes rows, raises alert if MAPE > 25%
    for 3+ consecutive evaluation weeks

Endpoint data:
  GET /api/forecast/milk/accuracy   → per-farm MAPE by month + alert flags
"""

from __future__ import annotations

import json
from dataclasses import dataclass, asdict
from datetime import date, datetime, timezone, timedelta
from pathlib import Path

import pandas as pd
from sqlalchemy import text

from config.db import get_session
from config.settings import get_output_path

OUTPUT_DIR = get_output_path("models")

_MAPE_ALERT_THRESHOLD = 25.0     # percent
_CONSECUTIVE_WEEKS_ALERT = 3     # number of bad weeks before alert fires
_TABLE = "milk_forecast_accuracy_log"


# ── Table bootstrap ───────────────────────────────────────────────────────────

def ensure_table() -> None:
    ddl = text(f"""
        CREATE TABLE IF NOT EXISTS `{_TABLE}` (
          id               BIGINT AUTO_INCREMENT PRIMARY KEY,
          farm_id          INT            NOT NULL,
          forecast_run_ts  VARCHAR(32)    NOT NULL,
          forecast_date    DATE           NOT NULL,
          forecasted_value DOUBLE         NOT NULL,
          actual_value     DOUBLE         NOT NULL,
          abs_error        DOUBLE         NOT NULL,
          pct_error        DOUBLE         NOT NULL,
          evaluated_at     DATETIME       NOT NULL,
          INDEX idx_farm_date (farm_id, forecast_date)
        ) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4
    """)
    with get_session() as session:
        session.execute(ddl)
        session.commit()


# ── Actual milk fetch ─────────────────────────────────────────────────────────

def _fetch_actual_milk(farm_ids: list[int], since: str, until: str) -> pd.DataFrame:
    """Fetch actual daily milk totals from events table."""
    if not farm_ids:
        return pd.DataFrame(columns=["farm_id", "event_date", "actual_value"])
    id_list = ",".join(str(i) for i in farm_ids)
    query = text(f"""
        SELECT
          farm_id,
          DATE(created_at) AS event_date,
          SUM(COALESCE(quantity, 0)) AS actual_value
        FROM events
        WHERE type = 'Milking'
          AND farm_id IN ({id_list})
          AND DATE(created_at) BETWEEN :since AND :until
        GROUP BY farm_id, DATE(created_at)
    """)
    try:
        with get_session() as session:
            rows = session.execute(query, {"since": since, "until": until}).mappings().all()
        df = pd.DataFrame(rows)
        df["event_date"] = pd.to_datetime(df["event_date"]).dt.strftime("%Y-%m-%d")
        df["actual_value"] = pd.to_numeric(df["actual_value"], errors="coerce").fillna(0)
        return df
    except Exception:
        return pd.DataFrame(columns=["farm_id", "event_date", "actual_value"])


# ── Core evaluation ───────────────────────────────────────────────────────────

@dataclass
class AccuracyRow:
    farm_id: int
    forecast_run_ts: str
    forecast_date: str
    forecasted_value: float
    actual_value: float
    abs_error: float
    pct_error: float
    evaluated_at: str


def evaluate_latest_forecast() -> list[AccuracyRow]:
    """Load newest v2 forecast file and score against actuals already in DB.

    Only evaluates forecast dates that are in the past (actual data exists).
    Skips dates already recorded in accuracy_log (idempotent).
    """
    ensure_table()

    # Find newest v2 forecast file
    files = sorted(OUTPUT_DIR.glob("milk_forecast_v2_*.json"), reverse=True)
    if not files:
        # Try v1 as fallback
        files = sorted(OUTPUT_DIR.glob("milk_forecast_*.json"), reverse=True)
        if not files:
            return []

    payload = json.loads(files[0].read_text())
    run_ts = payload.get("generated_at", str(files[0].stem))
    forecasts = payload.get("forecasts", [])
    if not forecasts:
        return []

    today = date.today().isoformat()
    rows_to_insert: list[AccuracyRow] = []
    evaluated_at = datetime.now(timezone.utc).isoformat()

    farm_ids = [f["farm_id"] for f in forecasts]
    # Collect date range of all forecast dates that are in the past
    all_fc_dates = [
        b["date"]
        for f in forecasts
        for b in f.get("forecast", f.get("forecast_dates", []))
        if isinstance(b, dict) and b.get("date", "9999") <= today
    ]
    if not all_fc_dates:
        return []

    since = min(all_fc_dates)
    until = max(all_fc_dates)
    actuals_df = _fetch_actual_milk(farm_ids, since, until)

    # Fetch already-logged (farm_id, forecast_date, forecast_run_ts) tuples to skip
    try:
        with get_session() as session:
            existing = session.execute(text(
                f"SELECT farm_id, forecast_date, forecast_run_ts FROM `{_TABLE}` "
                f"WHERE forecast_date BETWEEN :since AND :until",
            ), {"since": since, "until": until}).fetchall()
        logged_keys = {(int(r[0]), str(r[1])[:10], str(r[2])) for r in existing}
    except Exception:
        logged_keys = set()

    for fc in forecasts:
        farm_id = fc["farm_id"]
        forecast_list = fc.get("forecast", [])

        # Support both v2 (list of dicts) and v1 (parallel date/value lists)
        if forecast_list and isinstance(forecast_list[0], dict):
            pairs = [(b["date"], b["yhat"]) for b in forecast_list if b.get("date", "9999") <= today]
        else:
            dates  = fc.get("forecast_dates", [])
            values = fc.get("forecast_values", [])
            pairs  = [(d, v) for d, v in zip(dates, values) if d <= today]

        farm_actuals = actuals_df[actuals_df["farm_id"] == farm_id].set_index("event_date")

        for fc_date, fc_val in pairs:
            key = (farm_id, fc_date, run_ts)
            if key in logged_keys:
                continue
            if fc_date not in farm_actuals.index:
                continue  # no actual yet for this date

            actual = float(farm_actuals.loc[fc_date, "actual_value"])
            abs_err = abs(fc_val - actual)
            pct_err = (abs_err / actual * 100) if actual > 0 else 0.0

            rows_to_insert.append(AccuracyRow(
                farm_id=farm_id,
                forecast_run_ts=run_ts,
                forecast_date=fc_date,
                forecasted_value=round(fc_val, 2),
                actual_value=round(actual, 2),
                abs_error=round(abs_err, 2),
                pct_error=round(pct_err, 2),
                evaluated_at=evaluated_at,
            ))

    if rows_to_insert:
        _persist_rows(rows_to_insert)

    return rows_to_insert


def _persist_rows(rows: list[AccuracyRow]) -> None:
    sql = text(f"""
        INSERT INTO `{_TABLE}`
          (farm_id, forecast_run_ts, forecast_date, forecasted_value,
           actual_value, abs_error, pct_error, evaluated_at)
        VALUES
          (:farm_id, :forecast_run_ts, :forecast_date, :forecasted_value,
           :actual_value, :abs_error, :pct_error, :evaluated_at)
    """)
    with get_session() as session:
        for row in rows:
            session.execute(sql, asdict(row))
        session.commit()


# ── MAPE summary & alert detection ───────────────────────────────────────────

@dataclass
class FarmAccuracySummary:
    farm_id: int
    month: str             # "YYYY-MM"
    n_evaluated: int
    mape: float
    mae: float
    alert: bool            # MAPE > threshold in this month


@dataclass
class AccuracyAlert:
    farm_id: int
    consecutive_bad_weeks: int
    latest_week_mape: float
    message: str


def get_accuracy_summary(months_back: int = 3) -> dict:
    """Return per-farm MAPE by month and rolling-week alert flags.

    Monthly MAPE:
      For each (farm_id, YYYY-MM): mean(pct_error) where actual > 0

    Weekly alerts:
      If a farm's weekly MAPE exceeds 25% for 3+ consecutive ISO weeks,
      emit an AccuracyAlert with a retraining recommendation.
    """
    ensure_table()
    since = (date.today() - timedelta(days=months_back * 31)).isoformat()

    try:
        with get_session() as session:
            rows = session.execute(text(f"""
                SELECT farm_id,
                       DATE_FORMAT(forecast_date, '%Y-%m') AS month,
                       COUNT(*) AS n_evaluated,
                       AVG(pct_error) AS mape,
                       AVG(abs_error) AS mae
                FROM `{_TABLE}`
                WHERE forecast_date >= :since
                  AND actual_value > 0
                GROUP BY farm_id, DATE_FORMAT(forecast_date, '%Y-%m')
                ORDER BY farm_id, month
            """), {"since": since}).mappings().all()
        monthly_df = pd.DataFrame(rows)
    except Exception:
        monthly_df = pd.DataFrame()

    monthly: list[FarmAccuracySummary] = []
    if not monthly_df.empty:
        for _, r in monthly_df.iterrows():
            monthly.append(FarmAccuracySummary(
                farm_id=int(r["farm_id"]),
                month=str(r["month"]),
                n_evaluated=int(r["n_evaluated"]),
                mape=round(float(r["mape"]), 2),
                mae=round(float(r["mae"]), 2),
                alert=float(r["mape"]) > _MAPE_ALERT_THRESHOLD,
            ))

    alerts = _detect_consecutive_week_alerts(since)

    return {
        "generated_at": datetime.now(timezone.utc).isoformat(),
        "mape_alert_threshold_pct": _MAPE_ALERT_THRESHOLD,
        "consecutive_weeks_for_alert": _CONSECUTIVE_WEEKS_ALERT,
        "monthly_summary": [asdict(m) for m in monthly],
        "alerts": [asdict(a) for a in alerts],
    }


def _detect_consecutive_week_alerts(since: str) -> list[AccuracyAlert]:
    """Detect farms with MAPE > threshold for N+ consecutive ISO weeks."""
    try:
        with get_session() as session:
            rows = session.execute(text(f"""
                SELECT farm_id,
                       YEARWEEK(forecast_date, 1) AS iso_week,
                       AVG(pct_error)             AS week_mape
                FROM `{_TABLE}`
                WHERE forecast_date >= :since
                  AND actual_value > 0
                GROUP BY farm_id, YEARWEEK(forecast_date, 1)
                ORDER BY farm_id, iso_week
            """), {"since": since}).mappings().all()
        df = pd.DataFrame(rows)
    except Exception:
        return []

    if df.empty:
        return []

    alerts: list[AccuracyAlert] = []
    for farm_id, grp in df.groupby("farm_id"):
        grp = grp.sort_values("iso_week").reset_index(drop=True)
        grp["bad"] = grp["week_mape"] > _MAPE_ALERT_THRESHOLD

        # Count max consecutive bad weeks (run-length encoding)
        max_run = 0
        current_run = 0
        for bad in grp["bad"]:
            current_run = current_run + 1 if bad else 0
            max_run = max(max_run, current_run)

        if max_run >= _CONSECUTIVE_WEEKS_ALERT:
            latest_mape = round(float(grp.iloc[-1]["week_mape"]), 2)
            alerts.append(AccuracyAlert(
                farm_id=int(farm_id),
                consecutive_bad_weeks=int(max_run),
                latest_week_mape=latest_mape,
                message=(
                    f"Farm {farm_id}: MAPE={latest_mape}% for "
                    f"{max_run} consecutive weeks — model retraining recommended"
                ),
            ))
    return alerts


# ── Entry point ───────────────────────────────────────────────────────────────

if __name__ == "__main__":
    print("Evaluating milk forecast accuracy...")
    ensure_table()
    new_rows = evaluate_latest_forecast()
    print(f"  Scored {len(new_rows)} new forecast/actual pairs")
    summary = get_accuracy_summary()
    print(f"  Monthly records: {len(summary['monthly_summary'])}")
    if summary["alerts"]:
        print(f"  ALERTS ({len(summary['alerts'])}):")
        for a in summary["alerts"]:
            print(f"    {a['message']}")
    else:
        print("  No MAPE alerts")
