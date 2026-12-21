"""
Evaluate a model on the full test split and on each domain slice.

Uses the data.yaml and data_test_<domain>.yaml files written by
src/zogan/ai/data/build_dataset.py, so day, night IR and thermal performance are
reported separately instead of hidden in one mAP number.

Usage:
    zogan evaluate --weights runs/detect/zogan_v2/weights/best.pt --dataset /content/datasets/zogan_v2
"""

import argparse
import json
import sys
from pathlib import Path
from typing import Dict, List


from zogan.ai.data.taxonomy import DOMAINS


def slice_yamls(dataset: Path, split: str = "test") -> Dict[str, Path]:
    """'all' → data.yaml, plus one entry per data_<split>_<domain>.yaml."""
    out = {"all": dataset / "data.yaml"}
    for domain in DOMAINS:  # known domains only, so no stray file can replace the full-test-set "all" entry
        p = dataset / f"data_{split}_{domain}.yaml"
        if p.is_file():
            out[domain] = p
    if not out["all"].is_file():
        raise FileNotFoundError(f"No data.yaml in {dataset}")
    return out


def metrics_row(name: str, metrics) -> dict:
    box = metrics.box
    per_class = {metrics.names[int(c)]: round(float(box.ap50[i]), 4) for i, c in enumerate(box.ap_class_index)}
    return {
        "slice": name,
        "precision": round(float(box.mp), 4),
        "recall": round(float(box.mr), 4),
        "mAP50": round(float(box.map50), 4),
        "mAP50-95": round(float(box.map), 4),
        "per_class_mAP50": per_class,
    }


def format_table(rows: List[dict]) -> str:
    lines = [f"{'slice':<10} {'P':>7} {'R':>7} {'mAP50':>7} {'mAP50-95':>9}  per-class mAP50"]
    for r in rows:
        per_class = ", ".join(f"{k}={v:.3f}" for k, v in r["per_class_mAP50"].items())
        lines.append(
            f"{r['slice']:<10} {r['precision']:>7.3f} {r['recall']:>7.3f} {r['mAP50']:>7.3f} {r['mAP50-95']:>9.3f}  {per_class}"
        )
    return "\n".join(lines)


def evaluate(weights: str, dataset: Path, imgsz: int = 640, batch: int = 16) -> List[dict]:
    if weights.lower().endswith(".onnx"):
        # shortcut: mAP comes from Ultralytics val(), which can't run RF-DETR exports; port it if mAP is needed.
        raise SystemExit(
            f"{weights}: mAP needs a YOLO model. For an RF-DETR ONNX model, compare it with "
            f"`zogan promote --candidate {weights} --dataset {dataset}` (found/false elephants per slice)."
        )
    from ultralytics import YOLO

    model = YOLO(weights)
    rows = []
    for name, yaml_path in slice_yamls(dataset).items():
        m = model.val(data=str(yaml_path), split="test", imgsz=imgsz, batch=batch, plots=False, verbose=False)
        rows.append(metrics_row(name, m))
    return rows


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description="Per-domain test-set evaluation.")
    parser.add_argument("--weights", required=True, help="Model weights (.pt or exported model)")
    parser.add_argument("--dataset", type=Path, required=True, help="Dataset folder built by build_dataset.py")
    parser.add_argument("--imgsz", type=int, default=640)
    parser.add_argument("--batch", type=int, default=16)
    parser.add_argument("--json", type=Path, default=None, help="Also write results to this JSON file")
    args = parser.parse_args(argv)

    rows = evaluate(args.weights, args.dataset, args.imgsz, args.batch)
    print(format_table(rows))
    if args.json:
        args.json.write_text(json.dumps(rows, indent=2), encoding="utf-8")
    return 0


if __name__ == "__main__":
    sys.exit(main())
