"""Old alerts must not reach people as news, and a corrected clock must not make a fresh alert look old."""

import zogan.alerts.dispatcher as dispatcher
from zogan import config
from zogan.alerts.models import AlertEvent
from zogan.alerts.queue import PersistentAlertQueue

T0 = 1_800_000_000.0
MAX_AGE = config.ALERT_MAX_DELIVERY_AGE_SECONDS


def _queue(tmp_path, *ages, now=T0):
    q = PersistentAlertQueue(tmp_path / "q.jsonl")
    for i, age in enumerate(ages):
        q.enqueue(AlertEvent(alert_level="HIGH", event_id=f"e{i}"), now=now - age)
    return q


def _fake_send(monkeypatch, configured=True):
    sent = []
    monkeypatch.setattr(dispatcher, "_configured", lambda channel: configured)
    monkeypatch.setattr(dispatcher, "_send", lambda c, event, *a: sent.append(event.event_id) or {"success": True})
    return sent


def test_expired_alerts_are_dropped_before_sending(tmp_path, monkeypatch):
    sent = _fake_send(monkeypatch)
    q = _queue(tmp_path, 30 * 86400, MAX_AGE, MAX_AGE - 60)
    dispatcher.process_delivery_queue(queue=q, now=T0)
    assert sent == ["e2"] and q.failed_count == 2
    reloaded = PersistentAlertQueue(tmp_path / "q.jsonl")
    assert reloaded.pending_count == 0 and reloaded.failed_count == 2


def test_alerts_for_an_unconfigured_channel_age_out(tmp_path, monkeypatch):
    sent = _fake_send(monkeypatch, configured=False)
    q = _queue(tmp_path, MAX_AGE + 1, 60)
    dispatcher.process_delivery_queue(queue=q, now=T0)
    assert sent == [] and q.pending_count == 1


def _worker(q):
    clock = {"wall": T0, "mono": 0.0}
    w = dispatcher.DeliveryWorker(queue=q, clock=lambda: clock["wall"], monotonic=lambda: clock["mono"])
    w.run_once()
    return w, clock


def test_clock_corrected_forward_does_not_expire_a_fresh_alert(tmp_path, monkeypatch):
    sent = _fake_send(monkeypatch, configured=False)
    q = _queue(tmp_path)
    w, clock = _worker(q)
    q.enqueue(AlertEvent(alert_level="CRITICAL", event_id="fresh"), now=T0)
    clock.update(wall=T0 + 20 * 86400, mono=5.0)  # a Pi without a clock chip gets the real time from NTP
    _fake = _fake_send(monkeypatch)
    w.run_once()
    assert _fake == ["fresh"] and sent == []


def test_clock_corrected_backward_does_not_stall_retries(tmp_path, monkeypatch):
    q = _queue(tmp_path)
    w, clock = _worker(q)
    q.enqueue(AlertEvent(alert_level="CRITICAL", event_id="fresh"), now=T0)
    clock.update(wall=T0 - 86400, mono=5.0)
    sent = _fake_send(monkeypatch)
    w.run_once()
    assert sent == ["fresh"]


def test_alert_from_an_earlier_run_still_expires_after_a_clock_correction(tmp_path, monkeypatch):
    _queue(tmp_path, 60)
    q = PersistentAlertQueue(tmp_path / "q.jsonl")  # restarted: queued by an earlier run
    sent = _fake_send(monkeypatch, configured=False)
    w, clock = _worker(q)
    clock.update(wall=T0 + 20 * 86400, mono=5.0)
    w.run_once()
    assert sent == [] and q.failed_count == 1
