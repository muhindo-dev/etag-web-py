"""CLI entrypoint for advanced anomaly detection."""

from __future__ import annotations

import argparse

from anomaly.advanced import run_advanced_anomaly_detection, save_advanced_anomaly_report


def _build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description="Run advanced anomaly detectors")
    parser.add_argument("--days", type=int, default=180, help="Lookback window in days (default: 180)")
    return parser


def main() -> None:
    args = _build_parser().parse_args()
    print(f"Running advanced anomaly detection (days={args.days})...")
    report = run_advanced_anomaly_detection(days_back=args.days)
    out = save_advanced_anomaly_report(report)
    print(f"  Signals: {report.total_signals}")
    print(f"  High/Medium/Low: {report.high_severity}/{report.medium_severity}/{report.low_severity}")
    print(f"Saved: {out}")


if __name__ == "__main__":
    main()
