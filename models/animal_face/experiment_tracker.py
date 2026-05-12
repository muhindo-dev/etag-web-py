"""Experiment tracker: local JSONL + MLflow (when available).

Tracks training runs with params, metrics, and artefact paths.
Local JSONL is always written. MLflow logging is added on top when
mlflow is installed (file-based tracking URI — no server required).

Layout
------
outputs/animal_face/experiments/
    runs.jsonl             — one JSON object per line, one per run
    latest_run.json        — copy of the last run
    mlruns/                — MLflow file store (auto-created by mlflow)

API mirrors the subset of MLflow we actually need:
    tracker.start_run(name, params)
    tracker.log_metric(key, value)
    tracker.log_metrics(metrics_dict)
    tracker.log_params(params_dict)
    tracker.end_run(status, artefact_dir)
    tracker.get_best_run(metric, higher_is_better) → dict
    tracker.list_runs(n) → list[dict]
"""
from __future__ import annotations

import datetime
import json
import os
import uuid
from pathlib import Path
from typing import Any, Optional

try:
    import mlflow
    _MLFLOW_AVAILABLE = True
except ImportError:
    mlflow = None
    _MLFLOW_AVAILABLE = False

_MLFLOW_EXPERIMENT_NAME = "animal_face_recognition"


class ExperimentTracker:
    """Local JSONL experiment tracker with optional MLflow integration."""

    def __init__(self, experiments_dir: str | Path) -> None:
        self.experiments_dir = Path(experiments_dir)
        self.experiments_dir.mkdir(parents=True, exist_ok=True)
        self._runs_file = self.experiments_dir / "runs.jsonl"
        self._current_run: Optional[dict] = None
        self._mlflow_run = None   # active mlflow run context

        # Configure MLflow file store under experiments_dir/mlruns
        if _MLFLOW_AVAILABLE:
            tracking_uri = (self.experiments_dir / "mlruns").as_uri()
            mlflow.set_tracking_uri(tracking_uri)
            mlflow.set_experiment(_MLFLOW_EXPERIMENT_NAME)

    # ── Run lifecycle ─────────────────────────────────────────────────────

    def start_run(
        self,
        name: str = "",
        params: Optional[dict] = None,
    ) -> str:
        """Start a new experiment run.  Returns run_id."""
        run_id = str(uuid.uuid4())[:8]
        self._current_run = {
            "run_id": run_id,
            "name": name or f"run_{run_id}",
            "started_at": datetime.datetime.utcnow().isoformat(),
            "ended_at": None,
            "status": "RUNNING",
            "params": dict(params or {}),
            "metrics": {},
            "artefact_dir": None,
        }
        # Start MLflow run in parallel
        if _MLFLOW_AVAILABLE:
            try:
                self._mlflow_run = mlflow.start_run(run_name=self._current_run["name"])
                if params:
                    # MLflow param values must be strings ≤500 chars
                    safe = {k: str(v)[:500] for k, v in params.items()}
                    mlflow.log_params(safe)
            except Exception:
                self._mlflow_run = None
        return run_id

    def log_param(self, key: str, value: Any) -> None:
        if self._current_run is None:
            raise RuntimeError("No active run. Call start_run() first.")
        self._current_run["params"][key] = value
        if _MLFLOW_AVAILABLE and self._mlflow_run:
            try:
                mlflow.log_param(key, str(value)[:500])
            except Exception:
                pass

    def log_params(self, params: dict) -> None:
        for k, v in params.items():
            self.log_param(k, v)

    def log_metric(self, key: str, value: float) -> None:
        if self._current_run is None:
            raise RuntimeError("No active run. Call start_run() first.")
        self._current_run["metrics"][key] = round(float(value), 6)
        if _MLFLOW_AVAILABLE and self._mlflow_run:
            try:
                mlflow.log_metric(key, float(value))
            except Exception:
                pass

    def log_metrics(self, metrics: dict) -> None:
        for k, v in metrics.items():
            self.log_metric(k, v)

    def end_run(
        self,
        status: str = "FINISHED",
        artefact_dir: Optional[str] = None,
    ) -> dict:
        """Finalise the run and flush to disk."""
        if self._current_run is None:
            raise RuntimeError("No active run.")
        self._current_run["ended_at"] = datetime.datetime.utcnow().isoformat()
        self._current_run["status"] = status
        if artefact_dir:
            self._current_run["artefact_dir"] = str(artefact_dir)
            # Log artefact dir to MLflow
            if _MLFLOW_AVAILABLE and self._mlflow_run:
                try:
                    mlflow.log_artifact(str(artefact_dir))
                except Exception:
                    pass

        run = dict(self._current_run)
        self._flush(run)
        self._current_run = None

        # End MLflow run
        if _MLFLOW_AVAILABLE and self._mlflow_run:
            try:
                mlflow_status = "FINISHED" if status == "FINISHED" else "FAILED"
                mlflow.end_run(mlflow_status)
            except Exception:
                pass
            self._mlflow_run = None

        return run

    # ── Queries ───────────────────────────────────────────────────────────

    def list_runs(self, n: int = 20) -> list[dict]:
        """Return the last `n` completed runs, newest first."""
        if not self._runs_file.exists():
            return []
        with open(self._runs_file) as f:
            lines = [l.strip() for l in f if l.strip()]
        runs = [json.loads(l) for l in lines]
        return list(reversed(runs[-n:]))

    def get_best_run(
        self,
        metric: str = "top1_accuracy",
        higher_is_better: bool = True,
    ) -> Optional[dict]:
        """Return the run with the best value for `metric`."""
        runs = self.list_runs(n=10_000)
        valid = [r for r in runs if metric in r.get("metrics", {})]
        if not valid:
            return None
        key_fn = lambda r: r["metrics"][metric]
        return max(valid, key=key_fn) if higher_is_better else min(valid, key=key_fn)

    def get_run(self, run_id: str) -> Optional[dict]:
        for run in self.list_runs(n=10_000):
            if run.get("run_id") == run_id:
                return run
        return None

    # ── Internal ──────────────────────────────────────────────────────────

    def _flush(self, run: dict) -> None:
        with open(self._runs_file, "a") as f:
            f.write(json.dumps(run) + "\n")

        # Keep latest_run.json as a convenience
        with open(self.experiments_dir / "latest_run.json", "w") as f:
            json.dump(run, f, indent=2)

        for run in self.list_runs(n=10_000):
            if run.get("run_id") == run_id:
                return run
        return None

    # ── Internal ──────────────────────────────────────────────────────────

    def _flush(self, run: dict) -> None:
        with open(self._runs_file, "a") as f:
            f.write(json.dumps(run) + "\n")

        # Keep latest_run.json as a convenience
        with open(self.experiments_dir / "latest_run.json", "w") as f:
            json.dump(run, f, indent=2)
