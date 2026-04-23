"""CLI entrypoint for baseline disease risk scoring."""

from __future__ import annotations

import argparse

from models.train_disease_risk import run_disease_risk_scoring, save_disease_risk_report


def _build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description="Run baseline disease risk scoring model")
    parser.add_argument("--days", type=int, default=180, help="Lookback window in days (default: 180)")
    return parser


def main() -> None:
    args = _build_parser().parse_args()
    print(f"Running disease risk scoring (days={args.days})...")
    report = run_disease_risk_scoring(days_back=args.days)
    out = save_disease_risk_report(report)
    print(f"Saved: {out}")


if __name__ == "__main__":
    main()
