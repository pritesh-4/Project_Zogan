"""Offline queue durability: failed saves are visible, corrupt lines are kept aside, overflow keeps the urgent."""

import os

from zogan.alerts.models import DELIVERY_FAILED, create_alert_event
from zogan.alerts.queue import PersistentAlertQueue


def event(level):
    return create_alert_event(confidence=0.9, risk_info={"risk_level": level})


def test_save_failure_is_reported_and_items_stay_in_memory(tmp_path, monkeypatch):
    q = PersistentAlertQueue(tmp_path / "q.jsonl")
    real_replace = os.replace
    monkeypatch.setattr(os, "replace", lambda *a: (_ for _ in ()).throw(OSError("disk full")))
    item = q.enqueue(event("HIGH"), error="offline")
    assert not q.persisted and "disk full" in q.last_save_error
    assert q.pending_count == 1 and q.get(item.key) is not None  # still retried while the program runs
    assert [p.name for p in tmp_path.iterdir()] == []  # no stray temp file

    monkeypatch.setattr(os, "replace", real_replace)
    q.enqueue(event("HIGH"), error="offline")
    assert q.persisted
    assert PersistentAlertQueue(tmp_path / "q.jsonl").pending_count == 2  # both reached the disk


def test_corrupt_lines_are_quarantined_not_dropped(tmp_path):
    path = tmp_path / "q.jsonl"
    q = PersistentAlertQueue(path)
    q.enqueue(event("HIGH"), error="offline")
    with open(path, "a", encoding="utf-8") as f:
        f.write('{"torn": \n')
    reloaded = PersistentAlertQueue(path)
    assert reloaded.pending_count == 1 and reloaded.corrupt_lines == 1
    assert (tmp_path / "q.jsonl.corrupt").read_text(encoding="utf-8") == '{"torn": \n'


def test_full_queue_never_drops_a_higher_level_alert_for_a_lower_one(tmp_path):
    q = PersistentAlertQueue(tmp_path / "q.jsonl", max_size=2)
    q.enqueue(event("CRITICAL"), error="offline")
    q.enqueue(event("HIGH"), error="offline")

    low = q.enqueue(event("LOW"), error="offline")
    assert low.status == DELIVERY_FAILED and q.get(low.key) is None
    assert sorted(it.event.alert_level for it in q.get_pending()) == ["CRITICAL", "HIGH"]

    q.enqueue(event("CRITICAL"), error="offline")  # more urgent than HIGH: HIGH makes room
    assert sorted(it.event.alert_level for it in q.get_pending()) == ["CRITICAL", "CRITICAL"]


def test_pipeline_health_degrades_when_the_queue_is_not_on_disk(tmp_path):
    from zogan.ai.pipeline import Pipeline
    from zogan.monitoring import SystemHealthMonitor

    health = SystemHealthMonitor()
    fake = type("P", (), {"health": health})()
    Pipeline._on_delivery_stats(fake, {"queue_error": "OSError: read-only file system", "pending_remaining": 3})
    snap = health.get_snapshot()
    assert snap.alert_delivery_status != "HEALTHY"
