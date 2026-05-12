"""Persistent embedding store for animal-face recognition.

Layout on disk
--------------
<version_dir>/
    embedding_store.npz   — numpy arrays: embeddings (N,D), labels (N,) int
    embedding_store.json  — metadata list: [{animal_id, image_path, idx}, ...]

The store is append-friendly at build time but treated as immutable
at inference time (a new version is always written after re-training).

Thread safety
-------------
Not thread-safe.  The Flask server is single-threaded in dev mode;
add a lock if you move to multi-threaded or Gunicorn.
"""
from __future__ import annotations

import json
from dataclasses import dataclass, field
from pathlib import Path
from typing import Optional

import numpy as np


@dataclass
class EmbeddingRecord:
    animal_id: int
    image_path: str
    embedding: np.ndarray          # shape (D,) float32, L2-normalised
    metadata: dict = field(default_factory=dict)


class EmbeddingStore:
    """Stores embeddings + labels in memory; save/load from disk."""

    def __init__(self) -> None:
        self._records: list[EmbeddingRecord] = []

    # ── Build ────────────────────────────────────────────────────────────

    def add(self, record: EmbeddingRecord) -> None:
        self._records.append(record)

    def add_batch(self, records: list[EmbeddingRecord]) -> None:
        self._records.extend(records)

    def clear(self) -> None:
        self._records.clear()

    # ── Properties ───────────────────────────────────────────────────────

    @property
    def size(self) -> int:
        return len(self._records)

    @property
    def animal_ids(self) -> list[int]:
        return sorted(set(r.animal_id for r in self._records))

    @property
    def n_animals(self) -> int:
        return len(self.animal_ids)

    def embeddings_matrix(self) -> np.ndarray:
        """Return (N, D) float32 matrix of all stored embeddings."""
        if not self._records:
            return np.zeros((0, 1), dtype=np.float32)
        return np.stack([r.embedding for r in self._records], axis=0)

    def labels_array(self) -> np.ndarray:
        """Return (N,) int array of animal_ids for each embedding."""
        return np.array([r.animal_id for r in self._records], dtype=np.int64)

    def image_paths(self) -> list[str]:
        return [r.image_path for r in self._records]

    def records(self) -> list[EmbeddingRecord]:
        return list(self._records)

    # ── Per-animal prototype ──────────────────────────────────────────────

    def compute_prototypes(self) -> dict[int, np.ndarray]:
        """Compute mean (L2-normalised) prototype embedding per animal."""
        from collections import defaultdict

        per_animal: dict[int, list[np.ndarray]] = defaultdict(list)
        for r in self._records:
            per_animal[r.animal_id].append(r.embedding)

        prototypes: dict[int, np.ndarray] = {}
        for aid, embs in per_animal.items():
            proto = np.stack(embs, axis=0).mean(axis=0)
            norm = np.linalg.norm(proto)
            prototypes[aid] = proto / (norm + 1e-8)

        return prototypes

    # ── Persist ───────────────────────────────────────────────────────────

    def save(self, directory: str | Path) -> None:
        """Save to <directory>/embedding_store.{npz,json}."""
        directory = Path(directory)
        directory.mkdir(parents=True, exist_ok=True)

        embeddings = self.embeddings_matrix()
        labels = self.labels_array()
        np.savez_compressed(
            directory / "embedding_store.npz",
            embeddings=embeddings,
            labels=labels,
        )

        metadata = [
            {
                "idx": i,
                "animal_id": r.animal_id,
                "image_path": r.image_path,
                **r.metadata,
            }
            for i, r in enumerate(self._records)
        ]
        with open(directory / "embedding_store.json", "w") as f:
            json.dump(metadata, f, indent=2)

    def load(self, directory: str | Path) -> "EmbeddingStore":
        """Load from <directory>/embedding_store.{npz,json}."""
        directory = Path(directory)
        npz = np.load(directory / "embedding_store.npz")
        embeddings = npz["embeddings"].astype(np.float32)
        labels = npz["labels"].astype(np.int64)

        with open(directory / "embedding_store.json") as f:
            metadata_list = json.load(f)

        self._records = []
        for i, meta in enumerate(metadata_list):
            animal_id = int(meta["animal_id"])
            image_path = meta["image_path"]
            extra = {k: v for k, v in meta.items() if k not in ("idx", "animal_id", "image_path")}
            self._records.append(
                EmbeddingRecord(
                    animal_id=animal_id,
                    image_path=image_path,
                    embedding=embeddings[i],
                    metadata=extra,
                )
            )
        return self

    @classmethod
    def from_directory(cls, directory: str | Path) -> "EmbeddingStore":
        store = cls()
        return store.load(directory)

    def __repr__(self) -> str:
        return (
            f"EmbeddingStore(size={self.size}, "
            f"animals={self.n_animals}, "
            f"ids={self.animal_ids})"
        )
