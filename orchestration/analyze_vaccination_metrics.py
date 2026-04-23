"""CLI entrypoint for Batch 7 vaccination analytics."""

from __future__ import annotations

import argparse
import sys

from analysis.vaccination_analytics import generate_vaccination_report


def main():
    parser = argparse.ArgumentParser(description="Generate vaccination analytics report")
    parser.add_argument("--days", type=int, default=365, help="Number of days to look back (default: 365)")
    parser.add_argument("--farm_id", type=int, default=None, help="Optional farm ID filter")
    parser.add_argument("--district_id", type=int, default=None, help="Optional district ID filter")
    args = parser.parse_args()

    try:
        report = generate_vaccination_report(days=args.days, farm_id=args.farm_id, district_id=args.district_id)
        if report is None:
            print("ERROR: No vaccination data available for the given parameters.", file=sys.stderr)
            sys.exit(1)

        summary = report["summary"]
        print("✓ Vaccination report generated successfully.")
        print(f"  Period: {report['period']['start_date']} to {report['period']['end_date']}")
        print(f"  Records: {summary['total_records']}")
        print(f"  Total Doses: {summary['total_doses']:,}")
        print(f"  Animals Vaccinated: {summary['total_animals_vaccinated']:,}")
        print(f"  Active Farms: {summary['active_farms']}")
        print(f"  Campaign Batches: {summary['campaign_batches']}")
    except Exception as exc:
        print(f"ERROR: {exc}", file=sys.stderr)
        sys.exit(1)


if __name__ == "__main__":
    main()