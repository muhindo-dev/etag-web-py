"""CLI to build and persist all feature store datasets."""

from __future__ import annotations

import argparse
import json
from pathlib import Path
from datetime import datetime, timezone

from features.feature_store import build_all_features
from features.validation import validate_all
from config.settings import get_output_path

OUTPUT_DIR = get_output_path("features")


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

    # Validate all feature sets before saving
    validations = validate_all(features)
    for name, vr in validations.items():
        if not vr.ok:
            print(f"  [VALIDATION FAIL] {name}: {'; '.join(vr.issues)}")
        elif vr.warnings:
            for w in vr.warnings:
                print(f"  [WARN] {name}: {w}")

    saved = []

    for name, result in features.items():
        if not result.ok:
            print(f"  {name}: SKIPPED ({result.status}) — {result.reason}")
            continue
        vr = validations.get(name)
        if vr and not vr.ok:
            print(f"  {name}: SKIPPED (validation failed) — {'; '.join(vr.issues)}")
            continue
        df = result.data
        out_path = OUTPUT_DIR / f"{name}_{run_ts}.json"
        df.to_json(out_path, orient="records", date_format="iso", default_handler=str)
        saved.append(str(out_path))
        print(f"  {name}: {result.n_rows} rows → {out_path}")
        print(f"    Columns: {list(df.columns)}")

    manifest = OUTPUT_DIR / f"manifest_{run_ts}.json"
    manifest.write_text(json.dumps({"run_ts": run_ts, "days_back": args.days, "files": saved}, indent=2))
    print(f"\nManifest: {manifest}")


if __name__ == "__main__":
    main()
