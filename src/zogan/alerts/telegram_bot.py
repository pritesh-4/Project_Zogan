"""
Project Zogan Telegram bot: two-way.

Alert messages carry buttons:
  ✅ Acknowledge      someone is handling the incident; reminders stop (updates and the all-clear still come);
                      who and when is kept in logs/acks.jsonl
  🐘 Real elephant / ❌ False alarm
                      a review verdict (src/zogan/alerts/review.py), so false alarms become training data

Commands: /status /incident /last /clip /stats /help (and /start).

It long-polls Telegram (getUpdates), so the device needs no public IP or open port. Only the configured chats
(TELEGRAM_CHAT_ID plus TELEGRAM_EXTRA_CHAT_IDS) can use it; anyone else is told their chat ID and nothing else.
Run inside the pipeline (started by Pipeline.run) or alone, reading the logs:

    zogan bot            # bot without the camera (status from the logs)
    zogan bot --test     # send a test alert with buttons
    zogan bot --chats    # list chats that messaged the bot (to find a group's ID)

Only one process may poll a bot token at a time; a second gets HTTP 409 and backs off.
"""

import argparse
import json
import re
import sys
import threading
import time
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Callable, Dict, List, Optional

if hasattr(sys.stdout, "reconfigure"):
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")

from zogan import config
from zogan.alerts.history import load_alerts
from zogan.alerts.messages import is_camera_sighting, local_time, parse_time, render_long
from zogan.alerts.models import AlertEvent
from zogan.alerts.subscribers import APPROVED, PENDING, REJECTED, PhoneBook, SubscriberStore, normalize_phone
from zogan.alerts.telegram import _PHOTO_IDS, admin_chat_ids, alert_keyboard, call_api, get_telegram_credentials

# Who may do what. Anyone: learn about the bot and ask to link. Subscribers (approved): read-only views.
# Admins (TELEGRAM_CHAT_ID / TELEGRAM_EXTRA_CHAT_IDS): everything, including the alert buttons and approvals.
PUBLIC_COMMANDS = [
    ("help", "What this bot does"),
    ("subscribe", "Ask to receive elephant alerts"),
    ("id", "This chat's ID and access"),
]
SUBSCRIBER_COMMANDS = [
    ("report", "Warn everyone: /report 3 elephants near the school path"),
    ("status", "Device health, model and alert delivery"),
    ("incident", "The elephant incident happening now"),
    ("last", "Latest elephant alert, with photo"),
    ("clip", "Video clip of the latest alert"),
    ("history", "Recent alerts: /history [count]"),
    ("settings", "Alert level and snooze"),
    ("unsubscribe", "Stop receiving alerts"),
    ("id", "This chat's ID and access"),
    ("help", "What this bot does"),
]
ADMIN_COMMANDS = [c for c in SUBSCRIBER_COMMANDS if c[0] not in ("unsubscribe", "settings")] + [
    ("stats", "Reviewed alerts: real vs false alarms"),
    ("subscribers", "Linked chats and pending requests"),
    ("remove", "Unlink a chat: /remove <chat id>"),
    ("broadcast", "Message every linked chat: /broadcast <text>"),
    ("addphone", "SMS alerts to a basic phone: /addphone <number> <name>"),
    ("removephone", "Stop SMS to a number: /removephone <number>"),
    ("phones", "Numbers that get SMS alerts"),
    ("test", "Send a test alert to this chat"),
]
COMMANDS = ADMIN_COMMANDS
ROLE_COMMANDS = {
    "admin": {c for c, _ in ADMIN_COMMANDS} | {"start"},
    "subscriber": {c for c, _ in SUBSCRIBER_COMMANDS} | {"start", "subscribe"},
    None: {c for c, _ in PUBLIC_COMMANDS} | {"start"},
}
ROLE_NAMES = {"admin": "operator (full access)", "subscriber": "linked chat (receives alerts)", None: "not linked"}
SNOOZE_HOURS = (1, 8)
VERDICT_CODES = {"e": "elephant", "f": "false_alarm", "u": "unsure"}
VERDICT_LABELS = {"elephant": "🐘 real elephant", "false_alarm": "❌ false alarm", "unsure": "❔ unsure"}
VIDEO_LIMIT_BYTES = 49 * 1024 * 1024  # Bot API upload limit is 50 MB


allowed_chat_ids = admin_chat_ids  # older name


def role_of(chat_id: str) -> Optional[str]:
    """'admin', 'subscriber' (approved link request) or None."""
    if chat_id in admin_chat_ids():
        return "admin"
    if config.TELEGRAM_SUBSCRIPTIONS_ENABLED and (SubscriberStore().get(chat_id) or {}).get("status") == APPROVED:
        return "subscriber"
    return None


def _chat_name(chat: Dict[str, Any], user: Optional[Dict[str, Any]] = None) -> str:
    if chat.get("title"):
        return chat["title"]
    src = user or chat
    return " ".join(p for p in (src.get("first_name"), src.get("last_name")) if p) or src.get("username") or "?"


def _fmt_ts(ts: Optional[float]) -> str:
    return local_time(datetime.fromtimestamp(ts, timezone.utc)) if ts else "-"


def latest_sighting(log_file: Optional[str] = None) -> Optional[dict]:
    """Newest alert record the camera made (not RESOLVED, ALL_CLEAR, SYSTEM, ESCALATION or a person's REPORT)."""
    for rec in reversed(load_alerts(log_file=log_file)):
        if is_camera_sighting(rec):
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
        self.username: Optional[str] = None
        self.ready = False  # token checked, webhook cleared, menus registered
        self.last_ok: Optional[float] = None
        self.last_error: Optional[str] = None
        self._last_report: Dict[str, float] = {}  # chat -> time of its last /report
        self._stop = threading.Event()
        self._thread: Optional[threading.Thread] = None

    # ------------------------------------------------------------------ lifecycle

    def setup(self) -> Dict[str, Any]:
        """
        Checks the token (getMe), clears any webhook (it would block getUpdates for good) and registers the
        command menus: the public one for everyone, the full one in admin chats.
        """
        me = self.api("getMe", {})
        if not me.get("success"):
            return me
        self.username = ((me.get("response") or {}).get("result") or {}).get("username")
        self.api("deleteWebhook", {"drop_pending_updates": False})

        def menu(cmds):
            return [{"command": c, "description": d} for c, d in cmds]

        public = PUBLIC_COMMANDS if config.TELEGRAM_SUBSCRIPTIONS_ENABLED else [PUBLIC_COMMANDS[0]]
        res = self.api("setMyCommands", {"commands": menu(public)})
        for chat_id in admin_chat_ids():
            self.api("setMyCommands", {"commands": menu(ADMIN_COMMANDS), "scope": {"type": "chat", "chat_id": chat_id}})
        self.ready = bool(res.get("success"))
        return res

    def start(self) -> "TelegramBot":
        self._thread = threading.Thread(target=self.run_forever, name="zogan_telegram_bot", daemon=True)
        self._thread.start()
        return self

    def stop(self, timeout: float = 2.0) -> None:
        self._stop.set()
        if self._thread is not None:
            self._thread.join(timeout=timeout)  # a long poll in flight is abandoned; the thread is a daemon

    def run_forever(self, poll_timeout: int = 25) -> None:
        """Polls until stop(). Survives any error; logs when polling breaks and when it recovers, not every retry."""
        failures = 0
        while not self._stop.is_set():
            try:
                if not self.ready:
                    res = self.setup()
                    if self.ready:
                        print(f"[TELEGRAM BOT] Connected as @{self.username}.")
                if self.ready:
                    res = self.poll_once(poll_timeout)
            except Exception as e:  # a bug in a handler or the network layer must not end the bot
                res = {"success": False, "error": f"{type(e).__name__}: {e}"}
            if res.get("success"):
                if failures:
                    print(f"[TELEGRAM BOT] Polling restored after {failures} failed attempt(s).")
                failures, self.last_ok, self.last_error = 0, self.clock(), None
                continue
            failures += 1
            error = str(res.get("error"))
            if error != self.last_error:
                print(f"[TELEGRAM BOT] Telegram unreachable or refused: {error}. Retrying.")
            self.last_error = error
            if "409" in error:
                delay = 30.0  # another process polls this token
            elif "401" in error or "404" in error:
                delay = 300.0  # token revoked or wrong: fix .env; no point hammering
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
        if self.clock() - msg.get("date", 0) > config.TELEGRAM_BOT_MAX_COMMAND_AGE_SECONDS:
            return  # sent while the device was off; answering now would be confusing
        words = text.split()
        command = words[0].split("@")[0][1:].lower()
        role = role_of(chat_id)
        allowed = ROLE_COMMANDS[role]
        if not config.TELEGRAM_SUBSCRIPTIONS_ENABLED:
            allowed = allowed - {"subscribe", "unsubscribe"}
        handler = getattr(self, f"cmd_{command}", None)
        if handler is None or command not in allowed:
            if role is None:
                hint = "Send /subscribe to ask for elephant alerts." if config.TELEGRAM_SUBSCRIPTIONS_ENABLED else ""
                self._reply(chat_id, f"This chat is not linked to Project Zogan. {hint}".strip())
            else:
                self._reply(chat_id, "Unknown command. Send /help for the list.")
            return
        handler(chat_id, {"msg": msg, "args": words[1:], "role": role})

    def _handle_button(self, query: Dict[str, Any]) -> None:
        msg = query.get("message") or {}
        chat_id = str(msg.get("chat", {}).get("id"))
        user = query.get("from") or {}
        who = " ".join(p for p in (user.get("first_name"), user.get("last_name")) if p) or user.get("username") or "?"
        data = query.get("data") or ""
        role = role_of(chat_id)
        if data.startswith("set:") and role == "subscriber":
            self._apply_setting(chat_id, data[4:], query.get("id"), msg.get("message_id"))
            return
        if role != "admin":
            self.api("answerCallbackQuery", {"callback_query_id": query.get("id"), "text": "Not authorised."})
            return

        if data.startswith("sub:"):
            _, decision, target = data.split(":", 2)
            self._decide(target, decision == "a", who, query.get("id"), chat_id, msg.get("message_id"))
        elif data.startswith("ack:"):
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
            from zogan.alerts.review import mark  # lazy: pulls in the dataset tools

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

    def cmd_start(self, chat_id: str, ctx: Optional[Dict[str, Any]] = None) -> None:
        self.cmd_help(chat_id, ctx)

    def cmd_help(self, chat_id: str, ctx: Optional[Dict[str, Any]] = None) -> None:
        role = (ctx or {}).get("role", "admin")
        lines = ["🐘 Project Zogan elephant early warning", f"Camera: {config.DEVICE_ID}"]
        if config.SITE_NAME:
            lines.append(f"Site: {config.SITE_NAME}")
        if role is None:
            lines += ["", "This bot sends alerts when a camera sees an elephant near a village."]
            if config.TELEGRAM_SUBSCRIPTIONS_ENABLED:
                lines.append("Send /subscribe to ask the operator to link this chat.")
        else:
            cmds = ADMIN_COMMANDS if role == "admin" else SUBSCRIBER_COMMANDS
            lines += ["", "Commands:"] + [f"/{c} - {d}" for c, d in cmds]
        if role == "admin":
            lines += [
                "",
                "Alert buttons:",
                "✅ Acknowledge - you are handling it; reminders stop, updates and the all-clear still come",
                (
                    "🐘 Real elephant / ❌ False alarm - helps train a better detector. Mark false alarm only if no "
                    "elephant appears anywhere in the clip (/clip)."
                ),
            ]
        lines += ["", "This is a research prototype, not a certified safety system. Always follow forest staff."]
        self._reply(chat_id, "\n".join(lines))

    # ------------------------------------------------------------------ linking other chats

    def cmd_subscribe(self, chat_id: str, ctx: Optional[Dict[str, Any]] = None) -> None:
        role = (ctx or {}).get("role")
        if role == "admin":
            self._reply(chat_id, "This is an operator chat: it already receives every alert.")
            return
        msg = (ctx or {}).get("msg") or {}
        chat, user = msg.get("chat") or {}, msg.get("from") or {}
        store = SubscriberStore()
        was = (store.get(chat_id) or {}).get("status")
        if was is None and len(store.by_status(PENDING)) >= config.TELEGRAM_MAX_PENDING_REQUESTS:
            self._reply(chat_id, "Too many requests are waiting for the operator. Please try again later.")
            return
        status = store.request(chat_id, _chat_name(chat, user), user.get("username"))
        if status == APPROVED:
            if was == APPROVED:
                self._reply(chat_id, "This chat is already linked. Send /unsubscribe to stop alerts.")
            else:
                self._welcome(chat_id)
        elif status == REJECTED:
            self._reply(chat_id, "An earlier request from this chat was declined. Please contact the operator.")
        elif was == PENDING:
            self._reply(chat_id, "Your request is waiting for the operator's approval.")
        else:
            self._reply(chat_id, "Request sent. You will get a message here when the operator approves it.")
            self._notify_admins_of_request(chat_id, store.get(chat_id) or {}, chat.get("type", "private"))

    def _notify_admins_of_request(self, chat_id: str, rec: Dict[str, Any], chat_type: str) -> None:
        who = rec.get("name", "?") + (f" (@{rec['username']})" if rec.get("username") else "")
        text = (
            f"📝 Linking request\n{who}\nChat ID: {chat_id} ({chat_type})\n\n"
            f"Approve to send them elephant alerts from {config.DEVICE_ID}"
            + (f" ({config.SITE_NAME})" if config.SITE_NAME else "")
            + ". Alerts reveal where elephants are: approve only people you trust."
        )
        keyboard = {
            "inline_keyboard": [
                [
                    {"text": "✅ Approve", "callback_data": f"sub:a:{chat_id}"},
                    {"text": "❌ Reject", "callback_data": f"sub:r:{chat_id}"},
                ]
            ]
        }
        for admin in admin_chat_ids():
            self._reply(admin, text, reply_markup=keyboard)

    def _decide(self, target: str, approve: bool, who: str, query_id: Any, admin_chat: str, message_id: Any) -> None:
        rec = SubscriberStore().decide(target, approve, who)
        if rec is None:
            self.api("answerCallbackQuery", {"callback_query_id": query_id, "text": "No such request (removed?)."})
            return
        verb = "Approved" if approve else "Rejected"
        self.api("answerCallbackQuery", {"callback_query_id": query_id, "text": f"{verb}."})
        self._reply(admin_chat, f"{verb}: {rec.get('name')} ({target}) by {who}.", message_id)
        if approve:
            self._welcome(target)
        else:
            self._reply(target, "Your request to receive Project Zogan alerts was declined.")

    def _set_menu(self, chat_id: str, linked: bool) -> None:
        """Linked chats get their own '/' menu; unlinking returns them to the public one."""
        scope = {"type": "chat", "chat_id": chat_id}
        if linked:
            cmds = [{"command": c, "description": d} for c, d in SUBSCRIBER_COMMANDS]
            self.api("setMyCommands", {"commands": cmds, "scope": scope})
        else:
            self.api("deleteMyCommands", {"scope": scope})

    def _welcome(self, chat_id: str) -> None:
        self._set_menu(chat_id, True)
        place = config.DEVICE_ID + (f" ({config.SITE_NAME})" if config.SITE_NAME else "")
        self._reply(
            chat_id,
            f"✅ Linked. This chat will receive elephant alerts from {place}: the first alert, updates when the risk "
            "rises, reminders and the all-clear.\n\nSend /help for commands, /unsubscribe to stop.\n"
            "This is a research prototype, not a certified safety system. Always follow forest staff.",
        )

    def cmd_unsubscribe(self, chat_id: str, ctx: Optional[Dict[str, Any]] = None) -> None:
        SubscriberStore().remove(chat_id, reason="unsubscribed")
        self._set_menu(chat_id, False)
        self._reply(chat_id, "Unlinked. This chat will not receive alerts any more. /subscribe to ask again.")

    def cmd_subscribers(self, chat_id: str, ctx: Optional[Dict[str, Any]] = None) -> None:
        store = SubscriberStore()
        lines = ["👥 Linked chats"]
        for title, status in (("Approved", APPROVED), ("Waiting for approval", PENDING), ("Declined", REJECTED)):
            chats = store.by_status(status)
            lines.append(f"\n{title}: {len(chats)}")
            lines += [
                f"{cid}  {r.get('name')}" + (f" @{r['username']}" if r.get("username") else "")
                for cid, r in chats.items()
            ]
        lines.append("\nUnlink with /remove <chat id>.")
        self._reply(chat_id, "\n".join(lines))

    def cmd_remove(self, chat_id: str, ctx: Optional[Dict[str, Any]] = None) -> None:
        args = (ctx or {}).get("args") or []
        if not args:
            self._reply(chat_id, "Usage: /remove <chat id> (see /subscribers).")
            return
        if SubscriberStore().remove(args[0], reason=f"removed by admin chat {chat_id}"):
            self._set_menu(args[0], False)
            self._reply(chat_id, f"Unlinked {args[0]}.")
            self._reply(args[0], "This chat was unlinked from Project Zogan alerts by the operator.")
        else:
            self._reply(chat_id, f"{args[0]} is not in the list.")

    def cmd_status(self, chat_id: str, ctx: Optional[Dict[str, Any]] = None) -> None:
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
        from zogan.alerts.queue import PersistentAlertQueue

        queue = PersistentAlertQueue()
        lines.append(f"Alert deliveries waiting to retry: {queue.pending_count} | given up: {queue.failed_count}")
        if (ctx or {}).get("role", "admin") == "admin" and st:  # operators only, like the BLIND messages
            lines.append(f"Camera view: {st.get('view') or 'not monitored'}")
        if (ctx or {}).get("role", "admin") == "admin" and config.TELEGRAM_SUBSCRIPTIONS_ENABLED:
            store = SubscriberStore()
            waiting = len(store.by_status(PENDING))
            lines.append(
                f"Linked chats: {len(store.approved_ids())}"
                + (f" | waiting for approval: {waiting}" if waiting else "")
            )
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

    def cmd_incident(self, chat_id: str, ctx: Optional[Dict[str, Any]] = None) -> None:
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

    def cmd_last(self, chat_id: str, ctx: Optional[Dict[str, Any]] = None) -> None:
        rec = latest_sighting()
        if not rec:
            self._reply(chat_id, "No alerts recorded yet.")
            return
        when = parse_time(rec.get("timestamp"))
        # "Latest alert" instead of a DELAYED note: the reader asked for an old message on purpose.
        text = "🕘 Latest alert\n\n" + render_long(rec, now=when.timestamp() if when else None)
        # Buttons only for admins; acknowledging an old incident is meaningless.
        keyboard = alert_keyboard({**rec, "incident_id": None}) if (ctx or {}).get("role", "admin") == "admin" else None
        thumb = rec.get("thumbnail_path")
        if thumb and Path(thumb).is_file():
            fields = {"chat_id": chat_id, "caption": text[:1024], "reply_markup": keyboard}
            file_id = _PHOTO_IDS.get(str(thumb))  # the alert already uploaded it: no second upload
            if file_id and self.api("sendPhoto", {**fields, "photo": file_id}).get("success"):
                return
            self.api("sendPhoto", fields, "photo", thumb, "image/jpeg", timeout=30.0)
        else:
            self._reply(chat_id, text, reply_markup=keyboard)

    def cmd_clip(self, chat_id: str, ctx: Optional[Dict[str, Any]] = None) -> None:
        rec = latest_sighting()
        clip = rec.get("clip_path") if rec else None
        if rec is None or not clip or not Path(clip).is_file():
            self._reply(chat_id, "No clip available for the latest alert (clips are deleted past the disk limit).")
            return
        if Path(clip).stat().st_size > VIDEO_LIMIT_BYTES:
            self._reply(chat_id, f"The clip is too large for Telegram; it is on the device at {clip}.")
            return
        when = parse_time(rec.get("timestamp"))
        caption = f"🎥 {rec.get('risk_level', '')} alert, {local_time(when) if when else rec.get('timestamp')}"
        self.api("sendVideo", {"chat_id": chat_id, "caption": caption}, "video", clip, "video/mp4", timeout=120.0)

    def cmd_stats(self, chat_id: str, ctx: Optional[Dict[str, Any]] = None) -> None:
        from zogan.alerts.review import load_reviews, stats, unique_alerts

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

    # ------------------------------------------------------------------ everyone

    def cmd_id(self, chat_id: str, ctx: Optional[Dict[str, Any]] = None) -> None:
        role = (ctx or {}).get("role")
        self._reply(chat_id, f"Chat ID: {chat_id}\nAccess: {ROLE_NAMES[role]}")

    # ------------------------------------------------------------------ linked chats

    def cmd_history(self, chat_id: str, ctx: Optional[Dict[str, Any]] = None) -> None:
        args = (ctx or {}).get("args") or []
        n = int(args[0]) if args and args[0].isdigit() else 10
        n = max(1, min(n, 30))
        sightings = [
            r
            for r in load_alerts()
            if r.get("event_state") != "RESOLVED" and r.get("kind") not in ("ALL_CLEAR", "SYSTEM")
        ][-n:]
        if not sightings:
            self._reply(chat_id, "No alerts recorded yet.")
            return
        lines = [f"🗂 Last {len(sightings)} alert{'s' if len(sightings) > 1 else ''} (newest first)"]
        for r in reversed(sightings):
            when = parse_time(r.get("timestamp"))
            kind = f" {r['kind']}" if r.get("kind") and r["kind"] != "ALERT" else ""
            zone = f", {r['place']}" if r.get("place") else f", {r['zone']}" if r.get("zone") else ""
            lines.append(f"{local_time(when) if when else r.get('timestamp')}  {r.get('risk_level', '?')}{kind}{zone}")
        self._reply(chat_id, "\n".join(lines))

    def _settings_view(self, chat_id: str):
        rec = SubscriberStore().get(chat_id) or {}
        level = rec.get("min_level", "HIGH")
        snooze = rec.get("snooze_until", 0)
        snoozed = snooze > self.clock()
        text = "\n".join(
            [
                "⚙️ Alert settings for this chat",
                "Alerts: " + ("CRITICAL only" if level == "CRITICAL" else "HIGH and CRITICAL"),
                "Snooze: " + (f"on until {_fmt_ts(snooze)}" if snoozed else "off"),
                "",
                "CRITICAL alerts always come through, even when snoozed.",
            ]
        )
        keyboard = {
            "inline_keyboard": [
                [
                    {
                        "text": ("• " if level != "CRITICAL" else "") + "HIGH + CRITICAL",
                        "callback_data": "set:lvl:HIGH",
                    },
                    {
                        "text": ("• " if level == "CRITICAL" else "") + "CRITICAL only",
                        "callback_data": "set:lvl:CRITICAL",
                    },
                ],
                [{"text": f"😴 Snooze {h} h", "callback_data": f"set:snz:{h}"} for h in SNOOZE_HOURS]
                + ([{"text": "🔔 Resume", "callback_data": "set:snz:0"}] if snoozed else []),
            ]
        }
        return text, keyboard

    def cmd_settings(self, chat_id: str, ctx: Optional[Dict[str, Any]] = None) -> None:
        text, keyboard = self._settings_view(chat_id)
        self._reply(chat_id, text, reply_markup=keyboard)

    def _apply_setting(self, chat_id: str, data: str, query_id: Any, message_id: Any) -> None:
        what, _, value = data.partition(":")
        store = SubscriberStore()
        if what == "lvl" and value in ("HIGH", "CRITICAL"):
            store.set_prefs(chat_id, min_level=value)
            note = "Level saved."
        elif what == "snz" and value.isdigit() and (int(value) in SNOOZE_HOURS or value == "0"):
            hours = int(value)
            store.set_prefs(chat_id, snooze_until=self.clock() + hours * 3600 if hours else 0)
            note = f"Snoozed for {hours} h." if hours else "Alerts resumed."
        else:
            return
        self.api("answerCallbackQuery", {"callback_query_id": query_id, "text": note})
        text, keyboard = self._settings_view(chat_id)
        self.api(
            "editMessageText", {"chat_id": chat_id, "message_id": message_id, "text": text, "reply_markup": keyboard}
        )

    # ------------------------------------------------------------------ operators

    def cmd_broadcast(self, chat_id: str, ctx: Optional[Dict[str, Any]] = None) -> None:
        msg = ((ctx or {}).get("msg") or {}).get("text", "")
        body = msg.split(maxsplit=1)[1].strip() if len(msg.split(maxsplit=1)) > 1 else ""
        if not body:
            self._reply(chat_id, "Usage: /broadcast <message to every linked chat>")
            return
        targets = SubscriberStore().approved_ids()
        text = f"📢 Message from the Zogan operator ({config.DEVICE_ID}):\n\n{body}"
        sent = sum(1 for t in targets if self._reply(t, text).get("success"))
        self._reply(chat_id, f"Broadcast delivered to {sent} of {len(targets)} linked chats.")

    def cmd_report(self, chat_id: str, ctx: Optional[Dict[str, Any]] = None) -> None:
        """
        A person saw an elephant: warn every linked chat (ALERT_ROUTES['REPORT']), marked as reported by a person.
        shortcut: text only; Telegram location pins and reports by SMS or missed call come when the field asks.
        """
        msg = (ctx or {}).get("msg") or {}
        parts = (msg.get("text") or "").split(maxsplit=1)
        body = parts[1].strip()[:300] if len(parts) > 1 else ""
        if not body:
            self._reply(chat_id, "Say what you saw and where: /report 3 elephants near the school path")
            return
        now = self.clock()
        wait = self._last_report.get(chat_id, -1e18) + config.REPORT_MIN_INTERVAL_SECONDS - now
        if wait > 0:
            self._reply(chat_id, f"You reported a few minutes ago. You can send another in {int(-(-wait // 60))} min.")
            return
        self._last_report[chat_id] = now
        user = msg.get("from") or {}
        who = " ".join(p for p in (user.get("first_name"), user.get("last_name")) if p) or user.get("username") or "?"
        event = AlertEvent(
            alert_level="HIGH",
            camera_id=config.DEVICE_ID,
            kind="REPORT",
            message=f"{body}\n\nReported by {who} at {_fmt_ts(now)}. Seen by a person, not the camera.",
        )
        from zogan.alerts.dispatcher import dispatch_alert  # lazy: the dispatcher pulls in every channel

        dispatch_alert(event, async_delivery=True)
        linked = len(SubscriberStore().approved_ids())
        self._reply(chat_id, f"Thank you. Your report is going to the operators and {linked} linked chats.")

    def cmd_addphone(self, chat_id: str, ctx: Optional[Dict[str, Any]] = None) -> None:
        args = (ctx or {}).get("args") or []
        n = next((i for i, a in enumerate(args) if not re.fullmatch(r"[+\d\-().]+", a)), len(args))
        number = normalize_phone("".join(args[:n]))  # "98765 43210 Ravi": the digit groups, then the name
        if number is None:
            self._reply(chat_id, "Usage: /addphone <number> <name>, e.g. /addphone 98765 43210 Ravi")
            return
        name = " ".join(args[n:]) or "-"
        new = PhoneBook().add(number, name, by=str(chat_id))
        hint = "" if config.SMS_GATEWAY_URL or config.EXOTEL_SMS_FROM else " SMS is not set up yet (docs/ALERTING.md)."
        self._reply(chat_id, f"{'Added' if new else 'Updated'} {number} ({name}) for SMS alerts.{hint}")

    def cmd_removephone(self, chat_id: str, ctx: Optional[Dict[str, Any]] = None) -> None:
        args = (ctx or {}).get("args") or []
        number = normalize_phone("".join(args)) if args else None
        if number and PhoneBook().remove(number):
            self._reply(chat_id, f"Removed {number}. It gets no more SMS alerts.")
        else:
            self._reply(chat_id, "Not in the list. See /phones.")

    def cmd_phones(self, chat_id: str, ctx: Optional[Dict[str, Any]] = None) -> None:
        phones = PhoneBook().numbers()
        lines = [f"📱 SMS alerts: {len(phones)} number(s) added here"] + [
            f"{n}  {r.get('name')}" for n, r in phones.items()
        ]
        if config.ALERT_SMS_RECIPIENTS:
            lines.append(f"Plus {len(config.ALERT_SMS_RECIPIENTS)} in the device config (ALERT_SMS_RECIPIENTS).")
        self._reply(chat_id, "\n".join(lines))

    def cmd_test(self, chat_id: str, ctx: Optional[Dict[str, Any]] = None) -> None:
        from zogan.alerts.telegram import send_telegram_alert

        res = send_telegram_alert(_test_event(), chat_id=chat_id)
        if not res.get("success"):
            self._reply(chat_id, f"Test alert failed: {res.get('error')}")


def _test_event() -> AlertEvent:
    return AlertEvent(
        alert_level="HIGH",
        confidence=0.9,
        camera_id=config.DEVICE_ID,
        kind="ALERT",
        incident_id="zogan-test",
        message="🧪 TEST ALERT: no elephant. Checking that alerts reach this chat.",
    )


# ---------------------------------------------------------------------------- command line


def send_test_alert() -> Dict[str, Any]:
    """A clearly labelled test alert with buttons, through the normal Telegram sender."""
    from zogan.alerts.telegram import send_telegram_alert

    return send_telegram_alert(_test_event())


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

    print(
        f"Zogan bot running; operator chats: {len(admin_chat_ids())}, linked chats: "
        f"{len(SubscriberStore().approved_ids())} (Ctrl+C to stop)."
    )
    try:
        TelegramBot().run_forever()
    except KeyboardInterrupt:
        pass  # Ctrl+C is the normal way to stop the bot
    return 0


if __name__ == "__main__":
    sys.exit(main())
