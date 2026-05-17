"""Retrain the animal-face model from images already on disk.

Scans outputs/animal_face/uploads/<animal_id>/ for all image files,
builds the portal_animals payload, and calls pipeline.train() directly.
"""
import sys
import os
import json
from pathlib import Path

# Ensure project root is on the path
REPO_ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(REPO_ROOT))
os.chdir(REPO_ROOT)

UPLOADS_DIR = REPO_ROOT / "outputs" / "animal_face" / "uploads"
IMAGE_EXTS = {".jpg", ".jpeg", ".png", ".bmp", ".webp"}


def discover_portal_animals() -> list[dict]:
    portal_animals = []
    for d in sorted(UPLOADS_DIR.iterdir()):
        if not d.is_dir():
            continue
        if not d.name.isdigit():
            continue
        animal_id = int(d.name)
        images = sorted(
            p for p in d.iterdir()
            if p.suffix.lower() in IMAGE_EXTS and p.is_file()
        )
        if not images:
            print(f"  [SKIP] animal {animal_id}: no images")
            continue
        main = str(images[0])
        extras = [str(p) for p in images[1:]]
        portal_animals.append({
            "animal_id": animal_id,
            "main_image": main,
            "extra_images": extras,
            "is_clean": True,
            "ready_for_training": True,
        })
        print(f"  [OK]   animal {animal_id}: {len(images)} image(s)")
    return portal_animals


def main():
    print("=" * 60)
    print("U-LITS Animal Face — Disk-based Retrain")
    print("=" * 60)

    print(f"\nScanning {UPLOADS_DIR} ...")
    portal_animals = discover_portal_animals()

    if not portal_animals:
        print("\nNo animals with images found. Aborting.")
        sys.exit(1)

    print(f"\nFound {len(portal_animals)} animals ready for training.")
    print("Starting pipeline.train() ...\n")

    from models.animal_face.pipeline import AnimalFacePipeline
    pipeline = AnimalFacePipeline()

    result = pipeline.train(portal_animals)

    print("\n" + "=" * 60)
    print("Training complete!")
    print("=" * 60)
    print(json.dumps(result, indent=2, default=str))

    top1 = result.get("metrics", {}).get("top1_accuracy")
    version = result.get("version")
    if top1 is not None:
        print(f"\ntop1_accuracy : {top1:.1%}")
    if version:
        print(f"model version : {version}")
    print()


if __name__ == "__main__":
    main()
