"""CLI entrypoint for data quality scorecard generation."""

from __future__ import annotations

import argparse
from pathlib import Path

from analysis.data_quality import run_quality_scorecard, write_scorecard_output


def _build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        description=(
            "Compute data quality scores from profiling outputs. "
            "Generates table-level and farm-level trustworthiness metrics."
        )
    )
    parser.add_argument(
        "--profiling-json",
        type=Path,
        default=None,
        help="Override path to profiling JSON output (default: latest from outputs/profiling/)",
    )
    return parser


def main() -> None:
    parser = _build_parser()
    args = parser.parse_args()

    report = run_quality_scorecard(profiling_json_path=args.profiling_json)
    json_path, md_path = write_scorecard_output(report)

    print("Quality scorecard generated")
    print(f"System Quality Level: {report.system_quality_level}")
    print(f"JSON report: {json_path}")
    print(f"Markdown report: {md_path}")

    if report.recommendations:
        print("\nRecommendations:")
        for rec in report.recommendations:
            print(f"  - {rec}")


if __name__ == "__main__":
    main()
