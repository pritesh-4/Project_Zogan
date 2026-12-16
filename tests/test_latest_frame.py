"""Live sources: a slow detector gets the newest frame, not one that waited in the stream buffer."""

import threading
import time

from zogan.ai import latest_frame
from zogan.ai.latest_frame import LatestFrameReader, open_capture


class CountingCamera:
    """A live camera at ~200 fps whose frames are their own sequence number; fails after `fail_after` frames."""

    def __init__(self, fail_after=None):
        self.n, self.fail_after, self.released = 0, fail_after, False
        self.lock = threading.Lock()

    def isOpened(self):
        return True

    def read(self):
        time.sleep(0.005)
        with self.lock:
            if self.fail_after is not None and self.n >= self.fail_after:
                return False, None
            self.n += 1
            return True, self.n

    def get(self, prop):
        return 25.0

    def release(self):
        self.released = True


def test_slow_reader_gets_the_newest_frame_and_never_the_same_one_twice():
    cam = CountingCamera()
    reader = LatestFrameReader(cam)
    try:
        seen = []
        for _ in range(4):
            ok, frame = reader.read()
            assert ok
            seen.append(frame)
            time.sleep(0.1)  # the detector: ~20 camera frames arrive meanwhile
        ok, frame = reader.read()
        assert cam.n - frame <= 3  # within a frame or two of live
        assert len(set(seen)) == len(seen) and seen == sorted(seen)
        assert reader.get(5) == 25.0  # other capture calls pass through
    finally:
        reader.release()
    assert cam.released


def test_a_failed_camera_read_reaches_the_pipeline():
    reader = LatestFrameReader(CountingCamera(fail_after=3))
    try:
        results = [reader.read()[0] for _ in range(5)]
    finally:
        reader.release()
    assert results[-1] is False  # the pipeline then reconnects, as with a plain capture


def test_only_live_sources_are_wrapped(monkeypatch):
    monkeypatch.setattr(latest_frame.cv2, "VideoCapture", lambda src, *a: CountingCamera())
    live = open_capture(0)
    try:
        assert isinstance(live, LatestFrameReader)
        assert isinstance(open_capture("rtsp://cam/stream"), LatestFrameReader)
        assert isinstance(open_capture("clip.mp4"), CountingCamera)  # files: every frame, in order
    finally:
        live.release()
    monkeypatch.setattr(latest_frame.config, "CAMERA_LATEST_FRAME_ONLY", False)
    assert isinstance(open_capture(0), CountingCamera)
