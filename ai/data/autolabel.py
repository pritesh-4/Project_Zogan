"""
Pre-label images with a YOLO model so a human only has to correct boxes.

Model classes are mapped into the Zogan taxonomy (ai/data/taxonomy.py, elephant
only); a COCO model such as yolo26n.pt / yolo26x.pt has an elephant class. Output is
standard YOLO txt labels plus classes.txt, which CVAT and Label Studio import.

Pre-labels are a starting point, not ground truth: review every image before
it goes into a dataset.

Usage:
    python ai/data/autolabel.py frames/images --model models/yolo26n.pt
    python ai/data/autolabel.py frames/images --model yolo26x.pt --conf 0.2 --labels frames/labels
"""

import argparse
import os
import sys
from pathlib import Path
from typing import Dict, Optional

sys.path.insert(0, str(Path(__file__).resolve().parent.parent.parent))

from ai.data.taxonomy import CLASS_IDS, CLASSES, map_class_name

IMAGE_EXTS = {".jpg", ".jpeg", ".png", ".bmp", ".webp"}


def build_class_map(model_names: Dict[int, str]) -> Dict[int, int]:
    """Model class id → Zogan class id, for classes the taxonomy knows."""
    out = {}
    for cid, name in model_names.items():
        target = map_class_name(name)
        if target is not None:
            out[int(cid)] = CLASS_IDS[target]
    if not out:
        raise ValueError(f"Model classes {list(model_names.values())} contain nothing mappable to {CLASSES}")
    return out


def to_yolo_lines(boxes, class_map: Dict[int, int]) -> list:
    """Converts Ultralytics boxes (cls, xywhn) to YOLO label lines, dropping unmapped classes."""
    lines = []
    for cls, xywhn in zip(boxes.cls.tolist(), boxes.xywhn.tolist()):
        target = class_map.get(int(cls))
        if target is None:
            continue
        x, y, w, h = (min(max(v, 0.0), 1.0) for v in xywhn)
        lines.append(f"{target} {x:.6f} {y:.6f} {w:.6f} {h:.6f}")
    return lines


def autolabel(
    images_dir: Path,
    model_path: str,
    labels_dir: Optional[Path] = None,
    conf: float = 0.25,
    imgsz: int = 640,
    overwrite: bool = False,
    batch: int = 16,
) -> dict:
    from ultralytics import YOLO

    labels_dir = labels_dir or images_dir.parent / "labels"
    labels_dir.mkdir(parents=True, exist_ok=True)
    (labels_dir / "classes.txt").write_text("\n".join(CLASSES) + "\n", encoding="utf-8")

    all_images = sorted(p for p in images_dir.iterdir() if p.suffix.lower() in IMAGE_EXTS)
    stems = [p.stem for p in all_images]
    clashes = sorted({s for s in stems if stems.count(s) > 1})
    if clashes:  # YOLO pairs labels by stem: a.jpg and a.png would share (and overwrite) a.txt
        raise ValueError(f"Images share a name with different extensions in {images_dir}: {clashes[:10]}")
    images = all_images
    if not overwrite:  # never clobber labels a human may already have corrected
        images = [p for p in all_images if not (labels_dir / f"{p.stem}.txt").exists()]

    stats = {"images": 0, "boxes": 0, "empty": 0, "skipped_existing": len(all_images) - len(images)}
    model = YOLO(model_path)
    class_map = build_class_map(model.names)
    for i in range(0, len(images), batch):
        chunk = images[i : i + batch]
        for img, result in zip(chunk, model.predict([str(p) for p in chunk], conf=conf, imgsz=imgsz, verbose=False)):
            lines = to_yolo_lines(result.boxes, class_map)
            # Write then rename, so an interrupted run never leaves a partial file that a rerun would skip.
            tmp = labels_dir / f"{img.stem}.txt.tmp"
            tmp.write_text("\n".join(lines) + ("\n" if lines else ""), encoding="utf-8")
            os.replace(tmp, labels_dir / f"{img.stem}.txt")
            stats["images"] += 1
            stats["boxes"] += len(lines)
            stats["empty"] += not lines
    return stats


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description="Pre-label images into the Zogan taxonomy with a YOLO model.")
    parser.add_argument("images", type=Path, help="Folder of images")
    parser.add_argument("--model", default="models/yolo26n.pt", help="YOLO weights (COCO or Zogan model)")
    parser.add_argument("--labels", type=Path, default=None, help="Output folder (default: sibling 'labels/')")
    parser.add_argument("--conf", type=float, default=0.25, help="Min confidence; keep low, humans remove extras")
    parser.add_argument("--imgsz", type=int, default=640)
    parser.add_argument("--overwrite", action="store_true", help="Replace existing label files")
    args = parser.parse_args(argv)

    stats = autolabel(args.images, args.model, args.labels, args.conf, args.imgsz, args.overwrite)
    print(f"Labeled {stats['images']} images: {stats['boxes']} boxes, {stats['empty']} with no boxes.")
    if stats["skipped_existing"]:
        print(f"Skipped {stats['skipped_existing']} images that already had labels (use --overwrite to redo).")
    print("Review every image in CVAT or Label Studio before using these labels for training.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
