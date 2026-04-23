"""CLI entrypoint for Batch 7 offline sync analytics."""

from __future__ import annotations

import argparse
import sys

from analysis.offline_sync_analytics import generate_offline_sync_report


def main():
    parser = argparse.ArgumentParser(description="Generate offline sync reliability analytics report")
    parser.add_argument("--days", type=int, default=365, help="Number of days to look back (default: 365)")
    parser.add_argument("--status", type=str, default=None, help="Optional queue status filter")
    parser.add_argument("--change_type", type=str, default=None, help="Optional change type filter")
    args = parser.parse_args()

    try:
        report = generate_offline_sync_report(days=args.days, status=args.status, change_type=args.change_type)
        if report is None:
            print("ERROR: No offline sync data available for the given parameters.", file=sys.stderr)
            sys.exit(1)

        summary = report["summary"]
        print("✓ Offline sync report generated successfully.")
        print(f"  Period: {report['period']['start_date']} to {report['period']['end_date']}")
        print(f"  Total Changes: {summary['total_changes']}")
        print(f"  Synced: {summary['synced_changes']}")
        print(f"  Failed: {summary['failed_changes']}")
        print(f"  Pending: {summary['pending_changes']}")
        print(f"  Success Rate: {summary['success_rate_pct']}%")
        print(f"  Stale Queue Count: {summary['stale_queue_count']}")
    except Exception as exc:
        print(f"ERROR: {exc}", file=sys.stderr)
        sys.exit(1)


if __name__ == "__main__":
    main()