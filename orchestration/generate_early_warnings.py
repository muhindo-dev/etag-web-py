"""CLI entrypoint to generate fused early warning signals."""

from __future__ import annotations

import argparse

from alerts.rules import generate_early_warning_report, save_early_warning_report


def _build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description="Generate early warning report from analytics artifacts")
    parser.add_argument("--max-items", type=int, default=100, help="Maximum warnings to keep (default: 100)")
    return parser


def main() -> None:
    args = _build_parser().parse_args()
    print(f"Generating early warnings (max_items={args.max_items})...")
    report = generate_early_warning_report(max_items=args.max_items)
    out = save_early_warning_report(report)
    print(f"  Total warnings: {report.total_warnings}")
    print(f"  Critical/High/Medium/Low: {report.critical_count}/{report.high_count}/{report.medium_count}/{report.low_count}")
    print(f"Saved: {out}")


if __name__ == "__main__":
    main()
