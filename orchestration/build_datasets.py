"""CLI entrypoint to build and persist all chart-ready aggregated datasets."""

from __future__ import annotations

import argparse
import json
from pathlib import Path
from datetime import datetime, timezone

from features.daily_aggregates import build_all_daily_datasets
from features.farm_aggregates import build_farm_combined_summary
from features.district_aggregates import build_district_combined_summary
from config.settings import get_output_path


OUTPUT_DIR = get_output_path("datasets")


def _build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description="Build chart-ready aggregated datasets")
    parser.add_argument("--days", type=int, default=30, help="Number of days back to aggregate (default: 30)")
    parser.add_argument("--only", choices=["daily", "farm", "district"], default=None,
                        help="Build only one dataset group")
    return parser


def _save_dataset(df, name: str, run_ts: str) -> Path:
    """Save dataframe as JSON and return path."""
    OUTPUT_DIR.mkdir(parents=True, exist_ok=True)
    out_path = OUTPUT_DIR / f"{name}_{run_ts}.json"
    out_path.write_text(df.to_json(orient="records", date_format="iso", default_handler=str))
    return out_path


def main() -> None:
    parser = _build_parser()
    args = parser.parse_args()

    run_ts = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ")
    days = args.days
    only = args.only

    print(f"Building chart-ready datasets (last {days} days)...")
    saved = []

    if only in (None, "daily"):
        print("\n[Stream 1] Daily aggregates...")
        daily = build_all_daily_datasets(days_back=days)
        for name, df in daily.items():
            path = _save_dataset(df, name, run_ts)
            saved.append(str(path))
            print(f"  {name}: {len(df)} rows → {path}")

    if only in (None, "farm"):
        print("\n[Stream 2] Farm-level aggregates...")
        farm_df = build_farm_combined_summary(days_back=days)
        path = _save_dataset(farm_df, "farm_summary", run_ts)
        saved.append(str(path))
        print(f"  farm_summary: {len(farm_df)} farms → {path}")

    if only in (None, "district"):
        print("\n[Stream 3] District-level aggregates...")
        dist_df = build_district_combined_summary(days_back=days)
        path = _save_dataset(dist_df, "district_summary", run_ts)
        saved.append(str(path))
        print(f"  district_summary: {len(dist_df)} districts → {path}")

    # Write manifest
    manifest_path = OUTPUT_DIR / f"manifest_{run_ts}.json"
    manifest_path.write_text(json.dumps({"run_ts": run_ts, "days_back": days, "files": saved}, indent=2))
    print(f"\nManifest written: {manifest_path}")
    print(f"Done. {len(saved)} dataset(s) saved.")


if __name__ == "__main__":
    main()
