"""
Privacy (src/zogan/ai/privacy.py): people pixelated in clips, thumbnails and uncertain frames; nothing unblurred kept
when people cannot be looked for; stored media expire after PRIVACY_RETENTION_DAYS.
"""

import os
import time
from pathlib import Path

import cv2
import numpy as np
import pytest

from zogan import config
from zogan.ai.event_clips import PART_SUFFIX, EventClipRecorder
from zogan.ai.privacy import PersonBlurrer, pixelate, prune_expired_media
from zogan.ai.uncertain_frames import UncertainFrameSaver

PERSON = (20, 10, 44, 58)  # x1, y1, x2, y2 in the 64x96 test frames


def _frame(i=0):
    """Noise, so a pixelated region is measurably flatter than the rest."""
    rng = np.random.default_rng(i)
    return rng.integers(0, 256, (72, 96, 3), dtype=np.uint8)


def _detail(img, box):
    x1, y1, x2, y2 = box
    return float(cv2.Laplacian(cv2.cvtColor(img[y1:y2, x1:x2], cv2.COLOR_BGR2GRAY), cv2.CV_64F).var())


def _blurrer(boxes=(PERSON,), every=1):
    return PersonBlurrer(find_people=lambda frame: list(boxes), every_n_frames=every)


def _broken():
    def fail(frame):
        raise RuntimeError("person model missing")

    return PersonBlurrer(find_people=fail)


def test_pixelate_removes_detail_inside_the_box_only():
    img = _frame()
    before_out = _detail(img, (60, 0, 96, 72))
    pixelate(img, [PERSON], pad=0.0)

    assert _detail(img, PERSON) < 0.2 * _detail(_frame(), PERSON)
    assert _detail(img, (60, 0, 96, 72)) == pytest.approx(before_out)


def _feed(rec, start, stop, fps=10):
    for i in range(int(start * fps), int(stop * fps)):
        rec.add_frame(_frame(i), i / fps)


def _frames(path):
    cap = cv2.VideoCapture(str(path))
    out = []
    while True:
        ok, f = cap.read()
        if not ok:
            break
        out.append(f)
    cap.release()
    return out


def test_clip_and_thumbnail_are_blurred_and_no_raw_part_is_left(tmp_path):
    rec = EventClipRecorder(
        tmp_path / "clips", pre_seconds=1.0, post_seconds=0.5, max_seconds=30, max_disk_mb=100, blurrer=_blurrer()
    )
    _feed(rec, 0, 2)
    paths = rec.trigger(2.0)
    _feed(rec, 2.1, 3)
    rec.close()  # waits for the background blur

    frames = _frames(paths["clip_path"])
    assert len(frames) > 5
    raw = _frame(5)
    for f in frames:
        assert _detail(f, PERSON) < 0.3 * _detail(raw, PERSON)
    assert _detail(cv2.imread(paths["thumbnail_path"]), PERSON) < 0.3 * _detail(raw, PERSON)
    assert not list((tmp_path / "clips").glob(f"*{PART_SUFFIX}")) and not list((tmp_path / "clips").glob("*.tmp.mp4"))


def test_no_clip_or_thumbnail_is_kept_when_people_cannot_be_looked_for(tmp_path):
    rec = EventClipRecorder(
        tmp_path / "clips", pre_seconds=1.0, post_seconds=0.5, max_seconds=30, max_disk_mb=100, blurrer=_broken()
    )
    _feed(rec, 0, 2)

    assert rec.trigger(2.0) is None
    rec.close()
    assert not list((tmp_path / "clips").glob("*"))


def test_a_clip_whose_blur_fails_later_is_deleted_not_kept_raw(tmp_path):
    calls = {"n": 0}

    def thumbnail_ok_then_fail(frame):
        calls["n"] += 1
        if calls["n"] > 1:
            raise RuntimeError("model crashed")
        return [PERSON]

    rec = EventClipRecorder(
        tmp_path / "clips",
        pre_seconds=1.0,
        post_seconds=0.5,
        max_seconds=30,
        max_disk_mb=100,
        blurrer=PersonBlurrer(find_people=thumbnail_ok_then_fail),
    )
    _feed(rec, 0, 2)
    paths = rec.trigger(2.0)
    _feed(rec, 2.1, 3)
    rec.close()

    assert not Path(paths["clip_path"]).exists()
    assert not list((tmp_path / "clips").glob("*.mp4"))


def test_parts_left_by_a_crash_are_blurred_at_the_next_start(tmp_path):
    clips = tmp_path / "clips"
    clips.mkdir()
    part = clips / f"20261221-100000-000{PART_SUFFIX}"
    writer = cv2.VideoWriter(str(part), cv2.VideoWriter_fourcc(*"mp4v"), 10, (96, 72))
    for i in range(6):
        writer.write(_frame(i))
    writer.release()

    rec = EventClipRecorder(clips, pre_seconds=1, post_seconds=1, max_seconds=30, max_disk_mb=100, blurrer=_blurrer())
    rec.close()

    assert not part.exists()
    frames = _frames(clips / "20261221-100000-000.mp4")
    assert len(frames) == 6 and _detail(frames[0], PERSON) < 0.3 * _detail(_frame(0), PERSON)


def test_people_between_looks_stay_covered(tmp_path):
    """Looking every 3rd frame: the frames between reuse the last boxes."""
    src, dst = tmp_path / "in.mp4", tmp_path / "out.mp4"
    writer = cv2.VideoWriter(str(src), cv2.VideoWriter_fourcc(*"mp4v"), 10, (96, 72))
    for i in range(7):
        writer.write(_frame(i))
    writer.release()
    looked = []

    def find(frame):
        looked.append(1)
        return [PERSON]

    assert PersonBlurrer(find_people=find, every_n_frames=3).blur_video(src, dst) == 7
    assert len(looked) == 3  # frames 0, 3, 6
    for i, f in enumerate(_frames(dst)):
        assert _detail(f, PERSON) < 0.3 * _detail(_frame(i), PERSON)


def test_uncertain_frames_are_blurred_or_not_saved(tmp_path):
    box = [{"bbox": (60, 20, 90, 60), "conf": 0.5}]
    saver = UncertainFrameSaver(tmp_path / "ok", min_conf=0.4, blurrer=_blurrer())
    original = _frame()
    path = saver.offer(original, box, now=1000.0)

    assert path is not None and _detail(cv2.imread(str(path)), PERSON) < 0.3 * _detail(original, PERSON)
    assert _detail(original, PERSON) == pytest.approx(_detail(_frame(), PERSON))  # the pipeline's frame untouched

    broken = UncertainFrameSaver(tmp_path / "broken", min_conf=0.4, blurrer=_broken())
    assert broken.offer(_frame(), box, now=1000.0) is None
    assert not list((tmp_path / "broken").rglob("*.jpg"))


def test_retention_deletes_old_media_and_their_labels(tmp_path, monkeypatch):
    monkeypatch.setattr(config, "EVENT_CLIP_DIR", str(tmp_path / "clips"))
    monkeypatch.setattr(config, "UNCERTAIN_FRAME_DIR", str(tmp_path / "uncertain"))
    monkeypatch.setattr(config, "PRIVACY_RETENTION_DAYS", 30.0)
    now = time.time()
    old, new = now - 31 * 86400, now - 29 * 86400
    files = {
        "clips/a.mp4": old,
        "clips/a.jpg": old,
        "clips/b.mp4": new,
        "uncertain/images/x.jpg": old,
        "uncertain/labels/x.txt": new,  # edited later by a labeller: still goes with its image
        "uncertain/images/y.jpg": new,
        "uncertain/labels/y.txt": new,
        "uncertain/manifest.csv": old,
    }
    for rel, mtime in files.items():
        p = tmp_path / rel
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text("x")
        os.utime(p, (mtime, mtime))

    assert prune_expired_media(now) == 3
    left = sorted(p.relative_to(tmp_path).as_posix() for p in tmp_path.rglob("*") if p.is_file())
    assert left == ["clips/b.mp4", "uncertain/images/y.jpg", "uncertain/labels/y.txt", "uncertain/manifest.csv"]

    monkeypatch.setattr(config, "PRIVACY_RETENTION_DAYS", 0)
    os.utime(tmp_path / "clips/b.mp4", (old, old))
    assert prune_expired_media(now) == 0  # 0 = keep until the disk quotas


def test_model_load_failure_is_not_retried_on_every_frame(monkeypatch, tmp_path):
    import zogan.ai.detector as detector

    loads = []

    def fail(path):
        loads.append(path)
        raise ValueError("broken weights")

    monkeypatch.setattr(detector, "load_model", fail)
    broken = tmp_path / "broken.pt"
    broken.write_bytes(b"x")
    blurrer = PersonBlurrer(model_path=str(broken))
    for _ in range(3):
        with pytest.raises(Exception):
            blurrer.blur(_frame())
    assert len(loads) == 1


def test_the_default_person_model_finds_real_people():
    """The shipped COCO model (PRIVACY_PERSON_MODEL) on Ultralytics' bundled street photo."""
    ultralytics = pytest.importorskip("ultralytics")
    photo = Path(ultralytics.__file__).parent / "assets" / "bus.jpg"
    model = Path(config.PROJECT_ROOT) / config.PRETRAINED_MODEL_PATH
    if not photo.is_file() or not model.is_file():
        pytest.skip("bus.jpg or the COCO model is not available")
    img = cv2.imread(str(photo))

    found = PersonBlurrer(model_path=str(model)).blur(img)

    assert found >= 3  # four people walk past the bus
