"""
Uncertain frames: camera frames where the detector saw a possible elephant below the alert threshold, saved for
labelling. They teach the next model the most: unclear elephants it should learn to confirm, and look-alikes (rocks,
cattle, shadows) it should learn to reject. Event clips only cover confirmed elephants, so without this these frames
are lost.

The folder is a dataset source for `zogan build-dataset` (src/zogan/ai/data/build_dataset.py):
  images/<stem>.jpg   the raw camera frame
  labels/<stem>.txt   YOLO pre-labels: the model's uncertain guesses. Check every one before training (CVAT and Label
                      Studio import this layout): fix real elephants, delete the box of a look-alike and keep the
                      empty file, which makes it a background image.
  classes.txt, manifest.csv  group = camera and day, so frames of one day never land in two splits.

People in the frame are pixelated before it is saved (src/zogan/ai/privacy.py); a frame is not saved if they
cannot be looked for. Limits: at most one frame per `min_interval_seconds`; a frame whose boxes all overlap (IoU >= 0.5) boxes saved in the
last `repeat_seconds` is skipped, so a rock flagged all day is saved once per window; the oldest frames are deleted
once the folder is over `max_disk_mb`. Disk errors are logged, never raised: saving must never stop detection.
"""

import logging
import time
from pathlib import Path
from typing import List, Optional, Sequence, Tuple

import cv2

from zogan import config
from zogan.ai.data.extract_frames import append_manifest, guess_domain
from zogan.ai.data.taxonomy import CLASS_IDS
from zogan.ai.detector import iou

logger = logging.getLogger(__name__)

SOURCE_NAME = "field_uncertain"
REPEAT_IOU = 0.5


class UncertainFrameSaver:
    def __init__(
        self,
        out_dir,
        min_conf: float,
        min_interval_seconds: float = 5.0,
        repeat_seconds: float = 600.0,
        max_disk_mb: float = 500.0,
        camera_id: str = "camera",
        jpeg_quality: int = 95,
        blurrer=None,
    ):
        self.out_dir = Path(out_dir)
        self.min_conf = float(min_conf)
        self.min_interval = float(min_interval_seconds)
        self.repeat_seconds = float(repeat_seconds)
        self.max_bytes = int(max_disk_mb * 1024 * 1024)
        self.camera_id = camera_id
        self.jpeg_quality = jpeg_quality
        self.blurrer = blurrer  # privacy.PersonBlurrer: people pixelated before saving; None keeps the frame as is
        self._last_save = float("-inf")
        self._recent: List[Tuple[float, Tuple[float, float, float, float]]] = []  # (saved at, bbox)
        self.saved = 0

    @classmethod
    def from_config(cls, blurrer=None) -> "UncertainFrameSaver":
        return cls(
            config.UNCERTAIN_FRAME_DIR,
            min_conf=config.UNCERTAIN_MIN_CONFIDENCE,
            min_interval_seconds=config.UNCERTAIN_MIN_INTERVAL_SECONDS,
            repeat_seconds=config.UNCERTAIN_REPEAT_SECONDS,
            max_disk_mb=config.UNCERTAIN_MAX_DISK_MB,
            camera_id=config.DEVICE_ID,
            blurrer=blurrer,
        )

    def offer(self, frame, boxes: Sequence[dict], now: Optional[float] = None) -> Optional[Path]:
        """
        boxes: the frame's elephant boxes below the alert threshold ({'bbox': xyxy, 'conf'}). Call only for frames
        with no confirmed elephant, before anything draws on the frame. Returns the saved image path, or None.
        """
        now = time.time() if now is None else now
        boxes = [b for b in boxes if b["conf"] >= self.min_conf]
        if not boxes or now - self._last_save < self.min_interval:
            return None
        self._recent = [(t, b) for t, b in self._recent if now - t < self.repeat_seconds]
        if all(any(iou(b["bbox"], old) >= REPEAT_IOU for _, old in self._recent) for b in boxes):
            return None  # the same spot was saved recently: a static look-alike or a lingering animal
        try:
            path = self._write(frame, boxes, now)
        except Exception as e:
            logger.warning("Uncertain frame not saved: %s", e)
            return None
        self._last_save = now
        self._recent.extend((now, tuple(b["bbox"])) for b in boxes)
        self.saved += 1
        return path

    def _write(self, frame, boxes: Sequence[dict], now: float) -> Path:
        images, labels = self.out_dir / "images", self.out_dir / "labels"
        images.mkdir(parents=True, exist_ok=True)
        labels.mkdir(parents=True, exist_ok=True)
        classes = self.out_dir / "classes.txt"
        if not classes.exists():
            classes.write_text("elephant\n", encoding="utf-8")
        self._enforce_quota()

        local = time.localtime(now)
        stem = f"{self.camera_id}_{time.strftime('%Y%m%d-%H%M%S', local)}-{int(now * 1000) % 1000:03d}"
        image = images / f"{stem}.jpg"
        if self.blurrer is not None:
            frame = frame.copy()  # the pipeline still draws on the original
            self.blurrer.blur(frame)  # raises if people cannot be looked for: then the frame is not saved
        if not cv2.imwrite(str(image), frame, [cv2.IMWRITE_JPEG_QUALITY, self.jpeg_quality]):
            raise OSError(f"could not write {image}")
        h, w = frame.shape[:2]
        lines = []
        for b in boxes:
            x1, y1, x2, y2 = (float(v) for v in b["bbox"])
            x1, x2 = min(max(x1, 0.0), w), min(max(x2, 0.0), w)
            y1, y2 = min(max(y1, 0.0), h), min(max(y2, 0.0), h)
            cx, cy, bw, bh = (x1 + x2) / 2 / w, (y1 + y2) / 2 / h, (x2 - x1) / w, (y2 - y1) / h
            lines.append(f"{CLASS_IDS['elephant']} {cx:.6f} {cy:.6f} {bw:.6f} {bh:.6f}")
        (labels / f"{stem}.txt").write_text("\n".join(lines) + "\n", encoding="utf-8")
        append_manifest(
            self.out_dir,
            [
                {
                    "file": f"images/{image.name}",
                    "group": f"{self.camera_id}_{time.strftime('%Y%m%d', local)}",
                    "source_video": "",
                    "frame_idx": "",
                    "timestamp_s": f"{now:.3f}",
                    "domain": guess_domain(frame),
                    "source": SOURCE_NAME,
                }
            ],
        )
        return image

    def _enforce_quota(self) -> None:
        """Deletes the oldest frames (and their labels) until the folder is under the disk limit."""
        frames = sorted((self.out_dir / "images").glob("*.jpg"), key=lambda p: p.stat().st_mtime)
        total = sum(p.stat().st_size for p in frames)
        for image in frames:
            if total <= self.max_bytes:
                break
            total -= image.stat().st_size
            image.unlink()
            (self.out_dir / "labels" / f"{image.stem}.txt").unlink(missing_ok=True)
