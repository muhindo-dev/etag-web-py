"""CLI entrypoint for output retention policies."""

from __future__ import annotations

import argparse

from orchestration.retention import cleanup_output_artifacts, save_retention_manifest


def _build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description="Apply output artifact retention policies")
    parser.add_argument("--dry-run", action="store_true", help="Preview deletions without removing files")
    return parser


def main() -> None:
    args = _build_parser().parse_args()
    result = cleanup_output_artifacts(dry_run=args.dry_run)
    manifest_path = save_retention_manifest(result)
    print(f"Retention deleted {result['deleted_count']} file(s). Manifest: {manifest_path}")


if __name__ == "__main__":
    main()
