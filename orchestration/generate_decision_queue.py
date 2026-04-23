"""CLI entrypoint for Batch 8-05 decision queue generation."""

from __future__ import annotations

import argparse
import sys

from analysis.decision_queue import generate_decision_queue


def main() -> None:
    parser = argparse.ArgumentParser(description="Generate ranked decision queue from B8 analytics")
    parser.add_argument("--min-priority", type=float, default=30.0,
                        help="Minimum priority score to include (0-100, default: 30)")
    parser.add_argument("--limit", type=int, default=200,
                        help="Maximum number of actions to return (default: 200)")
    args = parser.parse_args()

    try:
        report = generate_decision_queue(min_priority=args.min_priority, limit=args.limit)
        summary = report.get("summary", {})
        print("✓ Decision queue generated successfully.")
        print(f"  Total Actions: {summary.get('total_actions', 0)}")
        print(f"  Immediate: {summary.get('immediate_count', 0)}")
        print(f"  This Week: {summary.get('this_week_count', 0)}")
        breakdown = summary.get("action_type_breakdown", {})
        if breakdown:
            print("  Action Type Breakdown:")
            for atype, cnt in sorted(breakdown.items(), key=lambda x: x[1], reverse=True):
                print(f"    {atype}: {cnt}")
        scope = summary.get("scope_breakdown", {})
        if scope:
            print("  Scope Breakdown:")
            for s, cnt in sorted(scope.items(), key=lambda x: x[1], reverse=True):
                print(f"    {s}: {cnt}")
    except Exception as exc:
        print(f"ERROR: {exc}", file=sys.stderr)
        sys.exit(1)


if __name__ == "__main__":
    main()
