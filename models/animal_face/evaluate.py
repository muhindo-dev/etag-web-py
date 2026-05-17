"""Offline evaluation benchmark for the animal face recognition model.

Runs the trained model against a frozen held-out evaluation set and logs
metrics to MLflow.  Intended to be called:
  - After every retrain (hard gate: fail if top-1 < MIN_TOP1_ACCURACY)
  - Manually: python -m models.animal_face.evaluate

Usage
-----
    python -m models.animal_face.evaluate
    python -m models.animal_face.evaluate --eval-dir tests/fixtures/animal_face_eval
    python -m models.animal_face.evaluate --min-accuracy 0.6 --no-fail-gate
"""
from __future__ import annotations

import argparse
import json
import logging
import os
import sys
import time
from pathlib import Path

import numpy as np

logger = logging.getLogger(__name__)

# Accuracy gate: retrain fails if benchmark top-1 < this value
MIN_TOP1_ACCURACY = 0.60

_DEFAULT_EVAL_DIR = Path(__file__).resolve().parents[2] / "tests" / "fixtures" / "animal_face_eval"
_GT_FILENAME = "ground_truth.json"


# ── Public API ────────────────────────────────────────────────────────────────

def run_benchmark(
    eval_dir: str | Path | None = None,
    min_accuracy: float = MIN_TOP1_ACCURACY,
    apply_hard_gate: bool = True,
    log_to_mlflow: bool = True,
) -> dict:
    """Evaluate the current model against the frozen eval set.

    Parameters
    ----------
    eval_dir        : Path to the eval fixtures directory (ground_truth.json + images).
    min_accuracy    : Minimum top-1 accuracy required (hard gate threshold).
    apply_hard_gate : If True, raise RuntimeError when accuracy < min_accuracy.
    log_to_mlflow   : If True, log metrics to MLflow (best-effort, no crash on failure).

    Returns
    -------
    dict with keys: top1_accuracy, top5_accuracy, mrr, n_animals, n_images,
                    eval_dir, gate_passed, min_accuracy, duration_s
    """
    eval_dir = Path(eval_dir or _DEFAULT_EVAL_DIR)
    gt_path = eval_dir / _GT_FILENAME

    if not gt_path.exists():
        raise FileNotFoundError(
            f"Eval fixture not found: {gt_path}. "
            "Run: python tests/fixtures/generate_eval_fixtures.py"
        )

    ground_truth: dict[str, list[str]] = json.loads(gt_path.read_text())

    from models.animal_face.pipeline import get_pipeline
    pipeline = get_pipeline()

    if not pipeline._is_loaded:
        raise RuntimeError(
            "No trained model loaded. Complete a training session before benchmarking."
        )

    # ── Collect embeddings for eval images ────────────────────────────────────
    t0 = time.monotonic()
    embeddings_list: list[np.ndarray] = []
    labels_list: list[int] = []
    skipped = 0

    for animal_id_str, image_paths in ground_truth.items():
        animal_id = int(animal_id_str)
        for img_path in image_paths:
            p = Path(img_path)
            if not p.exists():
                skipped += 1
                continue
            try:
                emb = pipeline.extractor.extract(str(p))
                if emb is not None and np.all(np.isfinite(emb)):
                    embeddings_list.append(emb)
                    labels_list.append(animal_id)
                else:
                    skipped += 1
            except Exception as exc:
                logger.debug("Skipped %s: %s", p.name, exc)
                skipped += 1

    if len(embeddings_list) < 2:
        raise RuntimeError(
            f"Insufficient eval images extracted ({len(embeddings_list)} valid, "
            f"{skipped} skipped). Check that eval fixtures exist and model is loaded."
        )

    embeddings = np.stack(embeddings_list, axis=0)
    labels = np.array(labels_list, dtype=np.int64)

    # ── Leave-one-out evaluation ──────────────────────────────────────────────
    from models.animal_face.evaluation import leave_one_out_evaluate
    metrics, _, _ = leave_one_out_evaluate(embeddings, labels, [""] * len(labels_list))
    duration_s = time.monotonic() - t0

    result = {
        "top1_accuracy": float(metrics.top1_accuracy),
        "top5_accuracy": float(metrics.top5_accuracy),
        "mrr": float(metrics.mrr),
        "n_animals": int(len(set(labels_list))),
        "n_images": int(len(embeddings_list)),
        "skipped": skipped,
        "eval_dir": str(eval_dir),
        "gate_passed": metrics.top1_accuracy >= min_accuracy,
        "min_accuracy": min_accuracy,
        "duration_s": round(duration_s, 2),
    }

    logger.info(
        "Benchmark: top1=%.3f top5=%.3f mrr=%.3f n_animals=%d gate=%s",
        result["top1_accuracy"], result["top5_accuracy"], result["mrr"],
        result["n_animals"], "PASS" if result["gate_passed"] else "FAIL",
    )

    # ── MLflow logging (best-effort) ───────────────────────────────────────────
    if log_to_mlflow:
        _log_to_mlflow(result)

    # ── Hard gate ─────────────────────────────────────────────────────────────
    if apply_hard_gate and not result["gate_passed"]:
        raise RuntimeError(
            f"Eval benchmark FAILED: top-1 accuracy {metrics.top1_accuracy:.1%} "
            f"< required {min_accuracy:.1%}. Retrain rejected."
        )

    return result


def _log_to_mlflow(result: dict) -> None:
    """Log benchmark metrics to MLflow under an 'eval_benchmark' run."""
    try:
        import mlflow

        with mlflow.start_run(run_name="eval_benchmark", nested=True):
            mlflow.log_metrics({
                "eval_top1_accuracy": result["top1_accuracy"],
                "eval_top5_accuracy": result["top5_accuracy"],
                "eval_mrr": result["mrr"],
                "eval_n_animals": float(result["n_animals"]),
                "eval_n_images": float(result["n_images"]),
                "eval_duration_s": result["duration_s"],
                "eval_gate_passed": float(result["gate_passed"]),
            })
            mlflow.log_params({
                "eval_dir": result["eval_dir"],
                "eval_min_accuracy": result["min_accuracy"],
            })
    except Exception as exc:
        logger.debug("MLflow logging skipped: %s", exc)


# ── Retrain integration ────────────────────────────────────────────────────────

def check_retrain_gate(apply_gate: bool = True) -> dict:
    """Call from the retrain job after training completes.

    Returns benchmark result dict.  Raises RuntimeError if gate fails and
    apply_gate is True.
    """
    return run_benchmark(apply_hard_gate=apply_gate, log_to_mlflow=True)


# ── CLI ───────────────────────────────────────────────────────────────────────

def _cli() -> None:
    parser = argparse.ArgumentParser(
        description="Offline evaluation benchmark for animal face model",
        formatter_class=argparse.ArgumentDefaultsHelpFormatter,
    )
    parser.add_argument(
        "--eval-dir",
        default=str(_DEFAULT_EVAL_DIR),
        help="Path to eval fixtures directory",
    )
    parser.add_argument(
        "--min-accuracy",
        type=float,
        default=MIN_TOP1_ACCURACY,
        help="Hard gate threshold (top-1 accuracy)",
    )
    parser.add_argument(
        "--no-fail-gate",
        action="store_true",
        help="Report accuracy but do not exit non-zero on gate failure",
    )
    parser.add_argument(
        "--no-mlflow",
        action="store_true",
        help="Skip MLflow logging",
    )
    args = parser.parse_args()

    logging.basicConfig(level=logging.INFO, format="%(levelname)s %(message)s")

    os.environ.setdefault("KMP_DUPLICATE_LIB_OK", "TRUE")

    try:
        result = run_benchmark(
            eval_dir=args.eval_dir,
            min_accuracy=args.min_accuracy,
            apply_hard_gate=not args.no_fail_gate,
            log_to_mlflow=not args.no_mlflow,
        )
    except RuntimeError as exc:
        print(f"ERROR: {exc}", file=sys.stderr)
        sys.exit(1)
    except FileNotFoundError as exc:
        print(f"ERROR: {exc}", file=sys.stderr)
        sys.exit(2)

    print(
        f"\n{'='*50}\n"
        f"  Evaluation Benchmark Results\n"
        f"{'='*50}\n"
        f"  Top-1 Accuracy : {result['top1_accuracy']:.1%}\n"
        f"  Top-5 Accuracy : {result['top5_accuracy']:.1%}\n"
        f"  MRR            : {result['mrr']:.3f}\n"
        f"  Animals        : {result['n_animals']}\n"
        f"  Images         : {result['n_images']} ({result['skipped']} skipped)\n"
        f"  Duration       : {result['duration_s']}s\n"
        f"  Gate ({result['min_accuracy']:.0%})    : {'PASS ✓' if result['gate_passed'] else 'FAIL ✗'}\n"
        f"{'='*50}"
    )


if __name__ == "__main__":
    _cli()
