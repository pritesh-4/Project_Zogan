"""The alert log rotates at a size limit so an unattended device never fills its disk; history still sees it all."""

from zogan import config
from zogan.alerts import event_logger
from zogan.alerts.event_logger import log_alert
from zogan.alerts.history import count_alerts, load_alerts


def test_log_rotates_keeps_backups_and_history_reads_them_in_order(tmp_path, monkeypatch):
    log = tmp_path / "alerts.jsonl"
    monkeypatch.setattr(config, "ALERT_LOG_MAX_BYTES", 200)
    monkeypatch.setattr(config, "ALERT_LOG_BACKUPS", 2)

    for i in range(40):
        log_alert({"event_id": f"e{i}", "message": "x" * 40}, log_file=log)

    files = sorted(p.name for p in tmp_path.iterdir())
    assert files == ["alerts.jsonl", "alerts.jsonl.1", "alerts.jsonl.2"]  # oldest backups dropped
    assert all(p.stat().st_size <= 200 + 100 for p in tmp_path.iterdir())

    ids = [a["event_id"] for a in load_alerts(log)]
    assert ids == sorted(ids, key=lambda e: int(e[1:]))  # oldest first, across files
    assert ids[-1] == "e39"
    assert 0 < len(ids) < 40 and count_alerts(log) == len(ids)


def test_zero_limit_never_rotates(tmp_path, monkeypatch):
    log = tmp_path / "alerts.jsonl"
    monkeypatch.setattr(config, "ALERT_LOG_MAX_BYTES", 0)
    for i in range(20):
        log_alert({"event_id": f"e{i}", "message": "x" * 40}, log_file=log)
    assert [p.name for p in tmp_path.iterdir()] == ["alerts.jsonl"]
    assert len(load_alerts(log)) == 20


def test_failed_rotation_still_logs_the_alert(tmp_path, monkeypatch):
    log = tmp_path / "alerts.jsonl"
    log.write_text('{"event_id": "old"}\n' * 20, encoding="utf-8")
    monkeypatch.setattr(config, "ALERT_LOG_MAX_BYTES", 10)

    def locked(*args):
        raise PermissionError("file in use")  # Windows, while another thread reads the log

    monkeypatch.setattr(event_logger.os, "replace", locked)
    log_alert({"event_id": "new"}, log_file=log)
    assert load_alerts(log)[-1]["event_id"] == "new"
