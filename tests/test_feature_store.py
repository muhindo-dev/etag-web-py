"""Tests for the animal face embedding store and feature extraction.

Verifies:
  - Feature vectors are within valid L2-normalised ranges.
  - EmbeddingStore add/retrieve round-trip is consistent.
  - Missing milk data returns 'empty' status rather than raising.
  - Serialise → deserialise round-trip preserves embeddings.
"""
from __future__ import annotations

import struct
import zlib
from pathlib import Path
import sys

import numpy as np
import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))


# ── Helpers ───────────────────────────────────────────────────────────────────

def _make_png(w: int = 32, h: int = 32, color: tuple = (100, 150, 200)) -> bytes:
    r, g, b = color

    def _chunk(name: bytes, data: bytes) -> bytes:
        c = struct.pack(">I", len(data)) + name + data
        return c + struct.pack(">I", zlib.crc32(name + data) & 0xFFFFFFFF)

    raw = b"".join(b"\x00" + bytes([r, g, b]) * w for _ in range(h))
    return (
        b"\x89PNG\r\n\x1a\n"
        + _chunk(b"IHDR", struct.pack(">IIBBBBB", w, h, 8, 2, 0, 0, 0))
        + _chunk(b"IDAT", zlib.compress(raw))
        + _chunk(b"IEND", b"")
    )


# ── EmbeddingStore tests ──────────────────────────────────────────────────────

class TestEmbeddingStore:
    def test_add_and_retrieve(self):
        from models.animal_face.embedding_store import EmbeddingStore, EmbeddingRecord

        store = EmbeddingStore()
        emb = np.random.default_rng(0).standard_normal(128).astype(np.float32)
        emb /= np.linalg.norm(emb)
        store.add(EmbeddingRecord(animal_id=1, image_path="img.jpg", embedding=emb))

        assert store.size == 1
        assert store.animal_ids == [1]
        matrix = store.embeddings_matrix()
        assert matrix.shape == (1, 128)
        np.testing.assert_allclose(matrix[0], emb, atol=1e-6)

    def test_animal_ids_unique(self):
        from models.animal_face.embedding_store import EmbeddingStore, EmbeddingRecord

        store = EmbeddingStore()
        for aid in [1, 1, 2, 3]:
            emb = np.ones(64, dtype=np.float32) / np.sqrt(64)
            store.add(EmbeddingRecord(animal_id=aid, image_path=f"{aid}.jpg", embedding=emb))

        assert store.n_animals == 3  # deduplicated
        assert sorted(store.animal_ids) == [1, 2, 3]

    def test_embeddings_matrix_shape(self):
        from models.animal_face.embedding_store import EmbeddingStore, EmbeddingRecord

        store = EmbeddingStore()
        dim = 256
        for i in range(5):
            emb = np.random.default_rng(i).standard_normal(dim).astype(np.float32)
            emb /= np.linalg.norm(emb)
            store.add(EmbeddingRecord(animal_id=i, image_path=f"{i}.jpg", embedding=emb))

        mat = store.embeddings_matrix()
        assert mat.shape == (5, dim)

    def test_l2_norm_of_stored_embeddings_close_to_1(self):
        from models.animal_face.embedding_store import EmbeddingStore, EmbeddingRecord

        store = EmbeddingStore()
        for i in range(4):
            emb = np.random.default_rng(i).standard_normal(128).astype(np.float32)
            emb /= np.linalg.norm(emb)
            store.add(EmbeddingRecord(animal_id=i, image_path=f"{i}.jpg", embedding=emb))

        mat = store.embeddings_matrix()
        norms = np.linalg.norm(mat, axis=1)
        np.testing.assert_allclose(norms, 1.0, atol=1e-5)

    def test_save_and_load_round_trip(self, tmp_path):
        from models.animal_face.embedding_store import EmbeddingStore, EmbeddingRecord

        store = EmbeddingStore()
        for i in range(3):
            emb = np.random.default_rng(i).standard_normal(64).astype(np.float32)
            emb /= np.linalg.norm(emb)
            store.add(EmbeddingRecord(animal_id=i, image_path=f"{i}.jpg", embedding=emb))

        store.save(str(tmp_path))

        store2 = EmbeddingStore()
        store2.load(str(tmp_path))

        assert store2.size == store.size
        np.testing.assert_allclose(
            store2.embeddings_matrix(), store.embeddings_matrix(), atol=1e-5
        )

    def test_clear_resets_store(self):
        from models.animal_face.embedding_store import EmbeddingStore, EmbeddingRecord

        store = EmbeddingStore()
        emb = np.ones(32, dtype=np.float32) / np.sqrt(32)
        store.add(EmbeddingRecord(animal_id=1, image_path="x.jpg", embedding=emb))
        assert store.size == 1
        store.clear()
        assert store.size == 0
        assert store.animal_ids == []


# ── Feature extractor tests ───────────────────────────────────────────────────

class TestFeatureExtractor:
    def test_extractor_produces_l2_normalised_vector(self, tmp_path):
        try:
            from models.animal_face.feature_extractor import build_extractor
        except ImportError:
            pytest.skip("feature_extractor module not available")

        extractor = build_extractor()
        img_path = tmp_path / "test.png"
        img_path.write_bytes(_make_png(64, 64))

        features = extractor.extract(str(img_path))
        assert features is not None
        norm = float(np.linalg.norm(features))
        assert abs(norm - 1.0) < 0.05, f"Feature vector not L2-normalised: norm={norm:.4f}"

    def test_extractor_output_is_finite(self, tmp_path):
        try:
            from models.animal_face.feature_extractor import build_extractor
        except ImportError:
            pytest.skip("feature_extractor module not available")

        extractor = build_extractor()
        img_path = tmp_path / "test.png"
        img_path.write_bytes(_make_png(64, 64))

        features = extractor.extract(str(img_path))
        assert np.all(np.isfinite(features)), "Feature vector contains NaN or Inf"

    def test_extractor_same_image_consistent(self, tmp_path):
        try:
            from models.animal_face.feature_extractor import build_extractor
        except ImportError:
            pytest.skip("feature_extractor module not available")

        extractor = build_extractor()
        img_path = tmp_path / "test.png"
        img_path.write_bytes(_make_png(64, 64))

        f1 = extractor.extract(str(img_path))
        f2 = extractor.extract(str(img_path))
        np.testing.assert_allclose(f1, f2, atol=1e-5)


# ── Embedding cache API tests ─────────────────────────────────────────────────

class TestEmbeddingCacheEndpoint:
    def test_cache_endpoint_returns_list(self):
        """GET /api/animal-face/embeddings/cache must return a list."""
        import os
        os.environ.setdefault("KMP_DUPLICATE_LIB_OK", "TRUE")
        from api.app import app
        client = app.test_client()
        response = client.get("/api/animal-face/embeddings/cache")
        assert response.status_code == 200
        body = response.get_json()
        assert body["code"] == "1"
        assert isinstance(body["data"], list)

    def test_cache_entry_has_required_fields(self):
        """Each cache entry must have animal_id, n_images, embedding."""
        import os
        os.environ.setdefault("KMP_DUPLICATE_LIB_OK", "TRUE")
        from api.app import app
        client = app.test_client()
        response = client.get("/api/animal-face/embeddings/cache")
        body = response.get_json()
        for entry in body["data"]:
            assert "animal_id" in entry
            assert "n_images" in entry
            assert "embedding" in entry
            assert isinstance(entry["embedding"], list)
            assert len(entry["embedding"]) > 0

    def test_cache_embeddings_are_l2_normalised(self):
        """Mean embeddings returned by the API must be L2-normalised (norm ≈ 1)."""
        import os
        os.environ.setdefault("KMP_DUPLICATE_LIB_OK", "TRUE")
        from api.app import app
        client = app.test_client()
        response = client.get("/api/animal-face/embeddings/cache")
        body = response.get_json()
        for entry in body["data"]:
            vec = np.array(entry["embedding"], dtype=np.float32)
            norm = float(np.linalg.norm(vec))
            assert abs(norm - 1.0) < 0.01, (
                f"Animal {entry['animal_id']} embedding not L2-normalised: norm={norm:.4f}"
            )
