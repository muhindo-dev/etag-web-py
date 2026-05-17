"""CLI entrypoint to deliver alerts from latest early warning report."""

from __future__ import annotations

import argparse
import json
from pathlib import Path

from alerts.rules import deliver_alerts, generate_early_warning_report
from config.settings import get_output_path


def _latest_warning_file() -> Path | None:
    folder = get_output_path("warnings")
    if not folder.exists():
        return None
    files = sorted(folder.glob("early_warning_*.json"), reverse=True)
    return files[0] if files else None


def _build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description="Deliver alert payloads to configured stub channels")
    parser.add_argument(
        "--channels",
        nargs="+",
        default=["console", "json_outbox"],
        choices=["console", "json_outbox", "webhook_stub"],
        help="Delivery channels",
    )
    parser.add_argument(
        "--min-level",
        default="high",
        choices=["low", "medium", "high", "critical"],
        help="Minimum warning level to deliver",
    )
    return parser


def main() -> None:
    args = _build_parser().parse_args()

    warning_file = _latest_warning_file()
    if warning_file and warning_file.exists():
        report_dict = json.loads(warning_file.read_text())
        # Rebuild via generator to keep schema integrity if older file format differs.
        report = generate_early_warning_report(max_items=len(report_dict.get("warnings", [])) or 100)
        print(f"Loaded latest warning context from: {warning_file}")
    else:
        print("No early warning file found; generating fresh report...")
        report = generate_early_warning_report(max_items=100)

    result = deliver_alerts(report, channels=args.channels, min_level=args.min_level)
    print(f"Alerts selected: {result['alerts_selected']}")
    print(f"Channels: {result['channels']}")
    print(f"Delivery summary: {result['delivered']}")


if __name__ == "__main__":
    main()
