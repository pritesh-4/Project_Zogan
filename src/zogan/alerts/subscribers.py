"""
People and groups who receive alerts from the Zogan Telegram bot, beyond the operator's own chats.

Anyone can ask (/subscribe); an admin approves or rejects (unless TELEGRAM_SUBSCRIBE_APPROVAL is False). Alerts reveal
where elephants are, so approval is the default. Stored as JSON in TELEGRAM_SUBSCRIBERS_FILE (git-ignored with
logs/), written durably and re-read on every call, so a standalone bot and the pipeline see the same list.
Chat IDs and names are personal data: they stay on the device.

PhoneBook holds SMS numbers that operators add from the bot (/addphone), for villagers with basic phones. Same
storage rules, in SMS_RECIPIENTS_FILE.
"""

import json
import re
import threading
import time
from datetime import datetime, timezone
from pathlib import Path
from typing import Dict, List, Optional

from zogan import config
from zogan.alerts.queue import write_durably

PENDING, APPROVED, REJECTED = "pending", "approved", "rejected"
LEVEL_PRIORITY = {"LOW": 1, "MEDIUM": 2, "HIGH": 3, "CRITICAL": 4}
_LOCK = threading.Lock()


def _now() -> str:
    return datetime.now(timezone.utc).isoformat()


def _read(path: Path, key: str) -> Dict[str, dict]:
    """
    The stored records. A damaged file is moved aside, so the next write cannot wipe out what it still holds; one that
    exists but cannot be read right now raises OSError.
    """
    try:
        records = json.loads(path.read_text(encoding="utf-8"))[key]
        if not isinstance(records, dict):
            raise ValueError(f"'{key}' is not a list of records")
        return records
    except FileNotFoundError:
        return {}
    except (ValueError, TypeError, KeyError) as e:
        kept = path.with_name(f"{path.name}.corrupt-{time.time_ns()}")
        path.replace(kept)
        print(
            f"[CONTACTS ERROR] {path} is damaged ({e}): these people get NO alerts until it is repaired. Kept: {kept}"
        )
        return {}


def _write(path: Path, key: str, records: Dict[str, dict]) -> None:
    write_durably(path, json.dumps({key: records}, ensure_ascii=False, indent=1))


class SubscriberStore:
    def __init__(self, path: Optional[str] = None):
        self.path = Path(path or config.TELEGRAM_SUBSCRIBERS_FILE)

    def _load(self) -> Dict[str, dict]:
        return _read(self.path, "chats")

    def _save(self, chats: Dict[str, dict]) -> None:
        _write(self.path, "chats", chats)

    def get(self, chat_id) -> Optional[dict]:
        return self._load().get(str(chat_id))

    def request(self, chat_id, name: str, username: Optional[str] = None) -> str:
        """Records a linking request. Returns the chat's status afterwards: pending, approved or rejected."""
        with _LOCK:
            chats = self._load()
            rec = chats.get(str(chat_id))
            if rec and rec["status"] in (APPROVED, PENDING, REJECTED):
                return rec["status"]
            status = PENDING if config.TELEGRAM_SUBSCRIBE_APPROVAL else APPROVED
            chats[str(chat_id)] = {"name": name, "username": username, "status": status, "requested_at": _now()}
            self._save(chats)
            return status

    def decide(self, chat_id, approve: bool, by: str) -> Optional[dict]:
        """Approves or rejects a request; None if the chat never asked."""
        with _LOCK:
            chats = self._load()
            rec = chats.get(str(chat_id))
            if rec is None:
                return None
            rec.update(status=APPROVED if approve else REJECTED, decided_by=by, decided_at=_now())
            self._save(chats)
            return rec

    def remove(self, chat_id, reason: str = "") -> bool:
        with _LOCK:
            chats = self._load()
            rec = chats.pop(str(chat_id), None)
            if rec is not None:
                self._save(chats)
                print(f"[SUBSCRIBERS] Removed {rec.get('name')} ({chat_id}){': ' + reason if reason else ''}")
            return rec is not None

    def by_status(self, status: str) -> Dict[str, dict]:
        return {cid: rec for cid, rec in self._load().items() if rec["status"] == status}

    def approved_ids(self) -> List[str]:
        return list(self.by_status(APPROVED))

    def set_prefs(self, chat_id, **prefs) -> Optional[dict]:
        """Per-chat preferences: min_level ('HIGH' or 'CRITICAL'), snooze_until (unix time, 0 = off)."""
        with _LOCK:
            chats = self._load()
            rec = chats.get(str(chat_id))
            if rec is None:
                return None
            rec.update(prefs)
            self._save(chats)
            return rec

    def recipients_for(self, level: Optional[str], now: Optional[float] = None) -> List[str]:
        """
        Approved chats that want this message. CRITICAL always gets through, even when snoozed or filtered: a
        preference must never hide the most dangerous situation. An ALL_CLEAR carries the incident's peak level,
        so it reaches exactly those who were told about the incident.
        """
        now = time.time() if now is None else now
        prio = LEVEL_PRIORITY.get((level or "HIGH").upper(), 3)
        out = []
        for cid, rec in self.by_status(APPROVED).items():
            if prio < LEVEL_PRIORITY["CRITICAL"]:
                if prio < LEVEL_PRIORITY.get(rec.get("min_level", "HIGH"), 3):
                    continue
                if rec.get("snooze_until", 0) > now:
                    continue
            out.append(cid)
        return out


def normalize_phone(text: str) -> Optional[str]:
    """'+91 98765-43210', '09876543210' or '9876543210' -> '+919876543210'; None if it is not a phone number."""
    digits = re.sub(r"[\s\-().]", "", text or "")
    if re.fullmatch(r"\+\d{8,15}", digits):
        return digits
    if re.fullmatch(r"0?[6-9]\d{9}", digits):  # Indian mobile without country code
        return "+91" + digits[-10:]
    if re.fullmatch(r"91[6-9]\d{9}", digits):
        return "+" + digits
    return None


class PhoneBook:
    def __init__(self, path: Optional[str] = None):
        self.path = Path(path or config.SMS_RECIPIENTS_FILE)

    def numbers(self) -> Dict[str, dict]:
        return _read(self.path, "phones")

    def add(self, number: str, name: str, by: str) -> bool:
        """False if the number was already there (its name is updated)."""
        with _LOCK:
            phones = self.numbers()
            new = number not in phones
            phones[number] = {"name": name, "added_by": by, "added_at": _now()}
            _write(self.path, "phones", phones)
            return new

    def remove(self, number: str) -> bool:
        with _LOCK:
            phones = self.numbers()
            if phones.pop(number, None) is None:
                return False
            _write(self.path, "phones", phones)
            return True
