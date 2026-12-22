"""
=============================================================================
🐘 PROJECT ZOGAN — PERSISTENT ALERT DELIVERY QUEUE
=============================================================================

File-backed queue of remote deliveries that have not succeeded yet:
  - one item per delivery: (notification, channel, recipient), see alerts.models.delivery_key,
    so an incident's ALERT and its UPDATE, or Telegram and SMS, retry independently
  - survives restarts (logs/delivery_queue.jsonl, atomic rewrite)
  - capped exponential backoff, bounded by age rather than attempt count: a rural link can be
    down for an hour and the alert still matters (ALERT_MAX_DELIVERY_AGE_SECONDS)
  - permanent errors (bad token, unknown chat) fail at once; rate limits honour retry_after
  - bounded size: finished items are pruned first, then the oldest of the lowest level
=============================================================================
"""

import json
import os
import tempfile
import threading
import time
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Dict, List, Optional, Union

from zogan import config
from zogan.alerts.models import (
    DELIVERY_FAILED,
    DELIVERY_PENDING,
    DELIVERY_RETRYING,
    DELIVERY_SENT,
    AlertEvent,
    delivery_key,
)

LEVEL_PRIORITY = {"LOW": 1, "MEDIUM": 2, "HIGH": 3, "CRITICAL": 4}
ACTIVE = (DELIVERY_PENDING, DELIVERY_RETRYING)


def _utc(ts: float) -> str:
    return time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime(ts))


@dataclass
class QueueItem:
    """One remote delivery awaiting success."""

    event: AlertEvent
    enqueued_at: float
    attempts: int
    last_attempt_time: Optional[float]
    next_retry_time: float
    status: str
    error: Optional[str] = None
    channel: str = "telegram"
    recipient: Optional[str] = None
    this_run: bool = False  # queued since this program started; not saved

    @property
    def key(self) -> str:
        return delivery_key(self.event, self.channel, self.recipient)

    def to_dict(self) -> Dict[str, Any]:
        return {
            "event": self.event.to_dict(exclude_none=True),
            "enqueued_at": self.enqueued_at,
            "attempts": self.attempts,
            "last_attempt_time": self.last_attempt_time,
            "next_retry_time": self.next_retry_time,
            "status": self.status,
            "error": self.error,
            "channel": self.channel,
            "recipient": self.recipient,
        }

    @classmethod
    def from_dict(cls, data: Dict[str, Any]) -> "QueueItem":
        return cls(
            event=AlertEvent.from_dict(data.get("event", {})),
            enqueued_at=data.get("enqueued_at", time.time()),
            attempts=data.get("attempts", 1),
            last_attempt_time=data.get("last_attempt_time"),
            next_retry_time=data.get("next_retry_time", 0.0),
            status=data.get("status", DELIVERY_PENDING),
            error=data.get("error"),
            channel=data.get("channel") or "telegram",  # queue files from before channels were Telegram-only
            recipient=data.get("recipient"),
        )


def fsync_dir(path: Path) -> None:
    """Makes a rename in this folder survive a power cut (POSIX; Windows cannot open a folder for this)."""
    if os.name != "posix":
        return
    fd = os.open(str(path), os.O_RDONLY)
    try:
        os.fsync(fd)
    finally:
        os.close(fd)


def write_durably(path: Path, text: str) -> None:
    """Replaces `path` in one step that survives a power cut: unique temp file, fsync, rename. Raises OSError."""
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp = tempfile.mkstemp(prefix=path.name + ".", dir=path.parent)
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as f:
            f.write(text)
            f.flush()
            os.fsync(f.fileno())
        os.replace(tmp, path)
    except BaseException:
        try:
            os.unlink(tmp)
        except OSError:
            pass  # the temp file is gone already; the write error is what matters
        raise
    fsync_dir(path.parent)


class PersistentAlertQueue:
    """
    File-backed queue of pending remote deliveries, safe across outages, restarts and power cuts.

    Every change rewrites the file through a unique temp file, fsync and an atomic rename, so the file on disk is
    always one complete version. A save that fails keeps the deliveries in memory (still retried while the program
    runs) and is reported: `persisted` turns False and `last_save_error` says why. Unreadable lines are moved to
    `<file>.corrupt`, never silently dropped. One process writes the queue: the `zogan run` that owns the camera.
    """

    def __init__(
        self,
        queue_file: Optional[Union[str, Path]] = None,
        max_size: Optional[int] = None,
        retry_limit: Optional[int] = None,
        base_delay_seconds: Optional[float] = None,
        backoff_factor: Optional[float] = None,
        max_delay_seconds: Optional[float] = None,
        max_age_seconds: Optional[float] = None,
    ):
        self.queue_file = Path(queue_file if queue_file is not None else config.ALERT_QUEUE_FILE)
        self.max_size = max_size if max_size is not None else config.ALERT_QUEUE_MAX_SIZE
        self.retry_limit = retry_limit if retry_limit is not None else config.ALERT_RETRY_LIMIT
        self.base_delay = (
            base_delay_seconds if base_delay_seconds is not None else config.ALERT_RETRY_BASE_DELAY_SECONDS
        )
        self.backoff_factor = backoff_factor if backoff_factor is not None else config.ALERT_RETRY_BACKOFF_FACTOR
        self.max_delay = max_delay_seconds if max_delay_seconds is not None else config.ALERT_RETRY_MAX_DELAY_SECONDS
        self.max_age = max_age_seconds if max_age_seconds is not None else config.ALERT_MAX_DELIVERY_AGE_SECONDS

        self._lock = threading.RLock()
        self._items: Dict[str, QueueItem] = {}
        self.last_save_error: Optional[str] = None
        self.corrupt_lines = 0
        self._load()

    @property
    def persisted(self) -> bool:
        """False while the last save failed: queued deliveries would not survive a restart."""
        return self.last_save_error is None

    # ------------------------------------------------------------------ persistence

    def _load(self) -> None:
        with self._lock:
            self._items.clear()
            if not self.queue_file.exists():
                return
            bad: List[str] = []
            try:
                with open(self.queue_file, "r", encoding="utf-8") as f:
                    for line in f:
                        if not line.strip():
                            continue
                        try:
                            item = QueueItem.from_dict(json.loads(line))
                            self._items[item.key] = item
                        except Exception:
                            bad.append(line.rstrip("\n"))  # a torn line must not block the rest
            except Exception as e:
                print(f"[QUEUE WARNING] Failed to load offline queue from {self.queue_file}: {e}")
            if bad:
                self.corrupt_lines = len(bad)
                quarantine = self.queue_file.with_name(self.queue_file.name + ".corrupt")
                try:
                    with open(quarantine, "a", encoding="utf-8") as f:
                        f.write("\n".join(bad) + "\n")
                    print(f"[QUEUE WARNING] {len(bad)} unreadable queue line(s) moved to {quarantine}")
                except OSError as e:
                    print(f"[QUEUE WARNING] {len(bad)} unreadable queue line(s) skipped; could not keep them: {e}")

    def _save(self) -> bool:
        """Writes the whole queue durably. Returns False (and sets last_save_error) when it could not."""
        with self._lock:
            try:
                lines = [json.dumps(item.to_dict(), ensure_ascii=False) + "\n" for item in self._items.values()]
                write_durably(self.queue_file, "".join(lines))
            except Exception as e:
                if self.last_save_error is None:
                    print(f"[QUEUE ERROR] Failed to save offline queue to {self.queue_file}: {e}")
                self.last_save_error = f"{type(e).__name__}: {e}"
                return False
            if self.last_save_error is not None:
                print(f"[QUEUE] Offline queue saved again to {self.queue_file}")
            self.last_save_error = None
            return True

    # ------------------------------------------------------------------ writes

    def enqueue(
        self,
        event: AlertEvent,
        error: Optional[str] = None,
        now: Optional[float] = None,
        channel: str = "telegram",
        recipient: Optional[str] = None,
        retry_after: Optional[float] = None,
    ) -> QueueItem:
        """Adds a delivery for retry. The same delivery enqueued twice stays one item."""
        current_time = time.time() if now is None else now
        with self._lock:
            key = delivery_key(event, channel, recipient)
            existing = self._items.get(key)
            if existing and existing.status in ACTIVE:
                existing.error = error or existing.error
                existing.last_attempt_time = current_time
                self._save()
                return existing

            item = QueueItem(
                event=event,
                enqueued_at=current_time,
                attempts=max(1, event.delivery_attempts or 1),
                last_attempt_time=current_time,
                next_retry_time=current_time + max(self.base_delay, retry_after or 0.0),
                status=DELIVERY_PENDING,
                error=error,
                channel=channel,
                recipient=recipient,
                this_run=True,
            )
            event.delivery_status = item.status
            event.delivery_attempts = item.attempts
            event.last_delivery_attempt = _utc(current_time)
            event.delivery_error = error

            if len(self._items) >= self.max_size and not self._prune_excess(item):
                print(f"[QUEUE WARNING] Queue full ({self.max_size}) of higher-level alerts: not queuing {key}")
                item.status = event.delivery_status = DELIVERY_FAILED
                item.error = "queue full of higher-level alerts"
                return item
            self._items[key] = item
            self._save()
            return item

    def _prune_excess(self, incoming: QueueItem) -> bool:
        """
        Frees one slot for `incoming`: finished items first, then the oldest undelivered item of the lowest level,
        but never one of a higher level than `incoming`. False when no slot may be freed.
        """
        with self._lock:
            for k in [k for k, it in self._items.items() if it.status not in ACTIVE]:
                del self._items[k]
                if len(self._items) < self.max_size:
                    return True

            def level(it: QueueItem) -> int:
                return LEVEL_PRIORITY.get(it.event.alert_level or "", 0)

            overflow = len(self._items) - self.max_size + 1
            victims = sorted(self._items.items(), key=lambda kv: (level(kv[1]), kv[1].enqueued_at))[:overflow]
            if any(level(it) > level(incoming) for _, it in victims):
                return False
            for k, it in victims:
                print(f"[QUEUE WARNING] Queue full ({self.max_size}): dropping undelivered {it.channel} alert {k}")
                del self._items[k]
            return True

    def mark_sent(self, key: str, now: Optional[float] = None) -> None:
        current_time = time.time() if now is None else now
        with self._lock:
            item = self._items.get(key)
            if item:
                item.status = DELIVERY_SENT
                item.last_attempt_time = current_time
                item.error = None
                item.event.delivery_status = DELIVERY_SENT
                item.event.delivery_error = None
                self._save()

    def mark_attempt_failed(
        self,
        key: str,
        error: str,
        now: Optional[float] = None,
        permanent: bool = False,
        retry_after: Optional[float] = None,
    ) -> None:
        """Records a failed attempt; schedules the next one, or gives up (permanent error, attempt limit, age)."""
        current_time = time.time() if now is None else now
        with self._lock:
            item = self._items.get(key)
            if not item:
                return
            item.attempts += 1
            item.last_attempt_time = current_time
            item.error = error
            item.event.delivery_attempts = item.attempts
            item.event.delivery_error = error
            item.event.last_delivery_attempt = _utc(current_time)

            too_many = self.retry_limit > 0 and item.attempts >= self.retry_limit
            too_old = self.max_age > 0 and current_time - item.enqueued_at >= self.max_age
            if permanent or too_many or too_old:
                item.status = DELIVERY_FAILED
                why = "permanent error" if permanent else ("attempt limit" if too_many else "too old")
                print(f"[QUEUE] Giving up on {item.channel} delivery {key} ({why}): {error}")
            else:
                item.status = DELIVERY_RETRYING
                item.next_retry_time = current_time + max(
                    self.calculate_delay(item.attempts), float(retry_after or 0.0)
                )
            item.event.delivery_status = item.status
            self._save()

    def expire(self, now: float) -> int:
        """Gives up on deliveries older than max_age, whatever their channel: old alerts must not arrive as news."""
        if self.max_age <= 0:
            return 0
        with self._lock:
            old = [it for it in self._items.values() if it.status in ACTIVE and now - it.enqueued_at >= self.max_age]
            for item in old:
                item.status = item.event.delivery_status = DELIVERY_FAILED
                print(f"[QUEUE] Giving up on {item.channel} delivery {item.key} (too old): {item.error or 'not sent'}")
            if old:
                self._save()
            return len(old)

    def shift_clock(self, seconds: float) -> None:
        """
        The device clock was corrected by `seconds`. Alerts queued in this run move with it, so a fresh one neither
        expires nor stalls. The age of one from an earlier run is unknown: it is judged by the corrected clock.
        """
        with self._lock:
            for item in self._items.values():
                item.next_retry_time += seconds
                if item.this_run:
                    item.enqueued_at += seconds
            if self._items:
                self._save()

    def purge_completed(self) -> int:
        """Removes SENT items and compacts the file."""
        with self._lock:
            done = [k for k, it in self._items.items() if it.status == DELIVERY_SENT]
            for k in done:
                del self._items[k]
            if done:
                self._save()
            return len(done)

    def clear(self) -> None:
        with self._lock:
            self._items.clear()
            self._save()

    # ------------------------------------------------------------------ reads

    def calculate_delay(self, attempts: int) -> float:
        return min(self.max_delay, self.base_delay * (self.backoff_factor ** max(0, attempts - 1)))

    def calculate_next_retry(self, attempts: int, now: Optional[float] = None) -> float:
        return (time.time() if now is None else now) + self.calculate_delay(attempts)

    def get(self, key: str) -> Optional[QueueItem]:
        with self._lock:
            return self._items.get(key)

    @property
    def items(self) -> Dict[str, QueueItem]:
        with self._lock:
            return dict(self._items)

    def get_pending(self) -> List[QueueItem]:
        with self._lock:
            return [it for it in self._items.values() if it.status in ACTIVE]

    def get_ready_for_retry(self, now: Optional[float] = None) -> List[QueueItem]:
        current_time = time.time() if now is None else now
        with self._lock:
            ready = [it for it in self._items.values() if it.status in ACTIVE and it.next_retry_time <= current_time]
        # Most severe first, then oldest: when the link returns, CRITICAL goes out before LOW.
        return sorted(ready, key=lambda it: (-LEVEL_PRIORITY.get(it.event.alert_level or "", 0), it.enqueued_at))

    @property
    def pending_count(self) -> int:
        with self._lock:
            return sum(1 for it in self._items.values() if it.status in ACTIVE)

    @property
    def failed_count(self) -> int:
        with self._lock:
            return sum(1 for it in self._items.values() if it.status == DELIVERY_FAILED)

    @property
    def sent_count(self) -> int:
        with self._lock:
            return sum(1 for it in self._items.values() if it.status == DELIVERY_SENT)

    @property
    def total_count(self) -> int:
        with self._lock:
            return len(self._items)
