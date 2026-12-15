"""
Project Zogan Telegram bot: two-way.

Alert messages carry buttons:
  ✅ Acknowledge      someone is handling the incident; reminders stop (updates and the all-clear still come);
                      who and when is kept in logs/acks.jsonl
  🐘 Real elephant / ❌ False alarm
                      a review verdict (alerts/review.py), so false alarms become training data

Commands: /status /incident /last /clip /stats /help (and /start).

It long-polls Telegram (getUpdates), so the device needs no public IP or open port. Only the configured chats
(TELEGRAM_CHAT_ID plus TELEGRAM_EXTRA_CHAT_IDS) can use it; anyone else is told their chat ID and nothing else.
Run inside the pipeline (started by Pipeline.run) or alone, reading the logs:

    python alerts/telegram_bot.py            # bot without the camera (status from the logs)
    python alerts/telegram_bot.py --test     # send a test alert with buttons
    python alerts/telegram_bot.py --chats    # list chats that messaged the bot (to find a group's ID)

Only one process may poll a bot token at a time; a second gets HTTP 409 and backs off.
"""

import argparse
import json
import os
import sys
import threading
import time
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Callable, Dict, List, Optional

if hasattr(sys.stdout, "reconfigure"):
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")
# Run as a script, sys.path[0] is alerts/, where queue.py would shadow the stdlib queue.
if sys.path and Path(sys.path[0]).resolve() == Path(__file__).resolve().parent:
    sys.path[0] = str(Path(__file__).resolve().parent.parent)

import config
from alerts.history import load_alerts
from alerts.messages import local_time, parse_time, render_long
from alerts.models import AlertEvent
from alerts.telegram import alert_keyboard, call_api, get_telegram_credentials

COMMANDS = [
    ("status", "Device health, model and alert delivery"),
    ("incident", "The elephant incident happening now"),
    ("last", "Latest elephant alert, with photo"),
    ("clip", "Video clip of the latest alert"),
    ("stats", "Reviewed alerts: real vs false alarms"),
    ("help", "What this bot does"),
]
VERDICT_CODES = {"e": "elephant", "f": "false_alarm", "u": "unsure"}
VERDICT_LABELS = {"elephant": "🐘 real elephant", "false_alarm": "❌ false alarm", "unsure": "❔ unsure"}
VIDEO_LIMIT_BYTES = 49 * 1024 * 1024  # Bot API upload limit is 50 MB


def allowed_chat_ids() -> List[str]:
    """TELEGRAM_CHAT_ID plus TELEGRAM_EXTRA_CHAT_IDS (comma-separated), from the environment."""
    main = get_telegram_credentials()[1]
    extra = [c.strip() for c in (os.getenv("TELEGRAM_EXTRA_CHAT_IDS") or "").split(",") if c.strip()]
    return [c for c in [main, *extra] if c]


def _fmt_ts(ts: Optional[float]) -> str:
    return local_time(datetime.fromtimestamp(ts, timezone.utc)) if ts else "-"


def latest_sighting(log_file: Optional[str] = None) -> Optional[dict]:
    """Newest alert record that is a sighting (not RESOLVED, ALL_CLEAR or SYSTEM)."""
    for rec in reversed(load_alerts(log_file=log_file)):
        if rec.get("event_state") != "RESOLVED" and rec.get("kind") not in ("ALL_CLEAR", "SYSTEM"):
            return rec
    return None


class TelegramBot:
    def __init__(
        self,
        status_provider: Optional[Callable[[], Dict[str, Any]]] = None,
        on_ack: Optional[Callable[[str, str], bool]] = None,
        incident_provider: Optional[Callable[[], Optional[Dict[str, Any]]]] = None,
        api: Callable[..., Dict[str, Any]] = call_api,
        clock: Callable[[], float] = time.time,
    ):
        self.status_provider = status_provider  # live pipeline status; None when running alone
        self.on_ack = on_ack  # (incident_id, who) -> True if it was the active incident
        self.incident_provider = incident_provider
        self.api = api
        self.clock = clock
        self.offset: Optional[int] = None
        self._stop = threading.Event()
        self._thread: Optional[threading.Thread] = None

    # ------------------------------------------------------------------ lifecycle

    def setup(self) -> Dict[str, Any]:
        """Registers the command menu shown in Telegram's '/' list."""
        return self.api("setMyCommands", {"commands": [{"command": c, "description": d} for c, d in COMMANDS]})

    def start(self) -> "TelegramBot":
        self._thread = threading.Thread(target=self.run_forever, name="zogan_telegram_bot", daemon=True)
        self._thread.start()
        return self

    def stop(self, timeout: float = 2.0) -> None:
        self._stop.set()
        if self._thread is not None:
            self._thread.join(timeout=timeout)  # a long poll in flight is abandoned; the thread is a daemon

    def run_forever(self, poll_timeout: int = 25) -> None:
        self.setup()
        failures = 0
        while not self._stop.is_set():
            res = self.poll_once(poll_timeout)
            if res.get("success"):
                failures = 0
                continue
            failures += 1
            if "409" in str(res.get("error")):
                print("[TELEGRAM BOT] Another process is polling this bot token; retrying in 30 s.")
                delay = 30.0
            else:
                delay = min(60.0, 2.0**failures)
            self._stop.wait(delay)

    # ------------------------------------------------------------------ updates

    def poll_once(self, timeout: int = 25) -> Dict[str, Any]:
        """One getUpdates long poll; handles what arrives. Never raises."""
        fields = {"timeout": timeout, "allowed_updates": ["message", "callback_query"]}
        if self.offset is not None:
            fields["offset"] = self.offset
        res = self.api("getUpdates", fields, timeout=timeout + 10)
        if not res.get("success"):
            return res
        for update in (res.get("response") or {}).get("result", []):
            self.offset = update["update_id"] + 1
            try:
                self.handle(update)
            except Exception as e:  # one bad update must not stop the bot
                print(f"[TELEGRAM BOT] Failed to handle update {update.get('update_id')}: {e}")
        return res

    def handle(self, update: Dict[str, Any]) -> None:
        if "callback_query" in update:
            self._handle_button(update["callback_query"])
        elif "message" in update:
            self._handle_message(update["message"])

    def _reply(self, chat_id: Any, text: str, reply_to: Optional[int] = None, **extra) -> Dict[str, Any]:
        fields = {"chat_id": chat_id, "text": text, "reply_to_message_id": reply_to, **extra}
        return self.api("sendMessage", fields)

    def _handle_message(self, msg: Dict[str, Any]) -> None:
        text = (msg.get("text") or "").strip()
        chat_id = str(msg.get("chat", {}).get("id"))
        if not text.startswith("/"):
            return
        if chat_id not in allowed_chat_ids():
            self._reply(chat_id, f"This bot only answers its registered chats. This chat's ID is {chat_id}.")
            return
        if self.clock() - msg.get("date", 0) > config.TELEGRAM_BOT_MAX_COMMAND_AGE_SECONDS:
            return  # sent while the device was off; answering now would be confusing
        command = text.split()[0].split("@")[0][1:].lower()
        handler = getattr(self, f"cmd_{command}", None)
        if handler is None:
            self._reply(chat_id, "Unknown command. Send /help for the list.")
            return
        handler(chat_id)

    def _handle_button(self, query: Dict[str, Any]) -> None:
        msg = query.get("message") or {}
        chat_id = str(msg.get("chat", {}).get("id"))
        user = query.get("from") or {}
        who = " ".join(p for p in (user.get("first_name"), user.get("last_name")) if p) or user.get("username") or "?"
        data = query.get("data") or ""
        if chat_id not in allowed_chat_ids():
            self.api("answerCallbackQuery", {"callback_query_id": query.get("id"), "text": "Not authorised."})
            return

        if data.startswith("ack:"):
            incident_id = data[4:]
            active = bool(self.on_ack and self.on_ack(incident_id, who))
            self._audit_ack(incident_id, who, user.get("id"), active)
            note = "Reminders stopped." if active else "Recorded (incident already over or device not running)."
            self.api("answerCallbackQuery", {"callback_query_id": query.get("id"), "text": f"Acknowledged. {note}"})
            self._reply(chat_id, f"✅ Acknowledged by {who} at {_fmt_ts(self.clock())}. {note}", msg.get("message_id"))
        elif data.startswith("rv:"):
            _, code, event_id = data.split(":", 2)
            verdict = VERDICT_CODES.get(code)
            if verdict is None:
                return
            from alerts.review import mark  # lazy: pulls in the dataset tools

            mark(event_id, verdict, note=f"telegram: {who}")
            label = VERDICT_LABELS[verdict]
            self.api("answerCallbackQuery", {"callback_query_id": query.get("id"), "text": f"Saved: {label}"})
            self._reply(chat_id, f"Review saved: {label} (by {who}). Thank you.", msg.get("message_id"))

    def _audit_ack(self, incident_id: str, who: str, user_id: Any, active: bool) -> None:
        rec = {
            "incident_id": incident_id,
            "acknowledged_by": who,
            "user_id": user_id,
            "acknowledged_at": datetime.now(timezone.utc).isoformat(),
            "incident_active": active,
        }
        try:
            path = Path(config.ALERT_ACK_FILE)
            path.parent.mkdir(parents=True, exist_ok=True)
            with open(path, "a", encoding="utf-8") as f:
                f.write(json.dumps(rec, ensure_ascii=False) + "\n")
        except OSError as e:
            print(f"[TELEGRAM BOT] Could not record acknowledgement: {e}")

    # ------------------------------------------------------------------ commands

    def cmd_start(self, chat_id: str) -> None:
        self.cmd_help(chat_id)

    def cmd_help(self, chat_id: str) -> None:
        lines = ["🐘 Project Zogan elephant early warning", f"Camera: {config.DEVICE_ID}"]
        if config.SITE_NAME:
            lines.append(f"Site: {config.SITE_NAME}")
        lines += ["", "Commands:"] + [f"/{c} - {d}" for c, d in COMMANDS]
        lines += [
            "",
            "Alert buttons:",
            "✅ Acknowledge - you are handling it; reminders stop, updates and the all-clear still come",
            "🐘 Real elephant / ❌ False alarm - helps train a better detector. Mark false alarm only if no "
            "elephant appears anywhere in the clip (/clip).",
            "",
            "This is a research prototype, not a certified safety system.",
        ]
        self._reply(chat_id, "\n".join(lines))

    def cmd_status(self, chat_id: str) -> None:
        lines = [f"📟 Status: {config.DEVICE_ID}" + (f" ({config.SITE_NAME})" if config.SITE_NAME else "")]
        st = self.status_provider() if self.status_provider else None
        if st:
            lines += [
                f"Health: {st.get('health', '?')}" + (f" ({st['reason']})" if st.get("reason") else ""),
                f"Camera: {st.get('camera', '?')} | Detector: {st.get('detector', '?')}",
                f"Speed: {st.get('fps', 0):.1f} FPS | Up {st.get('uptime_min', 0):.0f} min | "
                f"{st.get('frames', 0)} frames",
                f"Model: {st.get('model', '?')}",
                f"Risk mode: {st.get('geo_mode', '?')}",
            ]
        else:
            lines.append("Detection is not running in this process (bot started alone); figures below are from logs.")
        from alerts.queue import PersistentAlertQueue

        queue = PersistentAlertQueue()
        lines.append(f"Alert deliveries waiting to retry: {queue.pending_count} | given up: {queue.failed_count}")
        last = latest_sighting()
        when = parse_time(last.get("timestamp")) if last else None
        lines.append(
            f"Last alert: {last.get('risk_level', '?')} at {local_time(when) if when else last.get('timestamp')}"
            if last
            else "Last alert: none"
        )
        inc = self.incident_provider() if self.incident_provider else None
        lines.append(
            f"Incident now: {inc['level']} since {_fmt_ts(inc['started_at'])}" if inc else "Incident now: none"
        )
        self._reply(chat_id, "\n".join(lines))

    def cmd_incident(self, chat_id: str) -> None:
        inc = self.incident_provider() if self.incident_provider else None
        if not inc:
            text = "No active elephant incident." if self.incident_provider else "Detection is not running here."
            self._reply(chat_id, text)
            return
        ack = f"Acknowledged by {inc['acknowledged_by']}" if inc.get("acknowledged_by") else "Not acknowledged yet"
        self._reply(
            chat_id,
            "\n".join(
                [
                    f"🐘 Incident {inc['incident_id']}",
                    f"Peak risk: {inc['level']}",
                    f"Started: {_fmt_ts(inc['started_at'])}",
                    f"Last seen: {_fmt_ts(inc['last_seen'])}",
                    f"Messages sent: {inc['messages_sent']}",
                    ack,
                ]
            ),
        )

    def cmd_last(self, chat_id: str) -> None:
        rec = latest_sighting()
        if not rec:
            self._reply(chat_id, "No alerts recorded yet.")
            return
        when = parse_time(rec.get("timestamp"))
        # "Latest alert" instead of a DELAYED note: the reader asked for an old message on purpose.
        text = "🕘 Latest alert\n\n" + render_long(rec, now=when.timestamp() if when else None)
        keyboard = alert_keyboard({**rec, "incident_id": None})  # acknowledging an old incident is meaningless
        thumb = rec.get("thumbnail_path")
        if thumb and Path(thumb).is_file():
            fields = {"chat_id": chat_id, "caption": text[:1024], "reply_markup": keyboard}
            self.api("sendPhoto", fields, "photo", thumb, "image/jpeg", timeout=30.0)
        else:
            self._reply(chat_id, text, reply_markup=keyboard)

    def cmd_clip(self, chat_id: str) -> None:
        rec = latest_sighting()
        clip = rec.get("clip_path") if rec else None
        if not clip or not Path(clip).is_file():
            self._reply(chat_id, "No clip available for the latest alert (clips are deleted past the disk limit).")
            return
        if Path(clip).stat().st_size > VIDEO_LIMIT_BYTES:
            self._reply(chat_id, f"The clip is too large for Telegram; it is on the device at {clip}.")
            return
        when = parse_time(rec.get("timestamp"))
        caption = f"🎥 {rec.get('risk_level', '')} alert, {local_time(when) if when else rec.get('timestamp')}"
        self.api("sendVideo", {"chat_id": chat_id, "caption": caption}, "video", clip, "video/mp4", timeout=120.0)

    def cmd_stats(self, chat_id: str) -> None:
        from alerts.review import load_reviews, stats, unique_alerts

        per_model = stats(unique_alerts(load_alerts()), load_reviews())
        if not per_model:
            self._reply(chat_id, "No alerts recorded yet.")
            return
        lines = ["📊 Alert reviews per model"]
        for model, c in per_model.items():
            reviewed = c["elephant"] + c["false_alarm"]
            rate = f"{100 * c['false_alarm'] / reviewed:.0f}% false" if reviewed else "no verdicts yet"
            lines.append(
                f"{model}: {sum(c.values())} alerts, {c['elephant']} real, {c['false_alarm']} false, "
                f"{c['unreviewed']} unreviewed ({rate})"
            )
        self._reply(chat_id, "\n".join(lines))


# ---------------------------------------------------------------------------- command line


def send_test_alert() -> Dict[str, Any]:
    """A clearly labelled test alert with buttons, through the normal Telegram sender."""
    from alerts.telegram import send_telegram_alert

    event = AlertEvent(
        alert_level="HIGH",
        confidence=0.9,
        camera_id=config.DEVICE_ID,
        kind="ALERT",
        message="🧪 TEST ALERT: no elephant. Checking that alerts reach this chat.",
    )
    return send_telegram_alert(event)


def list_chats() -> List[str]:
    """Chats that recently messaged the bot (from getUpdates, without consuming them)."""
    res = call_api("getUpdates", {"timeout": 0})
    seen = {}
    for u in (res.get("response") or {}).get("result", []):
        m = u.get("message") or (u.get("callback_query") or {}).get("message") or {}
        chat = m.get("chat") or {}
        if chat:
            seen[chat["id"]] = chat.get("title") or chat.get("username") or chat.get("first_name") or ""
    return [f"{cid}  {name}" for cid, name in seen.items()] or [
        res.get("error") or "No recent messages: send the bot a message first."
    ]


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description="Project Zogan Telegram bot")
    parser.add_argument("--test", action="store_true", help="send a test alert and exit")
    parser.add_argument("--chats", action="store_true", help="list chats that messaged the bot and exit")
    args = parser.parse_args(argv)

    token, chat_id = get_telegram_credentials()
    if not token:
        print("TELEGRAM_BOT_TOKEN is not set: put it in .env (see .env.example).")
        return 1
    if args.chats:
        print("\n".join(list_chats()))
        return 0
    if not chat_id:
        print("TELEGRAM_CHAT_ID is not set: run with --chats to find it, then put it in .env.")
        return 1
    if args.test:
        res = send_test_alert()
        print("Test alert sent." if res.get("success") else f"Failed: {res.get('error')}")
        return 0 if res.get("success") else 1

    print(f"Zogan bot running for chats {allowed_chat_ids()} (Ctrl+C to stop).")
    try:
        TelegramBot().run_forever()
    except KeyboardInterrupt:
        pass
    return 0


if __name__ == "__main__":
    sys.exit(main())
