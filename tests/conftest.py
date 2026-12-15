"""Every test writes logs, the retry queue and reviews under its own tmp_path, never the repo's logs/."""

import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

import config
import alerts.dispatcher as dispatcher


@pytest.fixture(autouse=True)
def _isolated_alert_files(tmp_path, monkeypatch):
    # The delivery worker sends whatever is queued at startup, so a test alert left in logs/ could reach a
    # real Telegram chat on the next run.
    monkeypatch.setattr(config, "ALERT_LOG_FILE", str(tmp_path / "alerts.jsonl"))
    monkeypatch.setattr(config, "ALERT_QUEUE_FILE", str(tmp_path / "delivery_queue.jsonl"))
    monkeypatch.setattr(config, "ALERT_REVIEW_FILE", str(tmp_path / "reviews.jsonl"))
    monkeypatch.setattr(dispatcher, "_GLOBAL_QUEUE", None)
    yield
    dispatcher._GLOBAL_QUEUE = None
