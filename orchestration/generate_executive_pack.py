"""CLI entrypoint for executive analytics pack generation."""

from __future__ import annotations

import argparse

from reports.executive_pack import build_executive_pack, write_executive_pack


def _build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description="Generate executive analytics pack (JSON/Markdown/XLSX/PDF)")
    parser.add_argument("--days", type=int, default=30, help="Reporting window in days (default: 30)")
    parser.add_argument(
        "--skip-weekly-refresh",
        action="store_true",
        help="Reuse the latest weekly insight artifact instead of generating a fresh one",
    )
    return parser


def main() -> None:
    args = _build_parser().parse_args()

    print(f"Generating executive analytics pack ({args.days}-day window)...")
    bundle = build_executive_pack(days_back=args.days, refresh_weekly=not args.skip_weekly_refresh)
    artifacts = write_executive_pack(bundle)

    print("\nExecutive Analytics Pack")
    print(f"  Status      : {bundle['summary'].get('status_level', 'unknown')}")
    print(f"  Anchor date : {bundle['summary'].get('anchor_date', 'n/a')}")
    print(f"  Warnings    : {bundle['summary'].get('warnings_total', 0)}")
    print(f"  Anomalies   : {bundle['summary'].get('advanced_anomaly_signals', 0)}")
    print("\nArtifacts:")
    for label, path in artifacts.items():
        print(f"  {label.upper()}: {path}")


if __name__ == "__main__":
    main()
