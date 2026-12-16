"""Place names: an image zone's local name ("school path") reaches the alert text and the SMS."""

from zogan import config
from zogan.ai import image_zones as iz
from zogan.alerts.messages import render_long, render_sms
from zogan.alerts.models import AlertEvent, create_alert_event
from tests.test_pipeline import FakeModel, _box, alerts, make_pipeline  # noqa: F401  (alerts is a fixture)

SCHOOL = {"name": "school path", "type": "VILLAGE", "polygon": [[0, 0.75], [1, 0.75], [1, 1], [0, 1]]}
FIELDS = {"name": "paddy fields", "type": "BUFFER", "polygon": [[0, 0.45], [1, 0.45], [1, 1], [0, 1]]}
AUTO = {"type": "VILLAGE", "polygon": [[0, 0.75], [1, 0.75], [1, 1], [0, 1]]}  # name becomes village_0


def test_place_name_prefers_most_severe_named_zone():
    zones = iz.load_image_zones([FIELDS, SCHOOL])
    assert iz.place_name([(0.5, 0.9)], zones) == "school path"  # inside both: VILLAGE wins
    assert iz.place_name([(0.5, 0.6)], zones) == "paddy fields"
    assert iz.place_name([(0.5, 0.1)], zones) is None
    assert iz.place_name([(0.5, 0.9)], iz.load_image_zones([AUTO])) is None  # auto names mean nothing to people


def test_pipeline_alert_carries_place(alerts, monkeypatch):  # noqa: F811
    monkeypatch.setattr(config, "IMAGE_ZONES", [SCHOOL])
    model = FakeModel([_box(0, 0.95, (200, 200, 400, 420), track_id=3)])
    make_pipeline(model, max_frames=20, sim_mode=False).run()
    risk_info = alerts["alerts"][0]["risk_info"]
    assert risk_info["place"] == "school path"
    event = create_alert_event(confidence=0.95, risk_info=risk_info)
    assert AlertEvent.from_dict(event.to_dict()).place == "school path"


def test_place_in_message_and_sms(monkeypatch):
    monkeypatch.setattr(config, "SITE_NAME", "Valparai east")
    named = AlertEvent(alert_level="HIGH", camera_id="cam-1", zone="VILLAGE", place="school path")
    assert "Place: school path" in render_long(named)
    assert "near school path, Valparai east" in render_sms(named)
    plain = AlertEvent(alert_level="HIGH", camera_id="cam-1", zone="VILLAGE")
    assert "Place:" not in render_long(plain)
    assert "near cam cam-1," in render_sms(plain)
