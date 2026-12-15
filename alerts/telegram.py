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
from typing import Any, Dict, Optional, Tuple, Union

import config
from alerts.messages import render_long
from alerts.models import AlertEvent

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
        pass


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
    """Human-readable alert text (alerts/messages.py); only values that exist are shown."""
    return render_long(event, now=now)


def send_telegram_message(
    message: str,
    token: Optional[str] = None,
    chat_id: Optional[str] = None,
    timeout: float = 10.0,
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

    url = TELEGRAM_API_URL_TEMPLATE.format(token=token)
    payload = urllib.parse.urlencode({"chat_id": chat_id, "text": message}).encode("utf-8")
    return _post(url, payload, "application/x-www-form-urlencoded", timeout)


def send_telegram_photo(
    photo_path: Union[str, Path],
    caption: str,
    token: Optional[str] = None,
    chat_id: Optional[str] = None,
    timeout: float = 20.0,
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
    try:
        photo = Path(photo_path).read_bytes()
    except OSError as e:
        return {"success": False, "status": "photo_error", "error": f"Cannot read photo {photo_path}: {e}"}

    if len(caption) > TELEGRAM_CAPTION_LIMIT:
        caption = caption[: TELEGRAM_CAPTION_LIMIT - 3] + "..."
    boundary = uuid.uuid4().hex
    parts = []
    for name, value in (("chat_id", str(chat_id)), ("caption", caption)):
        parts.append(
            f'--{boundary}\r\nContent-Disposition: form-data; name="{name}"\r\n\r\n{value}\r\n'.encode("utf-8")
        )
    parts.append(
        f'--{boundary}\r\nContent-Disposition: form-data; name="photo"; filename="{Path(photo_path).name}"\r\n'
        "Content-Type: image/jpeg\r\n\r\n".encode("utf-8")
        + photo
        + f"\r\n--{boundary}--\r\n".encode("utf-8")
    )
    url = TELEGRAM_PHOTO_URL_TEMPLATE.format(token=token)
    return _post(url, b"".join(parts), f"multipart/form-data; boundary={boundary}", timeout)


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
            pass
        return {
            "success": False,
            "status": "http_error",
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
) -> Dict[str, Any]:
    """
    Formats the given alert event and delivers it via Telegram.
    Guaranteed fail-safe; never crashes the caller.
    """
    try:
        msg = format_telegram_message(event)
        thumb = event.thumbnail_path if isinstance(event, AlertEvent) else event.get("thumbnail_path")
        # The thumbnail may be gone (disk quota) by the time a queued alert is retried: then send text only.
        if config.TELEGRAM_SEND_THUMBNAIL and thumb and Path(thumb).is_file():
            return send_telegram_photo(thumb, msg, token=token, chat_id=chat_id, timeout=max(timeout, 20.0))
        return send_telegram_message(msg, token=token, chat_id=chat_id, timeout=timeout)
    except Exception as e:
        return {
            "success": False,
            "status": "format_error",
            "error": f"Failed to format or send Telegram alert: {e}",
        }
