"""Motion gate: the detector is skipped only on still frames, and never while an elephant may be in view."""

import numpy as np

from zogan import config
from zogan.ai.motion import MotionGate
from tests.test_pipeline import FakeModel, _box, alerts, make_pipeline  # noqa: F401  (alerts is a fixture)


def still(value=40):
    return np.full((360, 640, 3), value, dtype=np.uint8)


def with_block(x, size=60):
    frame = still()
    frame[100 : 100 + size, x : x + size] = 220
    return frame


def gate(**kw):
    kw.setdefault("hold_seconds", 10.0)
    kw.setdefault("max_skip_seconds", 3.0)
    return MotionGate(**kw)


def test_first_frame_runs_then_a_still_view_is_skipped_until_the_max_skip():
    g = gate()
    assert g.should_detect(still(), 0.0)
    assert not g.should_detect(still(), 1.0)
    assert not g.should_detect(still(), 2.9)
    assert g.should_detect(still(), 3.0)  # bounded delay for a still elephant
    assert g.skipped == 2 and g.frames == 4


def test_motion_wakes_the_detector_for_the_hold_period():
    g = gate()
    g.should_detect(still(), 0.0)
    assert g.should_detect(with_block(100), 1.0)
    for t in (2.0, 5.0, 10.9):  # nothing moves any more, but a standing elephant would not move either
        assert g.should_detect(with_block(100), t)
    assert not g.should_detect(with_block(100), 11.5)


def test_slow_movement_adds_up_against_the_last_detector_frame():
    g = gate(min_area=0.01, max_skip_seconds=100.0)
    g.should_detect(with_block(100), 0.0)
    # 2 px per frame changes too little each frame; compared with the reference it soon counts.
    woke = [g.should_detect(with_block(100 + 2 * i), float(i)) for i in range(1, 30)]
    assert any(woke)


def test_sensor_noise_is_not_motion():
    g = gate(max_skip_seconds=100.0)
    rng = np.random.default_rng(0)
    g.should_detect(still(), 0.0)
    for t in range(1, 10):
        noisy = np.clip(still().astype(int) + rng.integers(-8, 9, size=still().shape), 0, 255).astype(np.uint8)
        assert not g.should_detect(noisy, float(t))


def test_keep_awake_and_resolution_change_force_detection():
    g = gate(max_skip_seconds=100.0)
    g.should_detect(still(), 0.0)
    g.keep_awake(1.0)
    assert g.should_detect(still(), 5.0)
    assert not g.should_detect(still(), 11.5)
    assert g.should_detect(np.full((480, 640, 3), 40, dtype=np.uint8), 12.0)  # camera reconnected at a new size


def test_pipeline_skips_the_detector_on_a_still_view(alerts, monkeypatch):  # noqa: F811
    monkeypatch.setattr(config, "MOTION_GATE_ENABLED", True)
    monkeypatch.setattr(config, "MOTION_GATE_MAX_SKIP_SECONDS", 3600.0)
    model = FakeModel()
    p = make_pipeline(model, max_frames=10)
    p.run()
    assert model.calls == 1
    assert p.motion_gate.skipped == 9


def test_pipeline_keeps_detecting_while_an_elephant_is_seen(alerts, monkeypatch):  # noqa: F811
    monkeypatch.setattr(config, "MOTION_GATE_ENABLED", True)
    monkeypatch.setattr(config, "MOTION_GATE_MAX_SKIP_SECONDS", 3600.0)
    model = FakeModel([_box(0, 0.5, (100, 100, 200, 200))])  # even a low-confidence one
    p = make_pipeline(model, max_frames=10)
    p.run()
    assert model.calls == 10


def test_gate_is_off_by_default(alerts):  # noqa: F811
    model = FakeModel()
    p = make_pipeline(model, max_frames=5)
    p.run()
    assert p.motion_gate is None and model.calls == 5
