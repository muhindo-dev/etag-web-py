"""Replay buffer for continual learning.

Purpose
-------
Maintain a bounded per-animal reservoir of verified training samples.
When the model receives new verified identifications (from user feedback),
those samples are added to the replay buffer.  Before each model update,
the buffer is sampled and replayed alongside new images to prevent the
model from "forgetting" previously-learned animals.

Strategy: reservoir sampling (random eviction) per animal.

Persistence
-----------
Buffer state is stored in outputs/animal_face/model/replay_buffer.json.
"""
from __future__ import annotations

import json
import random
from collections import defaultdict
from dataclasses import asdict, dataclass, field
from pathlib import Path
from typing import Optional


@dataclass
class BufferEntry:
    animal_id: int
    image_path: str
    verified: bool = True
    feedback_source: str = "user"   # "user" | "auto"
    added_at: str = ""

    def to_dict(self) -> dict:
        return asdict(self)

    @classmethod
    def from_dict(cls, d: dict) -> "BufferEntry":
        return cls(
            animal_id=int(d["animal_id"]),
            image_path=d["image_path"],
            verified=d.get("verified", True),
            feedback_source=d.get("feedback_source", "user"),
            added_at=d.get("added_at", ""),
        )


@dataclass
class HardNegativeEntry:
    """A stored hard negative pair for metric-learning mining."""
    anchor_animal_id: int
    negative_animal_id: int
    anchor_image_path: str
    negative_image_path: str
    similarity_score: float
    recorded_at: str = ""

    def to_dict(self) -> dict:
        return asdict(self)

    @classmethod
    def from_dict(cls, d: dict) -> "HardNegativeEntry":
        return cls(
            anchor_animal_id=int(d["anchor_animal_id"]),
            negative_animal_id=int(d["negative_animal_id"]),
            anchor_image_path=d["anchor_image_path"],
            negative_image_path=d["negative_image_path"],
            similarity_score=float(d["similarity_score"]),
            recorded_at=d.get("recorded_at", ""),
        )


class ReplayBuffer:
    """Per-animal bounded replay buffer with reservoir sampling.

    Also tracks hard negative pairs found during training for use by
    metric-learning fine-tuning.

    Parameters
    ----------
    max_per_animal     : maximum number of images to keep per animal
    max_hard_negatives : maximum hard negative pairs to retain (FIFO)
    """

    def __init__(self, max_per_animal: int = 50, max_hard_negatives: int = 200) -> None:
        self.max_per_animal = max_per_animal
        self.max_hard_negatives = max_hard_negatives
        # animal_id → list of BufferEntry
        self._buffer: dict[int, list[BufferEntry]] = defaultdict(list)
        self._hard_negatives: list[HardNegativeEntry] = []
        self._rng = random.Random(42)

    # ── Add / update ─────────────────────────────────────────────────────

    def add(self, entry: BufferEntry) -> None:
        """Add an entry to the buffer, evicting a random old one if full."""
        import datetime
        if not entry.added_at:
            entry.added_at = datetime.datetime.utcnow().isoformat()

        bucket = self._buffer[entry.animal_id]

        # Avoid duplicates by path
        for existing in bucket:
            if existing.image_path == entry.image_path:
                existing.verified = entry.verified
                return

        if len(bucket) >= self.max_per_animal:
            # Reservoir: replace a random existing entry
            idx = self._rng.randint(0, len(bucket) - 1)
            bucket[idx] = entry
        else:
            bucket.append(entry)

    def add_batch(self, entries: list[BufferEntry]) -> None:
        for e in entries:
            self.add(e)

    def add_hard_negative(self, pair) -> None:
        """Add a hard negative pair. Accepts HardNegativeEntry or an object with matching attrs."""
        import datetime
        if isinstance(pair, HardNegativeEntry):
            entry = pair
        else:
            entry = HardNegativeEntry(
                anchor_animal_id=int(pair.anchor_animal_id),
                negative_animal_id=int(pair.negative_animal_id),
                anchor_image_path=pair.anchor_image_path,
                negative_image_path=pair.negative_image_path,
                similarity_score=float(pair.similarity_score),
            )
        if not entry.recorded_at:
            entry.recorded_at = datetime.datetime.utcnow().isoformat()
        self._hard_negatives.append(entry)
        if len(self._hard_negatives) > self.max_hard_negatives:
            self._hard_negatives = self._hard_negatives[-self.max_hard_negatives:]

    def add_hard_negatives(self, pairs) -> None:
        for p in pairs:
            self.add_hard_negative(p)

    def get_hard_negatives(
        self,
        min_similarity: float = 0.0,
    ) -> list[HardNegativeEntry]:
        """Return stored hard negative pairs, optionally filtered by min similarity."""
        if min_similarity > 0.0:
            return [h for h in self._hard_negatives if h.similarity_score >= min_similarity]
        return list(self._hard_negatives)

    # ── Query ─────────────────────────────────────────────────────────────

    @property
    def animal_ids(self) -> list[int]:
        return sorted(k for k, v in self._buffer.items() if v)

    @property
    def total_size(self) -> int:
        return sum(len(v) for v in self._buffer.values())

    def get_animal_entries(self, animal_id: int) -> list[BufferEntry]:
        return list(self._buffer.get(animal_id, []))

    def sample_all(
        self,
        n_per_animal: Optional[int] = None,
        verified_only: bool = True,
    ) -> list[BufferEntry]:
        """Return up to `n_per_animal` entries per animal.

        Parameters
        ----------
        n_per_animal : max entries to return per animal; None = all
        verified_only: if True, only return entries where verified=True
        """
        result: list[BufferEntry] = []
        for aid in self.animal_ids:
            bucket = self._buffer[aid]
            if verified_only:
                bucket = [e for e in bucket if e.verified]
            if n_per_animal is not None and len(bucket) > n_per_animal:
                bucket = self._rng.sample(bucket, n_per_animal)
            result.extend(bucket)
        return result

    def all_image_paths_by_animal(self, verified_only: bool = True) -> dict[int, list[str]]:
        """Return {animal_id: [image_paths]} for all animals in buffer."""
        result: dict[int, list[str]] = {}
        for aid in self.animal_ids:
            entries = self._buffer[aid]
            if verified_only:
                entries = [e for e in entries if e.verified]
            result[aid] = [e.image_path for e in entries]
        return result

    # ── Persist ───────────────────────────────────────────────────────────

    def save(self, path: str | Path) -> None:
        Path(path).parent.mkdir(parents=True, exist_ok=True)
        data: dict = {
            "max_per_animal": self.max_per_animal,
            "max_hard_negatives": self.max_hard_negatives,
            "buffer": {
                str(aid): [e.to_dict() for e in entries]
                for aid, entries in self._buffer.items()
            },
            "hard_negatives": [h.to_dict() for h in self._hard_negatives],
        }
        with open(path, "w") as f:
            json.dump(data, f, indent=2)

    def load(self, path: str | Path) -> "ReplayBuffer":
        if not Path(path).exists():
            return self
        with open(path) as f:
            data = json.load(f)
        self.max_per_animal = data.get("max_per_animal", self.max_per_animal)
        self.max_hard_negatives = data.get("max_hard_negatives", self.max_hard_negatives)
        self._buffer = defaultdict(list)
        for aid_str, entries in data.get("buffer", {}).items():
            aid = int(aid_str)
            self._buffer[aid] = [BufferEntry.from_dict(e) for e in entries]
        self._hard_negatives = [
            HardNegativeEntry.from_dict(h) for h in data.get("hard_negatives", [])
        ]
        return self

    @classmethod
    def from_file(cls, path: str | Path, max_per_animal: int = 50) -> "ReplayBuffer":
        rb = cls(max_per_animal=max_per_animal)
        return rb.load(path)

    def __repr__(self) -> str:
        counts = {str(aid): len(v) for aid, v in self._buffer.items() if v}
        return f"ReplayBuffer(total={self.total_size}, per_animal={counts})"
