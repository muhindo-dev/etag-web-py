"""Quality gate for animal-face training and prediction images.

Checks performed
----------------
1. Minimum resolution (face must be large enough to contain identity signal).
2. Blur / sharpness (Laplacian variance — blurry faces degrade embeddings).
3. Brightness (too dark or overexposed — lighting check).
4. Aspect ratio (extreme crops are unlikely to be face crops).
5. Channel count (must be convertible to RGB).

Returns a QualityResult dataclass so callers can log issues per-image
without raising exceptions.

Torch upgrade note
------------------
When a real face-detector (SCRFD / YOLO) is integrated, this module
gains an additional `face_confidence` field from detector output.
"""
from __future__ import annotations

import io
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import numpy as np
from PIL import Image
from scipy import ndimage

# ── Thresholds (tunable via environment or config) ─────────────────────────
MIN_SIDE_PX: int = 48        # Both width AND height must exceed this
BLUR_THRESHOLD: float = 30.0  # Laplacian variance; below = too blurry (lowered for field photos)
BRIGHT_MIN: float = 10.0     # Mean pixel brightness (0–255)
BRIGHT_MAX: float = 248.0    # Mean pixel brightness (0–255)
ASPECT_MAX: float = 6.0      # max(w/h, h/w) must be below this


@dataclass
class QualityResult:
    passed: bool
    score: float                     # 0–1; 1 = perfect quality
    issues: list[str] = field(default_factory=list)
    details: dict[str, Any] = field(default_factory=dict)

    def __str__(self) -> str:
        status = "PASS" if self.passed else "FAIL"
        issues = "; ".join(self.issues) if self.issues else "none"
        return f"QualityGate[{status}] score={self.score:.3f} issues=[{issues}]"


def check_image_quality(
    image_source: str | Path | bytes,
    min_side: int = MIN_SIDE_PX,
    blur_threshold: float = BLUR_THRESHOLD,
    bright_min: float = BRIGHT_MIN,
    bright_max: float = BRIGHT_MAX,
    aspect_max: float = ASPECT_MAX,
) -> QualityResult:
    """Run all quality checks against a single image.

    Parameters
    ----------
    image_source : file path, URL string, or raw bytes.
    """
    issues: list[str] = []
    details: dict[str, Any] = {}

    # ── Load image ─────────────────────────────────────────────────────────
    try:
        if isinstance(image_source, (str, Path)):
            img = Image.open(str(image_source))
        else:
            img = Image.open(io.BytesIO(image_source))
        img = img.convert("RGB")
    except Exception as exc:
        return QualityResult(
            passed=False,
            score=0.0,
            issues=[f"Cannot open image: {exc}"],
            details={"load_error": str(exc)},
        )

    width, height = img.size
    details["width"] = width
    details["height"] = height

    # ── Check 1: minimum resolution ────────────────────────────────────────
    size_score = 1.0
    if width < min_side or height < min_side:
        short_side = min(width, height)
        size_score = short_side / min_side
        issues.append(f"Resolution too small ({width}×{height}; min {min_side}px)")

    # ── Check 2: aspect ratio ─────────────────────────────────────────────
    aspect = max(width, height) / (min(width, height) + 1e-6)
    details["aspect_ratio"] = round(aspect, 3)
    aspect_score = 1.0
    if aspect > aspect_max:
        aspect_score = aspect_max / aspect
        issues.append(f"Extreme aspect ratio ({aspect:.2f}; max {aspect_max})")

    # ── Check 3: sharpness / blur ─────────────────────────────────────────
    gray = np.array(img.convert("L"), dtype=np.float32)
    laplacian = ndimage.laplace(gray)
    blur_score_raw = float(laplacian.var())
    details["laplacian_variance"] = round(blur_score_raw, 2)
    blur_score_norm = min(1.0, blur_score_raw / (blur_threshold * 3))
    if blur_score_raw < blur_threshold:
        issues.append(
            f"Image too blurry (Laplacian var={blur_score_raw:.1f}; min {blur_threshold})"
        )

    # ── Check 4: brightness ───────────────────────────────────────────────
    gray_arr = np.array(img.convert("L"), dtype=np.float32)
    mean_brightness = float(gray_arr.mean())
    details["mean_brightness"] = round(mean_brightness, 2)
    brightness_score = 1.0
    if mean_brightness < bright_min:
        brightness_score = mean_brightness / bright_min
        issues.append(f"Image too dark (brightness={mean_brightness:.1f}; min {bright_min})")
    elif mean_brightness > bright_max:
        brightness_score = (255.0 - mean_brightness) / (255.0 - bright_max)
        issues.append(
            f"Image overexposed (brightness={mean_brightness:.1f}; max {bright_max})"
        )

    # ── Aggregate score ───────────────────────────────────────────────────
    # Geometric mean of sub-scores gives a single 0–1 quality value.
    sub_scores = [size_score, aspect_score, blur_score_norm, brightness_score]
    aggregate = float(np.prod(sub_scores) ** (1.0 / len(sub_scores)))
    aggregate = max(0.0, min(1.0, aggregate))
    details["sub_scores"] = {
        "size": round(size_score, 3),
        "aspect": round(aspect_score, 3),
        "blur": round(blur_score_norm, 3),
        "brightness": round(brightness_score, 3),
    }

    passed = len(issues) == 0

    return QualityResult(
        passed=passed,
        score=aggregate,
        issues=issues,
        details=details,
    )


def filter_images(
    image_paths: list[str | Path],
    min_side: int = MIN_SIDE_PX,
    blur_threshold: float = BLUR_THRESHOLD,
) -> tuple[list[str], list[dict]]:
    """Filter a list of image paths through the quality gate.

    Returns
    -------
    passing_paths  : paths that passed all checks
    quality_report : one dict per input image (path, passed, score, issues)
    """
    passing: list[str] = []
    report: list[dict] = []

    for p in image_paths:
        result = check_image_quality(p, min_side=min_side, blur_threshold=blur_threshold)
        report.append(
            {
                "path": str(p),
                "passed": result.passed,
                "score": result.score,
                "issues": result.issues,
                "details": result.details,
            }
        )
        if result.passed:
            passing.append(str(p))

    return passing, report
