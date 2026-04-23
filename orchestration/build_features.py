"""CLI to build and persist all feature store datasets."""

from __future__ import annotations

import argparse
import json
from pathlib import Path
from datetime import datetime, timezone

from features.feature_store import build_all_features

OUTPUT_DIR = Path("outputs/features")


def _build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description="Build farm-level feature store datasets")
    parser.add_argument("--days", type=int, default=365, help="Rolling window in days (default: 365)")
    return parser


def main() -> None:
    parser = _build_parser()
    args = parser.parse_args()

    print(f"Building feature store (last {args.days} days)...")
    OUTPUT_DIR.mkdir(parents=True, exist_ok=True)
    run_ts = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ")

    features = build_all_features(days_back=args.days)
    saved = []

    for name, df in features.items():
        out_path = OUTPUT_DIR / f"{name}_{run_ts}.json"
        df.to_json(out_path, orient="records", date_format="iso", default_handler=str)
        saved.append(str(out_path))
        print(f"  {name}: {len(df)} rows → {out_path}")
        if not df.empty:
            print(f"    Columns: {list(df.columns)}")

    manifest = OUTPUT_DIR / f"manifest_{run_ts}.json"
    manifest.write_text(json.dumps({"run_ts": run_ts, "days_back": args.days, "files": saved}, indent=2))
    print(f"\nManifest: {manifest}")


if __name__ == "__main__":
    main()
