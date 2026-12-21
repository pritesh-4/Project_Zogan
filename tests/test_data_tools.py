"""Tests for the data platform tools in ai/data/ (no network, no GPU)."""

import csv
import json
import sys
from pathlib import Path
from types import SimpleNamespace

import cv2
import numpy as np
import pytest
import yaml

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from zogan.ai.data import autolabel, build_dataset, extract_frames
from zogan.ai.data.taxonomy import CLASS_IDS, is_background, map_class_name
from zogan.ai.validate_dataset import DatasetValidator


# ---------------------------------------------------------------------------
# taxonomy
# ---------------------------------------------------------------------------
def test_taxonomy_is_elephant_only_with_known_background():
    assert map_class_name("Elephant") == "elephant"
    assert map_class_name("cow") is None
    assert is_background("Person") and is_background("zebra")
    assert not is_background("car")


# ---------------------------------------------------------------------------
# extract_frames
# ---------------------------------------------------------------------------
def _write_video(path: Path, frames):
    h, w = frames[0].shape[:2]
    vw = cv2.VideoWriter(str(path), cv2.VideoWriter_fourcc(*"MJPG"), 10, (w, h))
    for f in frames:
        vw.write(f)
    vw.release()


def _noise(seed, shape=(96, 128, 3), gray=False):
    img = np.random.default_rng(seed).integers(0, 255, shape, dtype=np.uint8)
    if gray:
        img = cv2.cvtColor(cv2.cvtColor(img, cv2.COLOR_BGR2GRAY), cv2.COLOR_GRAY2BGR)
    return cv2.GaussianBlur(img, (9, 9), 0)


def test_extract_frames_dedupes_static_scenes_and_writes_manifest(tmp_path):
    # 10 identical frames, then 10 frames of a different scene → 2 kept frames at full rate
    video = tmp_path / "clip.avi"
    _write_video(video, [_noise(1)] * 10 + [_noise(2)] * 10)
    out = tmp_path / "frames"

    assert extract_frames.main([str(video), "--out", str(out), "--fps", "10"]) == 0
    with open(out / "manifest.csv", newline="", encoding="utf-8") as f:
        rows = list(csv.DictReader(f))
    assert len(rows) == 2
    assert {r["group"] for r in rows} == {extract_frames.group_id(video)}
    assert all((out / r["file"]).is_file() for r in rows)

    # Re-running skips videos already in the manifest
    assert extract_frames.main([str(video), "--out", str(out), "--fps", "10"]) == 0
    with open(out / "manifest.csv", newline="", encoding="utf-8") as f:
        assert len(list(csv.DictReader(f))) == 2


def test_extract_frames_keeps_all_with_dedupe_off(tmp_path):
    video = tmp_path / "clip.avi"
    _write_video(video, [_noise(1)] * 6)
    rows = extract_frames.extract_video(video, tmp_path / "out", fps=10, dedupe_threshold=0)
    assert len(rows) == 6


def test_group_id_is_content_based(tmp_path):
    a, b = tmp_path / "a" / "clip.avi", tmp_path / "b" / "clip.avi"
    for p, seed in ((a, 1), (b, 2)):
        p.parent.mkdir()
        _write_video(p, [_noise(seed)] * 3)
    assert extract_frames.group_id(a) != extract_frames.group_id(b)
    copy = tmp_path / "copy.avi"
    copy.write_bytes(a.read_bytes())
    assert extract_frames.group_id(copy).split("-")[-1] == extract_frames.group_id(a).split("-")[-1]


def test_guess_domain_from_saturation():
    colour = np.zeros((10, 10, 3), np.uint8)
    colour[:, :, 2] = 200  # saturated red
    assert extract_frames.guess_domain(colour) == "day"
    assert extract_frames.guess_domain(_noise(3, gray=True)) == "night_ir"


# ---------------------------------------------------------------------------
# autolabel (model output conversion only; no inference)
# ---------------------------------------------------------------------------
class _Tensor(list):
    def tolist(self):
        return list(self)


def test_autolabel_maps_coco_classes_and_drops_unknown():
    class_map = autolabel.build_class_map({0: "person", 2: "car", 19: "cow", 20: "elephant"})
    assert class_map == {20: CLASS_IDS["elephant"]}

    boxes = SimpleNamespace(
        cls=_Tensor([20, 2, 0, 20]),
        xywhn=_Tensor([[0.5, 0.5, 0.2, 0.3], [0.1, 0.1, 0.1, 0.1], [0.9, 0.9, 0.1, 0.2], [0.9, 1.02, 0.1, 0.2]]),
    )
    lines = autolabel.to_yolo_lines(boxes, class_map)
    assert lines == ["0 0.500000 0.500000 0.200000 0.300000", "0 0.900000 1.000000 0.100000 0.200000"]


def test_autolabel_rejects_model_without_known_classes():
    with pytest.raises(ValueError):
        autolabel.build_class_map({0: "car", 1: "truck"})


# ---------------------------------------------------------------------------
# build_dataset + group leakage validation
# ---------------------------------------------------------------------------
def _make_source(root: Path, names, items, data_yaml=True, manifest=None):
    """items: list of (relative image path, label lines)."""
    for rel, lines in items:
        img = root / rel
        img.parent.mkdir(parents=True, exist_ok=True)
        cv2.imwrite(str(img), np.zeros((8, 8, 3), np.uint8))
        lbl = build_dataset.label_path_for(img)
        lbl.parent.mkdir(parents=True, exist_ok=True)
        lbl.write_text("\n".join(lines), encoding="utf-8")
    if data_yaml:
        (root / "data.yaml").write_text(yaml.safe_dump({"names": dict(enumerate(names))}), encoding="utf-8")
    else:
        (root / "classes.txt").write_text("\n".join(names), encoding="utf-8")
    if manifest:
        with open(root / "manifest.csv", "w", newline="", encoding="utf-8") as f:
            w = csv.DictWriter(f, fieldnames=["file", "group", "domain"])
            w.writeheader()
            w.writerows(manifest)


def test_assign_split_is_deterministic_and_respects_ratios():
    ratios = {"train": 0.8, "val": 0.1, "test": 0.1}
    splits = [build_dataset.assign_split("src", f"g{i}", ratios) for i in range(2000)]
    assert splits == [build_dataset.assign_split("src", f"g{i}", ratios) for i in range(2000)]
    assert 0.75 < splits.count("train") / 2000 < 0.85


def test_build_dataset_remaps_classes_groups_frames_and_validates(tmp_path):
    wild = tmp_path / "wild"
    _make_source(
        wild,
        ["buffalo", "elephant", "rhino", "zebra"],
        [(f"train/images/w{i}.jpg", [f"{i % 4} 0.5 0.5 0.2 0.2"]) for i in range(12)]
        + [("valid/images/empty.jpg", [])],
    )
    frames = tmp_path / "frames"
    items, manifest = [], []
    for v in range(6):
        for f in range(5):
            name = f"vid{v}_f{f}.jpg"
            items.append((f"images/{name}", ["0 0.5 0.5 0.1 0.1"]))
            manifest.append({"file": f"images/{name}", "group": f"vid{v}", "domain": "night_ir" if v % 2 else "day"})
    _make_source(frames, ["elephant"], items, data_yaml=False, manifest=manifest)

    spec = {
        "name": "t",
        "sources": [
            {
                "name": "wild",
                "path": str(wild),
                "license": "AGPL-3.0",
                "class_map": {"rhino": None},  # redundant with the background list; explicit override still works
            },
            {"name": "frames", "path": str(frames), "license": "own"},
        ],
    }
    out = tmp_path / "out"
    meta = build_dataset.build(spec, out)

    total = sum(s["images"] for s in meta["statistics"].values())
    assert total == 13 + 30
    with open(out / "manifest.csv", newline="", encoding="utf-8") as f:
        rows = list(csv.DictReader(f))
    groups = {}
    for r in rows:
        groups.setdefault(r["group"], set()).add(r["split"])
    assert all(len(s) == 1 for s in groups.values()), "a video was split across splits"

    # elephant→0; buffalo, rhino and zebra boxes dropped, their images kept as background
    all_labels = [line for p in (out / "labels").rglob("*.txt") for line in p.read_text().splitlines()]
    assert {line.split()[0] for line in all_labels} == {"0"}
    assert len(all_labels) == 3 + 30  # wild: w1, w5, w9 are elephants
    assert sum(s["negatives"] for s in meta["statistics"].values()) == 10  # 9 look-alikes + empty.jpg
    assert json.loads((out / "metadata.json").read_text())["sources"][0]["license"] == "AGPL-3.0"
    data = yaml.safe_load((out / "data.yaml").read_text())
    assert data["nc"] == 1 and data["names"] == {0: "elephant"} and "path" not in data
    for split in ("val", "test"):  # val slices for `zogan promote`, test slices for the final check
        slices = sorted(out.glob(f"{split}_*.txt"))
        assert slices, f"expected at least one per-domain {split} slice"
        for txt in slices:
            domain = txt.stem[len(split) + 1 :]
            assert yaml.safe_load((out / f"data_{split}_{domain}.yaml").read_text())[split] == txt.name

    assert DatasetValidator(out / "data.yaml").run() is True

    # Introduce leakage → validator fails
    with open(out / "manifest.csv", "a", newline="", encoding="utf-8") as f:
        moved = "val" if rows[0]["split"] != "val" else "train"
        f.write(f"x.jpg,{moved},{rows[0]['group']},frames,day,own,x\n")
    v = DatasetValidator(out / "data.yaml")
    assert v.run() is False
    assert any("Group leakage" in e for e in v.errors)


def test_build_dataset_rejects_unmapped_classes_and_missing_license(tmp_path):
    src = tmp_path / "src"
    _make_source(src, ["elephant", "truck"], [("images/a.jpg", ["0 0.5 0.5 0.1 0.1"])])
    with pytest.raises(ValueError, match="truck"):
        build_dataset.build({"sources": [{"name": "s", "path": str(src), "license": "x"}]}, tmp_path / "o1")
    with pytest.raises(ValueError, match="license"):
        build_dataset.build({"sources": [{"name": "s", "path": str(src)}]}, tmp_path / "o2")


def test_build_dataset_group_regex_and_overwrite_guard(tmp_path):
    src = tmp_path / "src"
    items = [(f"images/clip{c}_mp4-{f:04d}.jpg", ["0 0.5 0.5 0.1 0.1"]) for c in range(5) for f in range(4)]
    _make_source(src, ["elephant"], items)
    spec = {"sources": [{"name": "s", "path": str(src), "license": "x", "group_regex": r"^(.+?)_mp4"}]}
    out = tmp_path / "out"
    build_dataset.build(spec, out)
    with open(out / "manifest.csv", newline="", encoding="utf-8") as f:
        assert len({r["group"] for r in csv.DictReader(f)}) == 5

    with pytest.raises(FileExistsError):
        build_dataset.build(spec, out)
    build_dataset.build(spec, out, overwrite=True)  # rebuilds its own output

    foreign = tmp_path / "not_a_dataset"
    foreign.mkdir()
    (foreign / "precious.txt").write_text("keep me")
    with pytest.raises(FileExistsError, match="Refusing"):
        build_dataset.build(spec, foreign, overwrite=True)
    assert (foreign / "precious.txt").exists()


# ---------------------------------------------------------------------------
# evaluate_slices (no inference)
# ---------------------------------------------------------------------------
def test_evaluate_slices_finds_slices_and_formats_metrics(tmp_path):
    from zogan.ai import evaluate_slices

    with pytest.raises(FileNotFoundError):
        evaluate_slices.slice_yamls(tmp_path)
    for name in ("data.yaml", "data_test_day.yaml", "data_test_thermal.yaml"):
        (tmp_path / name).write_text("{}")
    assert list(evaluate_slices.slice_yamls(tmp_path)) == ["all", "day", "thermal"]

    box = SimpleNamespace(mp=0.9, mr=0.8, map50=0.85, map=0.6, ap50=[0.85, 0.5], ap_class_index=[0, 2])
    row = evaluate_slices.metrics_row("day", SimpleNamespace(box=box, names={0: "elephant", 2: "cattle"}))
    assert row["per_class_mAP50"] == {"elephant": 0.85, "cattle": 0.5}
    assert "day" in evaluate_slices.format_table([row])


# ---------------------------------------------------------------------------
# Regression tests for the Graphify review of PR #2
# ---------------------------------------------------------------------------
def test_extract_frames_dedupes_repeated_inputs_and_survives_bad_files(tmp_path):
    video = tmp_path / "clip.avi"
    _write_video(video, [_noise(1)] * 3)
    bad = tmp_path / "broken.mp4"
    bad.write_bytes(b"not a video")
    out = tmp_path / "frames"

    assert extract_frames.main([str(bad), str(video), str(video), "--out", str(out), "--fps", "10"]) == 1
    with open(out / "manifest.csv", newline="", encoding="utf-8") as f:
        assert len(list(csv.DictReader(f))) == 1  # good video extracted once despite the bad file and repeat


def test_manifest_is_matched_by_relative_path_not_file_name(tmp_path):
    src = tmp_path / "src"
    items = [(f"{cam}/images/frame_0001.jpg", ["0 0.5 0.5 0.1 0.1"]) for cam in ("camA", "camB")]
    manifest = [
        {"file": "camA/images/frame_0001.jpg", "group": "videoA", "domain": "day"},
        {"file": "camB/images/frame_0001.jpg", "group": "videoB", "domain": "thermal"},
    ]
    _make_source(src, ["elephant"], items, manifest=manifest)
    out = tmp_path / "out"
    build_dataset.build({"sources": [{"name": "s", "path": str(src), "license": "x"}]}, out)
    with open(out / "manifest.csv", newline="", encoding="utf-8") as f:
        got = {r["original"].replace("\\", "/"): (r["group"], r["domain"]) for r in csv.DictReader(f)}
    assert got == {
        "camA/images/frame_0001.jpg": ("s:videoA", "day"),
        "camB/images/frame_0001.jpg": ("s:videoB", "thermal"),
    }


def test_invalid_manifest_domain_is_rejected(tmp_path):
    src = tmp_path / "src"
    _make_source(
        src,
        ["elephant"],
        [("images/a.jpg", [])],
        manifest=[{"file": "images/a.jpg", "group": "v", "domain": "night-ir"}],
    )
    with pytest.raises(ValueError, match="night-ir"):
        build_dataset.build({"sources": [{"name": "s", "path": str(src), "license": "x"}]}, tmp_path / "out")


def test_conflicting_classes_txt_files_are_rejected(tmp_path):
    src = tmp_path / "src"
    _make_source(src, ["elephant"], [("a/images/x.jpg", [])], data_yaml=False)
    (src / "a" / "classes.txt").write_text("elephant\n")  # identical duplicate is fine
    assert build_dataset.read_source_names(src) == ["elephant"]
    (src / "a" / "classes.txt").write_text("person\nelephant\n")
    with pytest.raises(ValueError, match="Conflicting"):
        build_dataset.read_source_names(src)


def test_group_regex_optional_group_falls_back_to_whole_match(tmp_path):
    src = tmp_path / "src"
    items = [("images/seq_01.jpg", []), ("images/seq_02.jpg", []), ("images/clip9_x.jpg", [])]
    _make_source(src, ["elephant"], items)
    spec = {"sources": [{"name": "s", "path": str(src), "license": "x", "group_regex": r"^(clip\d+)?[a-z_]*"}]}
    out = tmp_path / "out"
    build_dataset.build(spec, out)
    with open(out / "manifest.csv", newline="", encoding="utf-8") as f:
        groups = sorted({r["group"] for r in csv.DictReader(f)})
    assert "s:None" not in groups
    assert groups == ["s:clip9", "s:seq_"]


# ---------------------------------------------------------------------------
# Regression tests for the remaining Graphify findings
# ---------------------------------------------------------------------------
def test_validator_reports_manifest_rows_missing_split(tmp_path):
    src = tmp_path / "src"
    _make_source(src, ["elephant"], [("images/a.jpg", ["0 0.5 0.5 0.1 0.1"])])
    out = tmp_path / "out"
    build_dataset.build({"sources": [{"name": "s", "path": str(src), "license": "x"}]}, out)
    with open(out / "manifest.csv", "a", newline="", encoding="utf-8") as f:
        f.write("images/train/x.jpg\n")  # row with no split / group
    v = DatasetValidator(out / "data.yaml")
    assert v.run() is False  # reported, not a TypeError crash
    assert any("missing group or split" in e for e in v.errors)


@pytest.mark.parametrize(
    "ratios", [{"train": 1.2, "val": -0.2, "test": 0.0}, {"train": 0.5, "val": "0.3", "test": 0.2}]
)
def test_invalid_split_ratios_are_rejected(tmp_path, ratios):
    with pytest.raises(ValueError, match="splits"):
        build_dataset.build({"splits": ratios, "sources": []}, tmp_path / "out")


def test_same_stem_different_extension_is_rejected(tmp_path):
    src = tmp_path / "src"
    _make_source(src, ["elephant"], [("images/a.jpg", []), ("images/a.png", [])])
    with pytest.raises(ValueError, match="share one label file"):
        build_dataset.build({"sources": [{"name": "s", "path": str(src), "license": "x"}]}, tmp_path / "out")
    with pytest.raises(ValueError, match="different extensions"):
        autolabel.autolabel(src / "images", "unused.pt")  # fails before loading any model


def test_group_id_differs_when_only_the_end_of_the_file_differs(tmp_path):
    head = b"\0" * (3 << 20)
    a, b = tmp_path / "a" / "rec.mp4", tmp_path / "b" / "rec.mp4"
    for p, tail in ((a, b"AAAA"), (b, b"BBBB")):
        p.parent.mkdir()
        p.write_bytes(head + tail)
    assert extract_frames.group_id(a) != extract_frames.group_id(b)


def test_evaluate_slices_ignores_unknown_slice_files(tmp_path):
    from zogan.ai import evaluate_slices

    for name in ("data.yaml", "data_test_all.yaml", "data_test_bogus.yaml", "data_test_night_ir.yaml"):
        (tmp_path / name).write_text("{}")
    slices = evaluate_slices.slice_yamls(tmp_path)
    assert slices == {"all": tmp_path / "data.yaml", "night_ir": tmp_path / "data_test_night_ir.yaml"}


class _FakeYOLO:
    def __init__(self, path, train_args=None):
        self.path, self.trained = path, False
        self.ckpt = {"train_args": train_args or {}, "optimizer": {"state": 1}, "epoch": 3}

    def train(self, **kwargs):
        self.trained = kwargs
        return SimpleNamespace(save_dir=str(Path(self.path).parent.parent))


def _resume_env(tmp_path, monkeypatch, saved_data):
    from zogan.ai import train

    weights = tmp_path / "runs" / "exp" / "weights"
    weights.mkdir(parents=True)
    (weights / "last.pt").write_bytes(b"x")
    (weights / "best.pt").write_bytes(b"x")
    made = []
    monkeypatch.setattr(train, "YOLO", lambda p: made.append(_FakeYOLO(p, {"data": str(saved_data)})) or made[-1])
    monkeypatch.chdir(tmp_path)
    monkeypatch.setattr(train, "REPO_ROOT", tmp_path)
    return train, made


def test_resume_ignores_missing_base_model_and_data_args(tmp_path, monkeypatch):
    saved = tmp_path / "ds" / "data.yaml"
    saved.parent.mkdir()
    saved.write_text("{}")
    train, made = _resume_env(tmp_path, monkeypatch, saved)
    best = train.train_custom_model(
        model_str="no_such_base.pt",
        data_str="no_such_data.yaml",
        project_dir=str(tmp_path / "runs"),
        exp_name="exp",
        resume=True,
    )
    assert made[0].trained == {"resume": True}
    assert best.name == "best.pt"


def test_resume_fails_clearly_when_checkpoint_dataset_is_missing(tmp_path, monkeypatch, capsys):
    train, made = _resume_env(tmp_path, monkeypatch, tmp_path / "gone" / "data.yaml")
    with pytest.raises(SystemExit):
        train.train_custom_model(project_dir=str(tmp_path / "runs"), exp_name="exp", resume=True)
    assert "dataset is missing" in capsys.readouterr().out
    assert made[0].trained is False


def test_resume_refuses_a_finished_run(tmp_path, monkeypatch, capsys):
    saved = tmp_path / "ds" / "data.yaml"
    saved.parent.mkdir()
    saved.write_text("{}")
    train, made = _resume_env(tmp_path, monkeypatch, saved)
    finished = _FakeYOLO("x", {"data": str(saved)})
    finished.ckpt.update(optimizer=None, epoch=-1)  # what Ultralytics leaves after a completed run
    monkeypatch.setattr(train, "YOLO", lambda p: finished)
    with pytest.raises(SystemExit):
        train.train_custom_model(project_dir=str(tmp_path / "runs"), exp_name="exp", resume=True)
    assert "already finished" in capsys.readouterr().out
    assert finished.trained is False
