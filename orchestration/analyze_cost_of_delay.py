"""CLI entrypoint for Batch 8-04 cost-of-delay analytics."""

from __future__ import annotations

import argparse
import sys

from analysis.cost_of_delay import generate_cost_of_delay_report


def main() -> None:
    parser = argparse.ArgumentParser(description="Generate cost-of-delay analytics report")
    parser.add_argument("--days", type=int, default=90, help="Lookback window in days (default: 90)")
    args = parser.parse_args()

    try:
        report = generate_cost_of_delay_report(days=args.days)
        summary = report.get("summary", {})
        print("✓ Cost-of-delay report generated successfully.")
        print(f"  Signals Analyzed: {summary.get('signals_analyzed', 0)}")
        print(f"  Farms Impacted: {summary.get('farms_impacted', 0)}")
        total = summary.get('total_estimated_cost_ugx', 0)
        print(f"  Total Estimated Cost At Risk: {total:,.0f} UGX")
        print(f"  Immediate Action Signals: {summary.get('immediate_action_signals', 0)}")
        print(f"  This-Week Signals: {summary.get('this_week_signals', 0)}")
        categories = summary.get("cost_by_category", {})
        if categories:
            print("  Cost By Category:")
            for cat, amt in sorted(categories.items(), key=lambda x: x[1], reverse=True):
                print(f"    {cat}: {amt:,.0f} UGX")
    except Exception as exc:
        print(f"ERROR: {exc}", file=sys.stderr)
        sys.exit(1)


if __name__ == "__main__":
    main()
