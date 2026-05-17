"""Batch orchestration utilities for scheduled analytics runs (cron-friendly)."""

from __future__ import annotations

import argparse
import json
from datetime import datetime, timezone
from pathlib import Path
from typing import Callable, Any

from alerts.rules import deliver_alerts, generate_early_warning_report, save_early_warning_report
from analysis.butchery_analytics import build_butchery_summary, save_butchery_artifacts
from anomaly.advanced import run_advanced_anomaly_detection, save_advanced_anomaly_report
from controllers.farm_monitoring_controller import run_live_monitoring
from models.train_disease_risk import run_disease_risk_scoring, save_disease_risk_report
from models.train_mortality_risk import run_mortality_risk_scoring, save_mortality_risk_report
from orchestration.retention import cleanup_output_artifacts, save_retention_manifest
from reports.executive_pack import build_executive_pack, write_executive_pack
from config.settings import get_output_path


OUTPUT_DIR = get_output_path("orchestration")


def _run_step(name: str, fn: Callable[[], Any], retries: int = 1) -> dict[str, Any]:
    start = datetime.now(timezone.utc)
    attempts = 0
    last_error = None
    result = None

    for _ in range(max(1, retries + 1)):
        attempts += 1
        try:
            result = fn()
            end = datetime.now(timezone.utc)
            return {
                "name": name,
                "status": "ok",
                "attempts": attempts,
                "started_at": start.isoformat(),
                "finished_at": end.isoformat(),
                "duration_seconds": round((end - start).total_seconds(), 2),
                "result": result,
            }
        except Exception as exc:  # noqa: BLE001
            last_error = str(exc)

    end = datetime.now(timezone.utc)
    return {
        "name": name,
        "status": "failed",
        "attempts": attempts,
        "started_at": start.isoformat(),
        "finished_at": end.isoformat(),
        "duration_seconds": round((end - start).total_seconds(), 2),
        "error": last_error,
    }


def run_batch5_cycle(
    days: int = 180,
    channels: list[str] | None = None,
    retries: int = 1,
    continue_on_error: bool = False,
    include_butchery: bool = True,
    include_batch5: bool = True,
    apply_retention: bool = False,
    retention_dry_run: bool = False,
) -> dict[str, object]:
    """Run one complete Batch-5 pipeline cycle and persist manifest."""
    channels = channels or ["console", "json_outbox"]
    started = datetime.now(timezone.utc)
    run_ts = started.strftime("%Y%m%dT%H%M%SZ")
    manifest_prefix = "batch5_cycle"

    artifacts: dict[str, Any] = {}
    steps: list[dict[str, Any]] = []
    failed = False

    step_disease = _run_step(
        "disease_risk",
        lambda: save_disease_risk_report(run_disease_risk_scoring(days_back=days)),
        retries=retries,
    )
    steps.append(step_disease)
    if step_disease["status"] == "ok":
        artifacts["disease_risk"] = str(step_disease["result"])
    else:
        failed = True
        if not continue_on_error:
            return _finalize_manifest(started, days, channels, steps, artifacts, failed, run_ts, manifest_prefix)

    if include_batch5:
        step_mortality = _run_step(
            "mortality_risk",
            lambda: save_mortality_risk_report(run_mortality_risk_scoring(days_back=days)),
            retries=retries,
        )
        steps.append(step_mortality)
        if step_mortality["status"] == "ok":
            artifacts["mortality_risk"] = str(step_mortality["result"])
        else:
            failed = True
            if not continue_on_error:
                return _finalize_manifest(started, days, channels, steps, artifacts, failed, run_ts, manifest_prefix)

        step_advanced = _run_step(
            "advanced_anomalies",
            lambda: save_advanced_anomaly_report(run_advanced_anomaly_detection(days_back=days)),
            retries=retries,
        )
        steps.append(step_advanced)
        if step_advanced["status"] == "ok":
            artifacts["advanced_anomalies"] = str(step_advanced["result"])
        else:
            failed = True
            if not continue_on_error:
                return _finalize_manifest(started, days, channels, steps, artifacts, failed, run_ts, manifest_prefix)

    warning_holder: dict[str, Any] = {}

    def _warning_step():
        report = generate_early_warning_report(max_items=100)
        path = save_early_warning_report(report)
        warning_holder["report"] = report
        warning_holder["path"] = str(path)
        return str(path)

    step_warning = _run_step("early_warning", _warning_step, retries=retries)
    steps.append(step_warning)
    if step_warning["status"] == "ok":
        artifacts["early_warning"] = str(step_warning["result"])
    else:
        failed = True
        if not continue_on_error:
            return _finalize_manifest(started, days, channels, steps, artifacts, failed, run_ts, manifest_prefix)

    def _delivery_step():
        report = warning_holder.get("report")
        if report is None:
            report = generate_early_warning_report(max_items=100)
        return deliver_alerts(report, channels=channels, min_level="high")

    step_delivery = _run_step("alert_delivery", _delivery_step, retries=retries)
    steps.append(step_delivery)
    if step_delivery["status"] == "ok":
        artifacts["alert_delivery"] = step_delivery["result"]
    else:
        failed = True
        if not continue_on_error:
            return _finalize_manifest(started, days, channels, steps, artifacts, failed, run_ts, manifest_prefix)

    if include_butchery:
        def _butchery_step():
            datasets = build_butchery_summary(days_back=days)
            return save_butchery_artifacts(datasets, run_ts, days)

        step_butchery = _run_step("butchery_analytics", _butchery_step, retries=retries)
        steps.append(step_butchery)
        if step_butchery["status"] == "ok":
            artifacts["butchery"] = step_butchery["result"]
        else:
            failed = True

    if include_batch5:
        def _executive_step():
            bundle = build_executive_pack(days_back=min(days, 30), refresh_weekly=True)
            saved = write_executive_pack(bundle)
            return {key: str(value) for key, value in saved.items()}

        step_executive = _run_step("executive_pack", _executive_step, retries=retries)
        steps.append(step_executive)
        if step_executive["status"] == "ok":
            artifacts["executive_pack"] = step_executive["result"]
        else:
            failed = True

    if apply_retention:
        def _retention_step():
            result = cleanup_output_artifacts(dry_run=retention_dry_run)
            manifest_path = save_retention_manifest(result)
            return {
                "deleted_count": result["deleted_count"],
                "dry_run": retention_dry_run,
                "manifest_path": str(manifest_path),
            }

        step_retention = _run_step("retention", _retention_step, retries=0)
        steps.append(step_retention)
        if step_retention["status"] == "ok":
            artifacts["retention"] = step_retention["result"]
        else:
            failed = True

    return _finalize_manifest(started, days, channels, steps, artifacts, failed, run_ts, manifest_prefix)


def run_batch4_cycle(
    days: int = 180,
    channels: list[str] | None = None,
    retries: int = 1,
    continue_on_error: bool = False,
    include_butchery: bool = True,
) -> dict[str, object]:
    """Backward-compatible wrapper for the legacy Batch 4 cycle."""
    channels = channels or ["console", "json_outbox"]
    started = datetime.now(timezone.utc)
    run_ts = started.strftime("%Y%m%dT%H%M%SZ")
    manifest_prefix = "batch4_cycle"

    artifacts: dict[str, Any] = {}
    steps: list[dict[str, Any]] = []
    failed = False

    step_disease = _run_step(
        "disease_risk",
        lambda: save_disease_risk_report(run_disease_risk_scoring(days_back=days)),
        retries=retries,
    )
    steps.append(step_disease)
    if step_disease["status"] == "ok":
        artifacts["disease_risk"] = str(step_disease["result"])
    else:
        failed = True
        if not continue_on_error:
            return _finalize_manifest(started, days, channels, steps, artifacts, failed, run_ts, manifest_prefix)

    warning_holder: dict[str, Any] = {}

    def _warning_step():
        report = generate_early_warning_report(max_items=100)
        path = save_early_warning_report(report)
        warning_holder["report"] = report
        return str(path)

    step_warning = _run_step("early_warning", _warning_step, retries=retries)
    steps.append(step_warning)
    if step_warning["status"] == "ok":
        artifacts["early_warning"] = str(step_warning["result"])
    else:
        failed = True
        if not continue_on_error:
            return _finalize_manifest(started, days, channels, steps, artifacts, failed, run_ts, manifest_prefix)

    def _delivery_step():
        report = warning_holder.get("report")
        if report is None:
            report = generate_early_warning_report(max_items=100)
        return deliver_alerts(report, channels=channels, min_level="high")

    step_delivery = _run_step("alert_delivery", _delivery_step, retries=retries)
    steps.append(step_delivery)
    if step_delivery["status"] == "ok":
        artifacts["alert_delivery"] = step_delivery["result"]
    else:
        failed = True
        if not continue_on_error:
            return _finalize_manifest(started, days, channels, steps, artifacts, failed, run_ts, manifest_prefix)

    if include_butchery:
        def _butchery_step():
            datasets = build_butchery_summary(days_back=days)
            return save_butchery_artifacts(datasets, run_ts, days)

        step_butchery = _run_step("butchery_analytics", _butchery_step, retries=retries)
        steps.append(step_butchery)
        if step_butchery["status"] == "ok":
            artifacts["butchery"] = step_butchery["result"]
        else:
            failed = True

    return _finalize_manifest(started, days, channels, steps, artifacts, failed, run_ts, manifest_prefix)


def run_monitoring_snapshot(
    farm_ids: list[int] | None = None,
    trigger_source: str = "midnight_job",
    persist_manifest: bool = True,
) -> dict[str, Any]:
    """Execute a scheduled monitoring run for all (or selected) active farms.

    Wraps :func:`run_live_monitoring` using the same ``_run_step`` pattern
    used by the Batch-5 pipeline so the result can be included in a combined
    nightly manifest.

    Args:
        farm_ids: Optional list of farm IDs to restrict the run.  When *None*
            all active monitoring profiles are evaluated.
        trigger_source: Passed through to the monitoring run record.
        persist_manifest: When True the step result is saved to
            ``outputs/orchestration/`` as a JSON manifest file.

    Returns:
        A dict with ``status``, ``summary``, timing fields, and optionally
        ``manifest_path``.
    """
    started = datetime.now(timezone.utc)
    run_ts = started.strftime("%Y%m%dT%H%M%SZ")

    step = _run_step(
        "monitoring_snapshot",
        lambda: run_live_monitoring(
            farm_ids=farm_ids,
            run_mode="scheduled",
            trigger_source=trigger_source,
        ),
        retries=1,
    )

    result: dict[str, Any] = {
        "started_at": step["started_at"],
        "finished_at": step["finished_at"],
        "duration_seconds": step["duration_seconds"],
        "status": step["status"],
    }

    if step["status"] == "ok":
        result["summary"] = step["result"].get("summary", {})
    else:
        result["error"] = step.get("error", "unknown error")

    if persist_manifest:
        OUTPUT_DIR.mkdir(parents=True, exist_ok=True)
        manifest_path = OUTPUT_DIR / f"monitoring_snapshot_{run_ts}.json"
        manifest_path.write_text(json.dumps(result, indent=2, default=str))
        result["manifest_path"] = str(manifest_path)

    return result


def _finalize_manifest(
    started: datetime,
    days: int,
    channels: list[str],
    steps: list[dict[str, Any]],
    artifacts: dict[str, Any],
    failed: bool,
    run_ts: str,
    manifest_prefix: str,
) -> dict[str, object]:
    finished = datetime.now(timezone.utc)
    manifest = {
        "started_at": started.isoformat(),
        "finished_at": finished.isoformat(),
        "duration_seconds": round((finished - started).total_seconds(), 2),
        "status": "failed" if failed else "ok",
        "days": days,
        "channels": channels,
        "steps": steps,
        "artifacts": artifacts,
    }

    OUTPUT_DIR.mkdir(parents=True, exist_ok=True)
    manifest_path = OUTPUT_DIR / f"{manifest_prefix}_{run_ts}.json"
    manifest_path.write_text(json.dumps(manifest, indent=2, default=str))
    manifest["manifest_path"] = str(manifest_path)
    return manifest


def _build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description="Run one Batch-5 orchestration cycle")
    parser.add_argument("--days", type=int, default=180, help="Lookback window for disease model")
    parser.add_argument(
        "--channels",
        nargs="+",
        default=["console", "json_outbox"],
        choices=["console", "json_outbox", "webhook_stub"],
        help="Alert delivery channels",
    )
    parser.add_argument("--retries", type=int, default=1, help="Retries per step after first attempt")
    parser.add_argument("--continue-on-error", action="store_true", help="Continue later steps when a step fails")
    parser.add_argument("--skip-butchery", action="store_true", help="Skip butchery analytics step")
    parser.add_argument("--legacy-batch4", action="store_true", help="Run only the pre-Batch-5 steps")
    parser.add_argument("--apply-retention", action="store_true", help="Apply output retention after the cycle")
    parser.add_argument("--retention-dry-run", action="store_true", help="Preview retention deletions only")
    return parser


def main() -> None:
    args = _build_parser().parse_args()
    print(
        "Running analytics cycle "
        f"(days={args.days}, channels={args.channels}, retries={args.retries}, "
        f"continue_on_error={args.continue_on_error}, include_butchery={not args.skip_butchery}, "
        f"include_batch5={not args.legacy_batch4}, apply_retention={args.apply_retention}, "
        f"retention_dry_run={args.retention_dry_run})..."
    )
    result = run_batch5_cycle(
        days=args.days,
        channels=args.channels,
        retries=args.retries,
        continue_on_error=args.continue_on_error,
        include_butchery=not args.skip_butchery,
        include_batch5=not args.legacy_batch4,
        apply_retention=args.apply_retention,
        retention_dry_run=args.retention_dry_run,
    )
    print(f"Done ({result['status']}). Manifest: {result['manifest_path']}")


if __name__ == "__main__":
    main()
