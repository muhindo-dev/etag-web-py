"""CLI entrypoint for profiling core analytics tables."""

from __future__ import annotations

import argparse

from analysis.profiling import run_core_table_profiling, write_profile_outputs


def _build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        description=(
            "Profile core tables and write JSON/Markdown outputs "
            "for row counts, null rates, duplicates, uniqueness, and freshness windows."
        )
    )
    parser.add_argument(
        "--tables",
        nargs="+",
        default=["animals", "events", "farms"],
        help="Override the default core tables.",
    )
    return parser


def main() -> None:
    parser = _build_parser()
    args = parser.parse_args()

    profile_data = run_core_table_profiling(table_names=args.tables)
    json_path, md_path = write_profile_outputs(profile_data)

    print("Profiling completed")
    print(f"JSON report: {json_path}")
    print(f"Markdown report: {md_path}")


if __name__ == "__main__":
    main()
