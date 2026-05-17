"""Persistent embedding store for animal-face recognition.

Layout on disk
--------------
<version_dir>/
    embedding_store.npz   — numpy arrays: embeddings (N,D), labels (N,) int  [legacy]
    embedding_store.faiss — FAISS IndexFlatIP (primary when faiss is installed)
    embedding_store.json  — metadata list: [{animal_id, image_path, idx}, ...]

The FAISS index is written alongside `.npz` so existing deployments that lack
faiss-cpu continue to work via the numpy fallback.  On load, the FAISS index is
preferred; `.npz` is the fallback.

The store is append-friendly at build time but treated as immutable
at inference time (a new version is always written after re-training).

Thread safety
-------------
Not thread-safe.  The Flask server is single-threaded in dev mode;
add a lock if you move to multi-threaded or Gunicorn.
"""
from __future__ import annotations

import json
import os
from dataclasses import dataclass, field
from pathlib import Path
from typing import Optional

import numpy as np

# Fix OpenMP duplicate-library issue on macOS when faiss-cpu and torch are both linked
os.environ.setdefault("KMP_DUPLICATE_LIB_OK", "TRUE")

try:
    import faiss as _faiss
    _FAISS_AVAILABLE = True
except ImportError:
    _faiss = None  # type: ignore[assignment]
    _FAISS_AVAILABLE = False


@dataclass
class EmbeddingRecord:
    animal_id: int
    image_path: str
    embedding: np.ndarray          # shape (D,) float32, L2-normalised
    metadata: dict = field(default_factory=dict)


class EmbeddingStore:
    """Stores embeddings + labels in memory; save/load from disk.

    When faiss-cpu is installed, a FAISS IndexFlatIP is maintained alongside
    the record list and persisted to `embedding_store.faiss`.  Callers can
    access it via `.faiss_index` to avoid rebuilding at retrieval time.
    """

    def __init__(self) -> None:
        self._records: list[EmbeddingRecord] = []
        self._faiss_index: Optional[object] = None   # faiss.Index | None

    # ── Build ────────────────────────────────────────────────────────────

    def add(self, record: EmbeddingRecord) -> None:
        self._records.append(record)
        self._faiss_index = None   # invalidate; rebuilt on next access

    def add_batch(self, records: list[EmbeddingRecord]) -> None:
        self._records.extend(records)
        self._faiss_index = None

    def clear(self) -> None:
        self._records.clear()
        self._faiss_index = None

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

    # ── FAISS index ───────────────────────────────────────────────────────

    def _rebuild_faiss_index(self) -> None:
        """Build (or rebuild) the in-memory FAISS IndexFlatIP from current records."""
        if not _FAISS_AVAILABLE or not self._records:
            self._faiss_index = None
            return
        gallery = self.embeddings_matrix()   # (N, D)
        d = gallery.shape[1]
        index = _faiss.IndexFlatIP(d)
        index.add(gallery.astype(np.float32))
        self._faiss_index = index

    @property
    def faiss_index(self) -> Optional[object]:
        """Return the FAISS index, building it lazily if needed. None if faiss unavailable."""
        if not _FAISS_AVAILABLE:
            return None
        if self._faiss_index is None and self._records:
            self._rebuild_faiss_index()
        return self._faiss_index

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
        """Save to <directory>/embedding_store.{npz,faiss,json}.

        Writes both .npz (numpy fallback) and .faiss (primary when faiss available)
        so deployments with or without faiss-cpu can load the store.
        """
        directory = Path(directory)
        directory.mkdir(parents=True, exist_ok=True)

        embeddings = self.embeddings_matrix()
        labels = self.labels_array()

        # Keep .npz for backward compat / numpy-only deployments
        np.savez_compressed(
            directory / "embedding_store.npz",
            embeddings=embeddings,
            labels=labels,
        )

        # Write FAISS index for fast load in faiss-enabled deployments
        if _FAISS_AVAILABLE and self._records:
            idx = self.faiss_index
            if idx is not None:
                _faiss.write_index(idx, str(directory / "embedding_store.faiss"))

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
        """Load from <directory>/embedding_store.{faiss|npz,json}.

        Prefers .faiss index (fast startup); falls back to .npz for legacy stores.
        """
        directory = Path(directory)

        # Load embeddings — FAISS index (primary) or .npz (fallback)
        faiss_path = directory / "embedding_store.faiss"
        npz_path = directory / "embedding_store.npz"

        if _FAISS_AVAILABLE and faiss_path.exists():
            self._faiss_index = _faiss.read_index(str(faiss_path))
            # Reconstruct embeddings from FAISS index for record population
            n = self._faiss_index.ntotal
            d = self._faiss_index.d
            embeddings = np.zeros((n, d), dtype=np.float32)
            self._faiss_index.reconstruct_n(0, n, embeddings)
            labels = None   # will be populated from JSON below
        else:
            self._faiss_index = None
            npz = np.load(npz_path)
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
                    embedding=embeddings[i] if i < len(embeddings) else np.zeros(embeddings.shape[1], dtype=np.float32),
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
