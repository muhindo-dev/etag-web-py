"""CLI entrypoint for Batch 8-03 field reliability scorecards."""

from __future__ import annotations

import argparse
import sys

from analysis.field_reliability import generate_field_reliability_report


def main() -> None:
    parser = argparse.ArgumentParser(description="Generate field reliability scorecard report")
    parser.add_argument("--days", type=int, default=180, help="Lookback window in days (default: 180)")
    args = parser.parse_args()

    try:
        report = generate_field_reliability_report(days=args.days)
        summary = report.get("summary", {})
        print("✓ Field reliability report generated successfully.")
        print(f"  Operators Scored: {summary.get('operators_scored', 0)}")
        print(f"  Overall Sync Success Rate: {summary.get('overall_sync_success_rate_pct', 0)}%")
        print(f"  Workflow Types Scored: {summary.get('workflow_types_scored', 0)}")
        print(f"  Overall Event Error Rate: {summary.get('overall_event_error_rate_pct', 0)}%")
        print(f"  Riskiest Workflow: {summary.get('riskiest_workflow', 'N/A')}")
    except Exception as exc:
        print(f"ERROR: {exc}", file=sys.stderr)
        sys.exit(1)


if __name__ == "__main__":
    main()
