"""CLI entrypoint for weekly analytics report generation."""

from __future__ import annotations

import argparse

from reports.weekly_generator import generate_weekly_report, write_weekly_report


def _build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description="Generate weekly analytics insight report")
    parser.add_argument("--days", type=int, default=7, help="Number of days in reporting window (default: 7)")
    return parser


def main() -> None:
    parser = _build_parser()
    args = parser.parse_args()

    print(f"Generating weekly analytics report ({args.days}-day window)...")
    report = generate_weekly_report(days_back=args.days)
    json_path, md_path = write_weekly_report(report)

    print(f"\nWeekly Insight Report")
    print(f"  Period       : {report.week_start} → {report.week_end}")
    print(f"  Status       : {report.status_level.upper()}")
    print(f"  KPIs         : {len(report.kpis)}")
    print(f"  Top alerts   : {len(report.top_alerts)}")
    print(f"  Risk rankings: {len(report.farm_risk_ranking)} farms ranked")
    print(f"\n  Narrative: {report.narrative_summary}")
    print(f"\nArtifacts:")
    print(f"  JSON: {json_path}")
    print(f"  Markdown: {md_path}")


if __name__ == "__main__":
    main()
