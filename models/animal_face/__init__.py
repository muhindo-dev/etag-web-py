"""Animal Face Continuous Learning Pipeline.

Architecture overview
---------------------
quality_gate       → checks blur, size, brightness of input images
augmentation       → PIL/numpy augmentations for training diversity
feature_extractor  → HOG + HSV-color features → PCA 64D embedding
                     (torch/timm ResNet50 drop-in when available)
embedding_store    → persistent numpy store: embeddings + labels + metadata
retrieval          → cosine top-k with per-animal max-pooling
calibration        → Platt-scaling (logistic) for calibrated probabilities
replay_buffer      → versioned FIFO buffer per animal (max N images)
evaluation         → top-1/top-5 accuracy, AUROC, forgetting score
experiment_tracker → local MLflow-style JSON experiment log
continual_learner  → incremental re-fit: replay + new samples
pipeline           → single orchestrator: train(), predict(), enroll(), feedback()

Torch upgrade path
------------------
When `pip install torch torchvision timm` succeeds, set
ANIMAL_FACE_USE_TORCH=1 in .env.  feature_extractor.py will
automatically switch to a pretrained timm ResNet50 backbone,
producing 2048D → PCA 128D embeddings.  All other modules are
backbone-agnostic.
"""
from __future__ import annotations

__all__ = ["pipeline"]
