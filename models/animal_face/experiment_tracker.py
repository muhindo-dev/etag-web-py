"""Experiment tracker: local JSONL + MLflow (when available).

Tracks training runs with params, metrics, and artefact paths.
Local JSONL is always written. MLflow logging is added on top when
mlflow is installed.

Tracking URI priority:
  1. MLFLOW_TRACKING_URI env var (e.g. sqlite:///outputs/mlflow.db)
  2. File-based fallback: file://<experiments_dir>/mlruns

Layout
------
outputs/animal_face/experiments/
    runs.jsonl             — one JSON object per line, one per run
    latest_run.json        — copy of the last run
    mlruns/                — MLflow file store (used only when no env URI is set)

API
---
    tracker.start_run(name, params)
    tracker.log_metric(key, value)
    tracker.log_metrics(metrics_dict)
    tracker.log_params(params_dict)
    tracker.log_accuracy_delta()          — logs delta vs previous best run
    tracker.end_run(status, artefact_dir)
    tracker.promote_to_production(model_dir, min_accuracy)  — MLflow model registry
    tracker.get_best_run(metric, higher_is_better) → dict
    tracker.list_runs(n) → list[dict]
    tracker.get_run(run_id) → dict | None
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
    import mlflow.pyfunc
    _MLFLOW_AVAILABLE = True
except ImportError:
    mlflow = None
    _MLFLOW_AVAILABLE = False

_MLFLOW_EXPERIMENT_NAME = "animal_face_recognition"
_MLFLOW_REGISTERED_MODEL = "animal_face_model"
_PRODUCTION_ACCURACY_GATE = 0.70  # promote to Production only if top1 >= this


class ExperimentTracker:
    """Local JSONL experiment tracker with optional MLflow integration."""

    def __init__(self, experiments_dir: str | Path) -> None:
        self.experiments_dir = Path(experiments_dir)
        self.experiments_dir.mkdir(parents=True, exist_ok=True)
        self._runs_file = self.experiments_dir / "runs.jsonl"
        self._current_run: Optional[dict] = None
        self._mlflow_run = None

        if _MLFLOW_AVAILABLE:
            self._configure_mlflow()

    def _configure_mlflow(self) -> None:
        """Set tracking URI (env var wins over local file store) and experiment."""
        env_uri = os.environ.get("MLFLOW_TRACKING_URI", "").strip()
        if env_uri:
            mlflow.set_tracking_uri(env_uri)
        else:
            # Fallback: file store next to experiments dir
            mlflow.set_tracking_uri((self.experiments_dir / "mlruns").as_uri())
        try:
            mlflow.set_experiment(_MLFLOW_EXPERIMENT_NAME)
        except Exception:
            pass

    # ── Run lifecycle ─────────────────────────────────────────────────────────

    def start_run(self, name: str = "", params: Optional[dict] = None) -> str:
        """Start a new experiment run. Returns run_id."""
        run_id = str(uuid.uuid4())[:8]
        self._current_run = {
            "run_id": run_id,
            "name": name or f"run_{run_id}",
            "started_at": datetime.datetime.now(datetime.timezone.utc).isoformat(),
            "ended_at": None,
            "status": "RUNNING",
            "params": dict(params or {}),
            "metrics": {},
            "artefact_dir": None,
        }
        if _MLFLOW_AVAILABLE:
            try:
                self._mlflow_run = mlflow.start_run(run_name=self._current_run["name"])
                if params:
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

    def log_accuracy_delta(self, metric: str = "top1_accuracy") -> None:
        """Log the change in `metric` vs the previous finished run.

        Writes `accuracy_delta` (positive = improvement) and
        `previous_top1_accuracy` to both JSONL and MLflow.
        No-op if fewer than two runs exist or current run has no metric yet.
        """
        if self._current_run is None:
            return
        current_val = self._current_run["metrics"].get(metric)
        if current_val is None:
            return

        prev = self._prev_finished_run(metric)
        if prev is None:
            return

        prev_val = prev["metrics"].get(metric, 0.0)
        delta = round(float(current_val) - float(prev_val), 6)
        self.log_metric("accuracy_delta", delta)
        self.log_metric("previous_top1_accuracy", prev_val)

    def end_run(self, status: str = "FINISHED", artefact_dir: Optional[str] = None) -> dict:
        """Finalise the run and flush to disk."""
        if self._current_run is None:
            raise RuntimeError("No active run.")
        self._current_run["ended_at"] = datetime.datetime.now(datetime.timezone.utc).isoformat()
        self._current_run["status"] = status
        if artefact_dir:
            self._current_run["artefact_dir"] = str(artefact_dir)
            if _MLFLOW_AVAILABLE and self._mlflow_run:
                try:
                    mlflow.log_artifact(str(artefact_dir))
                except Exception:
                    pass

        run = dict(self._current_run)
        self._flush(run)
        self._current_run = None

        if _MLFLOW_AVAILABLE and self._mlflow_run:
            try:
                mlflow.end_run("FINISHED" if status == "FINISHED" else "FAILED")
            except Exception:
                pass
            self._mlflow_run = None

        return run

    # ── Model registry (Task 10.1) ────────────────────────────────────────────

    def promote_to_production(
        self,
        model_dir: str | Path,
        min_accuracy: float = _PRODUCTION_ACCURACY_GATE,
    ) -> bool:
        """Register the model artifact in MLflow and promote to Production.

        Only promotes when the last logged `top1_accuracy` >= min_accuracy.
        Returns True if promoted, False if gate failed or MLflow unavailable.
        """
        if not _MLFLOW_AVAILABLE:
            return False

        best = self.get_best_run("top1_accuracy", higher_is_better=True)
        if best is None:
            return False

        top1 = best["metrics"].get("top1_accuracy", 0.0)
        if top1 < min_accuracy:
            return False

        try:
            model_uri = mlflow.get_artifact_uri() if self._mlflow_run else str(model_dir)
            # Register a plain python_function model pointing at the artifact dir
            result = mlflow.register_model(
                model_uri=f"runs:/{mlflow.active_run().info.run_id}/model"
                if (self._mlflow_run and mlflow.active_run())
                else str(model_dir),
                name=_MLFLOW_REGISTERED_MODEL,
            )
            client = mlflow.tracking.MlflowClient()
            client.transition_model_version_stage(
                name=_MLFLOW_REGISTERED_MODEL,
                version=result.version,
                stage="Production",
                archive_existing_versions=True,
            )
            return True
        except Exception:
            return False

    # ── Queries ───────────────────────────────────────────────────────────────

    def list_runs(self, n: int = 20) -> list[dict]:
        """Return the last `n` completed runs, newest first."""
        if not self._runs_file.exists():
            return []
        with open(self._runs_file) as f:
            lines = [ln.strip() for ln in f if ln.strip()]
        runs = [json.loads(ln) for ln in lines]
        return list(reversed(runs[-n:]))

    def get_best_run(
        self,
        metric: str = "top1_accuracy",
        higher_is_better: bool = True,
    ) -> Optional[dict]:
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

    # ── Internal ──────────────────────────────────────────────────────────────

    def _flush(self, run: dict) -> None:
        with open(self._runs_file, "a") as f:
            f.write(json.dumps(run) + "\n")
        with open(self.experiments_dir / "latest_run.json", "w") as f:
            json.dump(run, f, indent=2)

    def _prev_finished_run(self, metric: str) -> Optional[dict]:
        """Return the most-recent finished run before the current one that has `metric`."""
        current_id = (self._current_run or {}).get("run_id")
        for run in self.list_runs(n=10_000):
            if run.get("run_id") == current_id:
                continue
            if run.get("status") == "FINISHED" and metric in run.get("metrics", {}):
                return run
        return None
