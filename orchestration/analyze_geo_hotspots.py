"""CLI entrypoint for Batch 8 geo hotspot analytics."""

from __future__ import annotations

import argparse
import sys

from analysis.geo_hotspots import generate_geo_hotspot_report


def main() -> None:
    parser = argparse.ArgumentParser(description="Generate geo hotspot analytics report")
    parser.add_argument("--days", type=int, default=90, help="Lookback window in days (default: 90)")
    args = parser.parse_args()

    try:
        report = generate_geo_hotspot_report(days=args.days)
        if report is None:
            print("ERROR: No geo hotspot data generated.", file=sys.stderr)
            sys.exit(1)

        summary = report.get("summary", {})
        print("✓ Geo hotspot report generated successfully.")
        print(f"  Districts Scored: {summary.get('districts_scored', 0)}")
        print(f"  Critical Hotspots: {summary.get('critical_hotspots', 0)}")
        print(f"  High Hotspots: {summary.get('high_hotspots', 0)}")
        print(f"  Avg Hotspot Score: {summary.get('avg_hotspot_score', 0)}")
    except Exception as exc:
        print(f"ERROR: {exc}", file=sys.stderr)
        sys.exit(1)


if __name__ == "__main__":
    main()