"""
Remote alert channels beyond Telegram (which lives in src/zogan/alerts/telegram.py):

  ntfy   phone push through https://ntfy.sh or a self-hosted server; CRITICAL uses priority 5, which rings
         through Do Not Disturb on Android
  sms    an Android phone at the site (SMS_GATEWAY_URL: no internet, no DLT), else Exotel SMS (India), which
         needs TRAI DLT registration; the text is ALERT_SMS_TEMPLATE filled in
  voice  Exotel outbound call into a call flow that plays a recorded warning (local language, set up in Exotel)

Every send returns the same result dictionary as Telegram: success, status, error, and for failures `permanent`
(retrying cannot help: bad credentials, bad request) and `retry_after` (seconds the server asked us to wait).
Sends never raise. Credentials come from the environment (.env); everything else from config.
"""

import base64
import json
import os
import subprocess
import tempfile
import urllib.error
import urllib.parse
import urllib.request
from dataclasses import dataclass
from importlib.metadata import entry_points
from pathlib import Path
from typing import Any, Callable, Dict, List, Optional, Protocol, runtime_checkable

from zogan import config
from zogan.alerts.messages import KIND_ALL_CLEAR, KIND_ESCALATION, KIND_SYSTEM, render_long, render_sms, title
from zogan.alerts.models import AlertEvent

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
            header = e.headers.get("Retry-After") if e.headers else None
            retry_after = float(header) if header else None
        except ValueError:
            pass  # Retry-After given as a date, not seconds: use the default back-off
        detail = ""
        try:
            detail = e.read().decode("utf-8", errors="replace")[:200]
        except Exception:
            pass  # no readable error body; the HTTP status is reported anyway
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
        priority = NTFY_PRIORITY.get(data.get("risk_level") or "", 4)
    tag = NTFY_TAGS.get(event.kind or "", "rotating_light")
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
    if auth is None:
        return {"success": False, "status": "not_configured", "error": "Exotel credentials not set."}
    url = f"https://{config.EXOTEL_API_HOST}/v1/Accounts/{auth['sid']}/{path}"
    headers = {"Authorization": auth["Authorization"], "Content-Type": "application/x-www-form-urlencoded"}
    return http_request(url, urllib.parse.urlencode(form).encode("utf-8"), headers, timeout=timeout)


def sms_recipients() -> List[Optional[str]]:
    """ALERT_SMS_RECIPIENTS plus the numbers operators added with /addphone, each once."""
    from zogan.alerts.subscribers import PhoneBook  # lazy: subscribers is only needed when SMS is used

    try:
        added = list(PhoneBook().numbers())
    except OSError as e:  # the numbers in the settings must still be warned
        print(f"[SMS] Phone list unreadable, using ALERT_SMS_RECIPIENTS only: {e}")
        added = []
    return list(dict.fromkeys([*config.ALERT_SMS_RECIPIENTS, *added]))


def sms_configured() -> bool:
    backend = config.SMS_GATEWAY_URL or (_exotel_auth() and config.EXOTEL_SMS_FROM)
    return bool(backend and sms_recipients())


def send_sms(event: AlertEvent, recipient: Optional[str] = None, timeout: float = 10.0) -> Dict[str, Any]:
    if not (sms_configured() and recipient):
        return {"success": False, "status": "not_configured", "error": "SMS not configured."}
    if config.SMS_GATEWAY_URL:
        return _send_gateway_sms(render_sms(event), recipient, timeout)
    form = {"From": config.EXOTEL_SMS_FROM, "To": recipient, "Body": render_sms(event)}
    if config.EXOTEL_DLT_ENTITY_ID:
        form["DltEntityId"] = config.EXOTEL_DLT_ENTITY_ID
    if config.EXOTEL_DLT_TEMPLATE_ID:
        form["DltTemplateId"] = config.EXOTEL_DLT_TEMPLATE_ID
    return _exotel_post("Sms/send.json", form, timeout)


def _send_gateway_sms(text: str, recipient: str, timeout: float) -> Dict[str, Any]:
    """
    Local Server API of the Android "SMS Gateway" app (capcom6/android-sms-gateway, Apache-2.0). A 2xx answer means
    the phone accepted the message, not that it was delivered.
    """
    basic = base64.b64encode(f"{_env('SMS_GATEWAY_USER') or ''}:{_env('SMS_GATEWAY_PASSWORD') or ''}".encode()).decode()
    headers = {"Authorization": f"Basic {basic}", "Content-Type": "application/json"}
    body = json.dumps({"textMessage": {"text": text}, "phoneNumbers": [recipient]}).encode("utf-8")
    return http_request(f"{config.SMS_GATEWAY_URL.rstrip('/')}/message", body, headers, timeout=timeout)


def voice_configured() -> bool:
    return bool(
        _exotel_auth() and config.EXOTEL_CALLER_ID and config.EXOTEL_VOICE_FLOW_URL and config.ALERT_VOICE_RECIPIENTS
    )


def send_voice(event: AlertEvent, recipient: Optional[str] = None, timeout: float = 10.0) -> Dict[str, Any]:
    if not (voice_configured() and recipient):
        return {"success": False, "status": "not_configured", "error": "Exotel voice not configured."}
    form = {"From": recipient, "CallerId": config.EXOTEL_CALLER_ID, "Url": config.EXOTEL_VOICE_FLOW_URL}
    return _exotel_post("Calls/connect.json", form, timeout)


# ---------------------------------------------------------------------------- webhook (JSON or CAP 1.2)

WEBHOOK_DROP_KEYS = {"clip_path", "thumbnail_path", "delivery_status", "delivery_attempts", "last_delivery_attempt"}
WEBHOOK_DROP_KEYS |= {"delivery_error"}  # device-local paths and this device's own retry bookkeeping


def webhook_configured() -> bool:
    return bool(config.WEBHOOK_URL)


def send_webhook(event: AlertEvent, recipient: Optional[str] = None, timeout: float = 10.0) -> Dict[str, Any]:
    if not webhook_configured():
        return {"success": False, "status": "not_configured", "error": "WEBHOOK_URL not set."}
    fmt = config.WEBHOOK_FORMAT.lower()
    if fmt == "cap":
        from zogan.alerts.cap import render_cap

        body, content_type = render_cap(event), "application/cap+xml"
    elif fmt == "json":
        data = {k: v for k, v in event.to_dict(exclude_none=True).items() if k not in WEBHOOK_DROP_KEYS}
        data.update({"device_id": config.DEVICE_ID, "site": config.SITE_NAME or None})
        body, content_type = json.dumps(data, ensure_ascii=False).encode("utf-8"), "application/json"
    else:
        error = f"WEBHOOK_FORMAT must be 'json' or 'cap', not '{config.WEBHOOK_FORMAT}'"
        return {"success": False, "status": "config_error", "error": error, "permanent": True}
    headers = {"Content-Type": content_type}
    token = _env("WEBHOOK_TOKEN")
    if token:
        headers["Authorization"] = f"Bearer {token}"
    return http_request(config.WEBHOOK_URL, body, headers, timeout=timeout)


# ---------------------------------------------------------------------------- local alarm (siren, light, relay)


def local_alarm_configured() -> bool:
    return bool(config.LOCAL_ALARM_COMMAND)


def send_local_alarm(event: AlertEvent, recipient: Optional[str] = None, timeout: float = 10.0) -> Dict[str, Any]:
    """Runs LOCAL_ALARM_COMMAND (LOCAL_ALARM_CLEAR_COMMAND for ALL CLEAR) on this device; needs no network.

    The event travels in environment variables, never in the command text, so alert data cannot inject shell
    commands. Failures are permanent: a queued retry could sound a siren hours after the elephant left.
    """
    if not local_alarm_configured():
        return {"success": False, "status": "not_configured", "error": "LOCAL_ALARM_COMMAND not set."}
    command = config.LOCAL_ALARM_CLEAR_COMMAND if event.kind == KIND_ALL_CLEAR else config.LOCAL_ALARM_COMMAND
    if not command:
        return {"success": True, "status": "skipped"}  # nothing to switch off
    env = dict(os.environ)
    env.update(
        {
            "ZOGAN_KIND": event.kind or "ALERT",
            "ZOGAN_LEVEL": event.alert_level or "",
            "ZOGAN_CAMERA": event.camera_id or "",
            "ZOGAN_INCIDENT": event.incident_id or "",
            "ZOGAN_EVENT_ID": event.event_id,
        }
    )
    # stderr goes to a file, not a pipe: a script the command started could hold a pipe open past the timeout.
    # shortcut: a timed-out command's own children keep running; kill the process tree if scripts start hanging.
    with tempfile.TemporaryFile(mode="w+") as err:
        try:
            done = subprocess.run(command, shell=True, env=env, stdout=subprocess.DEVNULL, stderr=err, timeout=timeout)
        except subprocess.TimeoutExpired:
            error = f"Alarm command timed out after {timeout} s"
            return {"success": False, "status": "timeout", "error": error, "permanent": True}
        except OSError as e:
            return {"success": False, "status": "unexpected_error", "error": str(e), "permanent": True}
        err.seek(0)
        detail = err.read().strip()[-200:]
    if done.returncode != 0:
        error = f"Alarm command failed (exit {done.returncode})" + (f": {detail}" if detail else "")
        return {"success": False, "status": "command_error", "error": error, "permanent": True}
    return {"success": True, "status": "sent"}


# ---------------------------------------------------------------------------- channel interface and registry


@runtime_checkable
class Channel(Protocol):
    """One way of reaching people. Add a channel by implementing these four members and registering it.

    `send` must never raise: return {"success": bool, "status": str, "error": str} and, for failures,
    optionally `permanent` (retrying cannot help) and `retry_after` (seconds). Failed deliveries are
    queued and retried per recipient by the dispatcher, so one bad number never blocks the others.
    """

    @property
    def name(self) -> str:
        """The channel's name in ALERT_ROUTES, e.g. "sms"."""

    def is_configured(self) -> bool:
        """True when its credentials and settings are present."""

    def recipients(self, event: AlertEvent) -> List[Optional[str]]:
        """Who gets this event; [None] for a channel with one fixed destination."""

    def send(self, event: AlertEvent, recipient: Optional[str], timeout: float) -> Dict[str, Any]:
        """Delivers it; returns {"success": bool, "status": str, ...}. Never raises."""


@dataclass(frozen=True)
class FunctionChannel:
    """A Channel built from plain functions, for channels that need no state of their own."""

    name: str
    configured: Callable[[], Any]
    sender: Callable[..., Dict[str, Any]]
    recipient_list: Callable[[], List[Optional[str]]] = lambda: [None]

    def is_configured(self) -> bool:
        return bool(self.configured())

    def recipients(self, event: AlertEvent) -> List[Optional[str]]:
        return list(self.recipient_list())

    def send(self, event: AlertEvent, recipient: Optional[str], timeout: float) -> Dict[str, Any]:
        return self.sender(event, recipient=recipient, timeout=timeout)


# Telegram is built into the dispatcher (operator chat, approved subscribers, buttons); every other
# channel lives here. Third-party packages can add channels through the "zogan.channels" entry point group.
CHANNELS: Dict[str, Channel] = {}
ENTRY_POINT_GROUP = "zogan.channels"


def register_channel(channel: Channel, replace: bool = False) -> Channel:
    """Make a channel available to ALERT_ROUTES under channel.name."""
    if not isinstance(channel, Channel):
        raise TypeError(f"{channel!r} does not implement the Channel interface")
    if channel.name == "telegram" or (channel.name in CHANNELS and not replace):
        raise ValueError(f"A channel named '{channel.name}' is already registered")
    CHANNELS[channel.name] = channel
    return channel


def load_plugin_channels() -> List[str]:
    """Register channels that installed packages advertise; a broken plugin is reported, never fatal."""
    loaded: List[str] = []
    try:
        found = entry_points(group=ENTRY_POINT_GROUP)
    except Exception as e:
        print(f"[ALERT CHANNELS] Could not list channel plugins: {e}")
        return loaded
    for ep in found:
        try:
            obj = ep.load()
            channel = obj() if isinstance(obj, type) or (callable(obj) and not isinstance(obj, Channel)) else obj
            register_channel(channel)
            loaded.append(channel.name)
        except Exception as e:
            print(f"[ALERT CHANNELS] Plugin '{ep.name}' not loaded: {e}")
    return loaded


def known_channels() -> List[str]:
    return ["telegram", *CHANNELS]


register_channel(FunctionChannel("ntfy", ntfy_configured, send_ntfy))
register_channel(FunctionChannel("webhook", webhook_configured, send_webhook))
register_channel(FunctionChannel("local", local_alarm_configured, send_local_alarm))
register_channel(FunctionChannel("sms", sms_configured, send_sms, sms_recipients))
register_channel(FunctionChannel("voice", voice_configured, send_voice, lambda: list(config.ALERT_VOICE_RECIPIENTS)))
load_plugin_channels()


def validate_routes(routes: Dict[str, List[str]]) -> None:
    """Raises ValueError for channel names nobody implements: a typo must not silently drop alerts."""
    unknown = sorted({c for chans in routes.values() for c in chans if c not in known_channels()})
    if unknown:
        raise ValueError(f"ALERT_ROUTES names unknown channels {unknown}; known: {known_channels()}")
