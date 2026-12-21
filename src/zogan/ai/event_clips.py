"""
Event clips: video from before and after a confirmed elephant, saved to disk.

A rolling buffer holds the last `pre_seconds` of raw frames, JPEG-encoded so a
1080p buffer stays tens of MB instead of GBs. When the pipeline confirms an
elephant it calls `trigger()`: the buffer is written out and recording goes on
until `post_seconds` after the last trigger, capped at `max_seconds`. Frames
are the raw camera image, not the annotated display, so clips can be labeled
and fed back as training data. Each clip gets a JPEG thumbnail of the trigger
frame. Oldest clips are deleted once the folder exceeds `max_disk_mb`.

With a `blurrer` (src/zogan/ai/privacy.py), people are pixelated before
anything is kept: the thumbnail at once, the clip after it closes. The video is
recorded as `<stem>.part.mp4` and a background worker writes the pixelated
`<stem>.mp4` and deletes the part, so detection never waits for it. Parts left
by a crash are processed at the next start. If people cannot be looked for,
the part (or thumbnail) is deleted rather than kept unblurred.

Disk or codec failures are logged and the clip is dropped: recording must
never stop detection.
"""

import logging
import os
import time
from collections import deque
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from typing import Any, Optional, Tuple

import cv2

logger = logging.getLogger(__name__)

CLIP_SUFFIX = ".mp4"
THUMB_SUFFIX = ".jpg"
PART_SUFFIX = ".part.mp4"  # raw video waiting to be blurred


class EventClipRecorder:
    def __init__(
        self,
        out_dir,
        pre_seconds: float,
        post_seconds: float,
        max_seconds: float,
        max_disk_mb: float,
        jpeg_quality: int = 90,
        blurrer: Any = None,
    ):
        self.out_dir = Path(out_dir)
        self.pre_seconds = pre_seconds
        self.post_seconds = post_seconds
        self.max_seconds = max_seconds
        self.max_bytes = int(max_disk_mb * 1024 * 1024)
        self.jpeg_quality = jpeg_quality
        self._buffer: deque = deque()  # (timestamp, jpeg bytes)
        self._writer: Optional[cv2.VideoWriter] = None
        self._size: Optional[Tuple[int, int]] = None  # (w, h) of the open clip
        self._paths: Optional[dict] = None
        self._started_at = 0.0
        self._stop_at = 0.0
        self.blurrer = blurrer  # privacy.PersonBlurrer, or None to keep frames as recorded
        self._worker: Optional[ThreadPoolExecutor] = None
        self._part: Optional[Path] = None
        if blurrer is not None and self.out_dir.is_dir():
            for part in self.out_dir.glob(f"*{PART_SUFFIX}"):  # left by a crash or power cut
                self._submit(part)

    @property
    def recording(self) -> bool:
        return self._writer is not None

    @property
    def current(self) -> Optional[dict]:
        """{'clip_path', 'thumbnail_path'} of the clip being recorded, else None."""
        return self._paths if self.recording else None

    def add_frame(self, frame, now: float) -> None:
        """Feeds every raw frame, before anything draws on it."""
        try:
            if self._writer is not None:
                if (frame.shape[1], frame.shape[0]) != self._size:  # e.g. camera reconnected at another resolution
                    frame = cv2.resize(frame, self._size)
                self._writer.write(frame)
                if now >= self._stop_at or now - self._started_at >= self.max_seconds:
                    self._finish()
                return
            ok, jpeg = cv2.imencode(".jpg", frame, [cv2.IMWRITE_JPEG_QUALITY, self.jpeg_quality])
            if ok:
                self._buffer.append((now, jpeg))
            while self._buffer and self._buffer[0][0] < now - self.pre_seconds:
                self._buffer.popleft()
        except Exception as e:
            logger.warning("Event clip frame dropped: %s", e)
            self._finish()

    def trigger(self, now: float) -> Optional[dict]:
        """Starts a clip, or extends the open one. Returns its paths, or None if it could not start."""
        if self._writer is not None:
            self._stop_at = now + self.post_seconds
            return self._paths
        if not self._buffer:
            return None
        try:
            self.out_dir.mkdir(parents=True, exist_ok=True)
            self._enforce_quota()
            frames = [f for f in (cv2.imdecode(jpeg, cv2.IMREAD_COLOR) for _, jpeg in self._buffer) if f is not None]
            if not frames:
                raise OSError("buffered frames could not be decoded")
            h, w = frames[-1].shape[:2]
            stem = time.strftime("%Y%m%d-%H%M%S", time.localtime(now)) + f"-{int(now * 1000) % 1000:03d}"
            clip = self.out_dir / f"{stem}{CLIP_SUFFIX}"
            thumb = self.out_dir / f"{stem}{THUMB_SUFFIX}"
            video = self.out_dir / f"{stem}{PART_SUFFIX}" if self.blurrer is not None else clip
            thumb_frame = frames[-1].copy()
            if self.blurrer is not None:
                self.blurrer.blur(thumb_frame)  # raises if people cannot be looked for: then no clip at all
            fourcc = cv2.VideoWriter_fourcc(*"mp4v")  # type: ignore[attr-defined]  # missing from the cv2 stubs
            writer = cv2.VideoWriter(str(video), fourcc, self._buffer_fps(), (w, h))
            if not writer.isOpened():
                raise OSError(f"could not open video writer for {video}")
            for f in frames:
                writer.write(f if f.shape[:2] == (h, w) else cv2.resize(f, (w, h)))
            if not cv2.imwrite(str(thumb), thumb_frame):
                writer.release()
                raise OSError(f"could not write thumbnail {thumb}")
        except Exception as e:
            logger.warning("Event clip not recorded: %s", e)
            return None
        self._part = video if self.blurrer is not None else None
        self._buffer.clear()
        self._writer, self._size = writer, (w, h)
        self._paths = {"clip_path": str(clip), "thumbnail_path": str(thumb)}
        self._started_at, self._stop_at = now, now + self.post_seconds
        logger.info("Recording event clip %s", clip)
        return self._paths

    def close(self) -> None:
        """Finishes the open clip and waits for clips still being blurred."""
        self._finish()
        if self._worker is not None:
            self._worker.shutdown(wait=True)
            self._worker = None

    def _finish(self) -> None:
        if self._writer is not None:
            try:
                self._writer.release()
            except Exception as e:
                logger.warning("Event clip close failed: %s", e)
        self._writer = None
        if self._part is not None:
            self._submit(self._part)
            self._part = None

    def _submit(self, part: Path) -> None:
        if self._worker is None:
            self._worker = ThreadPoolExecutor(max_workers=1, thread_name_prefix="zogan_clip_privacy")
        self._worker.submit(self._blur_part, part)

    def _blur_part(self, part: Path) -> None:
        """<stem>.part.mp4 → pixelated <stem>.mp4; the part is deleted either way, never kept unblurred."""
        clip = part.with_name(part.name[: -len(PART_SUFFIX)] + CLIP_SUFFIX)
        tmp = part.with_name(part.name[: -len(PART_SUFFIX)] + ".tmp.mp4")
        try:
            self.blurrer.blur_video(part, tmp)
            os.replace(tmp, clip)
            logger.info("Event clip saved with people blurred: %s", clip)
        except Exception as e:
            logger.warning("Event clip %s deleted: people could not be blurred (%s)", clip.name, e)
        finally:
            for p in (part, tmp):
                try:
                    p.unlink(missing_ok=True)
                except OSError as e:
                    logger.warning("Could not delete %s: %s", p, e)

    def _buffer_fps(self) -> float:
        """Capture rate seen by the buffer, so the clip plays at real speed whatever the pipeline FPS."""
        span = self._buffer[-1][0] - self._buffer[0][0]
        fps = (len(self._buffer) - 1) / span if span > 0 else 10.0
        return min(max(fps, 1.0), 60.0)

    def _enforce_quota(self) -> None:
        """Deletes the oldest clips (and their thumbnails) until the folder is under the disk limit."""
        clips = sorted(
            (p for p in self.out_dir.glob(f"*{CLIP_SUFFIX}") if not p.name.endswith((PART_SUFFIX, ".tmp.mp4"))),
            key=lambda p: p.stat().st_mtime,
        )
        files = clips + list(self.out_dir.glob(f"*{THUMB_SUFFIX}"))
        total = sum(p.stat().st_size for p in files)
        for clip in clips:
            if total <= self.max_bytes:
                break
            for p in (clip, clip.with_suffix(THUMB_SUFFIX)):
                if p.exists():
                    total -= p.stat().st_size
                    p.unlink()
