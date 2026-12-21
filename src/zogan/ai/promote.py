"""
Promotion rule: a candidate model replaces the active one only if it wins on fixed held-out sets, slice by slice.

    zogan promote --candidate models/elephant_v3/best.pt --test path/to/data.yaml [--test negatives.yaml]
    zogan promote --candidate runs/detect/zogan_v3/weights/best.pt --dataset datasets/built/zogan_v3 --apply
    zogan promote --candidate ... --dataset datasets/built/zogan_v3 --split test     # once, before a release

Candidates are compared on the val split (--split, default val): trying candidate after candidate against the test
split would slowly fit the choice to it, and then it no longer measures anything. Run --split test once on the
candidate you intend to release, as the final check. Each --test YAML's split is one slice; --dataset adds every
slice of a build_dataset.py dataset (all, plus one per domain). Both models are counted like the model cards: an elephant is found when a prediction at
>= CONFIDENCE_THRESHOLD overlaps it with IoU >= 0.5; unmatched predictions are false elephant boxes.

The candidate passes only if, on every slice, it finds at least as many elephants and gives no more false boxes,
and is strictly better somewhere. A trade (fewer false alarms, more missed elephants) fails: that is a choice
for a person to make, not this tool. With --apply a passing candidate is written to the device config
(CUSTOM_MODEL_PATH and its CUSTOM_MODEL_SHA256 pin together); to change the repo default, copy the two printed
lines into src/zogan/config/settings.py.
"""

import argparse
import json
import os
import sys
from pathlib import Path
from typing import Any, Callable, Dict, List, Tuple

import cv2

from zogan import config
from zogan.ai.data.build_dataset import label_path_for
from zogan.ai.evaluate_slices import slice_yamls
from zogan.ai.model_manager import file_sha256, resolve_model_path
from zogan.ai.weather_benchmark import detector_predict, load_split, match, read_boxes
from zogan.config.device import DEFAULT_PATH, ENV_VAR, write_settings


def compare(slices: Dict[str, Path], active: Callable, candidate: Callable, split: str = "val") -> List[Dict]:
    """Per slice: elephants in the labels, and found / false boxes for each model."""
    rows = []
    for name, data in slices.items():
        images, class_id = load_split(str(data), split)
        r: Dict[str, Any] = {"slice": name, "images": 0, "elephants": 0, "active": {"found": 0, "false": 0}}
        r["candidate"] = {"found": 0, "false": 0}
        for img_path in images:
            img = cv2.imread(str(img_path))
            if img is None:
                continue
            h, w = img.shape[:2]
            truth = read_boxes(label_path_for(img_path), class_id, w, h)
            r["images"] += 1
            r["elephants"] += len(truth)
            for key, predict in (("active", active), ("candidate", candidate)):
                found, false = match(predict(img), truth)
                r[key]["found"] += found
                r[key]["false"] += false
        rows.append(r)
    return rows


def decide(rows: List[Dict]) -> Tuple[bool, List[str]]:
    """(passes, reasons it fails). No worse on any slice, better on at least one."""
    reasons = []
    better = False
    for r in rows:
        a, c = r["active"], r["candidate"]
        if c["found"] < a["found"]:
            reasons.append(f"{r['slice']}: fewer elephants found ({c['found']} vs {a['found']})")
        if c["false"] > a["false"]:
            reasons.append(f"{r['slice']}: more false boxes ({c['false']} vs {a['false']})")
        better |= c["found"] > a["found"] or c["false"] < a["false"]
    if not rows:
        reasons.append("no test slices")
    elif not reasons and not better:
        reasons.append("not better than the active model on any slice")
    return not reasons, reasons


def format_table(rows: List[Dict]) -> str:
    width = max([5] + [len(r["slice"]) for r in rows])
    lines = [
        f"{'slice':<{width}} {'images':>6} {'elephants':>9}   {'active found/false':>18}   {'candidate found/false':>21}"
    ]
    for r in rows:
        a, c = r["active"], r["candidate"]
        lines.append(
            f"{r['slice']:<{width}} {r['images']:>6} {r['elephants']:>9}   {a['found']:>9} / {a['false']:<6}"
            f"   {c['found']:>12} / {c['false']:<6}"
        )
    return "\n".join(lines)


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description="Promote a candidate model only if it wins on every test slice.")
    parser.add_argument("--candidate", required=True, help="Candidate weights")
    parser.add_argument("--active", default=None, help="Model to beat (default: the configured active model)")
    parser.add_argument("--test", action="append", default=[], help="Dataset YAML; its --split split is one slice")
    parser.add_argument(
        "--split",
        choices=("val", "test"),
        default="val",
        help="val to choose between candidates (default); test once, as the final check before a release",
    )
    parser.add_argument("--dataset", type=Path, default=None, help="Folder built by build_dataset.py")
    parser.add_argument("--apply", action="store_true", help="Write a passing candidate to the device config")
    parser.add_argument("--json", type=Path, default=None, help="Also write the comparison to this file")
    args = parser.parse_args(argv)

    slices: Dict[str, Path] = {t: Path(t) for t in args.test}
    if args.dataset:
        slices.update({f"dataset:{k}": v for k, v in slice_yamls(args.dataset, args.split).items()})
    if not slices:
        parser.error("give at least one --test YAML or --dataset")

    active = args.active or resolve_model_path(use_custom=True)[0]
    if not active or not Path(active).exists():
        print(f"Active model not found ({active}); pass --active.")
        return 2
    if not Path(args.candidate).is_file():
        print(f"Candidate not found: {args.candidate}")
        return 2

    rows = compare(slices, detector_predict(str(active)), detector_predict(args.candidate), args.split)
    ok, reasons = decide(rows)
    print(
        f"Active: {active}\nCandidate: {args.candidate}\nThreshold: {config.CONFIDENCE_THRESHOLD:.2f}\nSplit: {args.split}\n"
    )
    print(format_table(rows))
    if args.json:
        report = {"active": str(active), "candidate": args.candidate, "split": args.split, "passes": ok}
        report.update(reasons=reasons, rows=rows)
        args.json.write_text(json.dumps(report, indent=2), encoding="utf-8")

    if not ok:
        print("\nNOT PROMOTED:\n" + "\n".join(f"  - {r}" for r in reasons))
        return 1

    sha = file_sha256(args.candidate)
    print(
        f'\nPASSES. Settings for the candidate:\n  CUSTOM_MODEL_PATH = "{args.candidate}"\n  CUSTOM_MODEL_SHA256 = "{sha}"'
    )
    if args.apply:
        path = Path(os.environ[ENV_VAR]) if os.environ.get(ENV_VAR) else DEFAULT_PATH
        write_settings(path, {"CUSTOM_MODEL_PATH": args.candidate, "CUSTOM_MODEL_SHA256": sha})
        print(f"Saved both in {path}")
    else:
        print("Run again with --apply to save them in the device config.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
