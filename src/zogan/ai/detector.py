"""
=============================================================================
🐘 PROJECT ZOGAN — DETECTOR ABSTRACTION
=============================================================================

Clean model interface that encapsulates YOLO model loading, validation,
and inference. Designed so the model can be replaced without rewriting
camera code, tracker, risk engine, or alert engine.

Usage:
    detector = Detector()
    detector.load("models/elephant_v2/best.pt")
    detections = detector.predict(frame, conf_threshold=0.70)
=============================================================================
"""

import logging
from dataclasses import dataclass, field
from pathlib import Path
from types import SimpleNamespace
from typing import Any, Dict, List, Optional, Tuple, cast

import cv2
import numpy as np

logger = logging.getLogger(__name__)

# RF-DETR's training normalisation (ImageNet), which its exported ONNX graph expects.
_IMAGENET_MEAN = np.array([0.485, 0.456, 0.406], dtype=np.float32)
_IMAGENET_STD = np.array([0.229, 0.224, 0.225], dtype=np.float32)


def load_model(model_path: str):
    """
    Loads a detection backend by file type: `.onnx` is an RF-DETR export run with ONNX Runtime (Apache-2.0),
    anything else is Ultralytics YOLO (AGPL-3.0). Both expose `names` and an Ultralytics-style `track()`,
    which is all Pipeline uses.
    """
    if Path(model_path).suffix.lower() == ".onnx":
        return OnnxRFDETR(model_path)
    from ultralytics import YOLO  # only needed for this backend

    return YOLO(model_path)


def detect_class_boxes(model, frame, class_name: str, conf: float) -> List[Tuple[float, float, float, float]]:
    """xyxy boxes of one class (e.g. "person") from either backend, without tracking. [] if the model lacks it."""
    ids = [int(i) for i, n in model.names.items() if str(n).lower() == class_name.lower()]
    if not ids:
        return []
    if isinstance(model, OnnxRFDETR):
        return [xyxy for cls, score, xyxy in model.predict_boxes(frame) if cls in ids and score >= conf]
    boxes: List[Tuple[float, float, float, float]] = []
    for result in model.predict(frame, conf=conf, classes=ids, verbose=False):
        for box in result.boxes:
            x1, y1, x2, y2 = (float(v) for v in box.xyxy[0])
            boxes.append((x1, y1, x2, y2))
    return boxes


def iou(a, b) -> float:
    """Intersection over union of two (x1, y1, x2, y2) boxes."""
    ix = max(0.0, min(a[2], b[2]) - max(a[0], b[0]))
    iy = max(0.0, min(a[3], b[3]) - max(a[1], b[1]))
    inter = ix * iy
    union = (a[2] - a[0]) * (a[3] - a[1]) + (b[2] - b[0]) * (b[3] - b[1]) - inter
    return inter / union if union > 0 else 0.0


class IoUTracker:
    """
    Gives boxes persistent IDs by matching each frame's boxes to the last box of every live track.
    shortcut: greedy IoU, no motion model, so fast or crossing elephants can swap IDs; move to a ByteTrack-style
    tracker under a permissive license if field clips show swaps.
    """

    def __init__(self, iou_threshold: float = 0.3, max_missed: int = 30):
        self.iou_threshold = iou_threshold
        self.max_missed = max_missed
        self._tracks: Dict[int, dict] = {}  # id -> {"bbox", "cls", "missed"}
        self._next_id = 1

    def update(self, boxes: List[Tuple[int, Tuple[float, float, float, float]]]) -> List[int]:
        """boxes: (class_id, xyxy) per detection. Returns one track ID per box, in order."""
        pairs = sorted(
            (
                (iou(bbox, t["bbox"]), i, tid)
                for i, (cls, bbox) in enumerate(boxes)
                for tid, t in self._tracks.items()
                if t["cls"] == cls
            ),
            reverse=True,
        )
        ids: List[Optional[int]] = [None] * len(boxes)
        matched = set()
        for overlap, i, tid in pairs:
            if overlap < self.iou_threshold:
                break
            if ids[i] is None and tid not in matched:
                ids[i] = tid
                matched.add(tid)
        for tid in list(self._tracks):
            if tid not in matched:
                self._tracks[tid]["missed"] += 1
                if self._tracks[tid]["missed"] > self.max_missed:
                    del self._tracks[tid]
        for i, (cls, bbox) in enumerate(boxes):
            if ids[i] is None:
                ids[i] = self._next_id
                self._next_id += 1
            self._tracks[ids[i]] = {"bbox": bbox, "cls": cls, "missed": 0}  # type: ignore[index]
        return cast(List[int], ids)  # every slot is filled above


class OnnxRFDETR:
    """
    An RF-DETR model exported to ONNX (`RFDETRNano().export()` etc.), run with ONNX Runtime.

    Class names come from `classes.txt` beside the model, one name per line, line N = class id N (the ids the model
    was trained with; for COCO-format datasets these are the category ids, so line 0 may be a placeholder). `track()` returns Ultralytics-shaped results with IDs from IoUTracker.
    """

    def __init__(self, model_path: str, session=None, names: Optional[Dict[int, str]] = None, conf: float = 0.25):
        path = Path(model_path)
        if names is None:
            classes = path.with_name("classes.txt")
            if not classes.is_file():
                raise FileNotFoundError(f"{classes} is missing: list the model's class names, one per line")
            names = dict(enumerate(line.strip() for line in classes.read_text(encoding="utf-8").splitlines()))
        if session is None:
            import onnxruntime as ort  # optional dependency: pip install -e ".[onnx]"

            session = ort.InferenceSession(str(path), providers=ort.get_available_providers())
        self.names = names
        self.session = session
        self.conf = conf
        inp = session.get_inputs()[0]
        self._input_name = inp.name
        self._size = (int(inp.shape[3]), int(inp.shape[2]))  # (w, h); RF-DETR exports a fixed square input
        self._out_names = [o.name for o in session.get_outputs()]
        self.tracker = IoUTracker()

    def predict_boxes(self, frame) -> List[Tuple[int, float, Tuple[float, float, float, float]]]:
        """(class_id, score, xyxy in frame pixels) for every query above `conf`, best first."""
        h, w = frame.shape[:2]
        rgb = cv2.cvtColor(cv2.resize(frame, self._size), cv2.COLOR_BGR2RGB).astype(np.float32) / 255.0
        blob = ((rgb - _IMAGENET_MEAN) / _IMAGENET_STD).transpose(2, 0, 1)[None]
        outputs = dict(zip(self._out_names, self.session.run(None, {self._input_name: blob})))
        dets, logits = outputs["dets"][0], outputs["labels"][0]  # (Q, 4) cx,cy,w,h in 0..1; (Q, C) logits
        scores = 1.0 / (1.0 + np.exp(-logits))
        cls_ids = scores.argmax(axis=1)
        best = scores[np.arange(len(scores)), cls_ids]
        out = []
        for q in np.argsort(-best):
            if best[q] < self.conf:
                break
            cx, cy, bw, bh = dets[q]
            xyxy = (
                float((cx - bw / 2) * w),
                float((cy - bh / 2) * h),
                float((cx + bw / 2) * w),
                float((cy + bh / 2) * h),
            )
            out.append((int(cls_ids[q]), float(best[q]), xyxy))
        return out

    def track(self, frame, **kwargs):
        """Ultralytics-style: one result whose boxes carry cls, conf, xyxy and a track id. Extra kwargs ignored."""
        found = self.predict_boxes(frame)
        ids = self.tracker.update([(cls, xyxy) for cls, _, xyxy in found])
        boxes = [
            SimpleNamespace(cls=[cls], conf=[score], xyxy=[xyxy], id=[tid])
            for (cls, score, xyxy), tid in zip(found, ids)
        ]
        return [SimpleNamespace(boxes=boxes, names=self.names)]


@dataclass
class Detection:
    """A single object detection result."""

    class_name: str
    class_id: int
    confidence: float
    bbox: Tuple[int, int, int, int]  # (x1, y1, x2, y2)
    track_id: Optional[int] = None


@dataclass
class DetectorMetadata:
    """Information about the loaded model."""

    model_path: str = ""
    model_label: str = ""
    class_names: Dict[int, str] = field(default_factory=dict)
    target_class_id: Optional[int] = None
    target_class_found: bool = False


class Detector:
    """
    Encapsulates YOLO model loading, validation, and inference.

    Provides a clean interface:
      - load(path) → loads and validates model
      - predict(frame) → returns list of Detection objects
      - metadata() → returns model metadata
    """

    def __init__(self, target_class: str = "elephant"):
        self._model: Any = None  # ultralytics.YOLO once loaded
        self._target_class = target_class.lower()
        self._metadata = DetectorMetadata()
        self._tracker_config: Optional[str] = None

    def load(
        self,
        model_path: str,
        model_label: str = "",
        tracker_config: str = "bytetrack.yaml",
    ) -> None:
        """
        Loads a YOLO model from the specified path and validates
        that the target class exists in the model's class map.

        Raises:
            FileNotFoundError: If model file doesn't exist.
            ValueError: If target class not found in model.
            RuntimeError: If model fails to load.
        """
        path = Path(model_path)
        if not path.exists():
            raise FileNotFoundError(f"Model weights not found: {model_path}")

        try:
            from ultralytics import YOLO

            self._model = YOLO(str(path))
        except Exception as e:
            raise RuntimeError(f"Failed to load YOLO model from '{model_path}': {e}") from e

        # Validate target class
        class_names = self._model.names
        target_id = None
        for cid, cname in class_names.items():
            if cname.lower() == self._target_class:
                target_id = cid
                break

        if target_id is None:
            raise ValueError(f"Model does not contain '{self._target_class}' class. Available: {class_names}")

        self._tracker_config = tracker_config
        self._metadata = DetectorMetadata(
            model_path=str(path),
            model_label=model_label or path.stem,
            class_names=dict(class_names),
            target_class_id=target_id,
            target_class_found=True,
        )

        logger.info(
            "Model loaded: %s (target=%s, class_id=%d, classes=%d)",
            model_path,
            self._target_class,
            target_id,
            len(class_names),
        )

    @property
    def is_loaded(self) -> bool:
        """Returns True if a model is loaded and validated."""
        return self._model is not None and self._metadata.target_class_found

    def metadata(self) -> DetectorMetadata:
        """Returns metadata about the loaded model."""
        return self._metadata

    def predict(
        self,
        frame,
        conf_threshold: float = 0.70,
        use_tracking: bool = True,
    ) -> List[Detection]:
        """
        Runs inference on a single frame and returns all detections.

        Args:
            frame: BGR numpy array from cv2
            conf_threshold: Minimum confidence to include
            use_tracking: If True, uses ByteTrack for persistent IDs

        Returns:
            List of Detection objects for ALL detected classes
        """
        if not self.is_loaded:
            raise RuntimeError("No model loaded. Call load() first.")

        if use_tracking and self._tracker_config:
            results = self._model.track(frame, persist=True, tracker=self._tracker_config, verbose=False)
        else:
            results = self._model.predict(source=frame, conf=conf_threshold, verbose=False)

        detections: List[Detection] = []

        for result in results:
            for box in result.boxes:
                class_id = int(box.cls[0])
                confidence = float(box.conf[0])
                class_name = result.names.get(class_id, f"class_{class_id}")
                x1, y1, x2, y2 = map(int, box.xyxy[0])

                track_id = None
                if getattr(box, "id", None) is not None and box.id is not None:
                    track_id = int(box.id[0])

                detections.append(
                    Detection(
                        class_name=class_name.lower(),
                        class_id=class_id,
                        confidence=confidence,
                        bbox=(x1, y1, x2, y2),
                        track_id=track_id,
                    )
                )

        return detections

    def filter_target(
        self,
        detections: List[Detection],
        conf_threshold: float = 0.70,
    ) -> Tuple[List[Detection], List[Detection], List[Detection]]:
        """
        Separates detections into:
          1. Confirmed target detections (above threshold)
          2. Low-confidence target candidates (below threshold)
          3. Other object detections

        Returns:
            (confirmed, low_conf, others)
        """
        confirmed = []
        low_conf = []
        others = []

        for det in detections:
            if det.class_name == self._target_class:
                if det.confidence >= conf_threshold:
                    confirmed.append(det)
                else:
                    low_conf.append(det)
            else:
                others.append(det)

        return confirmed, low_conf, others
