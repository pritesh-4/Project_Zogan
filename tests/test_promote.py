"""Promotion rule: a candidate model replaces the active one only if it is no worse on every test slice."""

import pytest
import cv2
import numpy as np
import yaml

from zogan import config
from zogan.ai import promote
from zogan.ai.model_manager import file_sha256


def row(slice_, active, candidate):
    return {
        "slice": slice_,
        "active": dict(zip(("found", "false"), active)),
        "candidate": dict(zip(("found", "false"), candidate)),
    }


def test_candidate_must_be_no_worse_everywhere_and_better_somewhere():
    ok, _ = promote.decide([row("a", (80, 2), (85, 2)), row("b", (10, 1), (10, 0))])
    assert ok

    ok, reasons = promote.decide([row("a", (80, 2), (90, 0)), row("b", (10, 1), (9, 0))])  # misses one in b
    assert not ok and any("b" in r and "fewer elephants" in r for r in reasons)

    ok, reasons = promote.decide([row("a", (80, 2), (80, 3))])
    assert not ok and any("more false" in r for r in reasons)

    ok, reasons = promote.decide([row("a", (80, 2), (80, 2))])  # a tie gives no reason to change
    assert not ok and any("not better" in r for r in reasons)

    assert promote.decide([])[0] is False


def _dataset(tmp_path, name, n_elephants, splits=("val",)):
    """One-image YOLO dataset with n elephant boxes side by side (class 1, as in African Wildlife)."""
    root = tmp_path / name
    cfg = {"names": {0: "zebra", 1: "elephant"}}
    for split in splits:
        (root / "images" / split).mkdir(parents=True)
        (root / "labels" / split).mkdir(parents=True)
        cv2.imwrite(str(root / "images" / split / "a.jpg"), np.zeros((100, 400, 3), np.uint8))
        lines = [f"1 {0.125 + 0.25 * i} 0.5 0.2 0.8" for i in range(n_elephants)]
        (root / "labels" / split / "a.txt").write_text("\n".join(lines), encoding="utf-8")
        cfg[split] = f"images/{split}"
    data = root / "data.yaml"
    data.write_text(yaml.safe_dump(cfg), encoding="utf-8")
    return data


def _boxes(n):
    return [(0.9, (10 + 100 * i, 10, 90 + 100 * i, 90)) for i in range(n)]


def test_compare_counts_found_and_false_per_slice(tmp_path):
    slices = {"one": _dataset(tmp_path, "one", 2), "two": _dataset(tmp_path, "two", 3)}
    rows = promote.compare(slices, active=lambda img: _boxes(1), candidate=lambda img: _boxes(4))
    by = {r["slice"]: r for r in rows}
    assert by["one"]["elephants"] == 2
    assert by["one"]["active"] == {"found": 1, "false": 0}
    assert by["one"]["candidate"] == {"found": 2, "false": 2}
    assert by["two"]["candidate"] == {"found": 3, "false": 1}


def test_main_applies_a_passing_candidate_to_the_device_config(tmp_path, monkeypatch):
    data = _dataset(tmp_path, "one", 2)
    candidate = tmp_path / "cand.pt"
    candidate.write_bytes(b"candidate weights")
    device = tmp_path / "device.yaml"
    device.write_text("", encoding="utf-8")
    monkeypatch.setenv("ZOGAN_DEVICE_CONFIG", str(device))
    monkeypatch.setattr(promote, "detector_predict", lambda w: lambda img: _boxes(2 if w == str(candidate) else 1))

    assert promote.main(["--candidate", str(candidate), "--test", str(data), "--apply"]) == 0
    saved = yaml.safe_load(device.read_text(encoding="utf-8"))
    assert saved == {"CUSTOM_MODEL_PATH": str(candidate), "CUSTOM_MODEL_SHA256": file_sha256(str(candidate))}


def test_main_refuses_a_worse_candidate_and_changes_nothing(tmp_path, monkeypatch):
    data = _dataset(tmp_path, "one", 2)
    candidate = tmp_path / "cand.pt"
    candidate.write_bytes(b"candidate weights")
    device = tmp_path / "device.yaml"
    device.write_text("", encoding="utf-8")
    monkeypatch.setenv("ZOGAN_DEVICE_CONFIG", str(device))
    monkeypatch.setattr(promote, "detector_predict", lambda w: lambda img: _boxes(1 if w == str(candidate) else 2))
    report = tmp_path / "report.json"

    assert promote.main(["--candidate", str(candidate), "--test", str(data), "--apply", "--json", str(report)]) == 1
    assert device.read_text(encoding="utf-8") == ""
    assert report.is_file()
    assert config.CUSTOM_MODEL_PATH == "models/elephant_v2/best.pt"


def test_candidates_are_chosen_on_val_and_test_is_kept_for_the_final_check(tmp_path, monkeypatch):
    candidate = tmp_path / "cand.pt"
    candidate.write_bytes(b"candidate weights")
    monkeypatch.setattr(promote, "detector_predict", lambda w: lambda img: _boxes(2 if w == str(candidate) else 1))
    val_only = _dataset(tmp_path, "val_only", 2)
    test_only = _dataset(tmp_path, "test_only", 2, splits=("test",))

    assert promote.main(["--candidate", str(candidate), "--test", str(val_only)]) == 0
    with pytest.raises(ValueError, match="no 'val' split"):  # the default never reads test
        promote.main(["--candidate", str(candidate), "--test", str(test_only)])
    assert promote.main(["--candidate", str(candidate), "--test", str(test_only), "--split", "test"]) == 0
