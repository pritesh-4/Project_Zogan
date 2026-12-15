"""
=============================================================================
🐘 PROJECT ZOGAN — AUTOMATED TEST SUITE FOR PHASE 3.1
=============================================================================

Verifies the dataset tools on temporary mock data:
1. Validator error detection (missing/orphaned labels, bad lines, bad class ids, backgrounds)
2. Visualizer execution on a sample image + annotation

Usage:
    python test_dataset_validator.py
=============================================================================
"""

import shutil
import os
import subprocess
import sys
import tempfile
from pathlib import Path

# Ensure repository root is on sys.path
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

import cv2
import numpy as np
import yaml

# Ensure UTF-8 output
if hasattr(sys.stdout, "reconfigure"):
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")

REPO_ROOT = Path(__file__).resolve().parent.parent


def _subprocess_env():
    """Child processes need src/ on the path too (pytest's pythonpath setting only covers this process)."""
    env = dict(os.environ)
    src = str(REPO_ROOT / "src")
    env["PYTHONPATH"] = src + os.pathsep + env.get("PYTHONPATH", "") if env.get("PYTHONPATH") else src
    return env


def run_cmd(cmd_list, cwd=None):
    """Executes a subprocess command and returns (returncode, stdout, stderr)."""
    res = subprocess.run(
        cmd_list,
        cwd=cwd or REPO_ROOT,
        env=_subprocess_env(),
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        text=True,
        encoding="utf-8",
        errors="replace",
    )
    return res.returncode, res.stdout, res.stderr


def test_validator_error_cases():
    print("\n--- TEST 5: Validator Error Detection (Mock Scenarios) ---")
    # Create an isolated temporary test directory
    temp_dir = Path(tempfile.mkdtemp(prefix="zogan_dataset_test_"))
    try:
        images_train = temp_dir / "images" / "train"
        labels_train = temp_dir / "labels" / "train"
        images_train.mkdir(parents=True)
        labels_train.mkdir(parents=True)

        for split in ["val", "test"]:
            (temp_dir / "images" / split).mkdir(parents=True)
            (temp_dir / "labels" / split).mkdir(parents=True)

        # Create dummy image (100x100 black square)
        dummy_img = np.zeros((100, 100, 3), dtype=np.uint8)

        # 1. Valid case
        cv2.imwrite(str(images_train / "valid_001.jpg"), dummy_img)
        (labels_train / "valid_001.txt").write_text("0 0.500 0.500 0.300 0.400\n", encoding="utf-8")

        # 2. Valid background case (empty label file)
        cv2.imwrite(str(images_train / "bg_001.jpg"), dummy_img)
        (labels_train / "bg_001.txt").write_text("", encoding="utf-8")

        mock_yaml = temp_dir / "data.yaml"
        mock_config = {
            "path": str(temp_dir),
            "train": "images/train",
            "val": "images/val",
            "test": "images/test",
            "nc": 1,
            "names": {0: "elephant"},
        }
        with open(mock_yaml, "w", encoding="utf-8") as f:
            yaml.dump(mock_config, f)

        # Check valid mock dataset
        code, stdout, _ = run_cmd([sys.executable, "-m", "zogan.ai.validate_dataset", "--data", str(mock_yaml)])
        assert code == 0 and "STATUS: PASSED" in stdout, "Mock valid dataset failed validation!"
        assert "Total elephant boxes:              1" in stdout or "Total elephant boxes" in stdout
        print("  ✓ Mock valid sample + background image: PASSED")

        # 3. Missing label case
        cv2.imwrite(str(images_train / "no_label.jpg"), dummy_img)
        code, stdout, _ = run_cmd([sys.executable, "-m", "zogan.ai.validate_dataset", "--data", str(mock_yaml)])
        assert code == 1 and "STATUS: FAILED" in stdout, "Validator failed to flag missing label!"
        assert "Missing label file" in stdout
        print("  ✓ Missing label file correctly detected: FAILED as expected")
        (images_train / "no_label.jpg").unlink()

        # 4. Orphaned label case
        (labels_train / "orphan.txt").write_text("0 0.5 0.5 0.2 0.2\n", encoding="utf-8")
        code, stdout, _ = run_cmd([sys.executable, "-m", "zogan.ai.validate_dataset", "--data", str(mock_yaml)])
        assert code == 1 and "STATUS: FAILED" in stdout, "Validator failed to flag orphaned label!"
        assert "Orphaned label file" in stdout
        print("  ✓ Orphaned label file correctly detected: FAILED as expected")
        (labels_train / "orphan.txt").unlink()

        # 5. Malformed annotation line (4 tokens instead of 5)
        (labels_train / "valid_001.txt").write_text("0 0.5 0.5 0.2\n", encoding="utf-8")
        code, stdout, _ = run_cmd([sys.executable, "-m", "zogan.ai.validate_dataset", "--data", str(mock_yaml)])
        assert code == 1 and "STATUS: FAILED" in stdout, "Validator failed to flag malformed line!"
        assert "Malformed annotation" in stdout
        print("  ✓ Malformed annotation line (4 values) correctly detected: FAILED as expected")

        # 6. Out of bounds coordinate (x_center = 1.45)
        (labels_train / "valid_001.txt").write_text("0 1.45 0.5 0.2 0.2\n", encoding="utf-8")
        code, stdout, _ = run_cmd([sys.executable, "-m", "zogan.ai.validate_dataset", "--data", str(mock_yaml)])
        assert code == 1 and "STATUS: FAILED" in stdout, "Validator failed to flag out-of-bounds coordinate!"
        assert "Invalid coordinates" in stdout
        print("  ✓ Out-of-bounds coordinate correctly detected: FAILED as expected")

        # 7. Invalid class ID (class 2 when nc=1)
        (labels_train / "valid_001.txt").write_text("2 0.5 0.5 0.2 0.2\n", encoding="utf-8")
        code, stdout, _ = run_cmd([sys.executable, "-m", "zogan.ai.validate_dataset", "--data", str(mock_yaml)])
        assert code == 1 and "STATUS: FAILED" in stdout, "Validator failed to flag invalid class ID!"
        assert "Class ID" in stdout and "out of range" in stdout
        print("  ✓ Invalid class ID correctly detected: FAILED as expected")

    finally:
        shutil.rmtree(temp_dir, ignore_errors=True)
    print("✓ All validation error checks verified successfully.")


def test_visualizer():
    print("\n--- TEST 6: Visualizer Execution ---")
    temp_dir = Path(tempfile.mkdtemp(prefix="zogan_vis_test_"))
    try:
        dummy_img = np.zeros((200, 300, 3), dtype=np.uint8)
        img_path = temp_dir / "test_elephant.jpg"
        lbl_path = temp_dir / "test_elephant.txt"
        out_path = temp_dir / "preview.jpg"

        cv2.imwrite(str(img_path), dummy_img)
        lbl_path.write_text("0 0.500 0.500 0.400 0.600\n", encoding="utf-8")

        code, stdout, stderr = run_cmd(
            [
                sys.executable,
                "-m",
                "zogan.ai.visualize_dataset",
                str(img_path),
                "--save",
                str(out_path),
                "--no-show",
            ]
        )
        assert code == 0, f"Visualizer exited with error: {stderr}\n{stdout}"
        assert out_path.exists(), f"Visualizer did not generate output at {out_path}"
        print(f"  ✓ Visualizer generated annotated image: {out_path}")
    finally:
        shutil.rmtree(temp_dir, ignore_errors=True)
    print("✓ Visualizer test passed.")


def main():
    print("============================================================")
    print("🐘 RUNNING PROJECT ZOGAN PHASE 3.1 TEST SUITE")
    print("============================================================")
    test_validator_error_cases()
    test_visualizer()
    print("\n============================================================")
    print("🎉 ALL PHASE 3.1 TESTS PASSED SUCCESSFULLY!")
    print("============================================================")


def _make_dataset(root, train="images/train"):
    for split in ("train", "val", "test"):
        (root / "images" / split).mkdir(parents=True, exist_ok=True)
        (root / "labels" / split).mkdir(parents=True, exist_ok=True)
    (root / "data.yaml").write_text(
        yaml.safe_dump({"nc": 1, "names": {0: "elephant"}, "train": train, "val": "images/val", "test": "images/test"}),
        encoding="utf-8",
    )
    return root / "data.yaml"


def test_image_folder_outside_the_dataset_is_reported_not_a_crash(tmp_path):
    from zogan.ai.validate_dataset import DatasetValidator

    outside = tmp_path / "elsewhere"
    outside.mkdir()
    cv2.imwrite(str(outside / "unlabelled.jpg"), np.zeros((8, 8, 3), dtype=np.uint8))
    (outside / "notes.pdf").write_bytes(b"%PDF")
    v = DatasetValidator(_make_dataset(tmp_path / "ds", train=str(outside)))
    assert v.run() is False
    assert any("Missing label file" in e and "unlabelled.jpg" in e for e in v.errors)
    assert any("notes.pdf" in w for w in v.warnings)


def test_list_valued_split_is_a_validation_error(tmp_path):
    from zogan.ai.validate_dataset import DatasetValidator

    v = DatasetValidator(_make_dataset(tmp_path, train=["images/train", "images/more"]))
    assert v.run() is False
    assert sum("must be one non-empty folder path" in e for e in v.errors) == 1


def test_manifest_with_a_byte_order_mark_still_checks_group_leakage(tmp_path):
    from zogan.ai.validate_dataset import DatasetValidator

    data = _make_dataset(tmp_path)
    (tmp_path / "manifest.csv").write_text("group,split\nvid1,train\nvid1,test\n", encoding="utf-8-sig")
    v = DatasetValidator(data)
    v.run()
    assert any("Group leakage" in e and "vid1" in e for e in v.errors)


def test_split_path_that_is_a_file_is_reported_not_a_crash(tmp_path):
    from zogan.ai.validate_dataset import DatasetValidator

    data = _make_dataset(tmp_path, train="images/train.txt")
    (tmp_path / "images" / "train.txt").write_text("a list of images\n", encoding="utf-8")
    v = DatasetValidator(data)
    assert v.run() is False
    assert any("is a file, not a folder" in e for e in v.errors)


def test_empty_split_path_is_a_validation_error(tmp_path):
    from zogan.ai.validate_dataset import DatasetValidator

    v = DatasetValidator(_make_dataset(tmp_path, train=""))
    assert v.run() is False
    assert any("non-empty folder path" in e for e in v.errors)


def test_labels_beside_a_custom_image_folder_are_found(tmp_path):
    from zogan.ai.validate_dataset import DatasetValidator

    elsewhere = tmp_path / "camera_trap"
    (elsewhere / "images" / "train").mkdir(parents=True)
    (elsewhere / "labels" / "train").mkdir(parents=True)
    cv2.imwrite(str(elsewhere / "images" / "train" / "a.jpg"), np.zeros((8, 8, 3), dtype=np.uint8))
    (elsewhere / "labels" / "train" / "a.txt").write_text("0 0.5 0.5 0.2 0.2\n", encoding="utf-8")
    v = DatasetValidator(_make_dataset(tmp_path / "ds", train=str(elsewhere / "images" / "train")))
    v.run()
    assert not [e for e in v.errors if "label" in e.lower()], v.errors


def test_an_images_folder_above_the_dataset_is_not_used_for_labels(tmp_path):
    from zogan.ai.validate_dataset import DatasetValidator

    root = tmp_path / "images" / "my_dataset"  # the whole dataset lives under a folder named "images"
    data = _make_dataset(root, train="frames/train")  # and this split's path has no "images" of its own
    (root / "frames" / "train").mkdir(parents=True)
    (root / "labels" / "train").rmdir()
    v = DatasetValidator(data)
    v.run()
    assert any(str(root / "labels" / "train") in e for e in v.errors), v.errors


if __name__ == "__main__":  # running the file directly runs every test in it, through pytest
    import pytest

    raise SystemExit(pytest.main([__file__, "-v"]))
