"""Image-space zones (roadmap Track B): geometry, config validation, pipeline wiring, calibration save."""

import json
import math
from types import SimpleNamespace

import pytest
from pathlib import Path
import yaml

from zogan import config
from zogan.ai import image_zones as iz
from zogan.alerts.models import create_alert_event
from zogan.commands.draw_zones import save_zones, to_entry
from tests.test_pipeline import FakeModel, _box, alerts, make_pipeline  # noqa: F401  (alerts is a fixture)

# FakeCamera frames are 640x480. Bottom 25% is the village, the band above it the buffer.
VILLAGE = {"name": "village", "type": "VILLAGE", "polygon": [[0, 0.75], [1, 0.75], [1, 1], [0, 1]]}
BUFFER = {"name": "fields", "type": "BUFFER", "polygon": [[0, 0.45], [1, 0.45], [1, 0.75], [0, 0.75]]}


def test_contains_and_distance():
    zone = iz.load_image_zones([VILLAGE])[0]
    assert zone.contains((0.5, 0.9))
    assert not zone.contains((0.5, 0.5))
    assert zone.distance((0.5, 0.9), 640, 480) == 0.0
    # 0.25 of 480 px = 120 px above the edge, over a 800 px diagonal.
    assert math.isclose(zone.distance((0.5, 0.5), 640, 480), 120 / 800)


def test_classify_picks_most_severe_zone_and_foot_point():
    zones = iz.load_image_zones([BUFFER, VILLAGE])
    assert iz.foot_point((100, 100, 300, 300), 640, 480) == (200 / 640, 300 / 480)
    assert iz.classify((0.5, 0.9), zones) == "VILLAGE"
    assert iz.classify((0.5, 0.6), zones) == "BUFFER"
    assert iz.classify((0.5, 0.1), zones) == "OUTSIDE"
    assert iz.distance_to_protected((0.5, 0.1), iz.load_image_zones([BUFFER]), 640, 480) == float("inf")


@pytest.mark.parametrize(
    "entry",
    [
        {"type": "LAKE", "polygon": [[0, 0], [1, 0], [1, 1]]},
        {"type": "VILLAGE", "polygon": [[0, 0], [1, 0]]},
        {"type": "VILLAGE", "polygon": [[0, 0], [640, 0], [640, 480]]},  # pixels, not normalized
        {"type": "VILLAGE", "polygon": "nope"},
        "VILLAGE",
    ],
)
def test_bad_zone_config_fails_loudly(entry):
    with pytest.raises(ValueError):
        iz.load_image_zones([entry])


def test_image_zones_drive_risk_without_simulation(alerts, monkeypatch):  # noqa: F811
    monkeypatch.setattr(config, "IMAGE_ZONES", [VILLAGE, BUFFER])
    # Box bottom at y=420 of 480 → foot inside the village band.
    model = FakeModel([_box(0, 0.95, (200, 200, 400, 420), track_id=3)])
    p = make_pipeline(model, max_frames=20, sim_mode=False)
    assert p.run() is True

    r = p.current_risk_assessment
    assert p.geo_mode == "IMAGE_ZONES"
    assert r.zone == "VILLAGE" and r.level in ("HIGH", "CRITICAL")
    assert math.isinf(r.distance_to_protected)  # metres are never invented
    assert len(alerts["alerts"]) == 1
    assert alerts["alerts"][0]["risk_info"]["geo_mode"] == "IMAGE_ZONES"


def test_elephant_outside_zones_stays_low(alerts, monkeypatch):  # noqa: F811
    monkeypatch.setattr(config, "IMAGE_ZONES", [VILLAGE])
    model = FakeModel([_box(0, 0.95, (200, 20, 300, 100), track_id=3)])  # far up the frame
    p = make_pipeline(model, max_frames=20, sim_mode=True)  # zones win over simulation
    p.run()
    assert p.current_risk_assessment.zone == "OUTSIDE"
    assert p.current_risk_assessment.level in ("LOW", "MEDIUM")
    assert alerts["alerts"] == []


def test_approach_trend_from_image_distance(alerts, monkeypatch):  # noqa: F811
    monkeypatch.setattr(config, "IMAGE_ZONES", [VILLAGE])
    p = make_pipeline(FakeModel(), sim_mode=False)
    trends = []
    for bottom in (100, 160, 220, 280, 340):  # walking down the frame toward the village
        track = SimpleNamespace(track_id=1, bbox=(200, bottom - 80, 300, bottom))
        trends.append(p._locate_in_image([track], (480, 640, 3))[2])
    assert trends[0] == "UNKNOWN" and trends[-1] == "APPROACHING"
    for _ in range(config.TREND_WINDOW_SIZE):  # standing still (box jitter of 2 px) for a full window
        trend = p._locate_in_image([SimpleNamespace(track_id=1, bbox=(200, 262, 300, 342))], (480, 640, 3))[2]
    assert trend == "STABLE"


def test_trend_is_per_elephant_not_faked_by_a_second_one(alerts, monkeypatch):  # noqa: F811
    """Two elephants standing still at different spots: neither approaches, whichever is nearest."""
    monkeypatch.setattr(config, "IMAGE_ZONES", [VILLAGE])
    p = make_pipeline(FakeModel(), sim_mode=False)
    far = SimpleNamespace(track_id=1, bbox=(100, 20, 200, 100))
    near = SimpleNamespace(track_id=2, bbox=(400, 200, 500, 280))
    trends = [p._locate_in_image([far] if i < 3 else [far, near], (480, 640, 3))[2] for i in range(8)]
    # One shared tracker saw the nearest distance jump when elephant 2 appeared and called it APPROACHING.
    assert "APPROACHING" not in trends
    p._locate_in_image([near], (480, 640, 3))
    p.tracker.tracks.clear()
    p._locate_in_image([near], (480, 640, 3))
    assert set(p.image_trends) == {2}  # elephant 1's trend dropped once its track is gone


def test_unmeasured_distance_is_not_logged_as_infinity():
    event = create_alert_event(
        confidence=0.9, risk_info={"distance_to_protected_m": float("inf"), "geo_mode": "IMAGE_ZONES"}
    )
    assert event.distance_m is None and event.to_dict()["simulation"] is False
    json.dumps(event.to_dict(), allow_nan=False)  # raises if Infinity slipped into the log


def test_draw_tool_saves_normalized_zones_and_keeps_other_settings(tmp_path):
    path = tmp_path / "device.yaml"
    path.write_text("CAMERA_INDEX: 2\nIMAGE_ZONES: []\n", encoding="utf-8")
    entry = to_entry([(0, 360), (640, 360), (640, 480), (0, 480)], "VILLAGE", 0, 640, 480)
    save_zones(path, [entry])

    data = yaml.safe_load(path.read_text(encoding="utf-8"))
    assert data["CAMERA_INDEX"] == 2
    assert data["IMAGE_ZONES"][0]["polygon"] == [[0.0, 0.75], [1.0, 0.75], [1.0, 1.0], [0.0, 1.0]]
    assert iz.load_image_zones(data["IMAGE_ZONES"])[0].zone_type == "VILLAGE"

    with pytest.raises(ValueError):
        save_zones(path, [{"type": "VILLAGE", "polygon": [[0, 0], [1, 1]]}])


def test_draw_tool_saves_the_reference_view_for_the_visibility_monitor(tmp_path):
    import numpy as np

    path = tmp_path / "device.yaml"
    entry = to_entry([(0, 360), (640, 360), (640, 480), (0, 480)], "VILLAGE", 0, 640, 480)
    save_zones(path, [entry], np.full((480, 640, 3), 90, np.uint8))
    ref = yaml.safe_load(path.read_text(encoding="utf-8"))["VISIBILITY_REFERENCE_IMAGE"]
    assert ref.endswith(".jpg") and Path(ref).is_file() and Path(ref).parent == tmp_path
