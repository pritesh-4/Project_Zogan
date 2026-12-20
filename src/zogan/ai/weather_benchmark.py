"""
Weather robustness benchmark: how many elephants the detector still finds in fog, dust, rain, darkness, blur,
glare and with a dirty lens, at the live alert threshold.

    zogan weather-benchmark --weights models/elephant_v2/best.pt --data path/to/data.yaml --split test
    zogan weather-benchmark ... --kinds fog,low_light --severities 1,3,5 --json out.json --markdown out.md

--data is a YOLO dataset YAML (a build_dataset.py dataset, or e.g. Ultralytics' african-wildlife.yaml, which
Ultralytics downloads when given by name). Each test image is corrupted with src/zogan/ai/weather.py at severities 1-5.
Counted like the model card: an elephant is found when a prediction at >= CONFIDENCE_THRESHOLD overlaps it with
IoU >= 0.5; unmatched predictions are false elephant boxes.

It also records the visibility metrics (src/zogan/ai/visibility.py) of each corrupted image relative to its clean
version and suggests the monitor's POOR / BLIND thresholds: the metric level at which the detector has lost
20% / 50% of the elephants it finds in clean images. The corruptions are synthetic; field footage decides.
"""

import argparse
import json
import sys
from pathlib import Path
from typing import Callable, Dict, List, Optional, Sequence, Tuple

import cv2
import yaml


from zogan import config  # noqa: E402
from zogan.ai import weather  # noqa: E402
from zogan.ai.data.build_dataset import label_path_for  # noqa: E402
from zogan.ai.visibility import measure  # noqa: E402

IMAGE_SUFFIXES = {".jpg", ".jpeg", ".png", ".bmp"}
Box = Tuple[float, float, float, float]
# Which monitor metric each corruption moves, so thresholds can be suggested from where recall falls.
METRIC_FOR = {
    "fog": "contrast",
    "haze_dust": "contrast",
    "defocus": "sharpness",
    "motion_blur": "sharpness",
    "lens_drops": "sharpness",
    "low_light": "brightness",
}
SETTING_FOR = {"contrast": "VISIBILITY_CONTRAST", "sharpness": "VISIBILITY_SHARPNESS", "brightness": "VISIBILITY_DARK"}


# ----------------------------------------------------------------------------- data


def _split_images(entry, base: Path) -> List[Path]:
    images: List[Path] = []
    for item in entry if isinstance(entry, list) else [entry]:
        p = Path(item)
        p = p if p.is_absolute() else base / p
        if p.is_dir():
            images += sorted(f for f in p.rglob("*") if f.suffix.lower() in IMAGE_SUFFIXES)
        elif p.suffix == ".txt" and p.is_file():  # Ultralytics list file
            images += [Path(line.strip()) for line in p.read_text(encoding="utf-8").splitlines() if line.strip()]
    return images


def load_split(data: str, split: str = "test") -> Tuple[List[Path], int]:
    """Images of one split and the label id of 'elephant' in that dataset."""
    path = Path(data)
    if path.is_file():
        cfg = yaml.safe_load(path.read_text(encoding="utf-8")) or {}
        base = Path(cfg["path"]) if cfg.get("path") else path.parent
        base = base if base.is_absolute() else path.parent / base
    else:  # a built-in Ultralytics dataset name; it downloads on first use
        from ultralytics.data.utils import check_det_dataset

        cfg = check_det_dataset(data)
        base = Path(cfg.get("path", "."))
    if split not in cfg:
        raise ValueError(f"Dataset has no '{split}' split (has: {[k for k in ('train', 'val', 'test') if k in cfg]})")
    names = cfg.get("names") or {}
    names = dict(enumerate(names)) if isinstance(names, list) else {int(k): v for k, v in names.items()}
    ids = [i for i, n in names.items() if str(n).lower() == config.TARGET_CLASS.lower()]
    if not ids:
        raise ValueError(f"No '{config.TARGET_CLASS}' class in dataset names {names}")
    images = _split_images(cfg[split], base)
    if not images:
        raise ValueError(f"No images found for split '{split}'")
    return images, ids[0]


def read_boxes(label: Path, class_id: int, w: int, h: int) -> List[Box]:
    boxes = []
    if label.is_file():
        for line in label.read_text(encoding="utf-8").splitlines():
            parts = line.split()
            if len(parts) >= 5 and int(float(parts[0])) == class_id:
                cx, cy, bw, bh = (float(v) for v in parts[1:5])
                boxes.append(((cx - bw / 2) * w, (cy - bh / 2) * h, (cx + bw / 2) * w, (cy + bh / 2) * h))
    return boxes


# ----------------------------------------------------------------------------- matching


def iou(a: Box, b: Box) -> float:
    ix = max(0.0, min(a[2], b[2]) - max(a[0], b[0]))
    iy = max(0.0, min(a[3], b[3]) - max(a[1], b[1]))
    inter = ix * iy
    union = (a[2] - a[0]) * (a[3] - a[1]) + (b[2] - b[0]) * (b[3] - b[1]) - inter
    return inter / union if union > 0 else 0.0


def match(preds: Sequence[Tuple[float, Box]], truth: Sequence[Box], threshold: float = 0.5) -> Tuple[int, int]:
    """(elephants found, false boxes): greedy by confidence, each true box matched at most once."""
    used, found, false = set(), 0, 0
    for _, box in sorted(preds, key=lambda p: -p[0]):
        best, best_iou = None, threshold
        for i, t in enumerate(truth):
            if i not in used and iou(box, t) >= best_iou:
                best, best_iou = i, iou(box, t)
        if best is None:
            false += 1
        else:
            used.add(best)
            found += 1
    return found, false


def detector_predict(weights: str) -> Callable:
    """Elephant predictions (confidence, box) at the live threshold, through src/zogan/ai/detector.py."""
    if weights.lower().endswith(".onnx"):
        from zogan.ai import detector

        model = detector.OnnxRFDETR(weights, conf=config.CONFIDENCE_THRESHOLD)
        target = config.TARGET_CLASS.lower()

        def predict_onnx(image):
            return [
                (score, tuple(map(int, xyxy)))
                for cls, score, xyxy in model.predict_boxes(image)
                if model.names.get(cls, "").lower() == target
            ]

        return predict_onnx

    from zogan.ai.detector import Detector

    det = Detector(target_class=config.TARGET_CLASS)
    det.load(weights)

    def predict(image):
        thr = config.CONFIDENCE_THRESHOLD
        out = det.predict(image, conf_threshold=thr, use_tracking=False)
        return [(d.confidence, d.bbox) for d in out if d.class_name == config.TARGET_CLASS and d.confidence >= thr]

    return predict


# ----------------------------------------------------------------------------- benchmark


def run(
    images: Sequence[Path],
    class_id: int,
    predict: Callable,
    kinds: Sequence[str] = tuple(weather.CORRUPTIONS),
    severities: Sequence[int] = weather.SEVERITIES,
    seed: int = 0,
    progress: Optional[Callable[[str], None]] = None,
) -> Dict:
    cells: Dict[Tuple[str, int], Dict] = {}

    def cell(key):
        return cells.setdefault(
            key, {"found": 0, "false": 0, "ratios": {"contrast": [], "sharpness": []}, "bright": []}
        )

    total, n = 0, 0
    for idx, img_path in enumerate(images):
        img = cv2.imread(str(img_path))
        if img is None:
            continue
        n += 1
        h, w = img.shape[:2]
        truth = read_boxes(label_path_for(img_path), class_id, w, h)
        total += len(truth)
        clean_m, _ = measure(img)
        variants = [("clean", 0, img)] + [
            (k, s, weather.apply(img, k, s, seed=seed + idx)) for k in kinds for s in severities
        ]
        for kind, sev, variant in variants:
            found, false = match(predict(variant), truth)
            c = cell((kind, sev))
            c["found"] += found
            c["false"] += false
            m = clean_m if kind == "clean" else measure(variant)[0]
            c["bright"].append(m.brightness)
            c["ratios"]["contrast"].append(m.contrast / max(clean_m.contrast, 1e-6))
            c["ratios"]["sharpness"].append(m.sharpness / max(clean_m.sharpness, 1e-6))
        if progress and (idx + 1) % 10 == 0:
            progress(f"{idx + 1}/{len(images)} images")

    def mean(v):
        return sum(v) / len(v) if v else 0.0

    rows = []
    for (kind, sev), c in cells.items():
        rows.append(
            {
                "kind": kind,
                "severity": sev,
                "found": c["found"],
                "found_pct": round(100 * c["found"] / total, 1) if total else None,
                "false_per_100": round(100 * c["false"] / n, 1) if n else None,
                "contrast_ratio": round(mean(c["ratios"]["contrast"]), 3),
                "sharpness_ratio": round(mean(c["ratios"]["sharpness"]), 3),
                "brightness": round(mean(c["bright"]), 1),
            }
        )
    result = {"images": n, "elephants": total, "threshold": config.CONFIDENCE_THRESHOLD, "rows": rows}
    result["suggested_thresholds"] = suggest_thresholds(rows)
    return result


def suggest_thresholds(rows: List[Dict]) -> Dict[str, float]:
    """
    Per metric, the level at which detection has lost 20% (POOR) / 50% (BLIND) of the clean recall, taken
    over every corruption that moves that metric; the most cautious (earliest) level wins.
    """
    clean = next((r for r in rows if r["kind"] == "clean"), None)
    if not clean or not clean["found_pct"]:
        return {}
    key = {"contrast": "contrast_ratio", "sharpness": "sharpness_ratio", "brightness": "brightness"}
    out: Dict[str, float] = {}
    for kind, metric in METRIC_FOR.items():
        series = sorted((r for r in rows if r["kind"] == kind), key=lambda r: r["severity"])
        for suffix, keep in (("POOR", 0.8), ("BLIND", 0.5)):
            hit = next((r for r in series if r["found_pct"] < keep * clean["found_pct"]), None)
            if hit is None:
                continue
            name = f"{SETTING_FOR[metric]}_{suffix}"
            value = hit[key[metric]]
            out[name] = max(out.get(name, value), value)  # earlier alarm = higher level
    return {k: round(v, 3) for k, v in sorted(out.items())}


# ----------------------------------------------------------------------------- output


def format_table(result: Dict) -> str:
    rows = sorted(result["rows"], key=lambda r: (r["kind"] != "clean", r["kind"], r["severity"]))
    lines = [
        f"{result['images']} images, {result['elephants']} elephants, threshold {result['threshold']:.2f}",
        f"{'condition':<12} {'sev':>3} {'found':>9} {'%':>6} {'false/100':>9} {'contrast':>8} {'sharp':>6} {'bright':>6}",
    ]
    for r in rows:
        lines.append(
            f"{r['kind']:<12} {r['severity'] or '-':>3} {r['found']:>4}/{result['elephants']:<4} {str(r['found_pct']):>6} "
            f"{str(r['false_per_100']):>9} {r['contrast_ratio']:>8} {r['sharpness_ratio']:>6} {r['brightness']:>6}"
        )
    if result.get("suggested_thresholds"):
        lines += ["", "Suggested monitor thresholds (src/zogan/config/settings.py or device.yaml):"]
        lines += [f"  {k}: {v}" for k, v in result["suggested_thresholds"].items()]
    return "\n".join(lines)


def to_markdown(result: Dict) -> str:
    """Elephants found (%) per condition and severity, as a Markdown table."""
    rows = result["rows"]
    clean = next(r for r in rows if r["kind"] == "clean")
    kinds = sorted({r["kind"] for r in rows if r["kind"] != "clean"})
    sevs = sorted({r["severity"] for r in rows if r["kind"] != "clean"})
    by = {(r["kind"], r["severity"]): r for r in rows}
    head = "| Condition | " + " | ".join(f"Severity {s}" for s in sevs) + " |"
    lines = [
        f"Clean: {clean['found']}/{result['elephants']} elephants ({clean['found_pct']}%), "
        f"{clean['false_per_100']} false boxes per 100 images. Cells: elephants found (%), false boxes per 100 images.",
        "",
        head,
        "| :--- |" + " ---: |" * len(sevs),
    ]
    for k in kinds:
        cells = [f"{by[(k, s)]['found_pct']}% / {by[(k, s)]['false_per_100']}" for s in sevs if (k, s) in by]
        lines.append(f"| {k} | " + " | ".join(cells) + " |")
    return "\n".join(lines)


def _int_list(text: str) -> List[int]:
    if "-" in text:
        a, b = text.split("-")
        return list(range(int(a), int(b) + 1))
    return [int(x) for x in text.split(",")]


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description="Weather robustness benchmark for the elephant detector.")
    parser.add_argument("--weights", required=True)
    parser.add_argument("--data", required=True, help="Dataset YAML, or an Ultralytics dataset name")
    parser.add_argument("--split", default="test")
    parser.add_argument("--kinds", default=",".join(weather.CORRUPTIONS), help="Comma-separated corruptions")
    parser.add_argument("--severities", default="1-5", help="e.g. 1-5 or 1,3,5")
    parser.add_argument("--limit", type=int, default=None, help="Use only the first N images (quick runs)")
    parser.add_argument("--seed", type=int, default=0)
    parser.add_argument("--json", type=Path, default=None)
    parser.add_argument("--markdown", type=Path, default=None)
    args = parser.parse_args(argv)

    kinds = [k.strip() for k in args.kinds.split(",") if k.strip()]
    unknown = [k for k in kinds if k not in weather.CORRUPTIONS]
    if unknown:
        print(f"Unknown corruption(s): {unknown}. Choose from: {', '.join(weather.CORRUPTIONS)}")
        return 2
    images, class_id = load_split(args.data, args.split)
    images = images[: args.limit] if args.limit else images
    print(f"Benchmarking {args.weights} on {len(images)} images x {len(kinds)} conditions ...")
    result = run(images, class_id, detector_predict(args.weights), kinds, _int_list(args.severities), args.seed, print)
    print(format_table(result))
    if args.json:
        args.json.write_text(json.dumps(result, indent=2), encoding="utf-8")
    if args.markdown:
        args.markdown.write_text(to_markdown(result) + "\n", encoding="utf-8")
    return 0


if __name__ == "__main__":
    sys.exit(main())
