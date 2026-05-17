"""CLI entrypoint for running cleaning rules on extracted tables."""

from __future__ import annotations

import argparse
import json
from dataclasses import asdict
from pathlib import Path
from datetime import datetime, timezone

from data_access.extract_animals import AnimalExtractor
from data_access.extract_events import EventExtractor
from data_access.extract_farms import FarmExtractor
from cleaning.rules import clean_table
from config.settings import get_output_path


OUTPUT_DIR = get_output_path("cleaned")

EXTRACTORS = {
    "animals": AnimalExtractor,
    "events": EventExtractor,
    "farms": FarmExtractor,
}


def _build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description="Run deterministic cleaning rules on extracted tables")
    parser.add_argument(
        "--tables",
        nargs="+",
        choices=list(EXTRACTORS),
        default=list(EXTRACTORS),
        help="Tables to clean (default: all)",
    )
    parser.add_argument(
        "--limit",
        type=int,
        default=None,
        help="Limit rows per table for testing",
    )
    return parser


def main() -> None:
    parser = _build_parser()
    args = parser.parse_args()

    OUTPUT_DIR.mkdir(parents=True, exist_ok=True)
    run_ts = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ")
    all_reports = {}

    for table in args.tables:
        print(f"\nCleaning {table}...")
        extractor = EXTRACTORS[table]()
        df = extractor.fetch(limit=args.limit)
        print(f"  Loaded {len(df)} rows")

        cleaned_df, report = clean_table(table, df)

        # Save cleaned parquet-style JSON
        out_path = OUTPUT_DIR / f"{table}_cleaned_{run_ts}.json"
        cleaned_df.to_json(out_path, orient="records", date_format="iso", default_handler=str)

        all_reports[table] = asdict(report)

        print(f"  Output: {len(cleaned_df)} rows ({report.rows_dropped} dropped, {report.drop_rate}% drop rate)")
        if report.fields_imputed:
            print(f"  Imputed: {report.fields_imputed}")
        if report.warnings:
            for w in report.warnings:
                print(f"  ⚠ {w}")
        print(f"  Saved: {out_path}")

    # Write summary report
    summary_path = OUTPUT_DIR / f"cleaning_summary_{run_ts}.json"
    summary_path.write_text(json.dumps(all_reports, indent=2, default=str))
    print(f"\nCleaning summary: {summary_path}")


if __name__ == "__main__":
    main()
