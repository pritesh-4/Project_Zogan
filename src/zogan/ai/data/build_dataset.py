"""
Assemble a versioned training dataset from several labeled sources.

Each source is a folder of images with YOLO labels (Ultralytics layout: a
label sits at the image path with the last `images/` replaced by `labels/`)
and its class names in `data.yaml` or `classes.txt`. Source classes are
remapped into the Zogan taxonomy, and images are split into train/val/test
**by group** (source video or sequence) with a hash of the group ID, so:

  - frames of one group never land in two splits, and
  - a group always lands in the same split, so the test set stays stable
    as new data is added in later dataset versions.

The group comes from the source's manifest.csv (written by extract_frames.py),
else from `group_regex` on the file name, else each image is its own group.
That last fallback is only right for independent still photos: a source of
video frames needs a manifest or a group_regex, or frames will leak.

Output: images/, labels/, data.yaml, data_test_<domain>.yaml slices,
manifest.csv (one row per image) and metadata.json (counts and licenses).

Usage:
    zogan build-dataset datasets/specs/zogan_v2.yaml --out /content/datasets/zogan_v2

Spec format: see datasets/specs/example.yaml.
"""

import argparse
import csv
import hashlib
import json
import re
import shutil
import sys
from collections import Counter, defaultdict
from pathlib import Path
from typing import Dict, List, Optional

import yaml


from zogan.ai.data.taxonomy import CLASS_IDS, CLASSES, DOMAINS, data_yaml_names, is_background, map_class_name

IMAGE_EXTS = {".jpg", ".jpeg", ".png", ".bmp", ".webp"}
SPLITS = ["train", "val", "test"]
DEFAULT_RATIOS = {"train": 0.8, "val": 0.1, "test": 0.1}
MANIFEST_FIELDS = ["file", "split", "group", "source", "domain", "license", "original"]


def assign_split(source: str, group: str, ratios: Dict[str, float]) -> str:
    """Deterministic split from a hash of the group: same group → same split, on every build."""
    h = int(hashlib.sha1(f"{source}:{group}".encode("utf-8")).hexdigest(), 16) / float(1 << 160)
    edge = 0.0
    for split in SPLITS:
        edge += ratios[split]
        if h < edge:
            return split
    return SPLITS[-1]


def label_path_for(image: Path) -> Path:
    parts = list(image.parts)
    for i in range(len(parts) - 2, -1, -1):
        if parts[i] == "images":
            parts[i] = "labels"
            return Path(*parts).with_suffix(".txt")
    return image.with_suffix(".txt")


def read_source_names(root: Path) -> List[str]:
    for candidate in [root / "data.yaml", *root.glob("*.yaml")]:
        if candidate.is_file():
            names = (yaml.safe_load(candidate.read_text(encoding="utf-8")) or {}).get("names")
            if isinstance(names, dict):
                return [names[k] for k in sorted(names, key=int)]
            if isinstance(names, list):
                return names
    found: Dict[tuple, Path] = {}
    for candidate in sorted(root.rglob("classes.txt")):
        names = [line.strip() for line in candidate.read_text(encoding="utf-8").splitlines() if line.strip()]
        found.setdefault(tuple(names), candidate)
    if len(found) > 1:
        raise ValueError(f"Conflicting classes.txt files in {root}: {sorted(map(str, found.values()))}")
    if found:
        return list(next(iter(found)))
    raise FileNotFoundError(f"No class names in {root}: add data.yaml (names:) or classes.txt")


def build_class_map(
    source_names: List[str], overrides: Dict[str, Optional[str]], source: str
) -> Dict[int, Optional[int]]:
    """Source class id → Zogan id, or None to drop. Unmappable classes without an override are an error."""
    out, unknown = {}, []
    lowered = {str(k).lower(): v for k, v in (overrides or {}).items()}
    for cid, name in enumerate(source_names):
        if name.lower() in lowered:
            target = lowered[name.lower()]
            if target is not None and target not in CLASS_IDS:
                raise ValueError(f"Source '{source}': class_map target '{target}' is not one of {CLASSES}")
            out[cid] = None if target is None else CLASS_IDS[target]
            continue
        target = map_class_name(name)
        if target is not None:
            out[cid] = CLASS_IDS[target]
        elif is_background(name):
            out[cid] = None
        else:
            unknown.append(name)
    if unknown:
        raise ValueError(
            f"Source '{source}': no mapping for classes {unknown}. Add them to class_map "
            f"(a Zogan class, or null to drop those boxes)."
        )
    return out


def read_manifest(root: Path) -> Dict[str, dict]:
    path = root / "manifest.csv"
    if not path.is_file():
        return {}
    with open(path, newline="", encoding="utf-8") as f:
        # Keyed by path relative to the source root: same-named images in different folders stay distinct.
        return {Path(row["file"]).as_posix(): row for row in csv.DictReader(f)}


def remap_labels(label_file: Path, class_map: Dict[int, Optional[int]]) -> List[str]:
    if not label_file.is_file():
        raise FileNotFoundError(f"Missing label for image: {label_file}")
    lines = []
    for n, raw in enumerate(label_file.read_text(encoding="utf-8").splitlines(), 1):
        tokens = raw.split()
        if not tokens:
            continue
        if len(tokens) != 5:
            raise ValueError(f"{label_file}:{n}: expected 5 values, got {len(tokens)} (polygons are not supported)")
        cid = int(tokens[0])
        if cid not in class_map:
            raise ValueError(f"{label_file}:{n}: class id {cid} not in source class names")
        target = class_map[cid]
        if target is not None:
            lines.append(" ".join([str(target), *tokens[1:]]))
    return lines


def build(spec: dict, out_dir: Path, overwrite: bool = False) -> dict:
    ratios = spec.get("splits", DEFAULT_RATIOS)
    if (
        set(ratios) != set(SPLITS)
        or any(not isinstance(v, (int, float)) or not 0 <= v <= 1 for v in ratios.values())
        or abs(sum(ratios.values()) - 1.0) > 1e-6
    ):
        raise ValueError(f"splits must define {SPLITS} summing to 1.0, got {ratios}")
    if out_dir.exists() and any(out_dir.iterdir()):
        if not overwrite:
            raise FileExistsError(f"{out_dir} is not empty (pass --overwrite to rebuild)")
        if not (out_dir / "metadata.json").is_file():
            raise FileExistsError(f"Refusing to delete {out_dir}: it is not a dataset built by this tool")
        shutil.rmtree(out_dir)
    for split in SPLITS:
        (out_dir / "images" / split).mkdir(parents=True)
        (out_dir / "labels" / split).mkdir(parents=True)

    rows, used_names = [], set()
    for src in spec["sources"]:
        name, root = src["name"], Path(src["path"])
        if "license" not in src:
            raise ValueError(f"Source '{name}' needs a license entry")
        domain_default = src.get("domain", "day")
        if domain_default not in DOMAINS:
            raise ValueError(f"Source '{name}': domain must be one of {DOMAINS}")
        class_map = build_class_map(read_source_names(root), src.get("class_map"), name)
        manifest = read_manifest(root)
        group_re = re.compile(src["group_regex"]) if src.get("group_regex") else None
        if not manifest and not group_re:
            print(
                f"[WARNING] Source '{name}': no manifest.csv or group_regex, so every image is its own group. "
                f"Fine for independent photos; video frames would leak across splits."
            )

        images = sorted(p for p in root.rglob("*") if p.suffix.lower() in IMAGE_EXTS and "images" in p.parts)
        if not images:
            raise FileNotFoundError(f"Source '{name}': no images under an images/ folder in {root}")
        seen_labels: Dict[Path, Path] = {}
        for img in images:  # YOLO pairs labels by stem: a.jpg and a.png in one folder would share a.txt
            other = seen_labels.setdefault(label_path_for(img), img)
            if other != img:
                raise ValueError(f"Source '{name}': {other.name} and {img.name} share one label file")
        for img in images:
            meta = manifest.get(img.relative_to(root).as_posix(), {})
            domain = meta.get("domain") or domain_default
            if domain not in DOMAINS:
                raise ValueError(f"Source '{name}': manifest domain '{domain}' for {img.name} is not one of {DOMAINS}")
            if meta.get("group"):
                group = meta["group"]
            elif group_re and (m := group_re.search(img.stem)):
                # An optional capture group that did not participate is None: fall back to the whole match.
                group = (m.group(1) if m.groups() else None) or m.group(0)
            else:
                group = img.stem
            split = assign_split(name, group, ratios)
            lines = remap_labels(label_path_for(img), class_map)

            out_name = f"{name}_{img.stem}"
            while out_name in used_names:
                out_name += "_dup"
            used_names.add(out_name)
            shutil.copy2(img, out_dir / "images" / split / f"{out_name}{img.suffix.lower()}")
            (out_dir / "labels" / split / f"{out_name}.txt").write_text(
                "\n".join(lines) + ("\n" if lines else ""), encoding="utf-8"
            )
            rows.append(
                {
                    "file": f"images/{split}/{out_name}{img.suffix.lower()}",
                    "split": split,
                    "group": f"{name}:{group}",
                    "source": name,
                    "domain": domain,
                    "license": src["license"],
                    "original": str(img.relative_to(root)),
                    "_classes": [int(line.split()[0]) for line in lines],
                }
            )

    return write_outputs(spec, out_dir, rows)


def write_outputs(spec: dict, out_dir: Path, rows: List[dict]) -> dict:
    with open(out_dir / "manifest.csv", "w", newline="", encoding="utf-8") as f:
        writer = csv.DictWriter(f, fieldnames=MANIFEST_FIELDS, extrasaction="ignore")
        writer.writeheader()
        writer.writerows(rows)

    # No 'path' key: Ultralytics then resolves train/val/test relative to the YAML, so the folder can move.
    data = {"train": "images/train", "val": "images/val", "test": "images/test", "nc": len(CLASSES)}
    data["names"] = data_yaml_names()
    (out_dir / "data.yaml").write_text(yaml.safe_dump(data, sort_keys=False), encoding="utf-8")

    # Per-domain slices of val (for `zogan promote`) and test (final check): model.val(data="data_test_night_ir.yaml",
    # split="test"). Separate YAMLs because Ultralytics only resolves the standard split keys relative to the file.
    for split in ("val", "test"):
        by_domain = defaultdict(list)
        for r in rows:
            if r["split"] == split:
                by_domain[r["domain"]].append(f"./{r['file']}")
        for domain, files in sorted(by_domain.items()):
            (out_dir / f"{split}_{domain}.txt").write_text("\n".join(files) + "\n", encoding="utf-8")
            slice_yaml = dict(data, **{split: f"{split}_{domain}.txt"})
            text = yaml.safe_dump(slice_yaml, sort_keys=False)
            (out_dir / f"data_{split}_{domain}.yaml").write_text(text, encoding="utf-8")

    stats = {}
    for split in SPLITS:
        split_rows = [r for r in rows if r["split"] == split]
        boxes = Counter(CLASSES[c] for r in split_rows for c in r["_classes"])
        stats[split] = {
            "images": len(split_rows),
            "negatives": sum(1 for r in split_rows if not r["_classes"]),
            "groups": len({r["group"] for r in split_rows}),
            "boxes": {c: boxes.get(c, 0) for c in CLASSES},
            "domains": dict(Counter(r["domain"] for r in split_rows)),
        }
    metadata = {
        "dataset_name": spec.get("name", out_dir.name),
        "classes": CLASSES,
        "split_ratios": spec.get("splits", DEFAULT_RATIOS),
        "statistics": stats,
        "sources": [
            {k: s[k] for k in ("name", "license", "url", "notes") if k in s}
            | {"images": sum(1 for r in rows if r["source"] == s["name"])}
            for s in spec["sources"]
        ],
    }
    (out_dir / "metadata.json").write_text(json.dumps(metadata, indent=2), encoding="utf-8")
    return metadata


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description="Build a versioned Zogan dataset from labeled sources.")
    parser.add_argument("spec", type=Path, help="Dataset spec YAML (see datasets/specs/example.yaml)")
    parser.add_argument("--out", type=Path, required=True, help="Output dataset folder")
    parser.add_argument("--overwrite", action="store_true", help="Delete and rebuild a non-empty output folder")
    args = parser.parse_args(argv)

    spec = yaml.safe_load(args.spec.read_text(encoding="utf-8"))
    metadata = build(spec, args.out, args.overwrite)
    for split, s in metadata["statistics"].items():
        print(
            f"{split:5s}: {s['images']:6d} images, {s['groups']:5d} groups, boxes {s['boxes']}, domains {s['domains']}"
        )
    print(f"Licenses: {sorted({s['license'] for s in metadata['sources']})}")
    print(f"Dataset written to {args.out}  (validate: zogan validate-dataset --data {args.out / 'data.yaml'})")
    return 0


if __name__ == "__main__":
    sys.exit(main())
