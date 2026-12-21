"""
=============================================================================
🐘 PROJECT ZOGAN — TELEGRAM REMOTE ALERT SERVICE (PHASE 6)
=============================================================================

This module provides remote incident alert delivery via the Telegram Bot API.

Security & Architecture Rules:
  - Credentials read strictly from environment variables:
      TELEGRAM_BOT_TOKEN
      TELEGRAM_CHAT_ID
  - Automatically loads .env file if available (never committed to git).
  - NEVER hardcodes tokens or chat IDs.
  - Formats clear, readable alert messages with ONLY existing values.
  - Fail-safe exception handling: Telegram downtime, network drops, or missing
    credentials will NEVER crash the video detection pipeline.
=============================================================================
"""

import json
import os
import uuid
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple, Union

from zogan import config
from zogan.alerts.messages import render_long
from zogan.alerts.models import AlertEvent

# Environment variable keys
ENV_BOT_TOKEN: str = "TELEGRAM_BOT_TOKEN"
ENV_CHAT_ID: str = "TELEGRAM_CHAT_ID"

# Telegram Bot API Endpoint base URL
TELEGRAM_API_URL_TEMPLATE: str = "https://api.telegram.org/bot{token}/sendMessage"
TELEGRAM_PHOTO_URL_TEMPLATE: str = "https://api.telegram.org/bot{token}/sendPhoto"
TELEGRAM_CAPTION_LIMIT: int = 1024  # Bot API limit for photo captions
PERMANENT_HTTP_CODES = (400, 401, 403, 404)


def load_env(env_file: Union[str, Path] = ".env") -> None:
    """
    Safely loads environment variables from a .env file without overwriting
    pre-existing environment variables.
    """
    path = Path(env_file)
    if not path.is_file():
        return

    # Try python-dotenv if available
    try:
        import importlib

        dotenv = importlib.import_module("dotenv")
        dotenv.load_dotenv(dotenv_path=path, override=False)
        return
    except Exception:
        pass

    # Built-in fallback .env reader
    try:
        with open(path, "r", encoding="utf-8") as f:
            for line in f:
                line_str = line.strip()
                if not line_str or line_str.startswith("#"):
                    continue
                if "=" in line_str:
                    key, val = line_str.split("=", 1)
                    key = key.strip()
                    val = val.strip().strip("'\"")
                    if key and key not in os.environ:
                        os.environ[key] = val
    except Exception:
        pass  # an unreadable .env must not stop the program; settings stay as they are


# Attempt automatic .env loading upon module import
load_env()


def get_telegram_credentials() -> Tuple[Optional[str], Optional[str]]:
    """
    Retrieves TELEGRAM_BOT_TOKEN and TELEGRAM_CHAT_ID from the environment.

    Returns:
      (bot_token, chat_id) or (None, None) if not configured.
    """
    token = os.getenv(ENV_BOT_TOKEN)
    chat_id = os.getenv(ENV_CHAT_ID)

    clean_token = token.strip() if token else None
    clean_chat_id = chat_id.strip() if chat_id else None

    # Filter out empty strings or template placeholders
    if clean_token in ("", "YOUR_BOT_TOKEN", "YOUR_BOT_TOKEN_HERE"):
        clean_token = None
    if clean_chat_id in ("", "YOUR_CHAT_ID", "YOUR_CHAT_ID_HERE"):
        clean_chat_id = None

    return clean_token, clean_chat_id


def is_telegram_configured() -> bool:
    """
    Returns True if valid non-empty Telegram credentials are configured in the environment.
    """
    token, chat_id = get_telegram_credentials()
    return bool(token and chat_id)


def format_telegram_message(event: Union[AlertEvent, Dict[str, Any]], now: Optional[float] = None) -> str:
    """Human-readable alert text (src/zogan/alerts/messages.py); only values that exist are shown."""
    return render_long(event, now=now)


TELEGRAM_METHOD_URL_TEMPLATE: str = "https://api.telegram.org/bot{token}/{method}"


def admin_chat_ids() -> List[str]:
    """The operator's chats: TELEGRAM_CHAT_ID plus TELEGRAM_EXTRA_CHAT_IDS (comma-separated), from the environment."""
    main = get_telegram_credentials()[1]
    extra = [c.strip() for c in (os.getenv("TELEGRAM_EXTRA_CHAT_IDS") or "").split(",") if c.strip()]
    return [c for c in [main, *extra] if c]


# Messages that ask a person to act get buttons; the bot (src/zogan/alerts/telegram_bot.py) handles the presses.
BUTTON_KINDS = (None, "ALERT", "UPDATE", "REMINDER", "ESCALATION")


def alert_keyboard(event: Union[AlertEvent, Dict[str, Any]]) -> Optional[Dict[str, Any]]:
    """Inline buttons for a sighting: acknowledge the incident, and mark the alert real or false (review loop)."""
    data = event.to_dict(exclude_none=True) if isinstance(event, AlertEvent) else dict(event)
    if not config.TELEGRAM_BUTTONS or data.get("kind") not in BUTTON_KINDS or not data.get("event_id"):
        return None
    rows = []
    if data.get("incident_id"):
        rows.append([{"text": "✅ Acknowledge", "callback_data": f"ack:{data['incident_id']}"[:64]}])
    rows.append(
        [
            {"text": "🐘 Real elephant", "callback_data": f"rv:e:{data['event_id']}"[:64]},
            {"text": "❌ False alarm", "callback_data": f"rv:f:{data['event_id']}"[:64]},
        ]
    )
    return {"inline_keyboard": rows}


def call_api(
    method: str,
    fields: Optional[Dict[str, Any]] = None,
    file_field: Optional[str] = None,
    file_path: Optional[Union[str, Path]] = None,
    content_type: str = "application/octet-stream",
    token: Optional[str] = None,
    timeout: float = 10.0,
) -> Dict[str, Any]:
    """
    Any Bot API method. Dict/list field values are sent as JSON (reply_markup, commands). With a file, the request
    is multipart. Same result dictionary and never-raise rule as the other senders; the API's reply is in
    result["response"]["result"].
    """
    token = token or get_telegram_credentials()[0]
    if not token:
        return {"success": False, "status": "not_configured", "error": "TELEGRAM_BOT_TOKEN not set."}
    clean = {
        k: json.dumps(v, ensure_ascii=False) if isinstance(v, (dict, list)) else str(v)
        for k, v in (fields or {}).items()
        if v is not None
    }
    url = TELEGRAM_METHOD_URL_TEMPLATE.format(token=token, method=method)
    if not file_field:
        return _post(url, urllib.parse.urlencode(clean).encode("utf-8"), "application/x-www-form-urlencoded", timeout)
    if file_path is None:
        return {"success": False, "status": "photo_error", "error": f"No file given for {file_field}"}
    try:
        blob = Path(file_path).read_bytes()
    except (OSError, TypeError) as e:
        return {"success": False, "status": "photo_error", "error": f"Cannot read file {file_path}: {e}"}
    boundary = uuid.uuid4().hex
    parts = [
        f'--{boundary}\r\nContent-Disposition: form-data; name="{name}"\r\n\r\n{value}\r\n'.encode("utf-8")
        for name, value in clean.items()
    ]
    parts.append(
        f'--{boundary}\r\nContent-Disposition: form-data; name="{file_field}"; filename="{Path(file_path).name}"\r\n'
        f"Content-Type: {content_type}\r\n\r\n".encode("utf-8")
        + blob
        + f"\r\n--{boundary}--\r\n".encode("utf-8")
    )
    return _post(url, b"".join(parts), f"multipart/form-data; boundary={boundary}", timeout)


def send_telegram_message(
    message: str,
    token: Optional[str] = None,
    chat_id: Optional[str] = None,
    timeout: float = 10.0,
    reply_markup: Optional[Dict[str, Any]] = None,
) -> Dict[str, Any]:
    """
    Sends a text message via the Telegram Bot API (sendMessage).
    Never raises an unhandled exception so the detection pipeline remains unblocked.

    Returns:
      Result dictionary containing:
        - success: bool
        - status: 'sent', 'not_configured', 'http_error', 'network_error', 'api_error', 'timeout', etc.
        - error: Optional error description string
        - response: Optional decoded Telegram API response
    """
    if not token or not chat_id:
        env_token, env_chat_id = get_telegram_credentials()
        token = token or env_token
        chat_id = chat_id or env_chat_id

    if not token or not chat_id:
        return {
            "success": False,
            "status": "not_configured",
            "error": "Telegram credentials missing: TELEGRAM_BOT_TOKEN or TELEGRAM_CHAT_ID not set.",
        }
    fields = {"chat_id": chat_id, "text": message, "reply_markup": reply_markup}
    return call_api("sendMessage", fields, token=token, timeout=timeout)


def send_telegram_photo(
    photo_path: Union[str, Path],
    caption: str,
    token: Optional[str] = None,
    chat_id: Optional[str] = None,
    timeout: float = 20.0,
    reply_markup: Optional[Dict[str, Any]] = None,
) -> Dict[str, Any]:
    """Sends a JPEG with a caption (sendPhoto). Same result dictionary and fail-safe rules as send_telegram_message."""
    if not token or not chat_id:
        env_token, env_chat_id = get_telegram_credentials()
        token = token or env_token
        chat_id = chat_id or env_chat_id
    if not token or not chat_id:
        return {
            "success": False,
            "status": "not_configured",
            "error": "Telegram credentials missing: TELEGRAM_BOT_TOKEN or TELEGRAM_CHAT_ID not set.",
        }
    if len(caption) > TELEGRAM_CAPTION_LIMIT:
        caption = caption[: TELEGRAM_CAPTION_LIMIT - 3] + "..."
    fields = {"chat_id": chat_id, "caption": caption, "reply_markup": reply_markup}
    key = str(photo_path)
    file_id = _PHOTO_IDS.get(key)
    if file_id:  # already on Telegram's servers: send by reference, no upload
        res = call_api("sendPhoto", {**fields, "photo": file_id}, token=token, timeout=timeout)
        if res.get("success") or not res.get("permanent"):
            return res
        _PHOTO_IDS.pop(key, None)  # the reference was refused: upload again below
    res = call_api("sendPhoto", fields, "photo", photo_path, "image/jpeg", token=token, timeout=timeout)
    try:
        sizes = res["response"]["result"]["photo"]
        _PHOTO_IDS[key] = sizes[-1]["file_id"]
        while len(_PHOTO_IDS) > 32:
            _PHOTO_IDS.pop(next(iter(_PHOTO_IDS)))
    except (KeyError, IndexError, TypeError):
        pass  # unexpected reply shape: the photo is simply not cached for reuse
    return res


# Uploaded thumbnails by path -> Telegram file_id. Each alert photo is uploaded once, then sent by reference to
# every other chat: 30 subscribers cost one upload, not 30, on a slow rural uplink.
_PHOTO_IDS: Dict[str, str] = {}


def _post(url: str, payload: bytes, content_type: str, timeout: float) -> Dict[str, Any]:
    """POSTs to the Bot API and maps every outcome to a result dictionary; never raises."""
    req = urllib.request.Request(url, data=payload, method="POST")
    req.add_header("Content-Type", content_type)

    try:
        with urllib.request.urlopen(req, timeout=timeout) as response:
            status_code = response.getcode()
            body_bytes = response.read()
            body_data = json.loads(body_bytes.decode("utf-8"))

            if status_code == 200 and body_data.get("ok"):
                return {
                    "success": True,
                    "status": "sent",
                    "response": body_data,
                }
            else:
                desc = body_data.get("description", "Unknown Telegram API response")
                return {
                    "success": False,
                    "status": "api_error",
                    "error": desc,
                    "response": body_data,
                }

    except urllib.error.HTTPError as e:
        error_msg = f"HTTP Error {e.code}: {e.reason}"
        retry_after = None
        try:
            err_json = json.loads(e.read().decode("utf-8"))
            if "description" in err_json:
                error_msg += f" - {err_json['description']}"
            retry_after = (err_json.get("parameters") or {}).get("retry_after")
        except Exception:
            pass  # the error body is not JSON; the HTTP status already says what failed
        return {
            "success": False,
            "status": "http_error",
            "http_code": e.code,
            "error": error_msg,
            # Bad token / unknown chat / bad request: retrying for hours cannot help.
            "permanent": e.code in PERMANENT_HTTP_CODES,
            "retry_after": retry_after,
        }

    except urllib.error.URLError as e:
        return {"success": False, "status": "network_error", "error": f"Network Error: {e.reason}"}

    except TimeoutError:
        return {"success": False, "status": "timeout", "error": f"Request timed out after {timeout} seconds"}

    except Exception as e:
        return {"success": False, "status": "unexpected_error", "error": str(e)}


def send_telegram_alert(
    event: Union[AlertEvent, Dict[str, Any]],
    token: Optional[str] = None,
    chat_id: Optional[str] = None,
    timeout: float = 10.0,
    buttons: bool = True,
) -> Dict[str, Any]:
    """
    Formats the given alert event and delivers it via Telegram. Subscribers get it without buttons (buttons=False).

    Guaranteed fail-safe; never crashes the caller.
    """
    try:
        msg = format_telegram_message(event)
        keyboard = alert_keyboard(event) if buttons else None
        thumb = event.thumbnail_path if isinstance(event, AlertEvent) else event.get("thumbnail_path")
        # The thumbnail may be gone (disk quota) by the time a queued alert is retried: then send text only.
        if config.TELEGRAM_SEND_THUMBNAIL and thumb and Path(thumb).is_file():
            return send_telegram_photo(
                thumb, msg, token=token, chat_id=chat_id, timeout=max(timeout, 20.0), reply_markup=keyboard
            )
        return send_telegram_message(msg, token=token, chat_id=chat_id, timeout=timeout, reply_markup=keyboard)
    except Exception as e:
        return {
            "success": False,
            "status": "format_error",
            "error": f"Failed to format or send Telegram alert: {e}",
        }
