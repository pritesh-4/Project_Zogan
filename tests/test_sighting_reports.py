"""/report: a person's sighting warns every linked chat, marked as not seen by the camera, with a flood guard."""

import json
from pathlib import Path
import time

import pytest

import zogan.alerts.dispatcher as dispatcher
from zogan import config
from zogan.alerts.cap import render_cap
from zogan.alerts.messages import render_long
from zogan.alerts.models import AlertEvent
from zogan.alerts.telegram_bot import TelegramBot
from tests.test_telegram_bot import CHAT, FakeApi
from tests.test_telegram_subscribers import _approved, chat  # noqa: F401  (chat is a fixture)


def _report(text, chat_id="555", update_id=1):
    msg = {"chat": {"id": int(chat_id)}, "from": {"first_name": "Ravi"}, "text": text, "date": time.time()}
    return {"update_id": update_id, "message": msg}


@pytest.fixture
def sent(monkeypatch):
    out = []
    monkeypatch.setattr(
        dispatcher,
        "send_telegram_alert",
        lambda event, chat_id=None, **kw: out.append(chat_id) or {"success": True, "status": "sent"},
    )
    monkeypatch.setattr(config, "OFFLINE_QUEUE_ENABLED", False)
    return out


def _run(bot, *updates):
    bot.api.updates = list(updates)
    bot.poll_once()
    dispatcher.flush_in_flight(3.0)


def test_report_reaches_operator_and_linked_chats(chat, sent):  # noqa: F811
    _approved("555", "Ravi")
    _approved("666", "Meena")
    api = FakeApi()
    bot = TelegramBot(api=api)
    _run(bot, _report("/report 3 elephants near the school path"))
    assert sorted(sent, key=str) == sorted([None, "555", "666"], key=str)  # None is the operator chat

    logged = [json.loads(line) for line in Path(config.ALERT_LOG_FILE).read_text(encoding="utf-8").splitlines()]
    assert logged[-1]["kind"] == "REPORT"
    assert "3 elephants near the school path" in logged[-1]["message"]
    assert "Reported by Ravi" in logged[-1]["message"] and "not the camera" in logged[-1]["message"]
    assert "linked chats" in api.sent("sendMessage")[-1]["text"]


def test_second_report_within_interval_is_refused(chat, sent):  # noqa: F811
    _approved("555", "Ravi")
    clock = [1000.0]
    api = FakeApi()
    bot = TelegramBot(api=api, clock=lambda: clock[0])
    bot._handle_message({**_report("/report one")["message"], "date": clock[0]})
    bot._handle_message({**_report("/report two")["message"], "date": clock[0]})
    assert "another in 5 min" in api.sent("sendMessage")[-1]["text"]
    clock[0] += config.REPORT_MIN_INTERVAL_SECONDS + 1
    bot._handle_message({**_report("/report three")["message"], "date": clock[0]})
    assert "Thank you" in api.sent("sendMessage")[-1]["text"]


def test_empty_report_and_unlinked_chat(chat, sent):  # noqa: F811
    api = FakeApi()
    bot = TelegramBot(api=api)
    bot._handle_message(_report("/report", chat_id=CHAT)["message"])
    assert "Say what you saw" in api.sent("sendMessage")[-1]["text"]
    bot._handle_message(_report("/report elephant!", chat_id="999")["message"])  # not linked
    assert "not linked" in api.sent("sendMessage")[-1]["text"]
    assert sent == []


def test_report_route_text_and_cap():
    event = AlertEvent(alert_level="HIGH", camera_id="cam-1", kind="REPORT", message="2 near the tank")
    assert dispatcher.route_for(event) == config.ALERT_ROUTES["REPORT"]
    assert "local" not in config.ALERT_ROUTES["REPORT"] and "voice" not in config.ALERT_ROUTES["REPORT"]
    text = render_long(event)
    assert text.startswith("👀 ELEPHANT REPORTED BY A PERSON") and "Risk:" not in text
    assert b"<certainty>Observed</certainty>" in render_cap(event)
