"""Incidents across camera outages, clock jumps, restarts and a dead detector: people must never be told a wrong thing."""

import json
from pathlib import Path

import pytest

import zogan.ai.pipeline as pipeline_mod
import zogan.alerts.incidents as incidents
from zogan import config
from zogan.alerts.incidents import IncidentNotifier
from zogan.alerts.models import AlertEvent
from zogan.alerts.queue import PersistentAlertQueue
from zogan.monitoring.test_doubles import FakeCamera
from tests.test_pipeline import FakeModel, alerts, make_pipeline  # noqa: F401  (alerts is a fixture)

T0 = 1_800_000_000.0


def _alert(n, now, event_id="zogan-1", level="HIGH"):
    return n.classify(AlertEvent(alert_level=level, event_id=event_id, camera_id="cam"), now=now)


def _watch(n, start, seconds, step=5.0):
    """Empty frames every `step` seconds after `start`; returns the first message sent and its time."""
    t = start
    while t < start + seconds:
        t += step
        event = n.tick(False, now=t)
        if event:
            return event, t
    return None, t


# ------------------------------------------------------------------ ALL CLEAR needs watched time


@pytest.mark.parametrize("gap", [660.0, 3600.0, -3600.0])  # camera down 11 min; clock corrected by an hour either way
def test_time_without_frames_is_not_quiet_time(gap):
    n = IncidentNotifier(send=lambda e: None)
    _alert(n, T0)
    n.tick(True, now=T0)
    assert n.tick(False, now=T0 + gap) is None
    event, t = _watch(n, T0 + gap, 700)
    assert event.kind == "ALL_CLEAR" and t - (T0 + gap) == 600
    assert ("no camera picture for" in event.message) == (gap > 0)


def test_elephant_after_a_long_outage_is_a_new_alert_even_if_the_old_one_was_acknowledged():
    n = IncidentNotifier(send=lambda e: None)
    _alert(n, T0)
    n.acknowledge("zogan-1", "Asha", now=T0 + 60)
    n.tick(True, now=T0 + 3600)  # the pipeline ticks before it classifies
    assert _alert(n, T0 + 3601, "zogan-2") == "ALERT" and n.incident_id == "zogan-2" and n.acknowledged_by is None


def test_the_new_alert_is_not_merged_into_the_old_one_still_queued(tmp_path):
    n = IncidentNotifier(send=lambda e: None)
    q = PersistentAlertQueue(tmp_path / "q.jsonl")
    for now in (T0, T0 + 3600):  # camera and network both down for an hour; the risk engine kept its event ID
        n.tick(True, now=now)
        event = AlertEvent(alert_level="HIGH", event_id="zogan-1", camera_id="cam")
        assert n.classify(event, now=now) == "ALERT"
        q.enqueue(event, now=now)
    assert q.pending_count == 2


def test_one_false_frame_after_an_outage_does_not_cancel_the_all_clear():
    n = IncidentNotifier(send=lambda e: None)
    _alert(n, T0)
    n.tick(True, now=T0 + 3600)
    event, _ = _watch(n, T0 + 3600, 700)
    assert event.kind == "ALL_CLEAR" and event.incident_id == "zogan-1"


# ------------------------------------------------------------------ restart


def test_incident_survives_a_restart(tmp_path):
    state = tmp_path / "logs" / "state.json"
    n = IncidentNotifier(send=lambda e: None, state_file=state)
    _alert(n, T0, level="CRITICAL")
    n.acknowledge("zogan-1", "Asha", now=T0 + 30)

    sent = []
    again = IncidentNotifier(send=sent.append, clock=lambda: T0 + 60, state_file=state)
    assert again.summary()["acknowledged_by"] == "Asha" and again.summary()["level"] == "CRITICAL"
    event, _ = _watch(again, T0 + 60, 700)
    assert sent == [event] and event.kind == "ALL_CLEAR" and event.incident_id == "zogan-1"
    assert not IncidentNotifier(send=sent.append, clock=lambda: T0 + 900, state_file=state).active


def test_an_incident_of_shadow_mode_does_not_hide_the_first_real_alert(tmp_path, monkeypatch):
    state = tmp_path / "state.json"
    monkeypatch.setattr(config, "SHADOW_MODE", True)
    _alert(IncidentNotifier(send=lambda e: None, state_file=state), T0)  # logged only: nobody was told
    monkeypatch.setattr(config, "SHADOW_MODE", False)
    n = IncidentNotifier(send=lambda e: None, clock=lambda: T0 + 60, state_file=state)
    assert _alert(n, T0 + 60, "zogan-2") == "ALERT"


def test_an_incident_from_last_month_is_not_restored(tmp_path):
    state = tmp_path / "state.json"
    _alert(IncidentNotifier(send=lambda e: None, state_file=state), T0)
    assert not IncidentNotifier(send=lambda e: None, clock=lambda: T0 + 30 * 86400, state_file=state).active


@pytest.mark.parametrize("text", ["", "{", "[]", '{"incident": {"incident_id": "x"}}', '{"incident": 3}'])
def test_unreadable_state_never_stops_startup(tmp_path, text):
    state = tmp_path / "state.json"
    state.write_text(text, encoding="utf-8")
    n = IncidentNotifier(send=lambda e: None, clock=lambda: T0, state_file=state)
    assert not n.active and _alert(n, T0) == "ALERT"
    assert json.loads(state.read_text(encoding="utf-8"))["incident"]["incident_id"] == "zogan-1"


def test_system_messages_stay_rate_limited_across_a_restart_loop(tmp_path):
    sent = []
    for i in range(5):  # systemd restarts a crashing service every 10 s
        n = IncidentNotifier(send=sent.append, state_file=tmp_path / "state.json", clock=lambda: T0)
        n.system("detector", "FAILED", "broken", now=T0 + 10 * i)
    assert len(sent) == 1


def test_only_live_cameras_keep_incident_state(alerts, tmp_path):  # noqa: F811
    assert make_pipeline(FakeModel()).notifier.state_file is None
    live = make_pipeline(FakeModel(), source=0).notifier.state_file
    assert live == Path(config.INCIDENT_STATE_FILE) and tmp_path in live.parents


# ------------------------------------------------------------------ pipeline


def test_dead_detector_tells_the_operators_and_fails_the_run(alerts):  # noqa: F811
    p = make_pipeline(FakeModel(fail=True), max_frames=20)
    assert p.run() is False
    [msg] = [e.message for e in alerts["dispatched"] if e.kind == "SYSTEM"]
    assert "DETECTOR FAILED" in msg and "injected inference failure" in msg


def test_crash_in_the_frame_loop_tells_the_operators(alerts, monkeypatch):  # noqa: F811
    p = make_pipeline(FakeModel(), max_frames=5)
    monkeypatch.setattr(p, "_assess_risk", lambda *a: 1 / 0)
    assert p.run() is False
    [msg] = [e.message for e in alerts["dispatched"] if e.kind == "SYSTEM"]
    assert "PIPELINE STOPPED" in msg and "division by zero" in msg


def test_escalation_is_sent_while_the_camera_is_down(alerts, monkeypatch):  # noqa: F811
    monkeypatch.setattr(incidents, "is_telegram_configured", lambda: True)
    monkeypatch.setattr(config, "CAMERA_MAX_RECONNECT_ATTEMPTS", 2)
    p = make_pipeline(FakeModel(), FakeCamera(opened=False), source=0)
    _alert(p.notifier, p.notifier.clock() - config.ALERT_ESCALATE_AFTER_SECONDS)
    assert p.run() is False
    assert [e.kind for e in alerts["dispatched"]].count("ESCALATION") == 1


def test_sigterm_shuts_down_cleanly_and_flushes_alerts_before_clips(alerts, monkeypatch):  # noqa: F811
    import signal

    class Stopped(FakeCamera):
        def read(self):
            if self._frame_count == 3:
                signal.raise_signal(signal.SIGTERM)  # systemctl stop, docker stop
            return super().read()

    before = signal.getsignal(signal.SIGTERM)
    order = []
    monkeypatch.setattr(pipeline_mod.DeliveryWorker, "stop", lambda self: order.append("alerts"))
    p = make_pipeline(FakeModel(), Stopped())
    monkeypatch.setattr(p.clips, "close", lambda: order.append("clips"))  # may blur for minutes on a small board
    assert p.run() is True
    assert order == ["alerts", "clips"] and signal.getsignal(signal.SIGTERM) == before


def test_sigterm_during_shutdown_does_not_cut_the_flush_short(alerts, monkeypatch):  # noqa: F811
    import signal

    flushed = []

    def stop(self):
        signal.raise_signal(signal.SIGTERM)
        flushed.append(True)

    monkeypatch.setattr(pipeline_mod.DeliveryWorker, "stop", stop)
    assert make_pipeline(FakeModel(), max_frames=2).run() is True
    assert flushed == [True]
