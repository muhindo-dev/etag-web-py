"""CLI entrypoint for Batch 8 intervention outcome intelligence."""

from __future__ import annotations

import argparse
import sys

from analysis.intervention_outcomes import generate_intervention_outcomes_report


def main() -> None:
    parser = argparse.ArgumentParser(description="Generate intervention outcome intelligence report")
    parser.add_argument("--days", type=int, default=60, help="Evaluation lookback window in days (default: 60)")
    args = parser.parse_args()

    try:
        report = generate_intervention_outcomes_report(days=args.days)
        summary = report.get("summary", {})
        print("✓ Intervention outcomes report generated successfully.")
        print(f"  Farms Evaluated: {summary.get('farms_evaluated', 0)}")
        print(f"  Improved Farms: {summary.get('improved_farms', 0)}")
        print(f"  Stable Farms: {summary.get('stable_farms', 0)}")
        print(f"  Declined Farms: {summary.get('declined_farms', 0)}")
        print(f"  Avg Outcome Score: {summary.get('avg_outcome_score', 0)}")
    except Exception as exc:
        print(f"ERROR: {exc}", file=sys.stderr)
        sys.exit(1)


if __name__ == "__main__":
    main()