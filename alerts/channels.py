"""
Remote alert channels beyond Telegram (which lives in alerts/telegram.py):

  ntfy   phone push through https://ntfy.sh or a self-hosted server; CRITICAL uses priority 5, which rings
         through Do Not Disturb on Android
  sms    Exotel SMS (India): needs TRAI DLT registration; the text is ALERT_SMS_TEMPLATE filled in
  voice  Exotel outbound call into a call flow that plays a recorded warning (local language, set up in Exotel)

Every send returns the same result dictionary as Telegram: success, status, error, and for failures `permanent`
(retrying cannot help: bad credentials, bad request) and `retry_after` (seconds the server asked us to wait).
Sends never raise. Credentials come from the environment (.env); everything else from config.
"""

import base64
import json
import os
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path
from typing import Any, Dict, List, Optional

import config
from alerts.messages import KIND_ALL_CLEAR, KIND_ESCALATION, KIND_SYSTEM, render_long, render_sms, title
from alerts.models import AlertEvent

PERMANENT_HTTP_CODES = (400, 401, 403, 404)
NTFY_PRIORITY = {"CRITICAL": 5, "HIGH": 4}
NTFY_TAGS = {KIND_ALL_CLEAR: "white_check_mark", KIND_SYSTEM: "warning", KIND_ESCALATION: "sos"}


def http_request(
    url: str,
    data: Optional[bytes] = None,
    headers: Optional[Dict[str, str]] = None,
    method: str = "POST",
    timeout: float = 10.0,
) -> Dict[str, Any]:
    """One HTTP call mapped to a result dictionary; never raises."""
    req = urllib.request.Request(url, data=data, method=method, headers=headers or {})
    try:
        with urllib.request.urlopen(req, timeout=timeout) as response:
            body = response.read().decode("utf-8", errors="replace")
            return {"success": True, "status": "sent", "response": body}
    except urllib.error.HTTPError as e:
        retry_after = None
        try:
            retry_after = float(e.headers.get("Retry-After")) if e.headers and e.headers.get("Retry-After") else None
        except ValueError:
            pass
        detail = ""
        try:
            detail = e.read().decode("utf-8", errors="replace")[:200]
        except Exception:
            pass
        return {
            "success": False,
            "status": "http_error",
            "error": f"HTTP Error {e.code}: {e.reason}" + (f" - {detail}" if detail else ""),
            "permanent": e.code in PERMANENT_HTTP_CODES,
            "retry_after": retry_after,
        }
    except urllib.error.URLError as e:
        return {"success": False, "status": "network_error", "error": f"Network Error: {e.reason}"}
    except TimeoutError:
        return {"success": False, "status": "timeout", "error": f"Request timed out after {timeout} seconds"}
    except Exception as e:
        return {"success": False, "status": "unexpected_error", "error": str(e)}


def _env(name: str) -> Optional[str]:
    value = (os.getenv(name) or "").strip()
    return value or None


# ---------------------------------------------------------------------------- ntfy


def ntfy_configured() -> bool:
    return bool(config.NTFY_SERVER and config.NTFY_TOPIC)


def send_ntfy(event: AlertEvent, recipient: Optional[str] = None, timeout: float = 10.0) -> Dict[str, Any]:
    if not ntfy_configured():
        return {"success": False, "status": "not_configured", "error": "NTFY_TOPIC not set."}
    data = event.to_dict(exclude_none=True)
    if event.kind == KIND_ESCALATION:
        priority = 5  # nobody responded: ring through Do Not Disturb
    elif event.kind in (KIND_ALL_CLEAR, KIND_SYSTEM):
        priority = 3
    else:
        priority = NTFY_PRIORITY.get(data.get("risk_level"), 4)
    tag = NTFY_TAGS.get(event.kind, "rotating_light")
    headers = {}
    token = _env("NTFY_TOKEN")
    if token:
        headers["Authorization"] = f"Bearer {token}"
    server = config.NTFY_SERVER.rstrip("/")
    message, head = render_long(event), title(event)

    thumb = event.thumbnail_path
    if config.TELEGRAM_SEND_THUMBNAIL and thumb and Path(thumb).is_file():
        # Attachment upload: the body is the image, so the text travels as URL query parameters (UTF-8 safe).
        query = urllib.parse.urlencode(
            {"message": message, "title": head, "priority": priority, "tags": tag, "filename": Path(thumb).name}
        )
        url = f"{server}/{urllib.parse.quote(config.NTFY_TOPIC)}?{query}"
        return http_request(url, Path(thumb).read_bytes(), headers, method="PUT", timeout=max(timeout, 20.0))

    body = {"topic": config.NTFY_TOPIC, "message": message, "title": head, "priority": priority, "tags": [tag]}
    headers["Content-Type"] = "application/json"
    return http_request(server, json.dumps(body).encode("utf-8"), headers, timeout=timeout)


# ---------------------------------------------------------------------------- Exotel (SMS + voice)


def _exotel_auth() -> Optional[Dict[str, str]]:
    sid, key, token = _env("EXOTEL_SID"), _env("EXOTEL_API_KEY"), _env("EXOTEL_API_TOKEN")
    if not (sid and key and token):
        return None
    basic = base64.b64encode(f"{key}:{token}".encode()).decode()
    return {"sid": sid, "Authorization": f"Basic {basic}"}


def _exotel_post(path: str, form: Dict[str, str], timeout: float) -> Dict[str, Any]:
    auth = _exotel_auth()
    url = f"https://{config.EXOTEL_API_HOST}/v1/Accounts/{auth['sid']}/{path}"
    headers = {"Authorization": auth["Authorization"], "Content-Type": "application/x-www-form-urlencoded"}
    return http_request(url, urllib.parse.urlencode(form).encode("utf-8"), headers, timeout=timeout)


def sms_configured() -> bool:
    return bool(_exotel_auth() and config.EXOTEL_SMS_FROM and config.ALERT_SMS_RECIPIENTS)


def send_sms(event: AlertEvent, recipient: Optional[str] = None, timeout: float = 10.0) -> Dict[str, Any]:
    if not (sms_configured() and recipient):
        return {"success": False, "status": "not_configured", "error": "Exotel SMS not configured."}
    form = {"From": config.EXOTEL_SMS_FROM, "To": recipient, "Body": render_sms(event)}
    if config.EXOTEL_DLT_ENTITY_ID:
        form["DltEntityId"] = config.EXOTEL_DLT_ENTITY_ID
    if config.EXOTEL_DLT_TEMPLATE_ID:
        form["DltTemplateId"] = config.EXOTEL_DLT_TEMPLATE_ID
    return _exotel_post("Sms/send.json", form, timeout)


def voice_configured() -> bool:
    return bool(
        _exotel_auth() and config.EXOTEL_CALLER_ID and config.EXOTEL_VOICE_FLOW_URL and config.ALERT_VOICE_RECIPIENTS
    )


def send_voice(event: AlertEvent, recipient: Optional[str] = None, timeout: float = 10.0) -> Dict[str, Any]:
    if not (voice_configured() and recipient):
        return {"success": False, "status": "not_configured", "error": "Exotel voice not configured."}
    form = {"From": recipient, "CallerId": config.EXOTEL_CALLER_ID, "Url": config.EXOTEL_VOICE_FLOW_URL}
    return _exotel_post("Calls/connect.json", form, timeout)


# ---------------------------------------------------------------------------- registry

# name -> (is_configured, send, recipients). A channel with recipients gets one delivery per recipient,
# so one bad number never blocks the others.
CHANNELS = {
    "ntfy": (ntfy_configured, send_ntfy, lambda: [None]),
    "sms": (sms_configured, send_sms, lambda: list(config.ALERT_SMS_RECIPIENTS)),
    "voice": (voice_configured, send_voice, lambda: list(config.ALERT_VOICE_RECIPIENTS)),
}
KNOWN_CHANNELS = ("telegram", *CHANNELS)


def validate_routes(routes: Dict[str, List[str]]) -> None:
    """Raises ValueError for channel names nobody implements: a typo must not silently drop alerts."""
    unknown = sorted({c for chans in routes.values() for c in chans if c not in KNOWN_CHANNELS})
    if unknown:
        raise ValueError(f"ALERT_ROUTES names unknown channels {unknown}; known: {list(KNOWN_CHANNELS)}")
