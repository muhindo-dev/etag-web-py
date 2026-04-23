"""CLI entrypoint for preventive operations alert generation."""

from __future__ import annotations

import argparse

from alerts.rules import generate_operational_alerts


def _build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description="Generate operational alerts for preventive health and sync reliability")
    parser.add_argument("--max-items", type=int, default=100, help="Maximum number of alert rows")
    parser.add_argument(
        "--min-level",
        type=str,
        default="medium",
        choices=["low", "medium", "high", "critical"],
        help="Minimum severity to include",
    )
    return parser


def main() -> None:
    args = _build_parser().parse_args()
    result = generate_operational_alerts(max_items=args.max_items, min_level=args.min_level)
    print(f"Operational alerts selected: {result['alert_count']}")
    print(f"Generated file: {result['output_file']}")


if __name__ == "__main__":
    main()