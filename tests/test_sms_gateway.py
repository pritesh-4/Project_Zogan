"""SMS without internet: an Android phone gateway, the /addphone phone book, and Exotel as the fallback."""

import base64
import json
import urllib.parse

import pytest

import zogan.alerts.channels as channels
import zogan.alerts.dispatcher as dispatcher
from zogan import config
from zogan.alerts.models import AlertEvent
from zogan.alerts.subscribers import PhoneBook, normalize_phone
from zogan.alerts.telegram_bot import TelegramBot
from tests.test_alert_delivery import FakeUrlopen
from tests.test_telegram_bot import CHAT, FakeApi, chat  # noqa: F401  (chat is a fixture)


@pytest.fixture
def gateway(monkeypatch):
    monkeypatch.setattr(config, "SMS_GATEWAY_URL", "http://192.168.43.1:8080/")
    monkeypatch.setenv("SMS_GATEWAY_USER", "sms")
    monkeypatch.setenv("SMS_GATEWAY_PASSWORD", "secret")
    fake = FakeUrlopen()
    monkeypatch.setattr(channels.urllib.request, "urlopen", fake)
    return fake


def _event():
    return AlertEvent(alert_level="HIGH", camera_id="cam-1", place="school path")


@pytest.mark.parametrize(
    "raw, want",
    [
        ("+91 98765-43210", "+919876543210"),
        ("09876543210", "+919876543210"),
        ("9876543210", "+919876543210"),
        ("919876543210", "+919876543210"),
        ("+447700900123", "+447700900123"),
        ("12345", None),
        ("ravi", None),
    ],
)
def test_normalize_phone(raw, want):
    assert normalize_phone(raw) == want


def test_gateway_request_shape(gateway, monkeypatch):
    monkeypatch.setattr(config, "ALERT_SMS_RECIPIENTS", ["+919800000001"])
    assert channels.send_sms(_event(), recipient="+919800000001")["success"]
    req = gateway.requests[-1]
    assert req.full_url == "http://192.168.43.1:8080/message"
    assert req.get_header("Authorization") == "Basic " + base64.b64encode(b"sms:secret").decode()
    body = json.loads(req.data)
    assert body["phoneNumbers"] == ["+919800000001"]
    assert "near school path" in body["textMessage"]["text"]


def test_phone_book_numbers_join_config_recipients(gateway, monkeypatch):
    monkeypatch.setattr(config, "ALERT_SMS_RECIPIENTS", ["+919800000001"])
    PhoneBook().add("+919800000001", "dup", by="t")
    PhoneBook().add("+919800000002", "Ravi", by="t")
    assert channels.sms_recipients() == ["+919800000001", "+919800000002"]
    monkeypatch.setattr(config, "ALERT_SMS_RECIPIENTS", [])
    PhoneBook().remove("+919800000001")
    PhoneBook().remove("+919800000002")
    assert not channels.sms_configured()  # gateway set but nobody to text


def test_gateway_failure_is_queued_per_number(gateway, monkeypatch):
    PhoneBook().add("+919800000002", "Ravi", by="t")
    monkeypatch.setattr(config, "ALERT_ROUTES", {**config.ALERT_ROUTES, "HIGH": ["sms"]})
    monkeypatch.setattr(channels, "http_request", lambda *a, **k: {"success": False, "status": "network_error"})
    result = dispatcher.dispatch_alert(_event())
    assert result["enqueued"]
    assert dispatcher.get_alert_queue().pending_count == 1


def test_exotel_is_used_without_gateway(monkeypatch):
    fake = FakeUrlopen()
    monkeypatch.setattr(channels.urllib.request, "urlopen", fake)
    for k, v in {"EXOTEL_SID": "acme", "EXOTEL_API_KEY": "k", "EXOTEL_API_TOKEN": "t"}.items():
        monkeypatch.setenv(k, v)
    monkeypatch.setattr(config, "EXOTEL_SMS_FROM", "ZOGANA")
    PhoneBook().add("+919800000002", "Ravi", by="t")
    assert channels.send_sms(_event(), recipient="+919800000002")["success"]
    host = urllib.parse.urlsplit(fake.requests[-1].full_url).hostname or ""
    assert host == "exotel.com" or host.endswith(".exotel.com")


def _cmd(bot, text, chat_id=CHAT):
    bot._handle_message({"chat": {"id": int(chat_id)}, "text": text, "date": bot.clock()})
    return bot.api.sent("sendMessage")[-1]["text"]


def test_phone_commands_admin_only(chat):  # noqa: F811
    bot = TelegramBot(api=FakeApi())
    assert _cmd(bot, "/addphone 98765 43210 Ravi Kumar").startswith("Added +919876543210 (Ravi Kumar)")
    assert _cmd(bot, "/addphone 09876543210 Ravi K").startswith("Updated +919876543210")
    assert "Usage" in _cmd(bot, "/addphone ravi")
    assert "+919876543210  Ravi K" in _cmd(bot, "/phones")
    assert _cmd(bot, "/removephone +91 98765 43210").startswith("Removed")
    assert "Not in the list" in _cmd(bot, "/removephone 9876543210")
    assert "not linked" in _cmd(bot, "/addphone 9876543210 x", chat_id="999")
    assert PhoneBook().numbers() == {}
