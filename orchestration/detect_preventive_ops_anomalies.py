"""CLI entrypoint for preventive-health and offline-sync anomaly detection."""

from __future__ import annotations

import argparse

from anomaly.preventive_ops import run_preventive_ops_anomaly_detection, save_preventive_ops_report


def _build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description="Run preventive operations anomaly detectors")
    parser.add_argument("--days", type=int, default=365, help="Lookback window in days (default: 365)")
    return parser


def main() -> None:
    args = _build_parser().parse_args()
    print(f"Running preventive-ops anomaly detection (days={args.days})...")
    report = run_preventive_ops_anomaly_detection(days_back=args.days)
    out = save_preventive_ops_report(report)
    print(f"  Signals: {report.total_signals}")
    print(f"  High/Medium/Low: {report.high_severity}/{report.medium_severity}/{report.low_severity}")
    print(f"Saved: {out}")


if __name__ == "__main__":
    main()