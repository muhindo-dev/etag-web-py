"""
CLI entrypoint for Reproduction Analytics (B6-02)

Usage:
    python -m orchestration.analyze_reproduction_metrics --days 365
    python -m orchestration.analyze_reproduction_metrics --days 365 --farm_id 128
"""

import argparse
import sys

from analysis.reproduction_analytics import generate_reproduction_report


def main():
    parser = argparse.ArgumentParser(
        description="Generate reproduction and pregnancy analytics report"
    )
    parser.add_argument(
        "--days",
        type=int,
        default=365,
        help="Number of days to look back (default: 365)",
    )
    parser.add_argument(
        "--farm_id",
        type=int,
        default=None,
        help="Optional farm ID to filter by",
    )

    args = parser.parse_args()

    try:
        report = generate_reproduction_report(days=args.days, farm_id=args.farm_id)

        if report is None:
            print(
                "ERROR: No reproduction data available for the given parameters.",
                file=sys.stderr,
            )
            sys.exit(1)

        print(f"✓ Reproduction report generated successfully.")
        print(f"  Period: {report['period']['start_date']} to {report['period']['end_date']}")
        print(f"  Active Pregnancies: {report['summary']['active_pregnancies']}")
        print(f"  Avg Calving Interval: {report['summary']['avg_calving_interval_days']} days")
        print(f"  Herd Fertility Score: {report['summary']['herd_fertility_score']}")
        print(f"  Breeding Efficiency: {report['summary']['breeding_efficiency_pct']}%")

        status_counts = report["pregnancy_status_distribution"]["counts"]
        print(f"\n  Female Animal Distribution:")
        print(f"    Pregnant: {status_counts['pregnant']}")
        print(f"    Lactating: {status_counts['lactating']}")
        print(f"    Open: {status_counts['open']}")
        print(f"    Culled: {status_counts['culled']}")

        analytics = report["pregnancy_analytics"]
        print(f"\n  Pregnancy Analytics:")
        print(f"    Total Pregnancies (Historical): {analytics['total_pregnancies']}")
        print(f"    Successful: {analytics['successful']}")
        print(f"    Aborted: {analytics['aborted']}")
        print(f"    Success Rate: {analytics['success_rate_pct']}%")
        print(f"    Abort Rate: {analytics['abort_rate_pct']}%")
        print(f"    Avg Gestation: {analytics['avg_gestation_days']} days")

    except Exception as e:
        print(f"ERROR: {e}", file=sys.stderr)
        import traceback

        traceback.print_exc()
        sys.exit(1)


if __name__ == "__main__":
    main()
