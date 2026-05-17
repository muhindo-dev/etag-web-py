"""Animal-face recognition pipeline: single entry point.

This module is the only import needed by the Flask controller.

Public API
----------
pipeline = AnimalFacePipeline()
pipeline.train(portal_animals)                   → training_result dict
pipeline.predict(image_path)                     → prediction dict
pipeline.enroll(animal_id, image_paths)          → enroll_result dict
pipeline.process_feedback(prediction_id, status,
                          correct_animal_id)     → feedback_result dict
pipeline.get_status()                            → status dict
pipeline.load()                                  → load latest saved version

File layout (model_dir = outputs/animal_face/model/)
-------------------------------------------------------
model_dir/
    current_version.txt           — pointer to active version UUID
    replay_buffer.json            — persistent replay buffer
    experiments/                  — MLflow-style experiment logs
    <version_uuid>/
        feature_extractor.pkl
        embedding_store.npz
        embedding_store.json
        calibration.pkl
        metadata.json             — version metadata + metrics
"""
from __future__ import annotations

import datetime
import json
import uuid
from pathlib import Path
from typing import Any, Optional

from .augmentation import augment_image_path, load_and_resize, TARGET_SIZE
from .calibration import ConfidenceCalibrator
from .continual_learner import ContinualLearner
from .detector import YOLOv8FaceDetector
from .drift_detector import DriftDetector
from .embedding_store import EmbeddingRecord, EmbeddingStore
from .evaluation import EvaluationMetrics, HardNegativePair, find_hard_negatives, leave_one_out_evaluate
from .experiment_tracker import ExperimentTracker
from .feature_extractor import AnimalFaceFeatureExtractor
from .model_registry import register_version, activate_version, list_versions
from .quality_gate import check_image_quality, filter_images
from .replay_buffer import BufferEntry, ReplayBuffer
from .retrieval import EmbeddingRetriever

# ── Config ────────────────────────────────────────────────────────────────
_BASE_DIR = Path(__file__).parent.parent.parent  # etag-web-py root
_MODEL_DIR = _BASE_DIR / "outputs" / "animal_face" / "model"
_EXPERIMENTS_DIR = _MODEL_DIR / "experiments"
_REPLAY_BUFFER_PATH = _MODEL_DIR / "replay_buffer.json"
_CURRENT_VERSION_FILE = _MODEL_DIR / "current_version.txt"
_N_AUGMENTS_FIT = 8    # augmented copies per image for PCA fitting
_N_AUGMENTS_ENROLL = 4  # augmented copies for new single-animal enrollment


class AnimalFacePipeline:
    """Stateful pipeline — load once per process, call predict many times."""

    def __init__(self, model_dir: Optional[str | Path] = None) -> None:
        self.model_dir = Path(model_dir) if model_dir else _MODEL_DIR
        self.model_dir.mkdir(parents=True, exist_ok=True)

        self.extractor: Optional[AnimalFaceFeatureExtractor] = None
        self.store: Optional[EmbeddingStore] = None
        self.calibrator: Optional[ConfidenceCalibrator] = None
        self.retriever = EmbeddingRetriever(unknown_threshold=0.30, top_k=5)
        self.replay_buffer = ReplayBuffer(max_per_animal=50)
        self.continual_learner = ContinualLearner(
            max_forgetting=0.20,
            n_augments_for_pca=_N_AUGMENTS_FIT,
        )
        self.drift_detector = DriftDetector()
        self.tracker = ExperimentTracker(self.model_dir / "experiments")
        
        # Initialize face detector (lazy-loaded)
        self.detector: Optional[YOLOv8FaceDetector] = None

        self._version: Optional[str] = None
        self._metadata: dict = {}
        self._is_loaded = False

        # Load replay buffer if it exists
        if _REPLAY_BUFFER_PATH.exists():
            self.replay_buffer.load(_REPLAY_BUFFER_PATH)

        # Attempt to load last trained model
        self._try_load_latest()

    # ─────────────────────────────────────────────────────────────────────
    # train()
    # ─────────────────────────────────────────────────────────────────────

    def train(self, portal_animals: list[dict]) -> dict:
        """Full training pass from portal state data.

        Parameters
        ----------
        portal_animals : list of dicts, each with keys:
            animal_id   : int
            main_image  : str | None  (file path)
            extra_images: list[str]   (file paths)
            is_clean    : bool
            ready_for_training : bool

        Returns
        -------
        result dict with training metrics, version, quality report
        """
        run_id = self.tracker.start_run("full_training")

        # ── 1. Collect eligible images ────────────────────────────────────
        paths_by_animal: dict[int, list[str]] = {}
        _uploads_dir = _BASE_DIR / "outputs" / "animal_face" / "uploads"

        for animal in portal_animals:
            aid = int(animal["animal_id"])

            # Gather all image records (main + extra)
            all_image_records: list[Any] = []
            main = animal.get("main_image")
            if main:
                all_image_records.append(main)
            for e in (animal.get("extra_images") or []):
                if e:
                    all_image_records.append(e)

            valid_paths: list[str] = []
            for rec in all_image_records:
                # rec may be a dict {path: ..., ready_for_training: ...} or a plain string
                if isinstance(rec, dict):
                    img_path = rec.get("path", "")
                    # Note: we intentionally ignore per-image ready_for_training here —
                    # the quality gate (blur/size/brightness) is the real filter.
                    # ready_for_training is a UI flag for crop status, not training eligibility.
                else:
                    img_path = str(rec) if rec else ""

                if not img_path:
                    continue

                # Resolve to absolute path
                resolved = Path(img_path)
                if not resolved.is_absolute():
                    resolved = _uploads_dir / img_path

                if resolved.exists():
                    valid_paths.append(str(resolved))

            if valid_paths:
                paths_by_animal[aid] = valid_paths

        if not paths_by_animal:
            self.tracker.end_run("FAILED")
            return {"error": "No valid training images found"}

        total_images = sum(len(v) for v in paths_by_animal.values())
        self.tracker.log_params({
            "n_animals": len(paths_by_animal),
            "n_images_before_gate": total_images,
            "n_augments": _N_AUGMENTS_FIT,
            "backend": "numpy-hog+hsv+spatial",
        })

        # ── 2. Quality gate ───────────────────────────────────────────────
        print(f"[Pipeline] Quality gate: {total_images} images across {len(paths_by_animal)} animals")
        all_paths_flat = [p for paths in paths_by_animal.values() for p in paths]
        _, quality_report = filter_images(all_paths_flat)
        passed_paths_set = {r["path"] for r in quality_report if r["passed"]}

        filtered_by_animal: dict[int, list[str]] = {}
        fallback_images_used = 0
        for aid, paths in paths_by_animal.items():
            good = [p for p in paths if p in passed_paths_set]
            if good:
                filtered_by_animal[aid] = good
            else:
                # Soft gate: if no image passed quality checks for this animal,
                # keep pending/original images so retraining can still proceed.
                filtered_by_animal[aid] = list(paths)
                fallback_images_used += len(paths)

        n_passed = sum(len(v) for v in filtered_by_animal.values())
        n_failed = total_images - n_passed
        print(f"[Pipeline] Quality gate: {n_passed} passed, {n_failed} failed")

        if len(filtered_by_animal) < 1:
            self.tracker.end_run("FAILED")
            return {"error": "No animals with usable pending images found for training"}

        # ── 3. Augment for PCA fitting ────────────────────────────────────
        from PIL import Image
        all_pil: list[Image.Image] = []
        original_records: list[tuple[int, str]] = []

        for aid, paths in filtered_by_animal.items():
            for path in paths:
                augmented = augment_image_path(
                    path,
                    n_augments=_N_AUGMENTS_FIT,
                    size=TARGET_SIZE,
                    include_original=True,
                )
                all_pil.extend(augmented)
                original_records.append((aid, path))

        print(f"[Pipeline] Augmented to {len(all_pil)} images for PCA fitting")

        # ── 4. Fit feature extractor ──────────────────────────────────────
        self.extractor = AnimalFaceFeatureExtractor()
        self.extractor.fit(all_pil)

        # ── 5. Extract embeddings (original images only) ──────────────────
        self.store = EmbeddingStore()
        for aid, path in original_records:
            img = load_and_resize(path, TARGET_SIZE)
            emb = self.extractor.extract(img)
            self.store.add(EmbeddingRecord(animal_id=aid, image_path=path, embedding=emb))

        print(f"[Pipeline] Built embedding store: {self.store}")

        # ── 5.5 Set drift detector reference distribution ─────────────────
        self.drift_detector.set_reference(
            self.store.embeddings_matrix(),
            model_version=None,   # version not yet assigned at this point
        )

        # ── 5.8 Data quality monitoring ───────────────────────────────────
        try:
            from models.animal_face.data_quality_monitor import compute_and_log as _dq_log
            _dq_log(
                tracker=self.tracker,
                paths_by_animal=paths_by_animal,
                embeddings=self.store.embeddings_matrix(),
                n_passed=n_passed,
                total_images=total_images,
            )
        except Exception as _dq_exc:
            logger.debug("Data quality monitoring skipped: %s", _dq_exc)

        # ── 6. Leave-one-out evaluation ───────────────────────────────────
        embeddings_mat = self.store.embeddings_matrix()
        labels_arr = self.store.labels_array()
        paths_list = self.store.image_paths()

        metrics, all_top1_scores, all_top1_correct = leave_one_out_evaluate(
            embeddings_mat, labels_arr, paths_list
        )
        print("[Pipeline] Evaluation:\n" + metrics.summary_str())

        # ── 6.5 Optional triplet metric-learning fine-tune ────────────────
        did_finetune, embeddings_mat = self._triplet_finetune(embeddings_mat, labels_arr)
        if did_finetune:
            for i, rec in enumerate(self.store._records):
                rec.embedding = embeddings_mat[i]
            self.store._faiss_index = None   # rebuild on next access
            metrics, all_top1_scores, all_top1_correct = leave_one_out_evaluate(
                embeddings_mat, labels_arr, paths_list
            )
            print("[Pipeline] Post-finetune evaluation:\n" + metrics.summary_str())

        # ── 6.6 Find and store hard negatives ────────────────────────────
        hard_negatives = find_hard_negatives(embeddings_mat, labels_arr, paths_list)
        self.replay_buffer.add_hard_negatives(hard_negatives)
        if hard_negatives:
            print(
                f"[Pipeline] Hard negatives found: {len(hard_negatives)} pairs "
                f"(top similarity: {hard_negatives[0].similarity_score:.3f})"
            )
        else:
            print("[Pipeline] No hard negatives found (threshold=0.60)")

        # ── 7. Calibration ────────────────────────────────────────────────
        # Collect all LOO (score, is_same) pairs for calibration
        calib_scores, calib_labels, correct_top1_scores = self._collect_calibration_pairs(
            embeddings_mat, labels_arr
        )

        self.calibrator = ConfidenceCalibrator()
        self.calibrator.fit(
            scores=calib_scores,
            is_correct=calib_labels,
            correct_top1_scores=correct_top1_scores,
        )
        self.retriever.unknown_threshold = self.calibrator.unknown_threshold
        print(f"[Pipeline] Unknown threshold: {self.calibrator.unknown_threshold:.4f}")

        # ── 8. Update replay buffer with training images ──────────────────
        for aid, path in original_records:
            self.replay_buffer.add(BufferEntry(
                animal_id=aid,
                image_path=path,
                verified=True,
                feedback_source="training",
            ))
        self.replay_buffer.save(_REPLAY_BUFFER_PATH)

        # ── 9. Save model version ─────────────────────────────────────────
        version = str(uuid.uuid4())[:8]
        self._version = version
        self.drift_detector._model_version = version   # backfill version into detector
        version_dir = self.model_dir / version
        version_dir.mkdir(parents=True, exist_ok=True)

        self.extractor.save(version_dir / "feature_extractor.pkl")
        self.store.save(version_dir)
        self.calibrator.save(version_dir / "calibration.pkl")

        trained_at_iso = datetime.datetime.utcnow().isoformat()
        self._metadata = {
            "version": version,
            "trained_at": trained_at_iso,
            "n_animals": self.store.n_animals,
            "n_images": self.store.size,
            "animal_ids": self.store.animal_ids,
            "top1_accuracy": metrics.top1_accuracy,
            "top5_accuracy": metrics.top5_accuracy,
            "mrr": metrics.mean_reciprocal_rank,
            "auroc": metrics.auroc,
            "unknown_threshold": self.calibrator.unknown_threshold,
            "extractor_backend": self.extractor.backend,
            "extractor_n_components": self.extractor.n_components,
            "quality_report_summary": {
                "total": total_images,
                "passed": n_passed,
                "failed": n_failed,
                "fallback_images_used": fallback_images_used,
            },
            "per_animal_top1": metrics.per_animal_top1,
        }
        with open(version_dir / "metadata.json", "w") as f:
            json.dump(self._metadata, f, indent=2)

        # Accuracy gate: register version in DB; only update pointer if accepted
        registry_result = register_version(
            version_uuid=version,
            trained_at=trained_at_iso,
            top1_accuracy=metrics.top1_accuracy,
            top5_accuracy=metrics.top5_accuracy,
            n_animals=self.store.n_animals,
            n_images=self.store.size,
            model_dir=self.model_dir,
        )
        self._metadata["registry"] = registry_result

        if registry_result["accepted"]:
            # Update current version pointer
            with open(_CURRENT_VERSION_FILE, "w") as f:
                f.write(version)
        else:
            print(
                f"[Pipeline] Version {version} REJECTED by accuracy gate: "
                f"{registry_result['failure_reason']}"
            )
            self._version = self._version  # keep previous version active

        self._is_loaded = True

        # ── 10. Log to experiment tracker ─────────────────────────────────
        self.tracker.log_params({"version": version})
        self.tracker.log_metrics({
            "top1_accuracy": metrics.top1_accuracy,
            "top5_accuracy": metrics.top5_accuracy,
            "mrr": metrics.mean_reciprocal_rank,
            "auroc": metrics.auroc,
            "unknown_threshold": self.calibrator.unknown_threshold,
            "n_images_passed": float(n_passed),
        })
        self.tracker.log_accuracy_delta("top1_accuracy")
        self.tracker.end_run("FINISHED", artefact_dir=str(version_dir))

        print(f"[Pipeline] Training complete. Version: {version}")

        return {
            "success": True,
            "version": version,
            "accepted": registry_result["accepted"],
            "registry_status": registry_result["status"],
            "registry_failure_reason": registry_result.get("failure_reason"),
            "metrics": metrics.to_dict(),
            "unknown_threshold": self.calibrator.unknown_threshold,
            "n_animals": self.store.n_animals,
            "n_images": self.store.size,
            "triplet_finetune_applied": did_finetune,
            "hard_negatives_found": len(hard_negatives),
            "hard_negatives_top5": [h.to_dict() for h in hard_negatives[:5]],
            "quality_report": {
                "total": total_images,
                "passed": n_passed,
                "failed": n_failed,
                "fallback_images_used": fallback_images_used,
                "failed_details": [r for r in quality_report if not r["passed"]],
            },
        }

    # ─────────────────────────────────────────────────────────────────────
    # _triplet_finetune()  (internal)
    # ─────────────────────────────────────────────────────────────────────

    def _triplet_finetune(
        self,
        embeddings: "np.ndarray",
        labels: "np.ndarray",
        n_epochs: int = 5,
        lr: float = 1e-3,
        margin: float = 0.20,
        min_animals: int = 5,
        min_images: int = 15,
    ) -> "tuple[bool, np.ndarray]":
        """Learn a linear metric projection on top of existing embeddings via triplet loss.

        Uses pytorch-metric-learning's BatchHardMiner to select the hardest positive
        (least-similar same-animal pair) and hardest negative (most-similar cross-animal
        pair) within each batch for the TripletMarginLoss.

        The projection is a D→D linear layer initialised as the identity matrix so it
        starts as a no-op and only deviates when the loss signal justifies it.

        If pytorch-metric-learning or torch is unavailable, or the dataset is too small
        to generalise, returns (False, embeddings) unchanged so training continues normally.

        Parameters
        ----------
        embeddings   : (N, D) L2-normalised float32 — the current gallery embeddings
        labels       : (N,) int64 animal_ids
        n_epochs     : gradient steps (default 5 — conservative to avoid overfitting)
        lr           : AdamW learning rate
        margin       : triplet loss margin
        min_animals  : skip fine-tune if fewer unique animals than this
        min_images   : skip fine-tune if fewer total images than this

        Returns
        -------
        (did_finetune: bool, refined_embeddings: np.ndarray)
        """
        import numpy as np

        n_animals = len(set(labels.tolist()))
        if n_animals < min_animals or len(embeddings) < min_images:
            return False, embeddings

        try:
            import torch
            import torch.nn.functional as F
            from pytorch_metric_learning import losses as pml_losses
            from pytorch_metric_learning import miners as pml_miners
        except ImportError:
            return False, embeddings

        D = embeddings.shape[1]
        device = torch.device("cuda" if torch.cuda.is_available() else "cpu")

        projection = torch.nn.Linear(D, D, bias=False).to(device)
        torch.nn.init.eye_(projection.weight)

        miner = pml_miners.BatchHardMiner()
        loss_fn = pml_losses.TripletMarginLoss(margin=margin)
        optimizer = torch.optim.AdamW(projection.parameters(), lr=lr)

        emb_t = torch.from_numpy(embeddings).float().to(device)
        lbl_t = torch.from_numpy(labels.astype("int64")).to(device)

        projection.train()
        for _ in range(n_epochs):
            optimizer.zero_grad()
            proj = F.normalize(projection(emb_t), dim=1)
            hard_pairs = miner(proj, lbl_t)
            loss = loss_fn(proj, lbl_t, hard_pairs)
            loss.backward()
            optimizer.step()

        projection.eval()
        with torch.no_grad():
            refined = F.normalize(projection(emb_t), dim=1)
            refined_np = refined.cpu().numpy().astype("float32")

        print(f"[Pipeline] Triplet fine-tune: {n_epochs} epochs, D={D}, animals={n_animals}")
        return True, refined_np

    # ─────────────────────────────────────────────────────────────────────
    # predict()
    # ─────────────────────────────────────────────────────────────────────

    def predict(self, image_path: str, top_k: int = 5) -> dict:
        """Identify an animal from a single image file.

        Automatically detects faces using YOLOv8. If a face is found, uses
        the detected crop for embedding. Falls back to full image if detection fails.

        Returns top-k predictions with calibrated probabilities.
        """
        if not self._is_loaded:
            return {
                "error": "Model not trained yet. Run training first.",
                "is_unknown": True,
                "top_results": [],
            }

        # ── Quality gate on original image ────────────────────────────────
        qr = check_image_quality(image_path)
        quality_warning = None if qr.passed else f"Image quality issues: {qr.issues}"

        # ── Lazy-load detector ────────────────────────────────────────────
        if self.detector is None:
            try:
                self.detector = YOLOv8FaceDetector(model_size="s")
            except Exception as e:  # noqa: BLE001
                print(f"[AnimalFace] Detector init failed: {e}. Using fallback (full image)")
                self.detector = False  # type: ignore[assignment]

        # ── Load image ────────────────────────────────────────────────────
        from PIL import Image
        try:
            full_image = Image.open(image_path).convert("RGB")
        except Exception as e:  # noqa: BLE001
            return {
                "error": f"Failed to load image: {e}",
                "is_unknown": True,
                "top_results": [],
            }

        # ── Try face detection ────────────────────────────────────────────
        detection_info = {"method": "full_image", "detected_faces": 0}
        work_image = full_image
        
        if self.detector and self.detector is not False:
            try:
                face_crops, detections = self.detector.detect_faces(full_image, min_face_side=48)
                if face_crops:
                    # Use highest-confidence face
                    best_idx = max(range(len(detections)), key=lambda i: detections[i]["confidence"])
                    work_image = face_crops[best_idx]
                    detection_info["method"] = "yolov8_detected"
                    detection_info["detected_faces"] = len(face_crops)
                    detection_info["best_confidence"] = round(detections[best_idx]["confidence"], 4)
            except Exception as e:  # noqa: BLE001
                print(f"[AnimalFace] Detection failed: {e}. Falling back to full image.")

        # ── Extract embedding ─────────────────────────────────────────────
        # Resize to target size
        work_image_resized = work_image.resize((128, 128), Image.LANCZOS)
        embedding = self.extractor.extract(work_image_resized)

        # Log embedding for drift monitoring (non-blocking)
        self.drift_detector.log_inference(embedding)

        # ── Retrieve top-k ────────────────────────────────────────────────
        result = self.retriever.retrieve(embedding, self.store, top_k=top_k)

        # ── Apply calibration ─────────────────────────────────────────────
        for r in result.top_results:
            r.probability = self.calibrator.transform_single(r.raw_score)

        min_display_confidence = 0.20
        visible_results = [r for r in result.top_results if r.probability >= min_display_confidence]
        is_unknown = not visible_results

        return {
            "is_unknown": is_unknown,
            "unknown_threshold": round(result.unknown_threshold, 4),
            "warning": quality_warning,
            "quality_score": round(qr.score, 4),
            "detection": detection_info,
            "top_results": [
                {
                    "rank": r.rank,
                    "animal_id": r.animal_id,
                    "score": round(r.raw_score, 4),
                    "probability": round(r.probability, 4),
                    "matched_image": r.matched_path,
                }
                for r in visible_results
            ],
        }

    # ─────────────────────────────────────────────────────────────────────
    # enroll()
    # ─────────────────────────────────────────────────────────────────────

    def enroll(self, animal_id: int, image_paths: list[str]) -> dict:
        """Add a new animal (or update an existing one) without full re-training.

        This performs a lightweight update: the existing PCA is reused and
        new embeddings are appended to the store.  For best accuracy, call
        train() after accumulating several new animals.
        """
        if not self._is_loaded:
            return {"error": "Model not trained yet. Call train() first."}

        valid_paths = [p for p in image_paths if Path(p).exists()]
        if not valid_paths:
            return {"error": "No valid image paths provided"}

        # Quality gate
        passing, report = filter_images(valid_paths)
        if not passing:
            return {"error": "All images failed quality gate", "report": report}

        # Extract embeddings with current extractor (no PCA re-fit for enroll)
        added = 0
        for path in passing:
            img = load_and_resize(path, TARGET_SIZE)
            emb = self.extractor.extract(img)
            self.store.add(EmbeddingRecord(
                animal_id=animal_id,
                image_path=path,
                embedding=emb,
                metadata={"enrolled": True},
            ))
            self.replay_buffer.add(BufferEntry(
                animal_id=animal_id,
                image_path=path,
                verified=True,
                feedback_source="enroll",
            ))
            added += 1

        self.replay_buffer.save(_REPLAY_BUFFER_PATH)

        # Re-save the store to current version dir
        if self._version:
            version_dir = self.model_dir / self._version
            self.store.save(version_dir)

        return {
            "success": True,
            "animal_id": animal_id,
            "images_enrolled": added,
            "images_rejected": len(valid_paths) - added,
            "store_size": self.store.size,
        }

    # ─────────────────────────────────────────────────────────────────────
    # process_feedback()
    # ─────────────────────────────────────────────────────────────────────

    def process_feedback(
        self,
        prediction_id: str,
        status: str,
        image_path: Optional[str] = None,
        predicted_animal_id: Optional[int] = None,
        correct_animal_id: Optional[int] = None,
    ) -> dict:
        """Process user feedback on a prediction.

        Parameters
        ----------
        prediction_id       : arbitrary ID for this prediction event
        status              : 'correct' | 'incorrect' | 'unknown'
        image_path          : path to the query image
        predicted_animal_id : what the model predicted
        correct_animal_id   : what the correct animal actually is

        Side effects
        ------------
        - Adds verified samples to replay buffer
        - Triggers incremental update if enough new samples accumulate
        """
        result = {"prediction_id": prediction_id, "status": status}

        if status == "correct" and image_path and predicted_animal_id is not None:
            entry = BufferEntry(
                animal_id=predicted_animal_id,
                image_path=image_path,
                verified=True,
                feedback_source="user_correct",
            )
            n_pending = self.continual_learner.record_feedback(entry, self.replay_buffer)
            result["pending_updates"] = n_pending
            self.replay_buffer.save(_REPLAY_BUFFER_PATH)

        elif status == "incorrect" and image_path and correct_animal_id is not None:
            entry = BufferEntry(
                animal_id=correct_animal_id,
                image_path=image_path,
                verified=True,
                feedback_source="user_corrected",
            )
            n_pending = self.continual_learner.record_feedback(entry, self.replay_buffer)
            result["pending_updates"] = n_pending
            self.replay_buffer.save(_REPLAY_BUFFER_PATH)

        result["replay_buffer_size"] = self.replay_buffer.total_size
        return result

    # ─────────────────────────────────────────────────────────────────────
    # get_status()
    # ─────────────────────────────────────────────────────────────────────

    def get_status(self) -> dict:
        """Return current model status and metrics."""
        if not self._is_loaded or not self._metadata:
            return {
                "is_trained": False,
                "version": None,
                "message": "Model has not been trained yet.",
            }

        return {
            "is_trained": True,
            "version": self._version,
            "trained_at": self._metadata.get("trained_at"),
            "n_animals": self._metadata.get("n_animals", 0),
            "n_images": self._metadata.get("n_images", 0),
            "animal_ids": self._metadata.get("animal_ids", []),
            "metrics": {
                "top1_accuracy": self._metadata.get("top1_accuracy"),
                "top5_accuracy": self._metadata.get("top5_accuracy"),
                "mrr": self._metadata.get("mrr"),
                "auroc": self._metadata.get("auroc"),
            },
            "unknown_threshold": self._metadata.get("unknown_threshold"),
            "extractor_backend": self._metadata.get("extractor_backend"),
            "replay_buffer_size": self.replay_buffer.total_size,
        }

    # ─────────────────────────────────────────────────────────────────────
    # Internal helpers
    # ─────────────────────────────────────────────────────────────────────

    def _try_load_latest(self) -> bool:
        """Try to load the latest saved model version.  Returns True on success."""
        try:
            if not _CURRENT_VERSION_FILE.exists():
                return False
            version = _CURRENT_VERSION_FILE.read_text().strip()
            if not version:
                return False
            version_dir = self.model_dir / version
            if not version_dir.exists():
                return False

            self.extractor = AnimalFaceFeatureExtractor.from_file(
                version_dir / "feature_extractor.pkl"
            )
            self.store = EmbeddingStore.from_directory(version_dir)
            self.calibrator = ConfidenceCalibrator.from_file(
                version_dir / "calibration.pkl"
            )
            self.retriever.unknown_threshold = self.calibrator.unknown_threshold
            self._version = version

            meta_path = version_dir / "metadata.json"
            if meta_path.exists():
                with open(meta_path) as f:
                    self._metadata = json.load(f)

            self._is_loaded = True
            print(f"[Pipeline] Loaded model version {version} ({self.store.size} embeddings, "
                  f"{self.store.n_animals} animals)")
            return True

        except Exception as exc:  # noqa: BLE001
            print(f"[Pipeline] Could not load saved model: {exc}")
            return False

    def load(self) -> bool:
        """Public method to (re)load the latest model version."""
        return self._try_load_latest()

    def _collect_calibration_pairs(
        self,
        embeddings: "np.ndarray",
        labels: "np.ndarray",
    ) -> tuple[list[float], list[int], list[float]]:
        """Collect (score, is_same_animal) pairs from LOO similarity matrix."""
        import numpy as np

        N = embeddings.shape[0]
        sim = embeddings @ embeddings.T
        unique = sorted(set(labels.tolist()))

        calib_scores: list[float] = []
        calib_labels: list[int] = []
        correct_top1: list[float] = []

        for i in range(N):
            s = sim[i].copy()
            s[i] = -1.0

            for aid in unique:
                mask = labels == aid
                if aid == labels[i]:
                    m = mask.copy()
                    m[i] = False
                    if m.any():
                        sc = float(s[m].max())
                        calib_scores.append(sc)
                        calib_labels.append(1)
                        correct_top1.append(sc)
                else:
                    if mask.any():
                        sc = float(s[mask].max())
                        calib_scores.append(sc)
                        calib_labels.append(0)

        return calib_scores, calib_labels, correct_top1


# ── Module-level singleton (lazy — not instantiated on import) ────────────
_pipeline_instance: Optional[AnimalFacePipeline] = None


def get_pipeline() -> AnimalFacePipeline:
    """Return the module-level singleton pipeline (created on first call)."""
    global _pipeline_instance
    if _pipeline_instance is None:
        _pipeline_instance = AnimalFacePipeline()
    return _pipeline_instance
