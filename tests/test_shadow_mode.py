"""
Shadow mode (config.SHADOW_MODE): during a pilot's first weeks every alert is logged with "shadow": true and sent
to nobody; SYSTEM messages still reach the operator chat (and only it), and /report from a person still goes out.
"""

import json

import pytest

from zogan import config
import zogan.alerts.dispatcher as dispatcher
from zogan.alerts.models import DELIVERY_SKIPPED, AlertEvent
from zogan.alerts.queue import PersistentAlertQueue


@pytest.fixture
def sent(tmp_path, monkeypatch):
    monkeypatch.setattr(config, "SHADOW_MODE", True)
    monkeypatch.setattr(config, "ALERT_LOG_FILE", str(tmp_path / "alerts.jsonl"))
    monkeypatch.setattr(
        config,
        "ALERT_ROUTES",
        {
            "CRITICAL": ["local", "telegram", "sms", "voice"],
            "HIGH": ["telegram", "sms"],
            "ALL_CLEAR": ["telegram"],
            "SYSTEM": ["telegram", "ntfy"],
            "ESCALATION": ["telegram", "voice"],
            "REPORT": ["telegram"],
        },
    )
    calls = []
    monkeypatch.setattr(dispatcher, "_configured", lambda channel: True)
    monkeypatch.setattr(dispatcher, "_recipients", lambda channel, event: [None])
    monkeypatch.setattr(
        dispatcher,
        "_send",
        lambda channel, event, recipient, timeout: calls.append((channel, event.kind)) or {"success": True},
    )
    return calls


def _dispatch(tmp_path, **kw):
    return dispatcher.dispatch_alert(
        AlertEvent(camera_id="cam", confidence=0.9, **kw),
        log_file=tmp_path / "alerts.jsonl",
        queue=PersistentAlertQueue(queue_file=tmp_path / "queue.jsonl"),
        verbose=False,
    )


@pytest.mark.parametrize("kind", [None, "ALERT", "UPDATE", "REMINDER", "ESCALATION", "ALL_CLEAR"])
def test_camera_alerts_are_logged_and_sent_to_nobody(tmp_path, sent, kind):
    res = _dispatch(tmp_path, alert_level="CRITICAL", kind=kind)

    assert sent == []
    assert res["shadow"] is True and res["delivery_status"] == DELIVERY_SKIPPED
    record = json.loads((tmp_path / "alerts.jsonl").read_text(encoding="utf-8").splitlines()[-1])
    assert record["shadow"] is True and record["alert_level"] == "CRITICAL"


def test_system_messages_reach_the_operator_chat_only(tmp_path, sent):
    res = _dispatch(tmp_path, alert_level="HIGH", kind="SYSTEM", message="camera OFFLINE")

    assert sent == [("telegram", "SYSTEM")]  # not ntfy: a pilot's topic may already reach villagers
    assert "shadow" not in res


def test_a_persons_report_still_goes_out(tmp_path, sent):
    _dispatch(tmp_path, alert_level="HIGH", kind="REPORT", message="3 elephants near the school path")

    assert sent == [("telegram", "REPORT")]


def test_off_by_default_alerts_are_sent(tmp_path, sent, monkeypatch):
    monkeypatch.setattr(config, "SHADOW_MODE", False)

    res = _dispatch(tmp_path, alert_level="HIGH", kind="ALERT")

    assert sent == [("telegram", "ALERT"), ("sms", "ALERT")]
    record = json.loads((tmp_path / "alerts.jsonl").read_text(encoding="utf-8").splitlines()[-1])
    assert "shadow" not in record and "shadow" not in res


def test_shadow_flag_survives_the_log_round_trip():
    event = AlertEvent.from_dict(AlertEvent(shadow=True).to_dict())
    assert event.shadow is True
    assert "shadow" not in AlertEvent().to_dict()
