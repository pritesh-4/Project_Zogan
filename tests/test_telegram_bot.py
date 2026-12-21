"""Telegram bot: buttons, acknowledgement, review verdicts, commands and chat authorisation, against a fake Bot API."""

import json
import time
from datetime import datetime, timezone
from pathlib import Path

import pytest

from zogan import config
from zogan.alerts.incidents import IncidentNotifier
from zogan.alerts.models import AlertEvent
from zogan.alerts.telegram import alert_keyboard
from zogan.alerts.telegram_bot import TelegramBot

CHAT = "4242"


class FakeApi:
    def __init__(self, updates=None):
        self.calls = []
        self.updates = updates or []

    def __call__(
        self, method, fields=None, file_field=None, file_path=None, content_type=None, token=None, timeout=10.0
    ):
        self.calls.append((method, fields or {}, file_path))
        if method == "getUpdates":
            batch, self.updates = self.updates, []
            return {"success": True, "status": "sent", "response": {"ok": True, "result": batch}}
        return {"success": True, "status": "sent", "response": {"ok": True, "result": {}}}

    def sent(self, method):
        return [f for m, f, _ in self.calls if m == method]


@pytest.fixture
def chat(monkeypatch):
    monkeypatch.setenv("TELEGRAM_BOT_TOKEN", "123:abc")
    monkeypatch.setenv("TELEGRAM_CHAT_ID", CHAT)
    monkeypatch.setenv("TELEGRAM_EXTRA_CHAT_IDS", "-100777")


def _command(text, chat_id=CHAT, age=0.0, update_id=1):
    return {"update_id": update_id, "message": {"chat": {"id": int(chat_id)}, "text": text, "date": time.time() - age}}


def _press(data, chat_id=CHAT, update_id=1):
    return {
        "update_id": update_id,
        "callback_query": {
            "id": "cb1",
            "data": data,
            "from": {"id": 9, "first_name": "Asha"},
            "message": {"message_id": 77, "chat": {"id": int(chat_id)}},
        },
    }


def _log(tmp_path, monkeypatch, **fields):
    rec = {
        "event_id": "zogan-e1",
        "timestamp": datetime.now(timezone.utc).isoformat(),
        "alert_level": "HIGH",
        "risk_level": "HIGH",
        "camera_id": "cam-7",
        **fields,
    }
    with open(config.ALERT_LOG_FILE, "a", encoding="utf-8") as f:
        f.write(json.dumps(rec) + "\n")
    return rec


def test_alert_keyboard_only_on_sightings():
    kb = alert_keyboard(AlertEvent(event_id="zogan-e1", kind="ALERT", incident_id="zogan-e1"))
    datas = [b["callback_data"] for row in kb["inline_keyboard"] for b in row]
    assert datas == ["ack:zogan-e1", "rv:e:zogan-e1", "rv:f:zogan-e1"] and all(len(d) <= 64 for d in datas)
    assert alert_keyboard(AlertEvent(event_id="x", kind="ALL_CLEAR")) is None
    assert alert_keyboard(AlertEvent(event_id="x", kind="SYSTEM")) is None


def test_acknowledge_stops_reminders_but_not_updates(chat):
    notifier = IncidentNotifier(send=lambda e: None)
    t0 = 1_000_000.0
    notifier.classify(AlertEvent(event_id="zogan-e1", alert_level="HIGH"), now=t0)
    api = FakeApi([_press("ack:zogan-e1")])
    bot = TelegramBot(on_ack=lambda i, who: notifier.acknowledge(i, who, now=t0 + 5), api=api)
    bot.poll_once()

    assert notifier.acknowledged_by == "Asha"
    assert "Acknowledged by Asha" in api.sent("sendMessage")[0]["text"]
    assert api.sent("sendMessage")[0]["reply_to_message_id"] == 77
    ack = json.loads(Path(config.ALERT_ACK_FILE).read_text(encoding="utf-8"))
    assert ack["incident_id"] == "zogan-e1" and ack["incident_active"] is True
    assert notifier.classify(AlertEvent(event_id="zogan-e1", alert_level="HIGH"), now=t0 + 3600) is None
    assert notifier.classify(AlertEvent(event_id="zogan-e1", alert_level="CRITICAL"), now=t0 + 3601) == "UPDATE"


def test_verdict_buttons_write_reviews(chat):
    api = FakeApi([_press("rv:f:zogan-e1", update_id=5), _press("rv:e:zogan-e2", chat_id="-100777", update_id=6)])
    bot = TelegramBot(api=api)
    bot.poll_once()
    reviews = [json.loads(line) for line in Path(config.ALERT_REVIEW_FILE).read_text(encoding="utf-8").splitlines()]
    assert [(r["event_id"], r["verdict"]) for r in reviews] == [("zogan-e1", "false_alarm"), ("zogan-e2", "elephant")]
    assert reviews[0]["note"] == "telegram: Asha"
    assert bot.offset == 7  # confirmed: Telegram will not resend them


def test_strangers_can_only_ask_to_subscribe(chat):
    api = FakeApi([_command("/status", chat_id="999"), _press("rv:f:zogan-e1", chat_id="999", update_id=2)])
    TelegramBot(api=api).poll_once()
    [reply] = api.sent("sendMessage")
    assert reply["chat_id"] == "999" and "not linked" in reply["text"] and "/subscribe" in reply["text"]
    assert api.sent("answerCallbackQuery")[0]["text"] == "Not authorised."
    assert not Path(config.ALERT_REVIEW_FILE).exists()


def test_commands_old_ones_are_ignored(chat, tmp_path, monkeypatch):
    _log(tmp_path, monkeypatch)
    notifier = IncidentNotifier(send=lambda e: None)
    notifier.classify(AlertEvent(event_id="zogan-e1", alert_level="CRITICAL"))

    def status():
        return {
            "health": "HEALTHY",
            "camera": "ONLINE",
            "detector": "READY",
            "fps": 14.2,
            "uptime_min": 61,
            "frames": 5000,
            "model": "elephant_v2 (Custom)",
            "geo_mode": "IMAGE_ZONES",
            "view": "POOR: fog, dust or smoke since 05:10 IST",
        }

    api = FakeApi(
        [
            _command("/status"),
            _command("/incident", update_id=2),
            _command("/help@zogan_bot", update_id=3),
            _command("/status", age=3600, update_id=4),
            _command("/nonsense", update_id=5),
        ]
    )
    TelegramBot(status_provider=status, incident_provider=notifier.summary, api=api).poll_once()
    texts = [f["text"] for f in api.sent("sendMessage")]
    assert len(texts) == 4  # the hour-old /status is not answered
    assert "Health: HEALTHY" in texts[0] and "elephant_v2" in texts[0] and "Incident now: CRITICAL" in texts[0]
    assert "Camera view: POOR: fog, dust or smoke" in texts[0]
    assert "Peak risk: CRITICAL" in texts[1] and "Not acknowledged yet" in texts[1]
    assert "/clip" in texts[2] and "Unknown command" in texts[3]


def test_last_sends_photo_with_review_buttons_and_clip(chat, tmp_path, monkeypatch):
    thumb, clip = tmp_path / "a.jpg", tmp_path / "a.mp4"
    thumb.write_bytes(b"jpg")
    clip.write_bytes(b"mp4")
    _log(tmp_path, monkeypatch, thumbnail_path=str(thumb), clip_path=str(clip), kind="ALERT", incident_id="zogan-e1")
    _log(tmp_path, monkeypatch, event_state="RESOLVED", alert_level="LOW", risk_level="LOW")  # not a sighting
    api = FakeApi([_command("/last"), _command("/clip", update_id=2)])
    TelegramBot(api=api).poll_once()

    (method, fields, path), (vmethod, vfields, vpath) = [c for c in api.calls if c[0] in ("sendPhoto", "sendVideo")]
    assert method == "sendPhoto" and path == str(thumb)
    assert fields["caption"].startswith("🕘 Latest alert") and "DELAYED" not in fields["caption"]
    buttons = [b["callback_data"] for row in fields["reply_markup"]["inline_keyboard"] for b in row]
    assert buttons == ["rv:e:zogan-e1", "rv:f:zogan-e1"]  # no acknowledge on an old alert
    assert vmethod == "sendVideo" and vpath == str(clip)


def test_poll_failure_never_raises_and_bad_update_is_skipped(chat):
    api = FakeApi(
        [
            {"update_id": 1, "message": {"chat": {"id": int(CHAT)}, "text": "/status", "date": "bad"}},
            _command("/help", update_id=2),
        ]
    )
    bot = TelegramBot(api=api)
    bot.poll_once()
    assert bot.offset == 3 and len(api.sent("sendMessage")) == 1
