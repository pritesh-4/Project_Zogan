"""Linking other chats to the bot: request, admin approval, delivery to subscribers, rights, removal."""

import time

import pytest

import zogan.alerts.dispatcher as dispatcher
from zogan import config
from zogan.alerts.models import AlertEvent
from zogan.alerts.subscribers import SubscriberStore
from zogan.alerts.telegram_bot import TelegramBot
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
                "http_code": 403,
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
    menus = [f for f in api.sent("setMyCommands") if f.get("scope", {}).get("chat_id") == "555"]
    assert [c["command"] for c in menus[0]["commands"]][-1] == "help"  # the linked chat gets its own menu

    sent = _capture_telegram(monkeypatch)
    res = dispatcher.dispatch_alert(AlertEvent(alert_level="HIGH", kind="ALERT", event_id="zogan-x"), verbose=False)
    assert sent == [(None, True), ("555", False)]  # the operator gets buttons, the subscriber does not
    assert res["channels"]["telegram:555"] == "sent"
    sent.clear()
    dispatcher.dispatch_alert(AlertEvent(kind="SYSTEM", event_id="zogan-sys", message="camera offline"), verbose=False)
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
    TelegramBot(api=api, status_provider=lambda: {"view": "BLIND: too dark since 05:10 IST"}).poll_once()
    texts = [m["text"] for m in api.sent("sendMessage")]
    assert "Unknown command" in texts[0] and texts[1].startswith("📟 Status") and "Unlinked" in texts[2]
    assert "Camera view" not in texts[1]  # operators only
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
    dispatcher.dispatch_alert(AlertEvent(alert_level="HIGH", event_id="zogan-y"), verbose=False)
    assert store.get("555") is None

    monkeypatch.setattr(config, "TELEGRAM_SUBSCRIBE_APPROVAL", False)
    api = FakeApi([_subscribe("888")])
    TelegramBot(api=api).poll_once()
    assert store.approved_ids() == ["888"]
    assert not [m for m in api.sent("sendMessage") if "Linking request" in m["text"]]


def test_id_works_for_everyone(chat):
    _approved("555", "Ravi")
    api = FakeApi(
        [_command("/id", chat_id="999"), _command("/id", chat_id="555", update_id=2), _command("/id", update_id=3)]
    )
    TelegramBot(api=api).poll_once()
    texts = [m["text"] for m in api.sent("sendMessage")]
    assert "999" in texts[0] and "not linked" in texts[0]
    assert "linked chat" in texts[1] and "operator" in texts[2]


def test_settings_level_and_snooze_filter_delivery_but_never_critical(chat, monkeypatch):
    store = _approved("555", "Ravi")
    _approved("556", "Meena")
    api = FakeApi([_command("/settings", chat_id="555")])
    bot = TelegramBot(api=api)
    bot.poll_once()
    buttons = [b["callback_data"] for row in api.sent("sendMessage")[0]["reply_markup"]["inline_keyboard"] for b in row]
    assert "set:lvl:CRITICAL" in buttons and "set:snz:1" in buttons

    api.updates = [
        _press("set:lvl:CRITICAL", chat_id="555", update_id=2),
        _press("set:snz:8", chat_id="556", update_id=3),
    ]
    bot.poll_once()
    assert store.get("555")["min_level"] == "CRITICAL" and store.get("556")["snooze_until"] > time.time()
    assert len(api.sent("editMessageText")) == 2  # the settings message updates in place

    assert store.recipients_for("HIGH") == []
    assert sorted(store.recipients_for("CRITICAL")) == ["555", "556"]  # CRITICAL always gets through
    api.updates = [_press("set:snz:0", chat_id="556", update_id=4)]
    bot.poll_once()
    assert store.recipients_for("HIGH") == ["556"]

    api = FakeApi([_press("set:lvl:CRITICAL", chat_id="999")])  # strangers cannot change settings
    TelegramBot(api=api).poll_once()
    assert api.sent("answerCallbackQuery")[0]["text"] == "Not authorised."


def test_history_broadcast_and_test_alert(chat, monkeypatch):
    from zogan.alerts.event_logger import log_alert

    for level in ("HIGH", "CRITICAL"):
        log_alert(AlertEvent(alert_level=level, event_id=f"zogan-{level}"))
    _approved("555", "Ravi")
    api = FakeApi(
        [
            _command("/history 5", chat_id="555"),
            _command("/broadcast Road closed near the school", update_id=2),
            _command("/broadcast", update_id=3),
        ]
    )
    TelegramBot(api=api).poll_once()
    msgs = api.sent("sendMessage")
    assert msgs[0]["text"].startswith("🗂 Last 2 alerts") and msgs[0]["text"].index("CRITICAL") < msgs[0]["text"].index(
        "HIGH"
    )
    assert any(m["chat_id"] == "555" and "Road closed near the school" in m["text"] for m in msgs)
    assert "delivered to 1 of 1" in msgs[-2]["text"] and msgs[-1]["text"].startswith("Usage")

    sent = []
    import zogan.alerts.telegram as telegram

    monkeypatch.setattr(
        telegram,
        "send_telegram_alert",
        lambda e, chat_id=None, **k: sent.append((chat_id, e.message)) or {"success": True},
    )
    api = FakeApi([_command("/test")])
    TelegramBot(api=api).poll_once()
    assert sent[0][0] == CHAT and "TEST ALERT" in sent[0][1]


def test_too_many_pending_requests_are_refused(chat, monkeypatch):
    monkeypatch.setattr(config, "TELEGRAM_MAX_PENDING_REQUESTS", 1)
    api = FakeApi([_subscribe("555"), _subscribe("556", update_id=2)])
    TelegramBot(api=api).poll_once()
    assert SubscriberStore().get("556") is None
    assert "Too many requests" in api.sent("sendMessage")[-1]["text"]


def test_a_403_inside_other_error_text_does_not_unsubscribe(chat, monkeypatch):
    _approved("555", "Ravi")

    def send(event, chat_id=None, timeout=None, buttons=True):
        if chat_id is None:
            return {"success": True, "status": "sent"}
        return {"success": False, "status": "timeout", "error": "Request 4031 timed out after 10 seconds"}

    monkeypatch.setattr(dispatcher, "is_telegram_configured", lambda: True)
    monkeypatch.setattr(dispatcher, "send_telegram_alert", send)
    monkeypatch.setattr(config, "ALERT_ROUTES", {"HIGH": ["telegram"]})
    dispatcher.dispatch_alert(AlertEvent(alert_level="HIGH", event_id="zogan-z"), verbose=False)
    assert SubscriberStore().approved_ids() == ["555"]


def test_failed_unlink_keeps_the_real_403_result(chat, monkeypatch):
    _approved("555", "Ravi")
    _capture_telegram(monkeypatch, fail_for="555")

    def broken_remove(self, *a, **k):
        raise OSError("disk full")

    monkeypatch.setattr(SubscriberStore, "remove", broken_remove)
    res = dispatcher.dispatch_alert(AlertEvent(alert_level="HIGH", event_id="zogan-w"), verbose=False)
    assert res["channels"]["telegram:555"] == "http_error"  # not replaced by a generic crash


def test_queued_retry_is_dropped_once_the_chat_unsubscribes(chat, monkeypatch):
    from zogan.alerts.queue import PersistentAlertQueue

    store = _approved("555", "Ravi")
    sent = _capture_telegram(monkeypatch)
    queue = PersistentAlertQueue()
    event = AlertEvent(alert_level="HIGH", camera_id="cam-1")
    item = queue.enqueue(event, error="offline", channel="telegram", recipient="555", now=0.0)
    store.remove("555", reason="unsubscribed")
    dispatcher.process_delivery_queue(queue=queue, now=10_000.0)
    assert sent == [] and queue.get(item.key).status == "FAILED"


def test_retry_pass_purges_delivered_items(chat, monkeypatch):
    from zogan.alerts.queue import PersistentAlertQueue

    _capture_telegram(monkeypatch, fail_for="nobody")
    queue = PersistentAlertQueue()
    queue.enqueue(AlertEvent(alert_level="HIGH", camera_id="cam-1"), error="offline", now=0.0)
    dispatcher.process_delivery_queue(queue=queue, now=10_000.0)
    assert queue.sent_count == 1
    dispatcher.process_delivery_queue(queue=queue, now=10_005.0)  # the next pass drops it from the file
    assert queue.total_count == 0
