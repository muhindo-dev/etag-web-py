"""Data augmentation for animal-face training images.

Primary: Albumentations (realistic barn conditions — blur, brightness, occlusion, noise).
Fallback: PIL + numpy transforms when albumentations is not available.

Rationale
---------
With ~3–6 images per animal, augmentation is essential to:
  - increase effective dataset size for PCA fitting
  - make embeddings robust to natural variation (lighting, angle, blur)

Albumentations pipeline (barn-condition aware)
----------------------------------------------
- HorizontalFlip                       — lateral symmetry
- RandomBrightnessContrast             — lighting shifts (day/night, indoor/outdoor)
- HueSaturationValue                   — colour cast from artificial lighting
- GaussianBlur / MotionBlur            — camera motion, out-of-focus shots
- GaussNoise                           — sensor noise at night
- RandomRotate90 / Rotate              — head tilt variation
- CoarseDropout (occlusion)            — mud, ear tags, partial occlusion
- RandomCrop + resize                  — varying camera distance
- CLAHE                                — contrast-limited adaptive hist EQ for dark barns
- ImageCompression                     — JPEG artefacts from farm cameras
"""
from __future__ import annotations

import math
import random
from typing import Callable

import numpy as np
from PIL import Image, ImageEnhance, ImageFilter

try:
    import albumentations as A
    _ALBU_AVAILABLE = True
except ImportError:
    _ALBU_AVAILABLE = False

# ── Configurable defaults ─────────────────────────────────────────────────
DEFAULT_N_AUGMENTS = 15      # augmented copies per original image (increased from 8 for richer dataset)
TARGET_SIZE = (128, 128)     # resize target before feature extraction


# ─────────────────────────────────────────────────────────────────────────────
# Albumentations pipeline (preferred — barn-realistic conditions)
# ─────────────────────────────────────────────────────────────────────────────

def _build_albu_pipeline(img_size: tuple[int, int] = (128, 128)) -> "A.Compose":
    """Build Albumentations pipeline tuned for barn/farm conditions."""
    h, w = img_size[1], img_size[0]
    return A.Compose([
        A.HorizontalFlip(p=0.5),
        A.RandomBrightnessContrast(
            brightness_limit=0.35, contrast_limit=0.35, p=0.8
        ),
        A.HueSaturationValue(
            hue_shift_limit=15, sat_shift_limit=30, val_shift_limit=25, p=0.6
        ),
        A.OneOf([
            A.GaussianBlur(blur_limit=(3, 7), p=1.0),
            A.MotionBlur(blur_limit=(3, 9), p=1.0),
        ], p=0.4),
        A.GaussNoise(std_range=(5.0 / 255, 20.0 / 255), p=0.4),
        A.Rotate(limit=15, border_mode=0, p=0.6),
        A.RandomScale(scale_limit=0.15, p=0.5),
        A.CoarseDropout(
            num_holes_range=(1, 3),
            hole_height_range=(h // 8, h // 4),
            hole_width_range=(w // 8, w // 4),
            fill=128,
            p=0.3,
        ),
        A.CLAHE(clip_limit=3.0, tile_grid_size=(4, 4), p=0.3),
        A.ImageCompression(quality_range=(60, 95), p=0.3),
        A.Resize(height=h, width=w, p=1.0),
    ])


def augment_with_albumentations(
    img: Image.Image,
    seed: int | None = None,
    pipeline: "A.Compose | None" = None,
) -> Image.Image:
    """Augment a single PIL image using Albumentations pipeline."""
    if pipeline is None:
        pipeline = _build_albu_pipeline()
    arr = np.array(img.convert("RGB"), dtype=np.uint8)
    if seed is not None:
        result = pipeline(image=arr, seed=seed)
    else:
        result = pipeline(image=arr)
    return Image.fromarray(result["image"])



def _random_flip(img: Image.Image, rng: random.Random) -> Image.Image:
    if rng.random() < 0.5:
        return img.transpose(Image.FLIP_LEFT_RIGHT)
    return img


def _random_brightness(img: Image.Image, rng: random.Random) -> Image.Image:
    factor = rng.uniform(0.70, 1.30)
    return ImageEnhance.Brightness(img).enhance(factor)


def _random_contrast(img: Image.Image, rng: random.Random) -> Image.Image:
    factor = rng.uniform(0.75, 1.25)
    return ImageEnhance.Contrast(img).enhance(factor)


def _random_saturation(img: Image.Image, rng: random.Random) -> Image.Image:
    factor = rng.uniform(0.70, 1.30)
    return ImageEnhance.Color(img).enhance(factor)


def _random_blur(img: Image.Image, rng: random.Random) -> Image.Image:
    if rng.random() < 0.4:
        radius = rng.uniform(0.3, 1.2)
        return img.filter(ImageFilter.GaussianBlur(radius=radius))
    return img


def _random_rotation(img: Image.Image, rng: random.Random) -> Image.Image:
    if rng.random() < 0.6:
        angle = rng.uniform(-15.0, 15.0)
        return img.rotate(angle, expand=False, fillcolor=(128, 128, 128))
    return img


def _random_crop_resize(img: Image.Image, rng: random.Random) -> Image.Image:
    """Random crop 85–100% of the image, then resize back."""
    if rng.random() < 0.6:
        w, h = img.size
        scale = rng.uniform(0.85, 1.0)
        new_w = int(w * scale)
        new_h = int(h * scale)
        left = rng.randint(0, w - new_w)
        top = rng.randint(0, h - new_h)
        img = img.crop((left, top, left + new_w, top + new_h))
        img = img.resize((w, h), Image.BILINEAR)
    return img


def _random_noise(img: Image.Image, rng: random.Random) -> Image.Image:
    """Add Gaussian noise (σ ≈ 5–15 pixel values)."""
    if rng.random() < 0.4:
        arr = np.array(img, dtype=np.float32)
        sigma = rng.uniform(5.0, 15.0)
        noise = np.random.RandomState(rng.randint(0, 2**31)).randn(*arr.shape) * sigma
        arr = np.clip(arr + noise, 0, 255).astype(np.uint8)
        return Image.fromarray(arr)
    return img


def _random_occlusion(img: Image.Image, rng: random.Random) -> Image.Image:
    """Random rectangular patch filled with mean color (simulates partial occlusion)."""
    if rng.random() < 0.3:
        arr = np.array(img, dtype=np.uint8)
        h, w = arr.shape[:2]
        patch_h = rng.randint(h // 6, h // 3)
        patch_w = rng.randint(w // 6, w // 3)
        top = rng.randint(0, h - patch_h)
        left = rng.randint(0, w - patch_w)
        fill = arr.mean(axis=(0, 1)).astype(np.uint8)
        arr[top:top + patch_h, left:left + patch_w] = fill
        return Image.fromarray(arr)
    return img


# ── Ordered list of all transforms ───────────────────────────────────────
_ALL_TRANSFORMS: list[Callable[[Image.Image, random.Random], Image.Image]] = [
    _random_flip,
    _random_brightness,
    _random_contrast,
    _random_saturation,
    _random_blur,
    _random_rotation,
    _random_crop_resize,
    _random_noise,
    _random_occlusion,
]


def augment_image(
    img: Image.Image,
    seed: int | None = None,
    n_transforms: int | None = None,
) -> Image.Image:
    """Apply augmentation to a single PIL image.

    Uses Albumentations when available (barn-realistic transforms).
    Falls back to PIL transforms if Albumentations is not installed.

    Parameters
    ----------
    img          : source PIL image (already RGB)
    seed         : random seed for reproducibility
    n_transforms : only used in PIL fallback mode (subset selection)
    """
    if _ALBU_AVAILABLE:
        return augment_with_albumentations(img, seed=seed)
    # PIL fallback
    rng = random.Random(seed)
    transforms = _ALL_TRANSFORMS if n_transforms is None else rng.sample(
        _ALL_TRANSFORMS, min(n_transforms, len(_ALL_TRANSFORMS))
    )
    result = img.copy()
    for t in transforms:
        result = t(result, rng)
    return result


def load_and_resize(image_path: str, size: tuple[int, int] = TARGET_SIZE) -> Image.Image:
    """Load an image from disk and resize to target size, RGB."""
    img = Image.open(image_path).convert("RGB")
    img = img.resize(size, Image.LANCZOS)
    return img


def augment_image_path(
    image_path: str,
    n_augments: int = DEFAULT_N_AUGMENTS,
    size: tuple[int, int] = TARGET_SIZE,
    include_original: bool = True,
) -> list[Image.Image]:
    """Load an image, optionally include original, then produce `n_augments` copies.

    Returns a list of PIL images (all resized to `size`).
    """
    img = load_and_resize(image_path, size)
    results: list[Image.Image] = []

    if include_original:
        results.append(img)

    for i in range(n_augments):
        augmented = augment_image(img, seed=i * 997 + hash(image_path) % 10_000)
        results.append(augmented)

    return results


def augment_dataset(
    image_paths: list[str],
    n_augments: int = DEFAULT_N_AUGMENTS,
    size: tuple[int, int] = TARGET_SIZE,
    include_original: bool = True,
) -> tuple[list[Image.Image], list[str]]:
    """Augment a list of image paths.

    Returns
    -------
    images      : flat list of all PIL images (original + augmented)
    source_paths: parallel list indicating which original path each image came from
    """
    images: list[Image.Image] = []
    source_paths: list[str] = []

    for path in image_paths:
        batch = augment_image_path(
            path,
            n_augments=n_augments,
            size=size,
            include_original=include_original,
        )
        images.extend(batch)
        source_paths.extend([path] * len(batch))

    return images, source_paths
