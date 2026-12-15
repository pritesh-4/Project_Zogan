"""Escalation when nobody acknowledges, one-upload photo delivery, and a bot that survives Telegram trouble."""

import pytest

import zogan.alerts.dispatcher as dispatcher
import zogan.alerts.incidents as incidents
import zogan.alerts.telegram as telegram
from zogan import config
from zogan.alerts.dispatcher import dispatch_alert, route_for
from zogan.alerts.incidents import IncidentNotifier
from zogan.alerts.models import AlertEvent
from zogan.alerts.subscribers import SubscriberStore
from zogan.alerts.telegram_bot import TelegramBot
from tests.test_telegram_bot import FakeApi


@pytest.fixture
def notifier(monkeypatch):
    monkeypatch.setattr(incidents, "is_telegram_configured", lambda: True)
    monkeypatch.setattr(config, "ALERT_ESCALATE_AFTER_SECONDS", 300.0)
    sent = []
    n = IncidentNotifier(send=sent.append, clock=lambda: 0.0)
    n.sent = sent
    return n


def _sighting(n, t, level="HIGH"):
    e = AlertEvent(alert_level=level, event_id=f"zogan-{t}")
    if n.classify(e, now=t):
        n.send(e)
    n.tick(True, now=t)


def test_escalates_once_when_nobody_acknowledges(notifier):
    _sighting(notifier, 0)
    _sighting(notifier, 299)
    assert [e.kind for e in notifier.sent] == ["ALERT"]
    _sighting(notifier, 300)
    _sighting(notifier, 900)
    kinds = [e.kind for e in notifier.sent]
    assert kinds.count("ESCALATION") == 1
    esc = next(e for e in notifier.sent if e.kind == "ESCALATION")
    assert esc.incident_id == "zogan-0" and "not been acknowledged for 5 min" in esc.message


def test_no_escalation_after_acknowledgement_or_without_buttons(notifier, monkeypatch):
    _sighting(notifier, 0)
    notifier.acknowledge("zogan-0", "Asha", now=60)
    _sighting(notifier, 400)
    assert "ESCALATION" not in [e.kind for e in notifier.sent]

    monkeypatch.setattr(incidents, "is_telegram_configured", lambda: False)  # nobody *could* acknowledge
    n = IncidentNotifier(send=notifier.sent.append, clock=lambda: 0.0)
    _sighting(n, 1000)
    _sighting(n, 1400)
    assert "ESCALATION" not in [e.kind for e in notifier.sent]


def test_escalation_reaches_operators_only_on_loud_channels(monkeypatch):
    store = SubscriberStore()
    store.request("555", "Ravi")
    store.decide("555", True, "admin")
    sent = []
    monkeypatch.setattr(dispatcher, "is_telegram_configured", lambda: True)
    monkeypatch.setattr(
        dispatcher, "send_telegram_alert", lambda e, chat_id=None, **k: sent.append(chat_id) or {"success": True}
    )
    esc = AlertEvent(alert_level="HIGH", kind="ESCALATION", event_id="zogan-1-esc", incident_id="zogan-1")
    assert route_for(esc) == ["telegram", "ntfy", "voice"]
    dispatch_alert(esc, verbose=False)
    assert sent == [None]  # operator chat; the subscriber is not asked to acknowledge
    assert telegram.alert_keyboard(esc)["inline_keyboard"][0][0]["callback_data"] == "ack:zogan-1"


def test_photo_is_uploaded_once_then_sent_by_reference(monkeypatch, tmp_path):
    thumb = tmp_path / "t.jpg"
    thumb.write_bytes(b"\xff\xd8jpeg")
    calls = []

    def fake_api(method, fields, file_field=None, file_path=None, *a, **k):
        calls.append((fields.get("chat_id"), file_path, fields.get("photo")))
        return {
            "success": True,
            "response": {"ok": True, "result": {"photo": [{"file_id": "small"}, {"file_id": "BIG"}]}},
        }

    monkeypatch.setattr(telegram, "call_api", fake_api)
    monkeypatch.setattr(telegram, "_PHOTO_IDS", {})
    for chat in ("1", "2", "3"):
        telegram.send_telegram_photo(thumb, "caption", token="t", chat_id=chat)
    assert calls[0] == ("1", thumb, None)  # uploaded
    assert calls[1:] == [("2", None, "BIG"), ("3", None, "BIG")]  # by reference


def test_bot_survives_errors_and_logs_once(capsys):
    class Flaky(FakeApi):
        def __init__(self):
            super().__init__()
            self.polls = 0

        def __call__(self, method, fields=None, *a, **k):
            if method == "getUpdates":
                self.polls += 1
                if self.polls <= 2:
                    raise ConnectionError("network down")
                bot._stop.set()
            return super().__call__(method, fields, *a, **k)

    api = Flaky()
    bot = TelegramBot(api=api)
    bot._stop.wait = lambda delay: None  # no real back-off in tests
    bot.run_forever(poll_timeout=0)
    out = capsys.readouterr().out
    assert api.polls == 3 and bot.ready and bot.last_error is None
    assert out.count("network down") == 1 and "Polling restored after 2" in out
    assert [m for m, *_ in api.calls][:2] == ["getMe", "deleteWebhook"]


def test_bot_keeps_retrying_setup_when_token_is_rejected():
    class Rejected(FakeApi):
        def __call__(self, method, fields=None, *a, **k):
            self.calls.append((method, fields or {}, None))
            if len(self.calls) >= 3:
                bot._stop.set()
            return {
                "success": False,
                "status": "http_error",
                "error": "HTTP Error 401: Unauthorized",
                "permanent": True,
            }

    api = Rejected()
    bot = TelegramBot(api=api)
    delays = []
    bot._stop.wait = delays.append
    bot.run_forever(poll_timeout=0)
    assert not bot.ready and [m for m, *_ in api.calls] == ["getMe"] * 3 and delays[0] == 300.0
