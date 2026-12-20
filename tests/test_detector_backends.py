"""
Detector backends: the ONNX RF-DETR backend (decode + IoU tracking) driven by a fake ONNX Runtime session,
and the file-type dispatch in load_model. No onnxruntime, model file or GPU needed.
"""

from pathlib import Path
from types import SimpleNamespace

import numpy as np
import pytest

from zogan import config
from zogan.ai.detector import IoUTracker, OnnxRFDETR, load_model
from tests.test_pipeline import VILLAGE, alerts, make_pipeline  # noqa: F401  (alerts is a fixture)


class FakeSession:
    """ONNX Runtime-shaped session returning fixed RF-DETR outputs: dets (1,Q,4) cxcywh 0..1, labels (1,Q,C) logits."""

    def __init__(self, dets, logits, size=64):
        self.dets = np.array([dets], dtype=np.float32)
        self.logits = np.array([logits], dtype=np.float32)
        self.size = size
        self.fed = None

    def get_inputs(self):
        return [SimpleNamespace(name="input", shape=[1, 3, self.size, self.size])]

    def get_outputs(self):
        return [SimpleNamespace(name="dets"), SimpleNamespace(name="labels")]

    def run(self, _, feed):
        self.fed = feed["input"]
        return [self.dets, self.logits]


NAMES = {0: "elephant", 1: "person"}
# Query 0: elephant (logit 3 -> 0.95) at centre; query 1: person (0.88); query 2: below threshold.
ELEPHANT = ([0.5, 0.5, 0.2, 0.4], [3.0, -5.0])
PERSON = ([0.1, 0.1, 0.1, 0.1], [-5.0, 2.0])
NOISE = ([0.9, 0.9, 0.1, 0.1], [-3.0, -3.0])


def make_backend(*queries):
    session = FakeSession([q[0] for q in queries], [q[1] for q in queries])
    return OnnxRFDETR("unused.onnx", session=session, names=NAMES), session


def test_decodes_boxes_to_frame_pixels_and_drops_low_scores():
    model, session = make_backend(NOISE, PERSON, ELEPHANT)
    found = model.predict_boxes(np.zeros((480, 640, 3), dtype=np.uint8))
    assert [(c, round(s, 2)) for c, s, _ in found] == [(0, 0.95), (1, 0.88)]
    assert found[0][2] == pytest.approx((256.0, 144.0, 384.0, 336.0))  # cx .5*640, w .2*640; cy .5*480, h .4*480
    assert session.fed.shape == (1, 3, 64, 64) and session.fed.dtype == np.float32


def test_track_returns_ultralytics_shaped_results_with_stable_ids():
    model, _ = make_backend(ELEPHANT)
    frame = np.zeros((480, 640, 3), dtype=np.uint8)
    first, second = model.track(frame)[0], model.track(frame, persist=True, tracker="x", verbose=False)[0]
    box = first.boxes[0]
    assert first.names[int(box.cls[0])] == "elephant" and tuple(map(int, box.xyxy[0])) == (256, 144, 384, 336)
    assert box.id[0] == second.boxes[0].id[0]


def test_iou_tracker_keeps_ids_while_boxes_overlap_and_forgets_after_max_missed():
    t = IoUTracker(max_missed=1)
    a = t.update([(0, (0, 0, 10, 10)), (0, (100, 100, 110, 110))])
    assert t.update([(0, (1, 1, 11, 11))]) == [a[0]]  # moved a little: same ID
    assert t.update([(1, (1, 1, 11, 11))]) != [a[0]]  # other class never takes an elephant's ID
    t.update([])
    assert t.update([(0, (100, 100, 110, 110))]) not in ([a[1]], [a[0]])  # missed too long: new ID


def test_load_model_picks_onnx_by_suffix_and_needs_class_names(tmp_path):
    model = tmp_path / "rfdetr.onnx"
    model.write_bytes(b"")
    with pytest.raises(FileNotFoundError, match="classes.txt"):
        load_model(str(model))


def test_pipeline_alerts_on_onnx_backend(alerts):  # noqa: F811
    model, _ = make_backend(ELEPHANT)
    p = make_pipeline(model, max_frames=20, sim_lat=VILLAGE[0], sim_lon=VILLAGE[1])
    assert p.run() is True
    assert len(alerts["alerts"]) == 1


def test_promote_and_weather_benchmark_predict_with_onnx_models(monkeypatch):
    from zogan.ai import detector, weather_benchmark

    made = {}

    def fake_backend(path, conf):
        made["conf"] = conf
        return make_backend(ELEPHANT, PERSON)[0]

    monkeypatch.setattr(detector, "OnnxRFDETR", fake_backend)
    predict = weather_benchmark.detector_predict("candidate.onnx")
    assert made["conf"] == config.CONFIDENCE_THRESHOLD
    assert predict(np.zeros((480, 640, 3), dtype=np.uint8)) == [(pytest.approx(0.95, abs=0.01), (256, 144, 384, 336))]


def test_evaluate_points_onnx_models_to_promote(tmp_path):
    from zogan.ai import evaluate_slices

    with pytest.raises(SystemExit, match="zogan promote"):
        evaluate_slices.evaluate("candidate.onnx", tmp_path)


def test_train_rfdetr_trains_exports_and_writes_class_names(tmp_path, monkeypatch):
    import sys

    from zogan.ai import train_rfdetr

    data = tmp_path / "ds"
    data.mkdir()
    (data / "data.yaml").write_text("train: images/train\nnames:\n  1: cattle\n  0: elephant\n", encoding="utf-8")
    calls = {}

    class Nano:
        def train(self, **kw):
            calls["train"] = kw
            run = Path(kw["output_dir"])
            run.mkdir(parents=True)
            (run / "checkpoint_best_total.pth").write_bytes(b"")
            (run / "checkpoint_best_ema.pth").write_bytes(b"")

    class Loaded:
        def export(self, output_dir):
            (Path(output_dir) / "rfdetr-nano.onnx").write_bytes(b"")

    def from_checkpoint(path):
        calls["checkpoint"] = Path(path).name
        return Loaded()

    monkeypatch.setitem(
        sys.modules, "rfdetr", SimpleNamespace(RFDETRNano=Nano, RFDETR=SimpleNamespace(from_checkpoint=from_checkpoint))
    )
    out = tmp_path / "out"
    assert train_rfdetr.main(["--data", str(data), "--out", str(out), "--epochs", "3"]) == 0
    assert calls["train"]["dataset_dir"] == str(data) and calls["train"]["epochs"] == 3
    assert calls["checkpoint"] == "checkpoint_best_ema.pth"  # EMA weights preferred
    assert (out / "classes.txt").read_text(encoding="utf-8").split() == ["elephant", "cattle"]  # id order
