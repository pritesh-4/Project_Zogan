"""Tests for src/zogan/ai/event_clips.py: rolling buffer, clip lifecycle, disk quota, failure safety."""

import os
import sys
from pathlib import Path

import cv2
import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from zogan.ai.event_clips import EventClipRecorder

FPS = 10


def _frame(i):
    f = np.zeros((48, 64, 3), np.uint8)
    f[:, :, 1] = (i * 7) % 256
    return f


def _recorder(tmp_path, **kw):
    kw = {"pre_seconds": 2.0, "post_seconds": 1.0, "max_seconds": 30.0, "max_disk_mb": 100.0, **kw}
    return EventClipRecorder(tmp_path / "clips", **kw)


def _feed(rec, start, stop):
    """Feeds frames at FPS for t in [start, stop)."""
    for i in range(int(start * FPS), int(stop * FPS)):
        rec.add_frame(_frame(i), i / FPS)


def _frame_count(path):
    cap = cv2.VideoCapture(str(path))
    n = 0
    while cap.read()[0]:
        n += 1
    cap.release()
    return n


def test_clip_holds_pre_roll_and_post_roll_then_stops(tmp_path):
    rec = _recorder(tmp_path)
    _feed(rec, 0, 10)
    paths = rec.trigger(10.0)
    assert paths and rec.recording and rec.current == paths
    _feed(rec, 10.1, 13)  # post_seconds=1.0 → stops at t=11
    assert not rec.recording and rec.current is None

    n = _frame_count(paths["clip_path"])
    assert 2 * FPS <= n <= 2 * FPS + 1 + FPS + 1  # ~2 s pre-roll + ~1 s post-roll, not the full 10 s
    assert Path(paths["thumbnail_path"]).is_file()


def test_triggers_extend_the_open_clip_up_to_the_cap(tmp_path):
    rec = _recorder(tmp_path, max_seconds=3.0)
    _feed(rec, 0, 1)
    first = rec.trigger(1.0)
    for i in range(11, 60):  # elephant keeps being confirmed every frame
        assert rec.trigger(i / FPS) == first
        rec.add_frame(_frame(i), i / FPS)
        if not rec.recording:
            break
    assert not rec.recording, "max_seconds must end a clip even while triggers continue"
    assert len(list((tmp_path / "clips").glob("*.mp4"))) == 1


def test_trigger_with_empty_buffer_does_nothing(tmp_path):
    assert _recorder(tmp_path).trigger(0.0) is None


def test_quota_deletes_oldest_clips_first(tmp_path):
    clips = tmp_path / "clips"
    clips.mkdir()
    for i, name in enumerate(["a", "b", "c"]):
        for suffix in (".mp4", ".jpg"):
            p = clips / f"{name}{suffix}"
            p.write_bytes(b"x" * 400_000)
            t = 1_000_000 + i
            os.utime(p, (t, t))
    rec = _recorder(tmp_path, max_disk_mb=2.0)  # 2.4 MB present → must drop "a" only
    _feed(rec, 0, 1)
    assert rec.trigger(1.0)
    rec.close()
    left = {p.name for p in clips.iterdir()}
    assert "a.mp4" not in left and "a.jpg" not in left
    assert {"b.mp4", "c.mp4", "b.jpg", "c.jpg"} <= left


def test_unwritable_folder_is_logged_not_raised(tmp_path):
    blocker = tmp_path / "clips"
    blocker.write_text("a file where the folder should be")
    rec = EventClipRecorder(blocker, pre_seconds=1, post_seconds=1, max_seconds=5, max_disk_mb=10)
    _feed(rec, 0, 1)
    assert rec.trigger(1.0) is None
    rec.add_frame(_frame(0), 1.1)  # keeps buffering, no exception
    assert not rec.recording
