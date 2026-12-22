"""
Privacy for stored images (India's Digital Personal Data Protection Act, 2023): people are pixelated before an
image or clip is kept, and stored media expire.

A camera at a forest edge also films villagers, children on the school path and forest staff. Zogan needs none of
them: its job is elephants. So everything it stores or sends as a picture (event clips, alert thumbnails, uncertain
frames) passes through `PersonBlurrer` first, and `prune_older_than` deletes media past PRIVACY_RETENTION_DAYS.

People are found by the COCO "person" class of a general detector (PRIVACY_PERSON_MODEL, loaded through
`zogan.ai.detector`), at a low confidence so that doubt blurs. This is best effort, not a guarantee: a person far
away, half hidden or in a dark IR frame can be missed, so the folders stay personal data (docs/PRIVACY.md).

When the person detector cannot run, nothing unblurred is kept: callers drop the image or clip.
"""

import logging
import threading
import time
from pathlib import Path
from typing import Callable, List, Optional, Sequence, Tuple

import cv2

from zogan import config

logger = logging.getLogger(__name__)

Box = Tuple[float, float, float, float]
BLOCKS = 12  # pixelation blocks across a person's box: a face becomes one or two blocks
LOAD_RETRY_SECONDS = 600.0  # a person model that failed to load is not retried on every frame


def pixelate(frame, boxes: Sequence[Box], pad: float = 0.15) -> None:
    """Pixelates each box (grown by `pad` of its size on every side), in place."""
    h, w = frame.shape[:2]
    for x1, y1, x2, y2 in boxes:
        px, py = (x2 - x1) * pad, (y2 - y1) * pad
        a, b = max(int(x1 - px), 0), max(int(y1 - py), 0)
        c, d = min(int(x2 + px + 1), w), min(int(y2 + py + 1), h)
        if c - a < 2 or d - b < 2:
            continue
        roi = frame[b:d, a:c]
        cell = max((c - a), (d - b)) / BLOCKS
        small = cv2.resize(
            roi, (max(1, int((c - a) / cell)), max(1, int((d - b) / cell))), interpolation=cv2.INTER_AREA
        )
        frame[b:d, a:c] = cv2.resize(small, (c - a, d - b), interpolation=cv2.INTER_NEAREST)


class PersonBlurrer:
    """
    Finds people and pixelates them. `find_people(frame) -> [xyxy]` can be injected (tests); by default the model at
    PRIVACY_PERSON_MODEL is loaded by `prepare()` at startup, or from disk on first use; only `prepare()` downloads,
    so the frame loop never waits for the network. One lock serializes the model across the pipeline thread
    (thumbnails, uncertain frames) and the clip worker.
    """

    def __init__(
        self,
        find_people: Optional[Callable[[object], List[Box]]] = None,
        model_path: str = "",
        conf: float = 0.25,
        every_n_frames: int = 3,
    ):
        self._find = find_people
        self.model_path = model_path
        self.conf = conf
        self.every_n_frames = max(1, int(every_n_frames))
        self._lock = threading.Lock()
        self._load_failed_at: Optional[float] = None

    @classmethod
    def from_config(cls) -> "PersonBlurrer":
        return cls(
            model_path=config.PRIVACY_PERSON_MODEL,
            conf=config.PRIVACY_PERSON_CONFIDENCE,
            every_n_frames=config.PRIVACY_DETECT_EVERY_N_FRAMES,
        )

    def find_people(self, frame) -> List[Box]:
        with self._lock:
            if self._find is None:
                self._load()
            return list(self._find(frame))  # type: ignore[misc]  # set by _load or it raised

    def prepare(self) -> threading.Thread:
        """Gets the person model ready in the background, trying again until it is there."""

        def run() -> None:
            from zogan.ai.model_manager import person_model_path

            while self._find is None:
                try:
                    if self.model_path == config.PRIVACY_PERSON_MODEL:
                        person_model_path()  # downloads it for an installed copy
                    with self._lock:
                        if self._find is None:
                            self._load_failed_at = None
                            self._load()
                except Exception:
                    time.sleep(LOAD_RETRY_SECONDS)  # _load logged why

        thread = threading.Thread(target=run, name="zogan_person_model", daemon=True)
        thread.start()
        return thread

    def _load(self) -> None:
        now = time.monotonic()
        if self._load_failed_at is not None and now - self._load_failed_at < LOAD_RETRY_SECONDS:
            raise RuntimeError(f"person model {self.model_path} unavailable (retry in a few minutes)")
        try:
            from zogan.ai.detector import detect_class_boxes, load_model
            from zogan.ai.model_manager import locate, person_model_path

            path: Optional[Path] = locate(self.model_path)
            if self.model_path == config.PRIVACY_PERSON_MODEL:
                path = person_model_path(download=False)
            if path is None or not path.is_file():  # Ultralytics would download a missing file itself, unverified
                raise FileNotFoundError(f"{self.model_path} not found")
            model = load_model(str(path))
            if not any(str(n).lower() == "person" for n in model.names.values()):
                raise ValueError(f"{self.model_path} has no 'person' class; set PRIVACY_PERSON_MODEL to a COCO model")
        except Exception as e:
            self._load_failed_at = now
            logger.error("Privacy: person model %s not loaded, no images or clips are kept: %s", self.model_path, e)
            raise
        self._find = lambda f: detect_class_boxes(model, f, "person", self.conf)

    def blur(self, frame) -> int:
        """Pixelates every person in `frame`, in place; returns how many. Raises if people cannot be looked for."""
        boxes = self.find_people(frame)
        pixelate(frame, boxes)
        return len(boxes)

    def blur_video(self, src, dst) -> int:
        """
        Writes `src` to `dst` with people pixelated; returns the frame count. People are looked for every
        `every_n_frames` frames, and the boxes of the last two looks cover the frames between (padded), so someone
        walking stays covered. Raises on any failure; `dst` may then be partial and is the caller's to delete.
        """
        cap = cv2.VideoCapture(str(src))
        if not cap.isOpened():
            raise OSError(f"could not open {src}")
        writer = None
        try:
            fps = cap.get(cv2.CAP_PROP_FPS) or 10.0
            previous: List[Box] = []
            current: List[Box] = []
            n = 0
            while True:
                ok, frame = cap.read()
                if not ok:
                    break
                if writer is None:
                    h, w = frame.shape[:2]
                    fourcc = cv2.VideoWriter_fourcc(*"mp4v")  # type: ignore[attr-defined]  # missing from the cv2 stubs
                    writer = cv2.VideoWriter(str(dst), fourcc, fps, (w, h))
                    if not writer.isOpened():
                        raise OSError(f"could not open video writer for {dst}")
                if n % self.every_n_frames == 0:
                    previous, current = current, self.find_people(frame)
                pixelate(frame, previous + current, pad=0.25)
                writer.write(frame)
                n += 1
            if writer is None:
                raise OSError(f"{src} has no frames")
            return n
        finally:
            cap.release()
            if writer is not None:
                writer.release()


def prune_older_than(folder, days: float, patterns: Sequence[str], now: Optional[float] = None) -> List[Path]:
    """Deletes files under `folder` matching `patterns` (globs) last changed more than `days` ago; returns them."""
    if days <= 0 or not Path(folder).is_dir():
        return []
    cutoff = (time.time() if now is None else now) - days * 86400
    removed = []
    for pattern in patterns:
        for path in Path(folder).glob(pattern):
            try:
                if path.is_file() and path.stat().st_mtime < cutoff:
                    path.unlink()
                    removed.append(path)
            except OSError as e:
                logger.warning("Could not delete expired %s: %s", path, e)
    return removed


def prune_expired_media(now: Optional[float] = None) -> int:
    """Applies PRIVACY_RETENTION_DAYS to event clips, thumbnails and uncertain frames (with their labels)."""
    days = config.PRIVACY_RETENTION_DAYS
    removed = len(prune_older_than(config.EVENT_CLIP_DIR, days, ["*.mp4", "*.jpg"], now))
    uncertain = Path(config.UNCERTAIN_FRAME_DIR)
    for image in prune_older_than(uncertain, days, ["images/*.jpg"], now):
        (uncertain / "labels" / f"{image.stem}.txt").unlink(missing_ok=True)  # its label goes with it
        removed += 1
    if removed:
        logger.info("Deleted %d stored images and clips older than %g days", removed, days)
    return removed
