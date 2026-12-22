"""
=============================================================================
🐘 PROJECT ZOGAN — UNIFIED ALERT DISPATCHER (PHASE 6 & PHASE 9)
=============================================================================

This module provides the single unified entry point for confirmed alert events:
  dispatch_alert(event)

Architectural Flow:
  Detection
      ↓
  Risk Engine
      ↓
  Alert Event
      ↓
  [1] LOCAL PERSISTENCE FIRST (logs/alerts.jsonl)
      ↓
  [2] REMOTE TELEGRAM NOTIFICATION (if configured & priority >= threshold)
      ↓
  [3] OFFLINE QUEUE (logs/delivery_queue.jsonl if delivery fails)
      ↓
  [4] RETRY WITH BOUNDED EXPONENTIAL BACKOFF

Reliability Guarantees:
  1. Local storage is strictly FIRST — remote network availability never
     dictates local incident persistence.
  2. Non-blocking delivery timeout ensures camera capture never stalls.
  3. Failed notifications are enqueued persistently for bounded retries.
  4. Stable event IDs guarantee deduplication across retries and restarts.
  5. Never crashes the video detection pipeline on any network/HTTP error.
=============================================================================
"""

import atexit
import sys
import time
import threading
from concurrent.futures import Future, ThreadPoolExecutor
from concurrent.futures import wait as wait_futures
from pathlib import Path
from typing import Any, Callable, Dict, List, Optional, Set, Union

from zogan import config
from zogan.alerts.channels import CHANNELS, http_request, validate_routes
from zogan.alerts.event_logger import log_alert
from zogan.alerts.messages import KIND_ALL_CLEAR, KIND_ESCALATION, KIND_REPORT, KIND_SYSTEM
from zogan.alerts.models import (
    DELIVERY_FAILED,
    DELIVERY_NOT_CONFIGURED,
    DELIVERY_PENDING,
    DELIVERY_SENT,
    DELIVERY_SKIPPED,
    AlertEvent,
)
from zogan.alerts.queue import PersistentAlertQueue
from zogan.alerts.subscribers import SubscriberStore
from zogan.alerts.telegram import admin_chat_ids, is_telegram_configured, send_telegram_alert

# Numeric priority mapping for alert levels
LEVEL_PRIORITY: Dict[str, int] = {
    "LOW": 1,
    "MEDIUM": 2,
    "HIGH": 3,
    "CRITICAL": 4,
}

DEFAULT_MIN_TELEGRAM_LEVEL: str = "HIGH"

# Global persistent queue singleton
_GLOBAL_QUEUE: Optional[PersistentAlertQueue] = None

# Thread pool for non-blocking asynchronous alert delivery
_DISPATCH_EXECUTOR: Optional[ThreadPoolExecutor] = None
_IN_FLIGHT: Set[Future] = set()  # first-attempt sends not finished yet, flushed on shutdown


def _get_dispatch_executor() -> ThreadPoolExecutor:
    """Returns thread pool executor for background remote dispatching."""
    global _DISPATCH_EXECUTOR
    if _DISPATCH_EXECUTOR is None:
        _DISPATCH_EXECUTOR = ThreadPoolExecutor(max_workers=2, thread_name_prefix="zogan_alert_worker")
    return _DISPATCH_EXECUTOR


def _shutdown_dispatch_executor() -> None:
    """Cleans up the dispatch executor upon process exit."""
    global _DISPATCH_EXECUTOR
    if _DISPATCH_EXECUTOR is not None:
        _DISPATCH_EXECUTOR.shutdown(wait=False)
        _DISPATCH_EXECUTOR = None


atexit.register(_shutdown_dispatch_executor)


def get_alert_queue() -> PersistentAlertQueue:
    """Returns the shared persistent alert delivery queue."""
    global _GLOBAL_QUEUE
    if _GLOBAL_QUEUE is None:
        _GLOBAL_QUEUE = PersistentAlertQueue()
    return _GLOBAL_QUEUE


def set_alert_queue(queue: Optional[PersistentAlertQueue]) -> None:
    """Sets or resets the shared persistent alert delivery queue (useful for testing)."""
    global _GLOBAL_QUEUE
    _GLOBAL_QUEUE = queue


def route_for(event: AlertEvent) -> List[str]:
    """Channels for this message (config.ALERT_ROUTES): by kind for ALL_CLEAR / SYSTEM / ESCALATION / REPORT, else by level."""
    if config.SHADOW_MODE and event.kind == KIND_SYSTEM:
        return ["telegram"]  # operator chat only: a pilot's ntfy topic may already reach villagers
    level = (event.alert_level or "HIGH").upper()
    key = event.kind if event.kind in (KIND_ALL_CLEAR, KIND_SYSTEM, KIND_ESCALATION, KIND_REPORT) else level
    return list(config.ALERT_ROUTES.get(key, ["telegram"]))


def _configured(channel: str) -> bool:
    if channel == "telegram":
        return is_telegram_configured()
    return CHANNELS[channel].is_configured()


def _recipients(channel: str, event: AlertEvent) -> List[Optional[str]]:
    if channel != "telegram":
        return CHANNELS[channel].recipients(event)
    # None is the operator's chat; approved subscribers (src/zogan/alerts/subscribers.py) follow, except for device messages.
    # SYSTEM is device maintenance; ESCALATION asks operators to acknowledge. Neither goes to subscribers.
    if not config.TELEGRAM_SUBSCRIPTIONS_ENABLED or event.kind in (KIND_SYSTEM, KIND_ESCALATION):
        return [None]
    try:
        admins = set(admin_chat_ids())
        wanted = SubscriberStore().recipients_for(event.alert_level)
        return [None] + [c for c in wanted if c not in admins]
    except Exception as e:
        print(f"[ALERT DISPATCHER] Subscriber list unreadable, operator chat only: {e}")
        return [None]


def _send(channel: str, event: AlertEvent, recipient: Optional[str], timeout: float) -> Dict[str, Any]:
    if channel == "telegram":
        if recipient is None:
            return send_telegram_alert(event, timeout=timeout)
        res = send_telegram_alert(event, chat_id=recipient, timeout=timeout, buttons=False)
        # Telegram answers 403 Forbidden when the person blocked the bot or the bot left the group.
        if not res.get("success") and res.get("http_code") == 403:
            try:
                SubscriberStore().remove(recipient, reason="blocked the bot or left the group")
            except Exception as e:  # the send result still says why it failed; unlinking can wait
                print(f"[ALERT DISPATCHER] Could not unlink blocked chat {recipient}: {e}")
        return res
    return CHANNELS[channel].send(event, recipient, timeout)


def _execute_remote_attempt(
    alert_obj: AlertEvent,
    result: Dict[str, Any],
    active_queue: PersistentAlertQueue,
    effective_timeout: float,
    event_level: str,
    min_telegram_level: str,
    verbose: bool,
    callback: Optional[Callable[[Dict[str, Any]], None]] = None,
) -> Dict[str, Any]:
    """Sends to every routed channel (and recipient); failures go to the persistent queue for retry."""
    outcomes = []  # SENT / PENDING / FAILED per delivery
    last_error: Optional[str] = None  # any channel's latest failure, for alert_obj.delivery_error
    channels: Dict[str, str] = {}
    route = route_for(alert_obj)
    if "telegram" not in route:
        result["telegram_status"] = "not_routed"

    for channel in route:
        try:
            ready = _configured(channel)
        except Exception:
            ready = False
        if channel == "telegram":
            result["telegram_configured"] = ready
        if not ready:
            channels[channel] = "not_configured"
            if channel == "telegram":
                result["telegram_status"] = "disabled"
            continue

        try:
            recipients = _recipients(channel, alert_obj)
        except Exception as e:  # a broken plugin channel must not stop the ones routed after it
            channels[channel] = "failed"
            last_error = f"{channel}: {e}"
            outcomes.append(DELIVERY_FAILED)
            continue

        for recipient in recipients:
            label = channel if recipient is None else f"{channel}:{recipient}"
            crashed = False
            if channel == "telegram":
                result["telegram_attempted"] = True
                alert_obj.delivery_attempts = (alert_obj.delivery_attempts or 0) + 1
                alert_obj.last_delivery_attempt = time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())
            try:
                res = _send(channel, alert_obj, recipient, effective_timeout)
            except Exception as e:
                crashed = True
                res = {"success": False, "status": "failed", "error": str(e)}

            if channel == "telegram" and recipient is None:
                # telegram_sent / telegram_status describe the operator chat; subscriber sends show in `channels`.
                result["telegram_sent"] = bool(res.get("success"))
                result["telegram_status"] = res.get("status", "unknown")
            if res.get("success"):
                channels[label] = "sent"
                outcomes.append(DELIVERY_SENT)
                continue

            error_msg = res.get("error") or "Unknown delivery error"
            channels[label] = res.get("status", "failed")
            if channel == "telegram" and recipient is None:
                result["telegram_error"] = error_msg
            last_error = f"{label}: {error_msg}"
            outcomes.append(DELIVERY_FAILED if crashed else DELIVERY_PENDING)
            if getattr(config, "OFFLINE_QUEUE_ENABLED", True) and active_queue:
                item = active_queue.enqueue(
                    alert_obj,
                    error=error_msg,
                    channel=channel,
                    recipient=recipient,
                    retry_after=res.get("retry_after"),
                )
                if res.get("permanent"):
                    active_queue.mark_attempt_failed(item.key, error_msg, permanent=True)
                else:
                    result["enqueued"] = True
                result["pending_count"] = active_queue.pending_count
                if not active_queue.persisted:
                    result["queue_error"] = active_queue.last_save_error

    result["channels"] = channels
    for status in (DELIVERY_FAILED, DELIVERY_PENDING, DELIVERY_SENT):
        if status in outcomes:
            result["delivery_status"] = status
            break
    else:
        result["delivery_status"] = DELIVERY_NOT_CONFIGURED
    alert_obj.delivery_status = result["delivery_status"]
    if result["delivery_status"] == DELIVERY_SENT:
        alert_obj.delivery_error = None
    elif result.get("telegram_error") or last_error:
        alert_obj.delivery_error = result.get("telegram_error") or last_error

    if verbose:
        shown = ", ".join(f"{k}: {v.upper()}" for k, v in channels.items()) or "no channels"
        queued = " [QUEUED FOR RETRY]" if result.get("enqueued") else ""
        kind = f" | {alert_obj.kind}" if alert_obj.kind else ""
        print(f"[ALERT DISPATCHED] Event ID: {alert_obj.event_id}{kind} | Level: {event_level} | {shown}{queued}")

    if callback:
        try:
            callback(result)
        except Exception:
            pass  # a broken callback must never stop alert delivery

    return result


def dispatch_alert(
    event: Union[AlertEvent, Dict[str, Any]],
    log_file: Optional[Union[str, Path]] = None,
    send_telegram: bool = True,
    min_telegram_level: str = DEFAULT_MIN_TELEGRAM_LEVEL,
    timeout: Optional[float] = None,
    verbose: bool = True,
    queue: Optional[PersistentAlertQueue] = None,
    async_delivery: bool = False,
    callback: Optional[Callable[[Dict[str, Any]], None]] = None,
) -> Dict[str, Any]:
    """
    Unified entry point to process and dispatch a confirmed alert event.

    Order of Operations:
      1. Normalize the event into an AlertEvent object.
      2. Record event LOCALLY to JSONL file FIRST.
      3. Evaluate alert-level policy (default: HIGH & CRITICAL trigger Telegram).
      4. Attempt remote notification via Telegram with fast timeout (or async in background).
      5. If remote delivery fails, enqueue into persistent offline queue for retry.
      6. Return a structured dispatch result summary.

    Guaranteed fail-safe; never crashes the caller or detection loop.
    """
    # 1. Normalize input event
    alert_obj: AlertEvent
    if isinstance(event, AlertEvent):
        alert_obj = event
    elif isinstance(event, dict):
        alert_obj = AlertEvent.from_dict(event)
    else:
        alert_obj = AlertEvent()

    event_level = (alert_obj.alert_level or alert_obj.risk_level or "HIGH").upper()
    event_priority = LEVEL_PRIORITY.get(event_level, 3)
    min_priority = LEVEL_PRIORITY.get(min_telegram_level.upper(), 3)

    # Use fast delivery timeout from config to avoid blocking video loop
    effective_timeout = timeout if timeout is not None else getattr(config, "ALERT_DELIVERY_TIMEOUT_SECONDS", 3.0)

    result: Dict[str, Any] = {
        "event_id": alert_obj.event_id,
        "alert_level": event_level,
        "risk_level": event_level,
        "logged": False,
        "log_error": None,
        "telegram_configured": False,
        "telegram_attempted": False,
        "telegram_sent": False,
        "telegram_status": "not_attempted",
        "telegram_error": None,
        "delivery_status": DELIVERY_PENDING,
        "enqueued": False,
    }

    shadow = config.SHADOW_MODE and send_telegram and alert_obj.kind not in (KIND_SYSTEM, KIND_REPORT)
    if shadow:
        alert_obj.shadow = True

    # 2. LOCAL EVENT LOGGING FIRST (logs/alerts.jsonl)
    # The fundamental principle: local event data must NEVER depend on network availability.
    try:
        logged_record = log_alert(alert_obj, log_file=log_file)
        result["logged"] = True
        result["logged_record"] = logged_record
    except Exception as e:
        result["log_error"] = str(e)
        if verbose:
            print(f"[ALERT LOGGER ERROR] Failed to record alert locally: {e}")

    # 3. Remote Telegram Dispatch Policy
    active_queue = queue if queue is not None else get_alert_queue()

    if shadow:
        alert_obj.delivery_status = DELIVERY_SKIPPED
        result.update(shadow=True, telegram_status="shadow_mode", delivery_status=DELIVERY_SKIPPED)
        if verbose:
            print(
                f"[ALERT DISPATCHED] Event ID: {alert_obj.event_id} | Level: {event_level} | SHADOW MODE: logged only"
            )
        if callback:
            try:
                callback(result)
            except Exception:
                pass  # a broken callback must never stop alert delivery
        return result

    if not send_telegram:
        alert_obj.delivery_status = DELIVERY_NOT_CONFIGURED
        result["telegram_status"] = "disabled"
        result["delivery_status"] = DELIVERY_NOT_CONFIGURED
        if verbose:
            print(f"[ALERT DISPATCHED] Event ID: {alert_obj.event_id} | Level: {event_level} | Telegram: DISABLED")
        if callback:
            try:
                callback(result)
            except Exception:
                pass  # a broken callback must never stop alert delivery
        return result

    if event_priority < min_priority and alert_obj.kind not in (KIND_ALL_CLEAR, KIND_SYSTEM):
        # Policy: LOW/MEDIUM are logged locally without remote notification
        alert_obj.delivery_status = DELIVERY_SKIPPED
        result["telegram_status"] = "skipped_level_threshold"
        result["delivery_status"] = DELIVERY_SKIPPED
        if verbose:
            print(
                f"[ALERT DISPATCHED] Event ID: {alert_obj.event_id} | "
                f"Level: {event_level} | Telegram: SKIPPED (Level {event_level} < {min_telegram_level})"
            )
        if callback:
            try:
                callback(result)
            except Exception:
                pass  # a broken callback must never stop alert delivery
        return result

    # If async_delivery is requested, submit to background thread and return immediately
    if async_delivery:
        result["async_scheduled"] = True
        executor = _get_dispatch_executor()
        future = executor.submit(
            _execute_remote_attempt,
            alert_obj,
            result,
            active_queue,
            effective_timeout,
            event_level,
            min_telegram_level,
            verbose,
            callback,
        )
        _IN_FLIGHT.add(future)
        future.add_done_callback(_IN_FLIGHT.discard)
        return result

    # Otherwise execute synchronously
    return _execute_remote_attempt(
        alert_obj=alert_obj,
        result=result,
        active_queue=active_queue,
        effective_timeout=effective_timeout,
        event_level=event_level,
        min_telegram_level=min_telegram_level,
        verbose=verbose,
        callback=callback,
    )


def process_delivery_queue(
    queue: Optional[PersistentAlertQueue] = None,
    timeout: Optional[float] = None,
    now: Optional[float] = None,
    verbose: bool = False,
) -> Dict[str, Any]:
    """
    Processes and drains pending items in the offline queue whose retry delays
    have expired.

    Returns:
        Summary dict containing attempted, sent, failed, and remaining pending counts.
    """
    active_queue = queue if queue is not None else get_alert_queue()
    current_time = time.time() if now is None else now
    effective_timeout = timeout if timeout is not None else getattr(config, "ALERT_DELIVERY_TIMEOUT_SECONDS", 3.0)
    # Items delivered by an earlier pass only make the file (rewritten on every change) bigger: SD-card wear.
    active_queue.purge_completed()
    active_queue.expire(current_time)

    ready_items = active_queue.get_ready_for_retry(now=current_time)

    stats: Dict[str, Any] = {
        "ready_count": len(ready_items),
        "attempted": 0,
        "sent": 0,
        "failed": 0,
        "pending_remaining": active_queue.pending_count,
    }

    for item in ready_items:
        try:
            if not _configured(item.channel):
                continue  # stays queued until the channel is configured again or the item ages out
        except Exception:
            continue
        if item.recipient is not None and not _still_wanted(item):
            active_queue.mark_attempt_failed(item.key, "recipient left (unsubscribed or removed)", permanent=True)
            continue
        stats["attempted"] += 1
        try:
            res = _send(item.channel, item.event, item.recipient, effective_timeout)
        except Exception as e:
            res = {"success": False, "error": str(e)}
        if res.get("success"):
            active_queue.mark_sent(item.key, now=current_time)
            stats["sent"] += 1
            if verbose:
                print(f"[RETRY SUCCESS] Delivered queued {item.channel} alert: {item.key}")
        else:
            err = res.get("error") or "Retry failed"
            active_queue.mark_attempt_failed(
                item.key,
                error=err,
                now=current_time,
                permanent=bool(res.get("permanent")),
                retry_after=res.get("retry_after"),
            )
            stats["failed"] += 1
            if verbose:
                print(f"[RETRY FAILED] {item.channel} alert {item.key}: {err}")

    stats["pending_remaining"] = active_queue.pending_count
    return stats


def _still_wanted(item) -> bool:
    """False once the person unsubscribed, was removed or snoozed: a 6-hour retry must not reach them anyway."""
    try:
        return item.recipient in _recipients(item.channel, item.event)
    except Exception:
        return True  # an unreadable list must not lose an alert


def drain_delivery_queue_async(
    queue: Optional[PersistentAlertQueue] = None,
    timeout: Optional[float] = None,
    callback: Optional[Callable[[Dict[str, Any]], None]] = None,
) -> None:
    """
    Executes process_delivery_queue asynchronously in a background thread
    so the detection loop is never blocked by retry attempts.
    """
    executor = _get_dispatch_executor()

    def _worker():
        res = process_delivery_queue(queue=queue, timeout=timeout)
        if callback:
            try:
                callback(res)
            except Exception:
                pass  # a broken callback must never stop alert delivery

    executor.submit(_worker)


def flush_in_flight(timeout: float) -> int:
    """Waits up to `timeout` seconds for first-attempt sends still running; returns how many are left."""
    pending = list(_IN_FLIGHT)
    if not pending:
        return 0
    _done, not_done = wait_futures(pending, timeout=timeout)
    return len(not_done)


CLOCK_STEP_SECONDS = 60.0  # wall clock against uptime: a bigger difference between two passes is a clock correction


def _uptime() -> float:
    """Seconds since boot, unaffected by clock corrections (on Linux including suspend, unlike time.monotonic)."""
    if sys.platform == "linux":
        return time.clock_gettime(time.CLOCK_BOOTTIME)
    return time.monotonic()


class DeliveryWorker:
    """
    Background thread that retries queued deliveries every ALERT_RETRY_POLL_SECONDS, independent of the video
    loop, so alerts go out when the link returns even if the camera is down. It also pings HEARTBEAT_URL (the
    dead-man's switch) while `alive()` says the pipeline is healthy. The first pass runs at start, which sends
    whatever a previous run left in the queue.
    """

    def __init__(
        self,
        queue: Optional[PersistentAlertQueue] = None,
        poll_seconds: Optional[float] = None,
        on_stats: Optional[Callable[[Dict[str, Any]], None]] = None,
        alive: Optional[Callable[[], bool]] = None,
        clock: Callable[[], float] = time.time,
        monotonic: Callable[[], float] = _uptime,
    ):
        validate_routes(config.ALERT_ROUTES)
        self.queue = queue
        self.poll_seconds = poll_seconds if poll_seconds is not None else config.ALERT_RETRY_POLL_SECONDS
        self.on_stats = on_stats
        self.alive = alive
        self.clock = clock
        self.monotonic = monotonic
        self._clock_offset: Optional[float] = None  # wall clock minus uptime at the last pass
        self.last_heartbeat: Optional[float] = None  # last ping the monitor accepted
        self._last_heartbeat_attempt: Optional[float] = None
        self.heartbeats_sent = 0
        self._stop = threading.Event()
        self._thread: Optional[threading.Thread] = None

    def start(self) -> "DeliveryWorker":
        self._thread = threading.Thread(target=self._run, name="zogan_delivery_worker", daemon=True)
        self._thread.start()
        return self

    def _run(self) -> None:
        while True:
            self.run_once()
            if self._stop.wait(self.poll_seconds):
                return

    def run_once(self, now: Optional[float] = None) -> Dict[str, Any]:
        """One retry pass plus a heartbeat if due; never raises."""
        current = self.clock() if now is None else now
        stats: Dict[str, Any] = {}
        try:
            if config.OFFLINE_QUEUE_ENABLED:
                active = self.queue if self.queue is not None else get_alert_queue()
                if now is None:
                    self._follow_clock(active, current)
                stats = process_delivery_queue(queue=active, now=current, verbose=True)
                if not active.persisted:
                    stats["queue_error"] = active.last_save_error
                if self.on_stats:
                    self.on_stats(stats)
        except Exception as e:
            print(f"[DELIVERY WORKER] Retry pass failed: {e}")
        self._heartbeat(current)
        return stats

    def _follow_clock(self, queue: PersistentAlertQueue, now: float) -> None:
        offset = now - self.monotonic()
        step = offset - self._clock_offset if self._clock_offset is not None else 0.0
        self._clock_offset = offset
        if abs(step) > CLOCK_STEP_SECONDS:
            print(f"[DELIVERY WORKER] Device clock corrected by {step:+.0f} s")
            queue.shift_clock(step)

    def _heartbeat(self, now: float) -> None:
        url = config.HEARTBEAT_URL
        if not url:
            return
        # A clock that stepped backwards (NTP on a device without an RTC) counts as "due", so pings never stall.
        if self.last_heartbeat is not None and 0 <= now - self.last_heartbeat < config.HEARTBEAT_INTERVAL_SECONDS:
            return
        # A failed ping is retried after HEARTBEAT_RETRY_SECONDS, not a whole interval later.
        retry = min(config.HEARTBEAT_RETRY_SECONDS, config.HEARTBEAT_INTERVAL_SECONDS)
        if self._last_heartbeat_attempt is not None and 0 <= now - self._last_heartbeat_attempt < retry:
            return
        try:
            if self.alive is not None and not self.alive():
                return  # silence is the signal: the monitor alerts when pings stop
            self._last_heartbeat_attempt = now
            res = http_request(url, method="GET", timeout=5.0)
            if res.get("success"):
                self.last_heartbeat = now
                self.heartbeats_sent += 1
        except Exception:
            pass  # a failed heartbeat is retried on the next pass

    def stop(self, flush_seconds: Optional[float] = None) -> None:
        """Stops the loop, then spends at most `flush_seconds` finishing in-flight sends and one last retry pass."""
        budget = config.ALERT_SHUTDOWN_FLUSH_SECONDS if flush_seconds is None else flush_seconds
        deadline = time.monotonic() + budget
        self._stop.set()
        if self._thread is not None:
            self._thread.join(timeout=budget)
        flush_in_flight(max(0.0, deadline - time.monotonic()))
        if not config.OFFLINE_QUEUE_ENABLED:
            return
        active = self.queue if self.queue is not None else get_alert_queue()
        if active.get_ready_for_retry() and time.monotonic() < deadline:
            self.run_once()
