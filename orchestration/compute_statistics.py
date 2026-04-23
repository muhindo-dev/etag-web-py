"""CLI entrypoint for statistics operations on analytics data."""

from __future__ import annotations

import argparse
from pathlib import Path
import json

from data_access.extract_animals import AnimalExtractor
from analysis.statistics import (
    compute_descriptive_stats,
    compute_percentiles,
    detect_outliers_iqr,
    detect_outliers_zscore,
    generate_summary_report,
)


def _build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        description="Compute statistics on extracted tables (animals, events, farms)"
    )
    parser.add_argument(
        "--describe",
        choices=["animals", "events", "farms"],
        help="Table to describe with full statistics",
    )
    parser.add_argument(
        "--farm_id",
        type=int,
        default=None,
        help="Optional: filter to specific farm_id",
    )
    parser.add_argument(
        "--output",
        type=Path,
        default=None,
        help="Optional: write results to JSON file",
    )
    return parser


def main() -> None:
    parser = _build_parser()
    args = parser.parse_args()

    if not args.describe:
        print("No table specified. Use --describe {animals|events|farms}")
        return

    # Extract data
    if args.describe == "animals":
        extractor = AnimalExtractor()
        df = extractor.fetch()
    else:
        print(f"Table {args.describe} extraction not yet implemented")
        return

    # Filter by farm if specified
    if args.farm_id and "farm_id" in df.columns:
        df = df[df["farm_id"] == args.farm_id]

    # Compute statistics
    numeric_cols = df.select_dtypes(include=["number"]).columns.tolist()
    report = {}

    print(f"\nStatistics for {args.describe} (rows: {len(df)}):")
    for col in numeric_cols:
        stats = compute_descriptive_stats(df[col])
        report[col] = stats
        print(f"  {col}: mean={stats['mean']}, median={stats['median']}, std={stats['std']}")

    # Write output if requested
    if args.output:
        args.output.parent.mkdir(parents=True, exist_ok=True)
        args.output.write_text(json.dumps(report, indent=2, default=str))
        print(f"\nResults written to: {args.output}")


if __name__ == "__main__":
    main()
