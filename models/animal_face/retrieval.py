"""Cosine-similarity retrieval engine for animal-face embeddings.

Implementation
--------------
Primary: FAISS IndexFlatIP on L2-normalised vectors (cosine = inner product).
Fallback: numpy dot-product when faiss is not installed.

Both produce identical results; FAISS is faster beyond ~5k embeddings.

Per-animal aggregation
----------------------
Multiple embeddings per animal are aggregated using MAX pooling over
cosine scores.  This is equivalent to the "max-of-cosine" retrieval
used in ReID / person search literature and outperforms mean-pooling
on small gallery sizes.

Open-set detection
------------------
If the highest per-animal score is below `unknown_threshold`, the
result is labelled "unknown_animal" and all animals are returned with
low confidence.  The threshold is calibrated during training (see
calibration.py).
"""
from __future__ import annotations

import os
from dataclasses import dataclass, field
from typing import Optional

import numpy as np

from .embedding_store import EmbeddingStore

# Fix OpenMP duplicate-library issue on macOS when faiss-cpu and torch are both linked
os.environ.setdefault("KMP_DUPLICATE_LIB_OK", "TRUE")

try:
    import faiss
    _FAISS_AVAILABLE = True
except ImportError:
    _FAISS_AVAILABLE = False


@dataclass
class RetrievalResult:
    animal_id: int
    raw_score: float       # cosine similarity, 0–1 (after L2 norm)
    probability: float     # calibrated probability (0–1); set by calibrator
    rank: int              # 1-based rank
    matched_path: str      # best-matching gallery image path


@dataclass
class PredictionResult:
    is_unknown: bool
    unknown_threshold: float
    top_results: list[RetrievalResult]
    query_embedding: Optional[np.ndarray] = field(default=None, repr=False)

    @property
    def best(self) -> Optional[RetrievalResult]:
        return self.top_results[0] if self.top_results else None

    def to_dict(self) -> dict:
        return {
            "is_unknown": self.is_unknown,
            "unknown_threshold": round(self.unknown_threshold, 4),
            "top_results": [
                {
                    "animal_id": r.animal_id,
                    "rank": r.rank,
                    "score": round(r.raw_score, 4),
                    "probability": round(r.probability, 4),
                    "matched_image": r.matched_path,
                }
                for r in self.top_results
            ],
        }


class EmbeddingRetriever:
    """Retrieve top-k animals for a query embedding.

    Uses FAISS IndexFlatIP when available (exact cosine search on L2-normalised
    vectors). Falls back to numpy dot product — identical results, slower at scale.

    Parameters
    ----------
    unknown_threshold : cosine score below which a query is "unknown"
    top_k             : maximum number of distinct animals to return
    """

    def __init__(self, unknown_threshold: float = 0.5, top_k: int = 5) -> None:
        self.unknown_threshold = unknown_threshold
        self.top_k = top_k
        self._faiss_index = None      # built lazily on first retrieve()
        self._index_version: Optional[str] = None   # invalidate when store changes

    # ── FAISS index management ────────────────────────────────────────────

    def _build_faiss_index(self, gallery: np.ndarray) -> None:
        """Build an inner-product FAISS index from L2-normalised gallery vectors."""
        if not _FAISS_AVAILABLE:
            self._faiss_index = None
            return
        d = gallery.shape[1]
        index = faiss.IndexFlatIP(d)   # inner product = cosine for L2-normed vecs
        index.add(gallery.astype(np.float32))
        self._faiss_index = index

    def _faiss_scores(self, query: np.ndarray, gallery: np.ndarray, index) -> np.ndarray:
        """Return full per-gallery-vector scores using FAISS or numpy fallback."""
        if _FAISS_AVAILABLE and index is not None:
            q = query.reshape(1, -1).astype(np.float32)
            n = gallery.shape[0]
            scores_k, indices_k = index.search(q, n)
            full_scores = np.zeros(n, dtype=np.float32)
            full_scores[indices_k[0]] = scores_k[0]
            return full_scores
        # Numpy fallback: exact cosine via dot product
        return (gallery @ query.reshape(-1, 1)).ravel()

    # ── Core retrieval ────────────────────────────────────────────────────

    def retrieve(
        self,
        query: np.ndarray,
        store: EmbeddingStore,
        top_k: Optional[int] = None,
    ) -> PredictionResult:
        """Retrieve top-k animals for a query embedding vector.

        Parameters
        ----------
        query   : (D,) float32 L2-normalised query embedding
        store   : fitted EmbeddingStore (populated from training)
        top_k   : override default top_k for this query
        """
        k = top_k or self.top_k

        if store.size == 0:
            return PredictionResult(
                is_unknown=True,
                unknown_threshold=self.unknown_threshold,
                top_results=[],
                query_embedding=query,
            )

        gallery = store.embeddings_matrix()   # (N, D)
        labels = store.labels_array()          # (N,)
        paths = store.image_paths()

        # Prefer the store's prebuilt FAISS index (loaded from disk, no rebuild cost).
        # Fall back to the retriever's own index (built lazily from gallery matrix).
        store_index = store.faiss_index   # may be None when faiss unavailable
        if store_index is not None and (
            not hasattr(store_index, "ntotal") or store_index.ntotal == gallery.shape[0]
        ):
            active_index = store_index
        else:
            if self._faiss_index is None or (
                _FAISS_AVAILABLE and self._faiss_index.ntotal != gallery.shape[0]
            ):
                self._build_faiss_index(gallery)
            active_index = self._faiss_index

        scores = self._faiss_scores(query, gallery, active_index)

        # Per-animal max-pooling aggregation
        unique_animals = store.animal_ids
        animal_max_score: dict[int, float] = {}
        animal_best_idx: dict[int, int] = {}

        for aid in unique_animals:
            mask = labels == aid
            if not mask.any():
                continue
            animal_scores = scores[mask]
            best_local = int(np.argmax(animal_scores))
            global_indices = np.where(mask)[0]
            best_global = int(global_indices[best_local])
            animal_max_score[aid] = float(animal_scores[best_local])
            animal_best_idx[aid] = best_global

        # Sort animals by descending max score
        sorted_animals = sorted(
            animal_max_score.items(), key=lambda x: x[1], reverse=True
        )

        top_results: list[RetrievalResult] = []
        for rank, (aid, score) in enumerate(sorted_animals[:k], start=1):
            top_results.append(
                RetrievalResult(
                    animal_id=aid,
                    raw_score=float(np.clip(score, 0.0, 1.0)),
                    probability=0.0,   # filled by calibrator
                    rank=rank,
                    matched_path=paths[animal_best_idx[aid]],
                )
            )

        is_unknown = (not top_results) or (top_results[0].raw_score < self.unknown_threshold)

        return PredictionResult(
            is_unknown=is_unknown,
            unknown_threshold=self.unknown_threshold,
            top_results=top_results,
            query_embedding=query,
        )

    # ── Batch retrieval (for evaluation / LOO-CV) ─────────────────────────

    def retrieve_batch(
        self,
        queries: np.ndarray,
        gallery: np.ndarray,
        gallery_labels: np.ndarray,
        gallery_paths: list[str],
        exclude_indices: Optional[list[int]] = None,
        top_k: Optional[int] = None,
    ) -> list[list[RetrievalResult]]:
        """Retrieve top-k for a batch of queries.

        Parameters
        ----------
        queries         : (Q, D) float32
        gallery         : (N, D) float32
        gallery_labels  : (N,) int
        gallery_paths   : list of N paths
        exclude_indices : for each query, optionally exclude one gallery index
                          (used in leave-one-out CV; length must equal Q or be None)
        top_k           : override
        """
        k = top_k or self.top_k
        Q = queries.shape[0]
        all_results: list[list[RetrievalResult]] = []

        sim_matrix = queries @ gallery.T   # (Q, N)

        unique_animals = sorted(set(gallery_labels.tolist()))

        for qi in range(Q):
            scores = sim_matrix[qi].copy()   # (N,)

            # Optionally mask out the query's own gallery entry (LOO-CV)
            if exclude_indices is not None and exclude_indices[qi] is not None:
                scores[exclude_indices[qi]] = -1.0

            animal_max_score: dict[int, float] = {}
            animal_best_idx: dict[int, int] = {}
            for aid in unique_animals:
                mask = gallery_labels == aid
                if not mask.any():
                    continue
                animal_scores = scores[mask]
                best_local = int(np.argmax(animal_scores))
                global_indices = np.where(mask)[0]
                best_global = int(global_indices[best_local])
                animal_max_score[aid] = float(animal_scores[best_local])
                animal_best_idx[aid] = best_global

            sorted_animals = sorted(
                animal_max_score.items(), key=lambda x: x[1], reverse=True
            )
            query_results = [
                RetrievalResult(
                    animal_id=aid,
                    raw_score=float(np.clip(sc, 0.0, 1.0)),
                    probability=0.0,
                    rank=r,
                    matched_path=gallery_paths[animal_best_idx[aid]],
                )
                for r, (aid, sc) in enumerate(sorted_animals[:k], start=1)
            ]
            all_results.append(query_results)

        return all_results
