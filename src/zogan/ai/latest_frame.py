"""
Newest-frame reading for live cameras.

OpenCV queues frames from a webcam or RTSP stream. When the detector is slower than the camera (a Raspberry Pi
CPU at a few FPS against a 25 FPS stream), each read() returns an older queued frame and the pipeline falls
behind the live scene, so alerts come late. LatestFrameReader keeps reading in a background thread and hands
the pipeline only the newest frame. Video files are not wrapped: they are processed frame by frame.
"""

import threading
from typing import Any, Optional, Tuple, Union

import cv2

from zogan import config


class LatestFrameReader:
    """Wraps a capture: read() returns the newest frame not yet returned, waiting for one if needed."""

    def __init__(self, capture, timeout: float = 10.0):
        self._cap = capture
        self._timeout = timeout
        self._cond = threading.Condition()
        self._frame: Optional[Any] = None
        self._fresh = False
        self._failed = False
        self._stop = False
        self._thread = threading.Thread(target=self._run, name="zogan_camera_reader", daemon=True)
        self._thread.start()

    def _run(self) -> None:
        while not self._stop:
            ok, frame = self._cap.read()
            with self._cond:
                if not ok:
                    self._failed = True  # the pipeline sees the failure and reconnects with a new capture
                else:
                    self._frame, self._fresh = frame, True
                self._cond.notify_all()
            if not ok:
                return

    def read(self) -> Tuple[bool, Optional[Any]]:
        with self._cond:
            self._cond.wait_for(lambda: self._fresh or self._failed, timeout=self._timeout)
            if not self._fresh:  # failed, or nothing arrived within the timeout (stalled stream)
                return False, None
            self._fresh = False
            return True, self._frame

    def isOpened(self) -> bool:
        return self._cap.isOpened()

    def release(self) -> None:
        self._stop = True
        self._thread.join(timeout=2.0)  # a stalled network read may not return; release anyway
        self._cap.release()

    def __getattr__(self, name):  # get/set and other capture calls go to the real capture
        return getattr(self._cap, name)


def is_stream_url(source) -> bool:
    """True for network sources such as rtsp://, http:// or udp:// URLs."""
    return isinstance(source, str) and "://" in source


def open_capture(source: Union[int, str]):
    """cv2.VideoCapture, wrapped in LatestFrameReader for live sources (camera index or stream URL)."""
    cap = cv2.VideoCapture(source)
    live = not isinstance(source, str) or is_stream_url(source)
    if live and config.CAMERA_LATEST_FRAME_ONLY and cap.isOpened():
        return LatestFrameReader(cap)
    return cap
