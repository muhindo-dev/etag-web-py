"""CLI entrypoint for anomaly detection runner."""

from __future__ import annotations

import argparse
import json
from dataclasses import asdict
from pathlib import Path
from datetime import datetime, timezone

from anomaly.detector import run_anomaly_detection
from config.settings import get_output_path


OUTPUT_DIR = get_output_path("anomalies")


def _build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description="Run baseline anomaly detection on farm data")
    parser.add_argument("--days", type=int, default=30, help="Days of data to analyze (default: 30)")
    return parser


def main() -> None:
    parser = _build_parser()
    args = parser.parse_args()

    print(f"Running anomaly detection (last {args.days} days)...")
    report = run_anomaly_detection(days_back=args.days)

    # Persist output
    OUTPUT_DIR.mkdir(parents=True, exist_ok=True)
    run_ts = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ")
    out_path = OUTPUT_DIR / f"anomaly_report_{run_ts}.json"

    report_dict = asdict(report)
    out_path.write_text(json.dumps(report_dict, indent=2, default=str))

    print(f"\nAnomaly Report:")
    print(f"  Total signals : {report.total_signals}")
    print(f"  High severity : {report.high_severity}")
    print(f"  Medium severity: {report.medium_severity}")
    print(f"  Low severity  : {report.low_severity}")

    if report.farm_risk_ranking:
        print(f"\n  Top 5 at-risk farms:")
        for r in report.farm_risk_ranking[:5]:
            print(f"    Farm {r['farm_id']}: score={r['risk_score']}, signals={r['signal_count']}, top={r['top_severity']}")

    print(f"\nReport written: {out_path}")


if __name__ == "__main__":
    main()
