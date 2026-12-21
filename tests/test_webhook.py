"""Webhook channel: JSON or CAP 1.2 XML posted to one URL, for EarthRanger-style systems and CAP aggregators."""

import json
import xml.etree.ElementTree as ET
from datetime import datetime, timezone

import pytest

from zogan import config
import zogan.alerts.channels as channels
from zogan.alerts import cap
from zogan.alerts.models import AlertEvent

NS = {"cap": "urn:oasis:names:tc:emergency:cap:1.2"}
TS = datetime(2026, 12, 15, 9, 0, 5, 123456, tzinfo=timezone.utc).isoformat()


def _event(kind="ALERT", level="CRITICAL", **kw):
    data = dict(event_id="zogan-1", timestamp=TS, alert_level=level, risk_score=88, confidence=0.91)
    data.update(camera_id="cam-7", kind=kind, incident_id="inc-1", **kw)
    return AlertEvent(**data)


class FakeUrlopen:
    def __init__(self):
        self.requests = []

    def __call__(self, req, timeout=None):
        self.requests.append(req)

        class R:
            def __enter__(self):
                return self

            def __exit__(self, *a):
                return False

            def read(self):
                return b"ok"

        return R()


@pytest.fixture
def hook(monkeypatch):
    fake = FakeUrlopen()
    monkeypatch.setattr(channels.urllib.request, "urlopen", fake)
    monkeypatch.setattr(config, "WEBHOOK_URL", "https://hooks.example/zogan")
    monkeypatch.setattr(config, "SITE_NAME", "Test village")
    monkeypatch.setattr(config, "CAP_AREA_CIRCLE", "")
    return fake


def test_unconfigured_webhook_is_skipped(monkeypatch):
    monkeypatch.setattr(config, "WEBHOOK_URL", "")
    assert not channels.CHANNELS["webhook"].is_configured()
    assert channels.send_webhook(_event())["status"] == "not_configured"


def test_json_body_has_the_event_without_local_file_paths(hook, monkeypatch):
    monkeypatch.setattr(config, "WEBHOOK_FORMAT", "json")
    monkeypatch.setenv("WEBHOOK_TOKEN", "wh_secret")
    assert channels.send_webhook(_event(clip_path="logs/clips/a.mp4", thumbnail_path="logs/clips/a.jpg"))["success"]
    req = hook.requests[-1]
    body = json.loads(req.data)
    assert req.full_url == "https://hooks.example/zogan" and req.get_header("Content-type") == "application/json"
    assert req.get_header("Authorization") == "Bearer wh_secret"
    assert body["event_id"] == "zogan-1" and body["risk_level"] == "CRITICAL" and body["site"] == "Test village"
    assert "clip_path" not in body and "thumbnail_path" not in body


def test_cap_alert_has_the_required_elements(hook, monkeypatch):
    monkeypatch.setattr(config, "WEBHOOK_FORMAT", "cap")
    assert channels.send_webhook(_event())["success"]
    req = hook.requests[-1]
    assert req.get_header("Content-type") == "application/cap+xml"
    root = ET.fromstring(req.data)
    get = lambda path: root.findtext(path, namespaces=NS)  # noqa: E731
    assert root.tag == "{urn:oasis:names:tc:emergency:cap:1.2}alert"
    assert get("cap:identifier") == "zogan-1"
    assert get("cap:sent") == "2026-12-15T09:00:05+00:00"  # CAP: no fractions, no "Z"
    assert (get("cap:status"), get("cap:msgType"), get("cap:scope")) == ("Actual", "Alert", "Public")
    assert get("cap:info/cap:category") == "Safety"
    assert get("cap:info/cap:responseType") == "Avoid"
    assert (get("cap:info/cap:urgency"), get("cap:info/cap:severity")) == ("Immediate", "Severe")
    assert get("cap:info/cap:certainty") == "Likely"  # a model detection, not a confirmed sighting
    assert get("cap:info/cap:area/cap:areaDesc") == "Test village, camera cam-7"
    assert root.find("cap:info/cap:area/cap:circle", NS) is None  # no coordinates unless configured


def test_cap_update_references_the_first_alert_and_all_clear(hook, monkeypatch):
    monkeypatch.setattr(config, "WEBHOOK_FORMAT", "cap")
    monkeypatch.setattr(config, "CAP_AREA_CIRCLE", "11.6,76.6 0.5")
    channels.send_webhook(_event())
    channels.send_webhook(_event(kind="UPDATE", event_id="zogan-2"))
    root = ET.fromstring(hook.requests[-1].data)
    assert root.findtext("cap:msgType", namespaces=NS) == "Update"
    assert root.findtext("cap:references", namespaces=NS).endswith(",zogan-1,2026-12-15T09:00:05+00:00")
    assert root.findtext("cap:info/cap:area/cap:circle", namespaces=NS) == "11.6,76.6 0.5"

    channels.send_webhook(_event(kind="ALL_CLEAR", event_id="zogan-3", level="LOW"))
    root = ET.fromstring(hook.requests[-1].data)
    assert root.findtext("cap:msgType", namespaces=NS) == "Update"
    assert root.findtext("cap:info/cap:responseType", namespaces=NS) == "AllClear"
    assert root.findtext("cap:info/cap:urgency", namespaces=NS) == "Past"


def test_cap_update_after_a_restart_still_references_the_first_alert(hook, monkeypatch):
    import importlib

    monkeypatch.setattr(config, "WEBHOOK_FORMAT", "cap")
    channels.send_webhook(_event())
    importlib.reload(cap)  # a new process: nothing in memory, only the references file
    channels.send_webhook(_event(kind="UPDATE", event_id="zogan-2"))
    root = ET.fromstring(hook.requests[-1].data)
    assert root.findtext("cap:references", namespaces=NS).endswith(",zogan-1,2026-12-15T09:00:05+00:00")


def test_simulated_location_is_an_exercise(hook, monkeypatch):
    monkeypatch.setattr(config, "WEBHOOK_FORMAT", "cap")
    channels.send_webhook(_event(simulation_mode=True))
    assert ET.fromstring(hook.requests[-1].data).findtext("cap:status", namespaces=NS) == "Exercise"


def test_unknown_format_is_a_permanent_error(hook, monkeypatch):
    monkeypatch.setattr(config, "WEBHOOK_FORMAT", "yaml")
    result = channels.send_webhook(_event())
    assert not result["success"] and result["permanent"] and not hook.requests
