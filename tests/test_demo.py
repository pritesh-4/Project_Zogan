"""`zogan demo`: the first thing a new user runs after installing."""

import json

import pytest

from zogan import config
from zogan.commands import demo

CHANGED_BY_DEMO = (
    "ALERT_LOG_FILE ALERT_QUEUE_FILE ALERT_ACK_FILE CAP_REFERENCES_FILE EVENT_CLIP_DIR UNCERTAIN_FRAME_DIR "
    "TELEGRAM_BOT_ENABLED MOTION_GATE_ENABLED ALERT_ROUTES IMAGE_ZONES"
).split()


@pytest.fixture(autouse=True)
def restore_settings(monkeypatch):
    """The demo changes settings for its own process; put them back for the tests after this one."""
    for name in CHANGED_BY_DEMO:
        monkeypatch.setattr(config, name, getattr(config, name))


def test_demo_passes_end_to_end_and_sends_nothing(tmp_path, monkeypatch, capsys):
    sent = []
    monkeypatch.setattr("zogan.alerts.dispatcher.send_telegram_alert", lambda *a, **k: sent.append(a))
    assert demo.main(["--out", str(tmp_path / "out")]) == 0
    out = capsys.readouterr().out
    assert out.count("PASS") == 4 and "All 4 steps passed" in out

    assert (tmp_path / "out" / "detected.jpg").is_file()
    alerts = [json.loads(line) for line in (tmp_path / "out" / "alerts.jsonl").read_text(encoding="utf-8").splitlines()]
    assert any(a.get("alert_level") in ("HIGH", "CRITICAL") for a in alerts)
    assert sent == []  # every route is empty: logged locally only
    assert all(routes == [] for routes in config.ALERT_ROUTES.values())


def test_demo_stops_with_a_clear_message_when_there_is_no_model(tmp_path, monkeypatch, capsys):
    monkeypatch.setattr("zogan.ai.model_manager.resolve_model_path", lambda *a, **k: (None, "Custom"))
    assert demo.main(["--out", str(tmp_path / "out")]) == 1
    out = capsys.readouterr().out
    assert "FAIL  no model: connect to the internet" in out and "[3/4]" not in out
