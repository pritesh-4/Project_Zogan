"""Linking other chats to the bot: request, admin approval, delivery to subscribers, rights, removal."""

import time

import pytest

import alerts.dispatcher as dispatcher
import config
from alerts.dispatcher import dispatch_alert
from alerts.models import AlertEvent
from alerts.subscribers import SubscriberStore
from alerts.telegram_bot import TelegramBot
from tests.test_telegram_bot import CHAT, FakeApi, _command, _press


@pytest.fixture
def chat(monkeypatch):
    monkeypatch.setenv("TELEGRAM_BOT_TOKEN", "123:abc")
    monkeypatch.setenv("TELEGRAM_CHAT_ID", CHAT)
    monkeypatch.setenv("TELEGRAM_EXTRA_CHAT_IDS", "-100777")


def _subscribe(chat_id="555", update_id=1, title=None):
    chat = {"id": int(chat_id), "type": "group" if title else "private"}
    if title:
        chat["title"] = title
    sender = {"id": 1, "first_name": "Ravi", "username": "ravi_k"}
    msg = {"chat": chat, "from": sender, "text": "/subscribe", "date": time.time()}
    return {"update_id": update_id, "message": msg}


def _approved(chat_id, name):
    store = SubscriberStore()
    store.request(chat_id, name)
    store.decide(chat_id, True, "admin")
    return store


def _capture_telegram(monkeypatch, fail_for=None):
    sent = []

    def send(event, chat_id=None, timeout=None, buttons=True):
        sent.append((chat_id, buttons))
        if chat_id == fail_for:
            return {
                "success": False,
                "status": "http_error",
                "permanent": True,
                "error": "HTTP Error 403: Forbidden - bot was blocked by the user",
            }
        return {"success": True, "status": "sent"}

    monkeypatch.setattr(dispatcher, "is_telegram_configured", lambda: True)
    monkeypatch.setattr(dispatcher, "send_telegram_alert", send)
    monkeypatch.setattr(config, "ALERT_ROUTES", {"HIGH": ["telegram"], "SYSTEM": ["telegram"]})
    return sent


def test_request_is_approved_by_an_admin_and_alerts_reach_the_subscriber(chat, monkeypatch):
    api = FakeApi([_subscribe(), _subscribe(update_id=2)])  # asking twice notifies the admins once
    bot = TelegramBot(api=api)
    bot.poll_once()
    msgs = api.sent("sendMessage")
    assert "Request sent" in msgs[0]["text"] and "waiting" in msgs[-1]["text"]
    notices = [m for m in msgs if "Linking request" in m["text"]]
    assert sorted(m["chat_id"] for m in notices) == ["-100777", CHAT]  # every admin chat
    assert "Ravi (@ravi_k)" in notices[0]["text"]
    assert notices[0]["reply_markup"]["inline_keyboard"][0][0]["callback_data"] == "sub:a:555"

    api.updates = [_press("sub:a:555", update_id=3)]
    bot.poll_once()
    assert SubscriberStore().approved_ids() == ["555"]
    assert any(m["chat_id"] == "555" and m["text"].startswith("✅ Linked") for m in api.sent("sendMessage"))

    sent = _capture_telegram(monkeypatch)
    res = dispatch_alert(AlertEvent(alert_level="HIGH", kind="ALERT", event_id="zogan-x"), verbose=False)
    assert sent == [(None, True), ("555", False)]  # the operator gets buttons, the subscriber does not
    assert res["channels"]["telegram:555"] == "sent"
    sent.clear()
    dispatch_alert(AlertEvent(kind="SYSTEM", event_id="zogan-sys", message="camera offline"), verbose=False)
    assert sent == [(None, True)]  # device maintenance stays with the operator


def test_subscriber_rights_and_unsubscribe(chat):
    store = _approved("555", "Ravi")
    api = FakeApi(
        [
            _command("/stats", chat_id="555"),
            _command("/status", chat_id="555", update_id=2),
            _command("/unsubscribe", chat_id="555", update_id=3),
        ]
    )
    TelegramBot(api=api).poll_once()
    texts = [m["text"] for m in api.sent("sendMessage")]
    assert "Unknown command" in texts[0] and texts[1].startswith("📟 Status") and "Unlinked" in texts[2]
    assert store.approved_ids() == []


def test_rejected_group_stays_rejected_and_admin_can_list_and_remove(chat):
    api = FakeApi([_subscribe("-100900", title="Village watch"), _press("sub:r:-100900", update_id=2)])
    bot = TelegramBot(api=api)
    bot.poll_once()
    store = SubscriberStore()
    assert store.get("-100900")["status"] == "rejected" and store.get("-100900")["name"] == "Village watch"
    api.updates = [_subscribe("-100900", update_id=3)]
    bot.poll_once()
    assert "declined" in api.sent("sendMessage")[-1]["text"]

    _approved("777", "Meena")
    api = FakeApi([_command("/subscribers"), _command("/remove 777", update_id=2)])
    TelegramBot(api=api).poll_once()
    texts = [m["text"] for m in api.sent("sendMessage")]
    assert "777  Meena" in texts[0] and "-100900  Village watch" in texts[0]
    assert store.get("777") is None and any(m["chat_id"] == "777" for m in api.sent("sendMessage"))


def test_only_admins_can_approve(chat):
    _approved("555", "Ravi")
    SubscriberStore().request("666", "Stranger")
    api = FakeApi([_press("sub:a:666", chat_id="555")])  # a subscriber cannot approve anyone
    TelegramBot(api=api).poll_once()
    assert SubscriberStore().get("666")["status"] == "pending"
    assert api.sent("answerCallbackQuery")[0]["text"] == "Not authorised."


def test_blocked_subscriber_is_dropped_and_open_mode_needs_no_approval(chat, monkeypatch):
    store = _approved("555", "Ravi")
    _capture_telegram(monkeypatch, fail_for="555")
    dispatch_alert(AlertEvent(alert_level="HIGH", event_id="zogan-y"), verbose=False)
    assert store.get("555") is None

    monkeypatch.setattr(config, "TELEGRAM_SUBSCRIBE_APPROVAL", False)
    api = FakeApi([_subscribe("888")])
    TelegramBot(api=api).poll_once()
    assert store.approved_ids() == ["888"]
    assert not [m for m in api.sent("sendMessage") if "Linking request" in m["text"]]
