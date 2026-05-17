"""Artifact retention policies for scheduled analytics outputs."""

from __future__ import annotations

from datetime import datetime, timezone
import json
from pathlib import Path
import re
from typing import Any


from config.settings import get_output_path

OUTPUT_ROOT = get_output_path()          # resolves to .../outputs/
ORCHESTRATION_DIR = get_output_path("orchestration")
TIMESTAMP_RE = re.compile(r"^(?P<prefix>.+)_(?P<timestamp>\d{8}T\d{6}Z)$")

DEFAULT_KEEP_RULES: dict[str, int] = {
    "alerts": 6,
    "warnings": 6,
    "anomalies": 6,
    "models": 6,
    "butchery": 4,
    "reports": 6,
    "reports/executive": 4,
    "orchestration": 10,
}


def _target_dir(base_dir: Path, relative_dir: str) -> Path:
    if relative_dir in {".", ""}:
        return base_dir
    return base_dir / relative_dir


def _is_protected(path: Path) -> bool:
    return path.name.endswith("_latest.json") or "smoketest" in path.name


def cleanup_output_artifacts(
    base_dir: Path = OUTPUT_ROOT,
    keep_rules: dict[str, int] | None = None,
    dry_run: bool = False,
) -> dict[str, Any]:
    """Delete older timestamped artifacts while keeping the latest N per prefix."""
    keep_rules = keep_rules or DEFAULT_KEEP_RULES
    deleted_files: list[str] = []
    groups_summary: list[dict[str, Any]] = []

    for relative_dir, keep_count in keep_rules.items():
        target_dir = _target_dir(base_dir, relative_dir)
        if not target_dir.exists() or not target_dir.is_dir():
            continue

        grouped: dict[str, list[Path]] = {}
        for path in target_dir.iterdir():
            if not path.is_file() or _is_protected(path):
                continue
            match = TIMESTAMP_RE.match(path.stem)
            if not match:
                continue
            prefix = match.group("prefix")
            grouped.setdefault(prefix, []).append(path)

        for prefix, paths in grouped.items():
            paths = sorted(paths, reverse=True)
            keep = paths[:keep_count]
            purge = paths[keep_count:]

            groups_summary.append({
                "directory": relative_dir,
                "prefix": prefix,
                "total_files": len(paths),
                "kept_files": len(keep),
                "deleted_files": len(purge),
            })

            if dry_run:
                deleted_files.extend(str(path) for path in purge)
                continue

            for path in purge:
                path.unlink(missing_ok=True)
                deleted_files.append(str(path))

    return {
        "generated_at": datetime.now(timezone.utc).isoformat(),
        "dry_run": dry_run,
        "keep_rules": keep_rules,
        "deleted_count": len(deleted_files),
        "deleted_files": deleted_files,
        "groups": groups_summary,
    }


def save_retention_manifest(result: dict[str, Any]) -> Path:
    """Persist retention results into the orchestration output folder."""
    ORCHESTRATION_DIR.mkdir(parents=True, exist_ok=True)
    run_ts = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ")
    path = ORCHESTRATION_DIR / f"retention_{run_ts}.json"
    path.write_text(json.dumps(result, indent=2, default=str))
    return path
