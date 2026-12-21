"""Uncertain frames: below-threshold elephants are saved as a labelled dataset source, rate-limited and bounded."""

import csv
from pathlib import Path

import numpy as np

from zogan import config
from zogan.ai.data.build_dataset import build
from zogan.ai.uncertain_frames import UncertainFrameSaver
from tests.test_pipeline import FakeModel, _box, alerts, make_pipeline  # noqa: F401  (alerts is a fixture)

FRAME = np.full((200, 400, 3), 90, dtype=np.uint8)
BOX = {"bbox": (100, 50, 200, 150), "conf": 0.55}


def saver(tmp_path, **kw):
    kw.setdefault("min_conf", 0.4)
    kw.setdefault("min_interval_seconds", 5.0)
    kw.setdefault("repeat_seconds", 600.0)
    return UncertainFrameSaver(tmp_path / "u", camera_id="cam1", **kw)


def test_saves_image_prelabel_classes_and_manifest(tmp_path):
    s = saver(tmp_path)
    image = s.offer(FRAME, [BOX, {"bbox": (0, 0, 10, 10), "conf": 0.2}], now=1_000_000.0)
    assert image is not None and image.is_file()
    label = (tmp_path / "u" / "labels" / f"{image.stem}.txt").read_text().split()
    assert label == ["0", "0.375000", "0.500000", "0.250000", "0.500000"]  # the 0.2 box is below min_conf
    assert (tmp_path / "u" / "classes.txt").read_text() == "elephant\n"
    rows = list(csv.DictReader((tmp_path / "u" / "manifest.csv").read_text(encoding="utf-8").splitlines()))
    assert rows[0]["file"] == f"images/{image.name}" and rows[0]["group"].startswith("cam1_")
    assert rows[0]["source"] == "field_uncertain"


def test_rate_limit_and_repeated_spot_are_skipped(tmp_path):
    s = saver(tmp_path)
    assert s.offer(FRAME, [BOX], now=0.0)
    assert s.offer(FRAME, [{"bbox": (300, 50, 390, 150), "conf": 0.5}], now=2.0) is None  # too soon
    assert s.offer(FRAME, [BOX], now=60.0) is None  # same spot within repeat_seconds: a static look-alike
    assert s.offer(FRAME, [{"bbox": (300, 50, 390, 150), "conf": 0.5}], now=61.0)  # new spot
    assert s.offer(FRAME, [BOX], now=700.0)  # repeat window over
    assert s.saved == 3


def test_disk_quota_deletes_oldest_frames_and_labels(tmp_path):
    s = saver(tmp_path, min_interval_seconds=0.0, repeat_seconds=0.0, max_disk_mb=0.0)
    noisy = np.random.default_rng(0).integers(0, 255, FRAME.shape, dtype=np.uint8)
    for t in range(3):
        s.offer(noisy, [BOX], now=1_000_000.0 + t)
    images = list((tmp_path / "u" / "images").glob("*.jpg"))
    labels = list((tmp_path / "u" / "labels").glob("*.txt"))
    assert len(images) == 1 and len(labels) == 1  # the quota keeps only the newest frame


def test_write_failure_is_logged_not_raised(tmp_path):
    (tmp_path / "u").write_text("a file where the folder should be")
    assert saver(tmp_path).offer(FRAME, [BOX], now=0.0) is None


def test_folder_is_a_build_dataset_source(tmp_path):
    s = saver(tmp_path, min_interval_seconds=0.0)
    s.offer(FRAME, [BOX], now=1_000_000.0)
    s.offer(FRAME, [{"bbox": (300, 20, 390, 120), "conf": 0.5}], now=1_000_001.0)
    spec = {"version": "t", "sources": [{"name": "unc", "path": str(tmp_path / "u"), "license": "own footage"}]}
    meta = build(spec, tmp_path / "ds")
    assert meta  # built without errors
    rows = list(csv.DictReader((tmp_path / "ds" / "manifest.csv").read_text(encoding="utf-8").splitlines()))
    assert len(rows) == 2 and len({r["split"] for r in rows}) == 1  # one camera-day group: one split


def test_pipeline_saves_only_frames_without_a_confirmed_elephant(alerts):  # noqa: F811
    p = make_pipeline(FakeModel([_box(0, 0.5, (100, 100, 200, 200))]), max_frames=3)
    p.run()
    assert len(list(Path(config.UNCERTAIN_FRAME_DIR, "images").glob("*.jpg"))) == 1  # rate-limited to one

    p = make_pipeline(FakeModel([_box(0, 0.95, (10, 10, 90, 90)), _box(0, 0.5, (100, 100, 200, 200))]), max_frames=3)
    p.uncertain_frames.out_dir = Path(config.UNCERTAIN_FRAME_DIR) / "second"
    p.run()
    assert not (Path(config.UNCERTAIN_FRAME_DIR) / "second").exists()
