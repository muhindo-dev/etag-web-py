"""Generate synthetic evaluation fixtures for animal face recognition.

Creates tests/fixtures/animal_face_eval/
  ├── ground_truth.json        — {animal_id: [image_path, ...]}
  └── <animal_id>/img_<n>.png  — 64×64 PNG with distinctive colour gradient

Run once to (re)generate:
    python tests/fixtures/generate_eval_fixtures.py

The eval set is intentionally synthetic and frozen — never used for training.
Real projects should replace these with genuine held-out cattle photos.
"""
from __future__ import annotations

import json
import math
import struct
import zlib
from pathlib import Path

# 10 synthetic animals, 5 images each = 50 total eval images
N_ANIMALS = 10
N_IMAGES_PER_ANIMAL = 5
IMG_SIZE = 64

FIXTURES_DIR = Path(__file__).parent / "animal_face_eval"
FIXTURES_DIR.mkdir(parents=True, exist_ok=True)


def _hue_to_rgb(h: float, s: float = 0.9, v: float = 0.85) -> tuple[int, int, int]:
    """Convert HSV to RGB, return (r, g, b) in 0–255."""
    h_i = int(h * 6) % 6
    f = h * 6 - int(h * 6)
    p, q, t = v * (1 - s), v * (1 - s * f), v * (1 - s * (1 - f))
    r, g, b = [
        (v, t, p), (q, v, p), (p, v, t),
        (p, q, v), (t, p, v), (v, p, q),
    ][h_i]
    return (int(r * 255), int(g * 255), int(b * 255))


def _make_gradient_png(
    w: int, h: int, color1: tuple, color2: tuple, angle_deg: float = 0.0
) -> bytes:
    """Create a PNG with a linear gradient between two colours."""
    angle = math.radians(angle_deg)
    cos_a, sin_a = math.cos(angle), math.sin(angle)

    def _chunk(name: bytes, data: bytes) -> bytes:
        c = struct.pack(">I", len(data)) + name + data
        return c + struct.pack(">I", zlib.crc32(name + data) & 0xFFFFFFFF)

    rows = []
    for y in range(h):
        row = bytearray(b"\x00")  # filter byte
        for x in range(w):
            # Normalise position to [-1, 1] along the gradient axis
            nx = (x / w - 0.5) * 2
            ny = (y / h - 0.5) * 2
            t = (nx * cos_a + ny * sin_a + 1) / 2  # clamp to [0, 1]
            t = max(0.0, min(1.0, t))
            r = int(color1[0] * (1 - t) + color2[0] * t)
            g = int(color1[1] * (1 - t) + color2[1] * t)
            b = int(color1[2] * (1 - t) + color2[2] * t)
            row += bytes([r, g, b])
        rows.append(bytes(row))

    raw = b"".join(rows)
    return (
        b"\x89PNG\r\n\x1a\n"
        + _chunk(b"IHDR", struct.pack(">IIBBBBB", w, h, 8, 2, 0, 0, 0))
        + _chunk(b"IDAT", zlib.compress(raw))
        + _chunk(b"IEND", b"")
    )


def generate() -> None:
    ground_truth: dict[int, list[str]] = {}

    for a_idx in range(N_ANIMALS):
        animal_id = a_idx + 1
        # Each animal gets a unique hue; slight hue shift per image for intra-class variation
        base_hue = a_idx / N_ANIMALS
        animal_dir = FIXTURES_DIR / str(animal_id)
        animal_dir.mkdir(exist_ok=True)
        paths = []

        for i in range(N_IMAGES_PER_ANIMAL):
            hue1 = (base_hue + i * 0.015) % 1.0
            hue2 = (base_hue + 0.08 + i * 0.01) % 1.0
            angle = 30 + i * 20  # vary gradient angle per image
            c1 = _hue_to_rgb(hue1)
            c2 = _hue_to_rgb(hue2)
            png_bytes = _make_gradient_png(IMG_SIZE, IMG_SIZE, c1, c2, angle)
            img_path = animal_dir / f"img_{i}.png"
            img_path.write_bytes(png_bytes)
            paths.append(str(img_path))

        ground_truth[animal_id] = paths

    gt_path = FIXTURES_DIR / "ground_truth.json"
    gt_path.write_text(json.dumps(ground_truth, indent=2))
    print(f"Generated {N_ANIMALS} animals × {N_IMAGES_PER_ANIMAL} images")
    print(f"Ground truth: {gt_path}")


if __name__ == "__main__":
    generate()
