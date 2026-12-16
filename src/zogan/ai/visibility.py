"""
"Can the camera see?" A no-detection frame in fog looks exactly like a frame with no elephant, so the pipeline
needs to know the difference.

measure(frame) takes a few cheap image statistics on a small grayscale copy. VisibilityMonitor turns them into
CLEAR / POOR / BLIND with reasons, only after a condition has held for VISIBILITY_SUSTAIN_SECONDS (a passing
dust cloud or one raindrop must not flap the state):

  DARK     too little light (an RGB camera at night without IR)
  HAZE     fog, dust or smoke: contrast far below the reference view
  BLUR     rain or condensation on the lens, or out of focus: sharpness far below the reference
  BLOCKED  most of the view is dark and textureless (lens covered, mud, a leaf)
  MOVED    the view no longer lines up with the reference frame the zones were drawn on
  FROZEN   a live feed delivering identical frames (stuck encoder)

With a reference frame (VISIBILITY_REFERENCE_IMAGE, saved by src/zogan/commands/draw_zones.py) contrast and sharpness are
judged relative to this camera's own clear view; without one, absolute fallbacks apply. The DARK and BLUR defaults
were set with src/zogan/ai/weather_benchmark.py on synthetic weather; the rest are untested starting values. Heavy
rain, snow and compression hurt detection without moving these metrics.
"""

import time
import zlib
from dataclasses import asdict, dataclass
from datetime import datetime, timezone
from pathlib import Path
from typing import Callable, List, Optional, Tuple

import cv2
import numpy as np

from zogan import config

CLEAR, POOR, BLIND = "CLEAR", "POOR", "BLIND"
RANK = {CLEAR: 0, POOR: 1, BLIND: 2}
DARK, HAZE, BLUR, BLOCKED, MOVED, FROZEN = "DARK", "HAZE", "BLUR", "BLOCKED", "MOVED", "FROZEN"
REASON_TEXT = {
    DARK: "too dark",
    HAZE: "fog, dust or smoke",
    BLUR: "blurred (rain or condensation on the lens?)",
    BLOCKED: "view blocked (lens covered or dirty)",
    MOVED: "camera moved: the drawn zones no longer match",
    FROZEN: "video frozen",
}
WORK_WIDTH = 320
TILE = 16


@dataclass
class VisibilityMetrics:
    brightness: float  # mean gray level, 0-255
    contrast: float  # RMS contrast (std of gray)
    sharpness: float  # variance of the Laplacian
    haze: float  # dark-channel mean, 0-1 (high in fog and dust)
    blocked_fraction: float  # share of tiles that are dark and flat
    motion: Optional[float] = None  # mean abs difference from the previous sample

    def to_dict(self) -> dict:
        return {k: (round(v, 3) if isinstance(v, float) else v) for k, v in asdict(self).items()}


def _small(frame: np.ndarray) -> np.ndarray:
    h, w = frame.shape[:2]
    if w <= WORK_WIDTH:
        return frame
    return cv2.resize(frame, (WORK_WIDTH, max(1, int(h * WORK_WIDTH / w))), interpolation=cv2.INTER_AREA)


def _gray(small: np.ndarray) -> np.ndarray:
    return cv2.cvtColor(small, cv2.COLOR_BGR2GRAY) if small.ndim == 3 else small


def measure(frame: np.ndarray, previous_gray: Optional[np.ndarray] = None) -> Tuple[VisibilityMetrics, np.ndarray]:
    """Metrics for one frame, plus its small grayscale copy (pass it back as previous_gray next time)."""
    small = _small(frame)
    gray = _gray(small)
    g = gray.astype(np.float32)
    dark = small.min(axis=2) if small.ndim == 3 else small
    dark = cv2.erode(dark, np.ones((7, 7), np.uint8))
    h, w = gray.shape
    th, tw = h // TILE, w // TILE
    tiles = g[: th * TILE, : tw * TILE].reshape(th, TILE, tw, TILE).swapaxes(1, 2).reshape(th, tw, -1)
    flat_dark = (tiles.std(axis=2) < 3.0) & (tiles.mean(axis=2) < 60)
    motion = None
    if previous_gray is not None and previous_gray.shape == gray.shape:
        motion = float(np.abs(g - previous_gray.astype(np.float32)).mean())
    metrics = VisibilityMetrics(
        brightness=float(g.mean()),
        contrast=float(g.std()),
        sharpness=float(cv2.Laplacian(gray, cv2.CV_64F).var()),
        haze=float(dark.mean() / 255.0),
        blocked_fraction=float(flat_dark.mean()) if flat_dark.size else 0.0,
        motion=motion,
    )
    return metrics, gray


def view_shift(reference_gray: np.ndarray, gray: np.ndarray) -> Tuple[float, float]:
    """(shift as a fraction of the frame width, match strength 0-1) between two small grayscale frames."""
    if reference_gray.shape != gray.shape:
        gray = cv2.resize(gray, (reference_gray.shape[1], reference_gray.shape[0]))
    win = cv2.createHanningWindow(gray.shape[::-1], cv2.CV_32F)
    (dx, dy), response = cv2.phaseCorrelate(reference_gray.astype(np.float32), gray.astype(np.float32), win)
    return float(np.hypot(dx, dy) / gray.shape[1]), float(response)


class VisibilityMonitor:
    def __init__(
        self,
        reference: Optional[np.ndarray] = None,
        live: bool = True,
        clock: Callable[[], float] = time.time,
    ):
        self.live = live
        self.clock = clock
        self.reference_metrics: Optional[VisibilityMetrics] = None
        self.reference_gray: Optional[np.ndarray] = None
        if reference is not None:
            self.reference_metrics, self.reference_gray = measure(reference)
        self.state = CLEAR
        self.reasons: List[str] = []
        self.since: float = self.clock()
        self.metrics: Optional[VisibilityMetrics] = None
        self._prev_gray: Optional[np.ndarray] = None
        self._last_sample: Optional[float] = None
        self._candidate: Tuple[str, Tuple[str, ...]] = (CLEAR, ())
        self._candidate_since: Optional[float] = None
        self._prev_crc: Optional[int] = None

    @classmethod
    def from_config(cls, live: bool = True, clock: Callable[[], float] = time.time) -> "VisibilityMonitor":
        ref = None
        path = config.VISIBILITY_REFERENCE_IMAGE
        if path:
            ref = cv2.imread(str(Path(path)))
            if ref is None:
                print(f"[VISIBILITY] Reference image not readable: {path}. Using absolute thresholds.")
        return cls(reference=ref, live=live, clock=clock)

    # ------------------------------------------------------------------ judging one sample

    def assess(self, m: VisibilityMetrics, gray: Optional[np.ndarray] = None) -> Tuple[str, List[str]]:
        """Instantaneous state and reasons for one sample (no hysteresis)."""
        found = []  # (reason, level)

        def grade(value, poor, blind, below=True):
            if below:
                return BLIND if value < blind else POOR if value < poor else None
            return BLIND if value > blind else POOR if value > poor else None

        ref = self.reference_metrics
        level = grade(m.brightness, config.VISIBILITY_DARK_POOR, config.VISIBILITY_DARK_BLIND)
        if level:
            found.append((DARK, level))
        else:  # contrast and sharpness drop in the dark anyway: only judge them in light
            if ref is not None and ref.contrast > 1:
                level = grade(
                    m.contrast / ref.contrast, config.VISIBILITY_CONTRAST_POOR, config.VISIBILITY_CONTRAST_BLIND
                )
            else:
                level = grade(m.contrast, config.VISIBILITY_ABS_CONTRAST_POOR, config.VISIBILITY_ABS_CONTRAST_BLIND)
            if level:
                found.append((HAZE, level))
            if ref is not None and ref.sharpness > 1:
                level = grade(
                    m.sharpness / ref.sharpness, config.VISIBILITY_SHARPNESS_POOR, config.VISIBILITY_SHARPNESS_BLIND
                )
            else:
                level = grade(m.sharpness, config.VISIBILITY_ABS_SHARPNESS_POOR, config.VISIBILITY_ABS_SHARPNESS_BLIND)
            if level and not any(r == HAZE and lv == BLIND for r, lv in found):  # dense fog also blurs: one cause
                found.append((BLUR, level))
        level = grade(m.blocked_fraction, config.VISIBILITY_BLOCKED_POOR, config.VISIBILITY_BLOCKED_BLIND, below=False)
        if level:
            found.append((BLOCKED, level))
        # Alignment is only meaningful when the view itself is usable.
        if self.reference_gray is not None and gray is not None and not found:
            shift, response = view_shift(self.reference_gray, gray)
            if shift > config.VISIBILITY_MOVED_SHIFT or response < config.VISIBILITY_MOVED_MIN_MATCH:
                found.append((MOVED, BLIND))
        if not found:
            return CLEAR, []
        worst = max(found, key=lambda f: RANK[f[1]])[1]
        return worst, [r for r, lv in found if lv == worst] + [r for r, lv in found if lv != worst]

    # ------------------------------------------------------------------ over time

    def update(self, frame: np.ndarray, now: Optional[float] = None) -> Optional[str]:
        """Call every frame; samples every VISIBILITY_CHECK_SECONDS. Returns the new state when it changes."""
        now = self.clock() if now is None else now
        if self._last_sample is not None and now - self._last_sample < config.VISIBILITY_CHECK_SECONDS:
            return None
        self._last_sample = now
        try:
            m, gray = measure(frame, self._prev_gray)
        except Exception as e:  # never let a metric crash detection
            print(f"[VISIBILITY] Could not measure frame: {e}")
            return None
        self._prev_gray, self.metrics = gray, m

        state, reasons = self.assess(m, gray)
        crc = zlib.crc32(
            np.ascontiguousarray(frame)
        )  # a stuck encoder repeats frames byte for byte; real sensors always have noise
        if self.live and crc == self._prev_crc:
            state, reasons = BLIND, [FROZEN] + reasons
        self._prev_crc = crc

        key = (state, tuple(reasons))
        if key != self._candidate:
            self._candidate, self._candidate_since = key, now
        if state == self.state and reasons == self.reasons:
            return None
        if self._candidate_since is None or now - self._candidate_since < config.VISIBILITY_SUSTAIN_SECONDS:
            return None
        changed = state != self.state
        self.state, self.reasons = state, reasons
        if changed:
            self.since = now
            return state
        return None

    @property
    def can_see(self) -> bool:
        return self.state != BLIND

    def describe(self) -> str:
        """'CLEAR', or e.g. 'BLIND: fog, dust or smoke since 05:10 IST'."""
        if self.state == CLEAR:
            return CLEAR
        from zogan.alerts.messages import local_time

        why = ", ".join(REASON_TEXT.get(r, r) for r in self.reasons) or "unknown"
        when = local_time(datetime.fromtimestamp(self.since, timezone.utc), with_date=False)
        return f"{self.state}: {why} since {when}"
