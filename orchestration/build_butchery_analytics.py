"""CLI to build butchery and packaging analytics outputs."""

from __future__ import annotations

import argparse
from datetime import datetime, timezone

from analysis.butchery_analytics import build_butchery_summary, save_butchery_artifacts


def _build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description="Build butchery analytics datasets")
    parser.add_argument("--days", type=int, default=180, help="Lookback window in days (default: 180)")
    return parser


def main() -> None:
    args = _build_parser().parse_args()
    run_ts = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ")

    print(f"Building butchery analytics (days={args.days})...")
    datasets = build_butchery_summary(days_back=args.days)
    saved = save_butchery_artifacts(datasets, run_ts, args.days)

    for name, path in saved.items():
        print(f"  {name}: {path}")


if __name__ == "__main__":
    main()
