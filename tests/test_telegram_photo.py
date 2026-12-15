"""Telegram alerts carry the event thumbnail, and fall back to text when it is missing."""

import json
from unittest.mock import MagicMock, patch

from zogan import config
from zogan.alerts.models import create_alert_event
from zogan.alerts.telegram import TELEGRAM_CAPTION_LIMIT, send_telegram_alert, send_telegram_photo


def _ok():
    resp = MagicMock()
    resp.getcode.return_value = 200
    resp.read.return_value = json.dumps({"ok": True, "result": {"message_id": 1}}).encode("utf-8")
    resp.__enter__.return_value = resp
    return resp


def _sent(mock_urlopen):
    req = mock_urlopen.call_args[0][0]
    return req.full_url, req.get_header("Content-type"), req.data


def test_alert_with_thumbnail_is_sent_as_photo(tmp_path):
    thumb = tmp_path / "t.jpg"
    thumb.write_bytes(b"\xff\xd8JPEGDATA\xff\xd9")
    event = create_alert_event(confidence=0.9, risk_info={"risk_level": "HIGH"}, thumbnail_path=str(thumb))
    with patch("urllib.request.urlopen", return_value=_ok()) as up:
        res = send_telegram_alert(event, token="tok", chat_id="42")
    url, ctype, body = _sent(up)
    assert res["success"] is True
    assert url.endswith("/sendPhoto") and ctype.startswith("multipart/form-data; boundary=")
    assert b"JPEGDATA" in body and b"Risk: HIGH" in body and b'name="chat_id"\r\n\r\n42' in body


def test_missing_thumbnail_or_disabled_falls_back_to_text(tmp_path, monkeypatch):
    event = create_alert_event(confidence=0.9, thumbnail_path=str(tmp_path / "deleted.jpg"))
    with patch("urllib.request.urlopen", return_value=_ok()) as up:
        send_telegram_alert(event, token="tok", chat_id="42")
    assert _sent(up)[0].endswith("/sendMessage")

    thumb = tmp_path / "t.jpg"
    thumb.write_bytes(b"jpg")
    monkeypatch.setattr(config, "TELEGRAM_SEND_THUMBNAIL", False)
    with patch("urllib.request.urlopen", return_value=_ok()) as up:
        send_telegram_alert(create_alert_event(confidence=0.9, thumbnail_path=str(thumb)), token="t", chat_id="1")
    assert _sent(up)[0].endswith("/sendMessage")


def test_long_caption_is_truncated_and_failures_never_raise(tmp_path):
    thumb = tmp_path / "t.jpg"
    thumb.write_bytes(b"jpg")
    with patch("urllib.request.urlopen", return_value=_ok()) as up:
        send_telegram_photo(thumb, "x" * 5000, token="tok", chat_id="42")
    body = _sent(up)[2]
    assert b"x" * (TELEGRAM_CAPTION_LIMIT - 3) + b"..." in body and b"x" * TELEGRAM_CAPTION_LIMIT not in body

    with patch("urllib.request.urlopen", side_effect=TimeoutError()):
        assert send_telegram_photo(thumb, "hi", token="tok", chat_id="42")["status"] == "timeout"
    assert send_telegram_photo(tmp_path / "none.jpg", "hi", token="t", chat_id="1")["status"] == "photo_error"
