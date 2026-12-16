"""A device clock that is plainly wrong (no RTC after a power cut) is reported instead of stamping alerts wrongly."""

import json
from datetime import datetime, timezone

from zogan import config
from zogan.commands.health_check import check_clock
from zogan.monitoring.health import clock_problem


def ts(*args):
    return datetime(*args, tzinfo=timezone.utc).timestamp()


def test_clock_before_the_release_is_wrong():
    assert clock_problem(now=ts(1970, 1, 1, 0, 5)) is not None  # a Pi with no RTC and no network
    assert "1970-01-01" in clock_problem(now=ts(1970, 1, 1, 0, 5))
    assert clock_problem(now=ts(2027, 3, 1)) is None


def test_clock_behind_the_last_logged_alert_is_wrong(tmp_path, monkeypatch):
    log = tmp_path / "alerts.jsonl"
    monkeypatch.setattr(config, "ALERT_LOG_FILE", str(log))
    log.write_text(
        json.dumps({"event_id": "a", "timestamp": "2027-03-01T10:00:00+00:00"})
        + "\n"
        + "{not json\n",  # a torn last line is ignored
        encoding="utf-8",
    )
    problem = clock_problem(now=ts(2027, 2, 28, 10, 0))
    assert problem and "behind the last alert" in problem
    assert clock_problem(now=ts(2027, 3, 1, 9, 58)) is None  # small skew is fine
    assert clock_problem(now=ts(2027, 3, 2)) is None


def test_health_check_reports_the_clock(monkeypatch, tmp_path):
    monkeypatch.setattr(config, "ALERT_LOG_FILE", str(tmp_path / "none.jsonl"))
    assert check_clock().startswith("OK")
    monkeypatch.setattr("zogan.commands.health_check.time.time", lambda: ts(1970, 1, 2))
    assert check_clock().startswith("WRONG")


def test_pipeline_tells_operators_once_when_the_clock_is_wrong(monkeypatch):
    import zogan.ai.pipeline as pipeline_module
    from tests.test_pipeline import FakeModel, make_pipeline

    monkeypatch.setattr(pipeline_module, "clock_problem", lambda: "clock reads 1970-01-01 00:05 UTC")
    p = make_pipeline(FakeModel(), max_frames=3)
    sent = []
    p.notifier.send = sent.append
    p.run()
    clock = [e for e in sent if "CLOCK WRONG" in (e.message or "")]
    assert len(clock) == 1 and "1970-01-01" in clock[0].message


def test_health_flags_config_that_would_stop_zogan_run(monkeypatch):
    from zogan.commands.health_check import check_channels, check_config, check_zones

    assert check_config() == "OK"
    monkeypatch.setattr(config, "ALERT_ROUTES", {**config.ALERT_ROUTES, "HIGH": ["telegram", "pager"]})
    monkeypatch.setattr(config, "IMAGE_ZONES", [{"type": "LAKE", "polygon": [[0, 0], [1, 0], [1, 1]]}])
    result = check_config()
    assert result.startswith("INVALID") and "pager" in result and "LAKE" in result
    monkeypatch.setattr(config, "IMAGE_ZONES", [{"type": "VILLAGE", "polygon": [[0, 0], [1, 0], [1, 1]]}])
    assert check_zones().startswith("OK (1 drawn")
    monkeypatch.setattr(config, "SMS_GATEWAY_URL", "http://phone:8080")
    monkeypatch.setattr(config, "ALERT_SMS_RECIPIENTS", ["+919800000001"])
    assert "sms (phone)" in check_channels()
