"""YOLOv8 face detector for animal face detection.

Downloads pretrained YOLOv8s model (small variant) on first use.
For animal face detection, we use a general face detection model as a
baseline; fine-tuning on animal-specific faces would improve accuracy further.

This module is flexible — YOLO can be easily replaced with SCRFD, MTCNN,
or other detectors by changing the backbone class.
"""
from __future__ import annotations

import warnings
from pathlib import Path
from typing import Optional

import numpy as np
from PIL import Image

try:
    from ultralytics import YOLO
    ULTRALYTICS_AVAILABLE = True
except ImportError:
    ULTRALYTICS_AVAILABLE = False


_FALLBACK_CONF_THRESHOLD = 0.4  # if max detection confidence is below this, use full image


class YOLOv8FaceDetector:
    """YOLOv8-small face detector.

    Detects faces in images and returns cropped face images.
    Uses pretrained YOLOv8s on COCO (general detector; works reasonably
    for animal faces due to similar face geometry to humans).

    When no detection passes `_FALLBACK_CONF_THRESHOLD`, the full image is
    returned as a single crop so downstream extraction never silently fails.
    """

    def __init__(self, model_size: str = "s", conf_threshold: float = 0.5):
        """
        Parameters
        ----------
        model_size   : 'n' (nano), 's' (small), 'm' (medium), 'l' (large), 'x' (xlarge)
        conf_threshold : confidence threshold for detections (0–1)
        """
        if not ULTRALYTICS_AVAILABLE:
            raise ImportError(
                "ultralytics not installed. "
                "Run: pip install ultralytics"
            )

        model_name = f"yolov8{model_size}.pt"
        print(f"[YOLOv8] Loading {model_name} (will auto-download on first use)...")
        self.model = YOLO(model_name)
        self.conf_threshold = conf_threshold
        self.model_size = model_size

    def detect_faces(
        self,
        image: Image.Image | np.ndarray | str,
        min_face_side: int = 32,
    ) -> tuple[list[Image.Image], list[dict]]:
        """Detect and crop faces from an image.

        Parameters
        ----------
        image           : PIL Image, numpy array, or file path
        min_face_side   : minimum width/height for a detected face (filter small noise)

        Returns
        -------
        face_crops  : list of PIL Image objects (RGB, 3D)
        detections  : list of dicts {x, y, w, h, conf, matched_class}
        """
        # Load image if path
        if isinstance(image, str):
            image = Image.open(image).convert("RGB")
        elif isinstance(image, np.ndarray):
            image = Image.fromarray(image.astype(np.uint8)).convert("RGB")

        image_np = np.array(image)

        # Run YOLO detection
        results = self.model(image_np, conf=self.conf_threshold, verbose=False)
        result = results[0]

        face_crops: list[Image.Image] = []
        detections: list[dict] = []

        # Extract bounding boxes
        for box in result.boxes:
            x1, y1, x2, y2 = map(int, box.xyxy[0].cpu().numpy())
            conf = float(box.conf[0].cpu().numpy())
            class_id = int(box.cls[0].cpu().numpy())
            class_name = result.names[class_id]

            w = x2 - x1
            h = y2 - y1

            # Filter tiny boxes
            if w < min_face_side or h < min_face_side:
                continue

            # Crop and save
            try:
                crop = image.crop((x1, y1, x2, y2))
                face_crops.append(crop)
                detections.append({
                    "x": x1,
                    "y": y1,
                    "w": w,
                    "h": h,
                    "confidence": conf,
                    "class": class_name,
                    "class_id": class_id,
                })
            except Exception as e:  # noqa: BLE001
                warnings.warn(f"Failed to crop face at ({x1},{y1},{x2},{y2}): {e}")

        # Fallback: no usable detection → use full image as the crop
        max_conf = max((d["confidence"] for d in detections), default=0.0)
        if not face_crops or max_conf < _FALLBACK_CONF_THRESHOLD:
            full_crop = image if isinstance(image, Image.Image) else Image.fromarray(image_np)
            face_crops = [full_crop]
            detections = [{
                "x": 0, "y": 0,
                "w": full_crop.width, "h": full_crop.height,
                "confidence": max_conf,
                "class": "full_image_fallback",
                "class_id": -1,
            }]

        return face_crops, detections

    def detect_and_align(
        self,
        image: Image.Image | np.ndarray | str,
        output_size: tuple[int, int] = (224, 224),
        min_face_side: int = 32,
    ) -> tuple[list[Image.Image], list[dict]]:
        """Detect faces and resize to output_size.

        Returns
        -------
        aligned_crops : list of PIL Images (output_size, RGB)
        detections    : list of detection dicts
        """
        crops, detections = self.detect_faces(image, min_face_side=min_face_side)
        resized = [c.resize(output_size, Image.LANCZOS) for c in crops]
        return resized, detections


class SimpleMultiScaleFaceDetector:
    """Fallback multi-scale detector for when YOLO is not available.
    
    Uses facenet-pytorch MTCNN as a fallback (slower but no PyTorch model download).
    """

    def __init__(self):
        try:
            from facenet_pytorch import MTCNN
            self.detector = MTCNN(keep_all=True, device="cpu")
            self.is_available = True
        except ImportError:
            self.is_available = False
            self.detector = None

    def detect_faces(
        self,
        image: Image.Image | np.ndarray | str,
    ) -> tuple[list[Image.Image], list[dict]]:
        """Detect faces using MTCNN."""
        if not self.is_available:
            raise ImportError(
                "facenet-pytorch not installed. "
                "Run: pip install facenet-pytorch"
            )

        if isinstance(image, str):
            image = Image.open(image).convert("RGB")
        elif isinstance(image, np.ndarray):
            image = Image.fromarray(image.astype(np.uint8)).convert("RGB")

        boxes, probs = self.detector.detect(image, landmarks=False)

        if boxes is None:
            return [], []

        face_crops = []
        detections = []

        for box, prob in zip(boxes, probs):
            x1, y1, x2, y2 = map(int, box)
            crop = image.crop((max(0, x1), max(0, y1), x2, y2))
            face_crops.append(crop)
            detections.append({
                "x": x1,
                "y": y1,
                "w": x2 - x1,
                "h": y2 - y1,
                "confidence": float(prob),
            })

        return face_crops, detections


def get_detector() -> YOLOv8FaceDetector | SimpleMultiScaleFaceDetector:
    """Get the best available face detector."""
    if ULTRALYTICS_AVAILABLE:
        return YOLOv8FaceDetector(model_size="s")
    else:
        return SimpleMultiScaleFaceDetector()
