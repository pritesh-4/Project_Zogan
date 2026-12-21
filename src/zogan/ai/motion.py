"""
Motion gate: skip the detector on frames where nothing in the view changed, to save CPU and power on off-grid sites.

Each frame is shrunk to a small blurred grayscale copy and compared with the copy from the last frame the detector
ran on. The frame has motion when more than `min_area` of its pixels changed by more than `pixel_delta`. Comparing
with the last detector frame (not the previous frame) lets slow movement add up until it counts.

A skipped frame is a frame in which an elephant cannot be seen, so the gate errs towards running the detector:
- after motion, or while the pipeline reports an elephant (`keep_awake`), the detector runs on every frame for
  `hold_seconds`; a standing or slowly grazing elephant hardly changes the image;
- on a still view the detector still runs at least every `max_skip_seconds`, which bounds the extra delay;
- the first frame, and any change of frame size, always runs the detector.
"""

from typing import Optional

import cv2
import numpy as np

from zogan import config


class MotionGate:
    def __init__(
        self,
        width: int = 320,
        pixel_delta: int = 25,
        min_area: float = 0.001,
        hold_seconds: float = 30.0,
        max_skip_seconds: float = 2.0,
    ):
        self.width = max(16, int(width))
        self.pixel_delta = int(pixel_delta)
        self.min_area = float(min_area)
        self.hold_seconds = float(hold_seconds)
        self.max_skip_seconds = float(max_skip_seconds)
        self._reference: Optional[np.ndarray] = None
        self._last_run = float("-inf")
        self._awake_until = float("-inf")
        self.frames = 0
        self.skipped = 0

    @classmethod
    def from_config(cls) -> "MotionGate":
        return cls(
            width=config.MOTION_GATE_WIDTH,
            pixel_delta=config.MOTION_GATE_PIXEL_DELTA,
            min_area=config.MOTION_GATE_MIN_AREA,
            hold_seconds=config.MOTION_GATE_HOLD_SECONDS,
            max_skip_seconds=config.MOTION_GATE_MAX_SKIP_SECONDS,
        )

    def _small(self, frame: np.ndarray) -> np.ndarray:
        h, w = frame.shape[:2]
        size = (self.width, max(1, round(h * self.width / w)))
        gray = frame if frame.ndim == 2 else cv2.cvtColor(frame, cv2.COLOR_BGR2GRAY)
        return cv2.GaussianBlur(cv2.resize(gray, size, interpolation=cv2.INTER_AREA), (5, 5), 0)

    def changed_fraction(self, small: np.ndarray) -> Optional[float]:
        """Share of pixels that differ from the reference by more than pixel_delta; None without a reference."""
        if self._reference is None or self._reference.shape != small.shape:
            return None
        return float(np.count_nonzero(cv2.absdiff(small, self._reference) > self.pixel_delta)) / small.size

    def should_detect(self, frame: np.ndarray, now: float) -> bool:
        """True when the detector must run on this frame. Call once per frame."""
        self.frames += 1
        small = self._small(frame)
        changed = self.changed_fraction(small)
        if changed is not None and changed >= self.min_area:
            self._awake_until = now + self.hold_seconds
        if changed is None or now < self._awake_until or now - self._last_run >= self.max_skip_seconds:
            self._reference, self._last_run = small, now
            return True
        self.skipped += 1
        return False

    def keep_awake(self, now: float) -> None:
        """The pipeline saw an elephant (any confidence): run the detector on every frame for hold_seconds."""
        self._awake_until = max(self._awake_until, now + self.hold_seconds)

    @property
    def duty(self) -> float:
        """Share of frames the detector ran on."""
        return 1.0 - self.skipped / self.frames if self.frames else 1.0
