"""Every test uses its own tmp_path for logs, queue and reviews, and never real credentials or channels."""

import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from zogan import config
import zogan.alerts.dispatcher as dispatcher


@pytest.fixture(autouse=True)
def _isolated_alert_files(tmp_path, monkeypatch):
    # The delivery worker sends whatever is queued at startup, so a test alert left in logs/ could reach a
    # real Telegram chat on the next run.
    monkeypatch.setattr(config, "ALERT_LOG_FILE", str(tmp_path / "alerts.jsonl"))
    monkeypatch.setattr(config, "ALERT_QUEUE_FILE", str(tmp_path / "delivery_queue.jsonl"))
    monkeypatch.setattr(config, "ALERT_REVIEW_FILE", str(tmp_path / "reviews.jsonl"))
    monkeypatch.setattr(config, "ALERT_ACK_FILE", str(tmp_path / "acks.jsonl"))
    monkeypatch.setattr(config, "TELEGRAM_SUBSCRIBERS_FILE", str(tmp_path / "subscribers.json"))
    monkeypatch.setattr(config, "INCIDENT_STATE_FILE", str(tmp_path / "incident_state.json"))
    monkeypatch.setattr(config, "CAP_REFERENCES_FILE", str(tmp_path / "cap_references.json"))
    monkeypatch.setattr(config, "UNCERTAIN_FRAME_DIR", str(tmp_path / "uncertain"))  # camera frames, never in logs/
    monkeypatch.setattr(config, "EVENT_CLIP_DIR", str(tmp_path / "clips"))  # retention pruning must never touch logs/
    # Pipeline tests would otherwise load the COCO person model; tests/test_privacy.py covers blurring.
    monkeypatch.setattr(config, "PRIVACY_BLUR_PEOPLE", False)
    monkeypatch.setattr(config, "MODEL_CACHE_DIR", str(tmp_path / "models"))
    monkeypatch.setattr(config, "MODEL_DOWNLOAD_URL", "")  # tests never download; test_model_download serves a file
    monkeypatch.setattr(config, "PRIVACY_PERSON_MODEL_URL", "")
    monkeypatch.setattr(dispatcher, "_GLOBAL_QUEUE", None)
    # Real credentials in .env must never be used by tests (or by scripts they start): placeholders read as
    # "not configured", and being non-empty they are not replaced when a subprocess loads .env.
    monkeypatch.setenv("TELEGRAM_BOT_TOKEN", "YOUR_BOT_TOKEN_HERE")
    monkeypatch.setenv("TELEGRAM_CHAT_ID", "YOUR_CHAT_ID_HERE")
    for name in (
        "TELEGRAM_EXTRA_CHAT_IDS",
        "NTFY_TOKEN",
        "EXOTEL_SID",
        "EXOTEL_API_KEY",
        "EXOTEL_API_TOKEN",
        "WEBHOOK_TOKEN",
        "SMS_GATEWAY_USER",
        "SMS_GATEWAY_PASSWORD",
    ):
        monkeypatch.delenv(name, raising=False)
    monkeypatch.setattr(config, "NTFY_TOPIC", "")
    monkeypatch.setattr(config, "WEBHOOK_URL", "")
    monkeypatch.setattr(config, "SMS_GATEWAY_URL", "")  # a real phone gateway must never send test SMS
    monkeypatch.setattr(config, "SMS_RECIPIENTS_FILE", str(tmp_path / "sms_recipients.json"))
    monkeypatch.setattr(config, "LOCAL_ALARM_COMMAND", "")  # a real siren command in device.yaml must never run
    monkeypatch.setattr(config, "HEARTBEAT_URL", "")
    yield
    # Background sends (async_delivery) must finish while the fakes and placeholder credentials are still in place:
    # one that outlives its test would run with the real .env token and reach a real chat.
    left = dispatcher.flush_in_flight(10.0)
    assert left == 0, f"{left} background alert sends still running after the test"
    dispatcher._GLOBAL_QUEUE = None
