"""Continual learner: incremental model update with replay.

Implements the Replay-based continual learning strategy described in
animal-face-detection-mode-idea.md:

1. Receive newly verified samples (from user feedback loop).
2. Add them to the replay buffer (bounded, per animal).
3. Sample from replay buffer to prevent catastrophic forgetting.
4. Re-fit PCA + scaler on combined (replay + new augmented) features.
5. Re-extract all embeddings, rebuild index.
6. Re-evaluate (LOO-CV) and compute forgetting score.
7. Accept update only if forgetting score < max_forgetting threshold.
8. Save new model version.

Torch upgrade note
------------------
When ArcFace fine-tuning is available, this module wraps the outer
learning loop and calls the fine-tuning step between PCA re-fit and
embedding re-extraction.  The continual update logic (replay sampling,
forgetting computation, version control) remains unchanged.
"""
from __future__ import annotations

import datetime
from pathlib import Path
from typing import Optional, Union

from .augmentation import augment_image_path, load_and_resize, TARGET_SIZE
from .calibration import ConfidenceCalibrator
from .embedding_store import EmbeddingRecord, EmbeddingStore
from .evaluation import (
    EvaluationMetrics,
    compute_forgetting_score,
    leave_one_out_evaluate,
)
from .feature_extractor import AnimalFaceFeatureExtractor
from .quality_gate import check_image_quality
from .replay_buffer import BufferEntry, ReplayBuffer


class ContinualLearner:
    """Orchestrates incremental model updates.

    Parameters
    ----------
    max_forgetting       : update rejected if forgetting score exceeds this
    n_augments_for_pca   : augmentations used when re-fitting PCA
    update_every_n_new   : auto-update is triggered when this many new
                           verified samples have accumulated in the buffer
    """

    def __init__(
        self,
        max_forgetting: float = 0.15,
        n_augments_for_pca: int = 6,
        update_every_n_new: int = 3,
    ) -> None:
        self.max_forgetting = max_forgetting
        self.n_augments_for_pca = n_augments_for_pca
        self.update_every_n_new = update_every_n_new
        self._pending_new: list[BufferEntry] = []

    # ── Accept feedback ───────────────────────────────────────────────────

    def record_feedback(
        self,
        entry: BufferEntry,
        replay_buffer: ReplayBuffer,
    ) -> int:
        """Add a verified sample to the buffer.

        Returns number of pending new samples accumulated since last update.
        """
        replay_buffer.add(entry)
        self._pending_new.append(entry)
        return len(self._pending_new)

    def needs_update(self) -> bool:
        """True when enough new samples have accumulated."""
        return len(self._pending_new) >= self.update_every_n_new

    def clear_pending(self) -> None:
        self._pending_new.clear()

    # ── Retrain trigger logic (all 4 triggers) ────────────────────────────

    def should_retrain(
        self,
        last_retrain_at: Optional[Union[datetime.datetime, str]],
        n_feedback_since_last: int,
        current_accuracy: Optional[float],
        n_animals_now: int,
        n_animals_at_last_train: int,
        *,
        # Tuneable thresholds
        feedback_24h_threshold: int = 5,
        accuracy_drop_threshold: float = 0.70,
        gallery_growth_pct: float = 0.20,
        weekly_feedback_threshold: int = 10,
    ) -> tuple[bool, list[str]]:
        """Check all 4 automatic retrain triggers.

        Parameters
        ----------
        last_retrain_at         : datetime (or ISO string) of last training; None = never
        n_feedback_since_last   : number of feedback items since last train
        current_accuracy        : current top-1 accuracy (0–1); None = unknown
        n_animals_now           : current gallery size in number of animals
        n_animals_at_last_train : gallery size when last trained (for growth check)

        Returns
        -------
        (should_retrain: bool, triggered_by: list[str])
        """
        reasons: list[str] = []

        # Parse last_retrain_at
        if isinstance(last_retrain_at, str) and last_retrain_at:
            try:
                last_retrain_at = datetime.datetime.fromisoformat(last_retrain_at)
            except ValueError:
                last_retrain_at = None

        now = datetime.datetime.utcnow()

        # Trigger 1: Feedback-driven — ≥5 corrections in 24h
        if last_retrain_at is not None:
            hours_since = (now - last_retrain_at.replace(tzinfo=None)).total_seconds() / 3600.0
            if hours_since <= 24 and n_feedback_since_last >= feedback_24h_threshold:
                reasons.append(
                    f"feedback_burst: {n_feedback_since_last} corrections in last {hours_since:.1f}h "
                    f"(threshold {feedback_24h_threshold})"
                )
        elif n_feedback_since_last >= feedback_24h_threshold:
            reasons.append(
                f"feedback_burst: {n_feedback_since_last} corrections since first use "
                f"(no prior train)"
            )

        # Trigger 2: Accuracy-based — current accuracy < 70%
        if current_accuracy is not None and current_accuracy < accuracy_drop_threshold:
            reasons.append(
                f"accuracy_drop: current top-1={current_accuracy:.1%} < threshold {accuracy_drop_threshold:.1%}"
            )

        # Trigger 3: Gallery growth — ≥20% new animals
        if n_animals_at_last_train > 0:
            growth = (n_animals_now - n_animals_at_last_train) / n_animals_at_last_train
            if growth >= gallery_growth_pct:
                reasons.append(
                    f"gallery_growth: {n_animals_now} animals vs {n_animals_at_last_train} at "
                    f"last train ({growth:.0%} growth, threshold {gallery_growth_pct:.0%})"
                )
        elif n_animals_now >= 2:
            reasons.append(f"gallery_growth: {n_animals_now} animals but never trained")

        # Trigger 4: Weekly — ≥10 feedback items since last train (time-gated: 7 days)
        if last_retrain_at is not None:
            days_since = (now - last_retrain_at.replace(tzinfo=None)).days
            if days_since >= 7 and n_feedback_since_last >= weekly_feedback_threshold:
                reasons.append(
                    f"weekly_schedule: {days_since} days since last train, "
                    f"{n_feedback_since_last} feedback items accumulated "
                    f"(threshold {weekly_feedback_threshold})"
                )

        return len(reasons) > 0, reasons

    # ── Full incremental update ───────────────────────────────────────────

    def update(
        self,
        replay_buffer: ReplayBuffer,
        old_extractor: AnimalFaceFeatureExtractor,
        old_store: EmbeddingStore,
        old_metrics: Optional[EvaluationMetrics],
        all_training_paths_by_animal: dict[int, list[str]],
        version_dir: Path,
    ) -> tuple[
        AnimalFaceFeatureExtractor,
        EmbeddingStore,
        ConfidenceCalibrator,
        EvaluationMetrics,
        dict,
    ]:
        """Re-train on replay + new data.  Returns updated artefacts.

        Parameters
        ----------
        replay_buffer              : current replay buffer
        old_extractor              : previously fitted feature extractor
        old_store                  : previously fitted embedding store
        old_metrics                : metrics before this update (for forgetting)
        all_training_paths_by_animal : {animal_id: [paths]} from portal state
                                       used to seed replay if buffer thin
        version_dir                : where to save new artefacts

        Returns
        -------
        (new_extractor, new_store, new_calibrator, new_metrics, update_report)
        """
        from .calibration import ConfidenceCalibrator

        print("[ContinualLearner] Starting incremental update …")

        # ── 1. Build combined image set (replay buffer + portal images) ──
        # Portal images take priority; replay buffer supplements
        combined_paths_by_animal: dict[int, list[str]] = {}

        # Start from the full portal training set
        for aid, paths in all_training_paths_by_animal.items():
            valid = [p for p in paths if Path(p).exists()]
            if valid:
                combined_paths_by_animal[aid] = list(valid)

        # Add verified replay entries that may not be in the portal state
        replay_map = replay_buffer.all_image_paths_by_animal(verified_only=True)
        for aid, paths in replay_map.items():
            existing = set(combined_paths_by_animal.get(aid, []))
            new_paths = [p for p in paths if p not in existing and Path(p).exists()]
            if new_paths:
                combined_paths_by_animal.setdefault(aid, []).extend(new_paths)

        if not combined_paths_by_animal:
            raise RuntimeError("No valid image paths found for continual update")

        # ── 2. Quality gate + augment for PCA re-fit ────────────────────
        from PIL import Image

        all_pil_images: list[Image.Image] = []
        per_image_records: list[tuple[int, str]] = []  # (animal_id, path)

        for aid, paths in combined_paths_by_animal.items():
            for path in paths:
                qr = check_image_quality(path)
                if not qr.passed:
                    print(f"  [skip] quality fail: {path}: {qr.issues}")
                    continue
                augmented = augment_image_path(
                    path,
                    n_augments=self.n_augments_for_pca,
                    size=TARGET_SIZE,
                    include_original=True,
                )
                all_pil_images.extend(augmented)
                per_image_records.append((aid, path))

        if len(per_image_records) < 2:
            raise RuntimeError("Not enough valid images for update (need ≥ 2 animals)")

        # ── 3. Re-fit feature extractor ──────────────────────────────────
        new_extractor = AnimalFaceFeatureExtractor(use_torch=old_extractor.use_torch)
        new_extractor.fit(all_pil_images)

        # ── 4. Extract embeddings for original (non-augmented) images ────
        new_store = EmbeddingStore()
        for aid, path in per_image_records:
            img = load_and_resize(path, TARGET_SIZE)
            emb = new_extractor.extract(img)
            new_store.add(EmbeddingRecord(animal_id=aid, image_path=path, embedding=emb))

        # ── 5. LOO-CV evaluation ─────────────────────────────────────────
        embeddings = new_store.embeddings_matrix()
        labels = new_store.labels_array()
        paths = new_store.image_paths()

        new_metrics, all_top1_scores, all_top1_correct = leave_one_out_evaluate(
            embeddings, labels, paths
        )

        # ── 6. Calibration ───────────────────────────────────────────────
        # Gather all (score, is_same) pairs from LOO-CV similarity matrix
        sim = embeddings @ embeddings.T
        calib_scores: list[float] = []
        calib_labels: list[int] = []
        correct_top1: list[float] = []
        N = embeddings.shape[0]
        unique = sorted(set(labels.tolist()))
        for i in range(N):
            s = sim[i].copy()
            s[i] = -1.0
            for aid in unique:
                mask = labels == aid
                if aid == labels[i]:
                    m = mask.copy(); m[i] = False
                    if m.any():
                        sc = float(s[m].max())
                        calib_scores.append(sc); calib_labels.append(1)
                        correct_top1.append(sc)
                else:
                    if mask.any():
                        sc = float(s[mask].max())
                        calib_scores.append(sc); calib_labels.append(0)

        new_calibrator = ConfidenceCalibrator()
        new_calibrator.fit(
            scores=calib_scores,
            is_correct=calib_labels,
            correct_top1_scores=correct_top1,
        )

        # ── 7. Forgetting score ──────────────────────────────────────────
        forgetting = 0.0
        if old_metrics is not None:
            old_animal_ids = list(old_metrics.per_animal_top1.keys())
            forgetting = compute_forgetting_score(old_metrics, new_metrics, old_animal_ids)

        print(
            f"[ContinualLearner] Update complete. "
            f"top-1={new_metrics.top1_accuracy:.1%} "
            f"forgetting={forgetting:+.3f}"
        )

        # ── 8. Save artefacts ─────────────────────────────────────────────
        version_dir.mkdir(parents=True, exist_ok=True)
        new_extractor.save(version_dir / "feature_extractor.pkl")
        new_store.save(version_dir)
        new_calibrator.save(version_dir / "calibration.pkl")

        update_report = {
            "updated_at": datetime.datetime.utcnow().isoformat(),
            "n_animals": new_store.n_animals,
            "n_images": new_store.size,
            "top1_accuracy": new_metrics.top1_accuracy,
            "top5_accuracy": new_metrics.top5_accuracy,
            "auroc": new_metrics.auroc,
            "forgetting_score": forgetting,
            "unknown_threshold": new_calibrator.unknown_threshold,
            "update_accepted": forgetting <= self.max_forgetting,
        }

        self.clear_pending()
        return new_extractor, new_store, new_calibrator, new_metrics, update_report
