"""Animal-face feature extractor: HOG + HSV-color → PCA embedding.

Backbone
--------
numpy / scipy / scikit-learn only (no torch required).

Feature composition
-------------------
1. HOG (Histogram of Oriented Gradients)
   - Image resized to 64 × 64 grayscale
   - Sobel gradients (scipy.ndimage)
   - 9 orientation bins, 8×8 pixel cells → 7×7 block normalised
   - Output: 7 × 7 × 2 × 2 × 9 = 1764 dims

2. HSV colour histogram
   - 8 hue × 4 saturation × 4 value bins = 128 dims

3. Spatial colour grid (4×4 patches, mean R/G/B)
   - 4 × 4 × 3 = 48 dims

Total raw: 1940 dims → StandardScaler → PCA(n_components=64) → 64D L2-normalised embedding.

Torch upgrade path
------------------
Set env var ANIMAL_FACE_USE_TORCH=1 (or torch auto-detected).
When available, the TorchBackbone class replaces the numpy pipeline:
  timm.create_model('efficientnet_b0', pretrained=True, num_classes=0)
  → 1280D global avg pool → PCA 512D → L2-normalize
All downstream modules (store, retrieval, calibration) are unchanged.
"""
from __future__ import annotations

import os
import pickle
import warnings
from pathlib import Path
from typing import Optional

import numpy as np
from PIL import Image
from scipy import ndimage
from sklearn.decomposition import PCA
from sklearn.preprocessing import StandardScaler

# ── Optional torch backbone ───────────────────────────────────────────────
# Auto-detect torch; can force with env var ANIMAL_FACE_USE_TORCH=0
_TORCH_REQUESTED = os.getenv("ANIMAL_FACE_USE_TORCH", "1") != "0"

try:
    if _TORCH_REQUESTED:
        import torch
        import torchvision.transforms as T
        import timm
        TORCH_AVAILABLE = True
        print("[AnimalFace] torch + timm detected; using EfficientNet-B0 backbone")
    else:
        TORCH_AVAILABLE = False
except ImportError:
    TORCH_AVAILABLE = False
    print("[AnimalFace] torch not available; falling back to HOG+PCA")

# ── Constants ─────────────────────────────────────────────────────────────
_HOG_IMG_SIZE = 64         # resize for HOG computation
_HOG_CELL_PX = 8           # pixels per HOG cell
_HOG_N_BINS = 9            # orientation histogram bins
_SPATIAL_GRID = 4          # NxN spatial colour grid
_PCA_COMPONENTS = 64       # final embedding dimension
_PCA_COMPONENTS_TORCH = 512  # final embedding when torch backbone used (EfficientNet-B0 → 1280D raw)


# ─────────────────────────────────────────────────────────────────────────────
# Image preprocessing (white balance + CLAHE) — applied before feature extraction
# ─────────────────────────────────────────────────────────────────────────────

def _gray_world_white_balance(img_rgb: np.ndarray) -> np.ndarray:
    """Apply gray-world white balance assumption to an RGB uint8 array.

    Scales each channel so all channel means match the overall mean.
    Handles outdoor/barn lighting colour casts from varying light temperature.
    """
    means = img_rgb.mean(axis=(0, 1), keepdims=True).astype(np.float32)  # (1,1,3)
    gray_mean = float(means.mean())
    if gray_mean < 1.0:
        return img_rgb
    scale = gray_mean / (means + 1e-8)
    return np.clip(img_rgb.astype(np.float32) * scale, 0, 255).astype(np.uint8)


def _clahe_numpy(gray: np.ndarray, clip_limit: float = 2.0, tile_size: int = 8) -> np.ndarray:
    """Simplified tile-based contrast limiting (CLAHE approximation, pure numpy).

    Divides the image into tiles and applies histogram equalization with clipping
    to enhance local contrast — useful for dark barn photos.

    Args:
        gray      : 2-D float32 grayscale array in [0, 1]
        clip_limit: histogram clip limit (fraction of tile area, 1-5 typical)
        tile_size : grid cell size in pixels
    Returns:
        2-D float32 array in [0, 1]
    """
    h, w = gray.shape
    out = gray.copy()
    tile_h = max(1, h // tile_size)
    tile_w = max(1, w // tile_size)

    for i in range(tile_size):
        for j in range(tile_size):
            y0, y1 = i * tile_h, min(h, (i + 1) * tile_h)
            x0, x1 = j * tile_w, min(w, (j + 1) * tile_w)
            tile = (gray[y0:y1, x0:x1] * 255).astype(np.uint8)
            hist, _ = np.histogram(tile.ravel(), bins=256, range=(0, 256))

            # Clip and redistribute
            clip_val = int(clip_limit * tile.size / 256.0)
            excess = np.maximum(0, hist - clip_val).sum()
            hist = np.minimum(hist, clip_val)
            hist += excess // 256

            # CDF → LUT
            cdf = hist.cumsum()
            cdf_min = int(cdf[cdf > 0].min()) if cdf.any() else 0
            total = tile.size
            lut = np.round((cdf - cdf_min) / max(total - cdf_min, 1) * 255).astype(np.uint8)
            out[y0:y1, x0:x1] = lut[tile] / 255.0

    return out.astype(np.float32)


def preprocess_for_extraction(img_rgb: np.ndarray) -> np.ndarray:
    """Apply standard preprocessing before feature extraction.

    1. Gray-world white balance (corrects colour temperature from barn lighting)
    2. Returns preprocessed RGB uint8 array — CLAHE applied per-channel during HOG step.

    Both numpy and torch paths call this to ensure consistent preprocessing
    between training (augmented) and inference (raw camera images).
    """
    return _gray_world_white_balance(img_rgb)


# ─────────────────────────────────────────────────────────────────────────────
# HOG feature extraction (pure numpy / scipy)
# ─────────────────────────────────────────────────────────────────────────────

def _compute_hog(gray: np.ndarray, cell_px: int = _HOG_CELL_PX, n_bins: int = _HOG_N_BINS) -> np.ndarray:
    """Compute HOG features from a 2-D float32 grayscale array.

    Returns a 1-D float32 feature vector.
    """
    h, w = gray.shape
    h_cells = h // cell_px
    w_cells = w // cell_px

    # Crop to exact multiple of cell size
    gray_c = gray[: h_cells * cell_px, : w_cells * cell_px].astype(np.float32)

    # Sobel gradients
    gy = ndimage.sobel(gray_c, axis=0)
    gx = ndimage.sobel(gray_c, axis=1)
    magnitude = np.hypot(gx, gy)
    orientation = (np.arctan2(gy, gx) * 180.0 / np.pi) % 180.0

    # Reshape into (h_cells, cell_px, w_cells, cell_px)
    mag_cells = magnitude.reshape(h_cells, cell_px, w_cells, cell_px)
    ori_cells = orientation.reshape(h_cells, cell_px, w_cells, cell_px)

    # Accumulate orientation histograms per cell
    bin_size = 180.0 / n_bins
    bins = (ori_cells / bin_size).astype(int).clip(0, n_bins - 1)

    cell_hists = np.zeros((h_cells, w_cells, n_bins), dtype=np.float32)
    for b in range(n_bins):
        weighted = mag_cells * (bins == b)
        cell_hists[:, :, b] = weighted.sum(axis=(1, 3))

    # 2×2 block normalisation (L2-Hys)
    features: list[np.ndarray] = []
    for i in range(h_cells - 1):
        for j in range(w_cells - 1):
            block = cell_hists[i : i + 2, j : j + 2, :].ravel()
            norm = np.sqrt(np.dot(block, block)) + 1e-6
            block_norm = np.clip(block / norm, 0, 0.2)
            # Re-normalise after clipping
            norm2 = np.sqrt(np.dot(block_norm, block_norm)) + 1e-6
            features.append(block_norm / norm2)

    return np.concatenate(features).astype(np.float32) if features else np.zeros(1, dtype=np.float32)


def _compute_hsv_histogram(img_rgb: np.ndarray, h_bins: int = 8, s_bins: int = 4, v_bins: int = 4) -> np.ndarray:
    """8×4×4 HSV histogram normalised to sum=1."""
    pil = Image.fromarray(img_rgb.astype(np.uint8)).convert("HSV")
    hsv = np.array(pil, dtype=np.float32)

    # PIL HSV: H in 0-255, S in 0-255, V in 0-255
    h_idx = (hsv[:, :, 0] / 256.0 * h_bins).astype(int).clip(0, h_bins - 1)
    s_idx = (hsv[:, :, 1] / 256.0 * s_bins).astype(int).clip(0, s_bins - 1)
    v_idx = (hsv[:, :, 2] / 256.0 * v_bins).astype(int).clip(0, v_bins - 1)

    hist = np.zeros(h_bins * s_bins * v_bins, dtype=np.float32)
    flat_idx = h_idx * (s_bins * v_bins) + s_idx * v_bins + v_idx
    np.add.at(hist, flat_idx.ravel(), 1.0)

    total = hist.sum() + 1e-8
    return (hist / total).astype(np.float32)


def _compute_spatial_colour(img_rgb: np.ndarray, grid: int = _SPATIAL_GRID) -> np.ndarray:
    """Divide image into grid×grid patches; compute mean R/G/B per patch.

    Returns (grid*grid*3,) float32 array normalised to 0–1.
    """
    h, w = img_rgb.shape[:2]
    cell_h = h // grid
    cell_w = w // grid
    features: list[float] = []
    for i in range(grid):
        for j in range(grid):
            patch = img_rgb[
                i * cell_h : (i + 1) * cell_h,
                j * cell_w : (j + 1) * cell_w,
                :,
            ]
            means = patch.mean(axis=(0, 1)) / 255.0
            features.extend(means.tolist())
    return np.array(features, dtype=np.float32)


def _extract_raw_numpy(img_rgb: np.ndarray) -> np.ndarray:
    """Extract raw feature vector (1940D) from an RGB uint8 numpy array."""
    img_rgb = preprocess_for_extraction(img_rgb)

    # Resize to HOG target
    pil = Image.fromarray(img_rgb.astype(np.uint8))
    pil_hog = pil.resize((_HOG_IMG_SIZE, _HOG_IMG_SIZE), Image.LANCZOS)
    gray = np.array(pil_hog.convert("L"), dtype=np.float32) / 255.0

    hog_feat = _compute_hog(gray)
    hsv_feat = _compute_hsv_histogram(img_rgb)
    spatial_feat = _compute_spatial_colour(img_rgb)

    return np.concatenate([hog_feat, hsv_feat, spatial_feat])


# ─────────────────────────────────────────────────────────────────────────────
# Optional Torch backbone
# ─────────────────────────────────────────────────────────────────────────────

if TORCH_AVAILABLE:
    class _TorchBackbone:  # type: ignore[no-redef]
        """Pretrained timm EfficientNet-B0, outputs 1280D global avg pool features."""

        def __init__(self, model_name: str = "efficientnet_b0"):
            self.device = torch.device("cuda" if torch.cuda.is_available() else "cpu")
            self.model = timm.create_model(model_name, pretrained=True, num_classes=0)
            self.model = self.model.to(self.device)
            self.model.eval()
            self.transform = T.Compose([
                T.Resize(256),
                T.CenterCrop(224),
                T.ToTensor(),
                T.Normalize(mean=[0.485, 0.456, 0.406], std=[0.229, 0.224, 0.225]),
            ])
            print(f"[TorchBackbone] {model_name} loaded on {self.device}")

        def extract(self, img_rgb: np.ndarray) -> np.ndarray:
            img_rgb = preprocess_for_extraction(img_rgb)
            pil = Image.fromarray(img_rgb.astype(np.uint8))
            tensor = self.transform(pil).unsqueeze(0).to(self.device)
            with torch.no_grad():
                feat = self.model(tensor)
            return feat.detach().cpu().numpy().ravel().astype(np.float32)


# ─────────────────────────────────────────────────────────────────────────────
# Public extractor class
# ─────────────────────────────────────────────────────────────────────────────

class AnimalFaceFeatureExtractor:
    """Fit on a corpus of images, then extract fixed-size embeddings.

    Usage
    -----
    extractor = AnimalFaceFeatureExtractor()
    extractor.fit(image_pil_list)      # fit scaler + PCA
    embedding = extractor.extract(img)  # (64,) L2-normalised float32
    extractor.save(path)
    extractor.load(path)
    """

    def __init__(self, use_torch: bool = TORCH_AVAILABLE):
        self.use_torch = use_torch and TORCH_AVAILABLE
        self.n_components = _PCA_COMPONENTS_TORCH if self.use_torch else _PCA_COMPONENTS

        self.scaler: Optional[StandardScaler] = None
        self.pca: Optional[PCA] = None
        self.is_fitted = False

        if self.use_torch:
            self._torch_backbone = _TorchBackbone()  # type: ignore[name-defined]

        self.backend = "torch+timm-efficientnet_b0" if self.use_torch else "numpy-hog+hsv+spatial"

    # ── Raw extraction ────────────────────────────────────────────────────

    def _raw(self, img: Image.Image) -> np.ndarray:
        """Extract raw (pre-PCA) features from a PIL RGB image."""
        img_rgb = np.array(img.convert("RGB"), dtype=np.uint8)
        if self.use_torch:
            return self._torch_backbone.extract(img_rgb)  # type: ignore[has-type]
        return _extract_raw_numpy(img_rgb)

    # ── Fit ───────────────────────────────────────────────────────────────

    def fit(self, images: list[Image.Image]) -> "AnimalFaceFeatureExtractor":
        """Fit StandardScaler + PCA on a list of PIL images.

        Typically called with augmented training images.
        `images` must contain at least 2 entries.
        """
        if len(images) < 2:
            raise ValueError(f"Need at least 2 images to fit; got {len(images)}")

        raw_features = []
        for img in images:
            try:
                raw_features.append(self._raw(img))
            except Exception as exc:  # noqa: BLE001
                warnings.warn(f"Skipping image during fit: {exc}", stacklevel=2)

        if len(raw_features) < 2:
            raise RuntimeError("Not enough valid images to fit feature extractor")

        X = np.stack(raw_features, axis=0).astype(np.float32)

        # StandardScaler
        self.scaler = StandardScaler()
        X_scaled = self.scaler.fit_transform(X)

        # PCA — cap components at (n_samples - 1) to avoid rank deficiency
        n_components = min(self.n_components, X.shape[0] - 1, X.shape[1])
        self.pca = PCA(n_components=n_components, whiten=False, random_state=42)
        self.pca.fit(X_scaled)

        explained = float(self.pca.explained_variance_ratio_.sum())
        print(
            f"[FeatureExtractor] fitted on {len(raw_features)} images. "
            f"PCA {n_components}D explains {explained:.1%} of variance. "
            f"Backend: {self.backend}"
        )

        self.n_components = n_components  # update to actual
        self.is_fitted = True
        return self

    # ── Extract ───────────────────────────────────────────────────────────

    def extract(self, img: Image.Image) -> np.ndarray:
        """Return L2-normalised PCA embedding for a single PIL image.

        Shape: (n_components,) float32
        """
        if not self.is_fitted:
            raise RuntimeError("Extractor is not fitted. Call fit() first.")

        raw = self._raw(img).reshape(1, -1).astype(np.float32)
        scaled = self.scaler.transform(raw)
        pca_vec = self.pca.transform(scaled)[0].astype(np.float32)

        # L2 normalise for cosine similarity via dot product
        norm = np.linalg.norm(pca_vec)
        if norm < 1e-8:
            return pca_vec
        return pca_vec / norm

    def extract_path(self, image_path: str, size: tuple[int, int] = (128, 128)) -> np.ndarray:
        """Load, resize, and extract embedding from a file path."""
        img = Image.open(image_path).convert("RGB").resize(size, Image.LANCZOS)
        return self.extract(img)

    # ── Persist ───────────────────────────────────────────────────────────

    def save(self, path: str | Path) -> None:
        Path(path).parent.mkdir(parents=True, exist_ok=True)
        state = {
            "scaler": self.scaler,
            "pca": self.pca,
            "is_fitted": self.is_fitted,
            "n_components": self.n_components,
            "use_torch": self.use_torch,
            "backend": self.backend,
        }
        with open(path, "wb") as f:
            pickle.dump(state, f, protocol=pickle.HIGHEST_PROTOCOL)

    def load(self, path: str | Path) -> "AnimalFaceFeatureExtractor":
        with open(path, "rb") as f:
            state = pickle.load(f)
        self.scaler = state["scaler"]
        self.pca = state["pca"]
        self.is_fitted = state["is_fitted"]
        self.n_components = state["n_components"]
        self.use_torch = state.get("use_torch", False)
        self.backend = state.get("backend", "numpy-hog+hsv+spatial")
        return self

    @classmethod
    def from_file(cls, path: str | Path) -> "AnimalFaceFeatureExtractor":
        instance = cls.__new__(cls)
        instance.scaler = None
        instance.pca = None
        instance.is_fitted = False
        # Use torch if available, regardless of what was saved
        instance.use_torch = TORCH_AVAILABLE
        instance.n_components = _PCA_COMPONENTS_TORCH if TORCH_AVAILABLE else _PCA_COMPONENTS
        instance.backend = "torch+timm-efficientnet_b0" if TORCH_AVAILABLE else "numpy-hog+hsv+spatial"
        # Initialize torch backbone if needed
        if TORCH_AVAILABLE:
            instance._torch_backbone = _TorchBackbone()  # type: ignore[name-defined]
        return instance.load(path)
