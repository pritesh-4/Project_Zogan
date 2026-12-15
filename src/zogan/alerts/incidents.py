"""
Incident threads: decides which alert decisions reach people, so recipients get a short, meaningful sequence
instead of a message every cooldown period.

  ALERT      first HIGH/CRITICAL decision of an incident
  UPDATE     the level rose above anything already sent (sent at once)
  REMINDER   still there, same or lower level: at most every ALERT_REMINDER_SECONDS, until someone
             acknowledges the incident (Telegram button); UPDATE and ALL_CLEAR are still sent after that
  ALL_CLEAR  no elephant seen for ALL_CLEAR_QUIET_SECONDS after an alerted incident
  ESCALATION nobody acknowledged within ALERT_ESCALATE_AFTER_SECONDS: once per incident, operators only
  SYSTEM     device health (camera/detector offline or recovered), rate-limited per subsystem and status

While the camera view is BLIND (fog, blocked lens: src/zogan/ai/visibility.py) the quiet period does not run, so fog rolling
in cannot produce an ALL_CLEAR; if the view was poor during it, the ALL_CLEAR says so.

A sighting before the quiet period ends continues the same incident, so an elephant that steps behind a tree
for a few seconds is not a new alert. The local alert log still records every decision; this only gates remote
delivery. The risk engine and AlertPolicy are unchanged.
"""

import time
import uuid
from datetime import datetime, timezone
from typing import Callable, Dict, Optional, Tuple

from zogan import config
from zogan.alerts.messages import (
    KIND_ALERT,
    KIND_ALL_CLEAR,
    KIND_ESCALATION,
    KIND_REMINDER,
    KIND_SYSTEM,
    KIND_UPDATE,
    local_time,
)
from zogan.alerts.models import AlertEvent, create_alert_event
from zogan.alerts.telegram import is_telegram_configured

LEVEL_PRIORITY = {"LOW": 1, "MEDIUM": 2, "HIGH": 3, "CRITICAL": 4}
ViewState = Callable[[], Tuple[str, str]]  # () -> (CLEAR / POOR / BLIND, reason text)


def _iso(ts: float) -> str:
    return datetime.fromtimestamp(ts, timezone.utc).isoformat()


class IncidentNotifier:
    def __init__(
        self,
        send: Callable[[AlertEvent], object],
        clock: Callable[[], float] = time.time,
        view_state: Optional[ViewState] = None,
    ):
        self.send = send  # dispatches one remote message (dispatch_alert in the pipeline)
        self.clock = clock
        self.view_state = view_state  # camera visibility; None = always assumed clear
        self._last_tick: Optional[float] = None
        self._blind_seconds = 0.0  # since the last sighting: not counted as quiet
        self._poor_seconds = 0.0  # since the last sighting: view POOR or BLIND
        self._poor_why = ""
        self.incident_id: Optional[str] = None
        self.started_at = 0.0
        self.last_seen = 0.0
        self.last_sent = 0.0
        self.max_sent_level: Optional[str] = None
        self.sequence = 0
        self.camera_id: Optional[str] = None
        self.acknowledged_by: Optional[str] = None
        self.acknowledged_at: Optional[float] = None
        self.escalated = False
        self._system_sent: Dict[Tuple[str, str], float] = {}

    @property
    def active(self) -> bool:
        return self.incident_id is not None

    def classify(self, event: AlertEvent, now: Optional[float] = None) -> Optional[str]:
        """
        Tags an alert decision with its place in the incident (kind, incident_id, sequence) and returns the kind,
        or None when it should only be logged locally. The caller sends tagged events.
        """
        now = self.clock() if now is None else now
        level = (event.alert_level or "HIGH").upper()
        if LEVEL_PRIORITY.get(level, 3) < LEVEL_PRIORITY["HIGH"]:
            return None  # below the remote threshold: logged locally, opens no incident
        self.last_seen = now
        self._blind_seconds = self._poor_seconds = 0.0
        if self.incident_id is None:
            kind = KIND_ALERT
            self.incident_id = event.event_id
            self.started_at = now
            self.sequence = 0
            self.camera_id = event.camera_id
            self.acknowledged_by = self.acknowledged_at = None
            self.escalated = False
        elif LEVEL_PRIORITY.get(level, 3) > LEVEL_PRIORITY.get(self.max_sent_level or "", 0):
            kind = KIND_UPDATE
        elif self.acknowledged_by is None and now - self.last_sent >= config.ALERT_REMINDER_SECONDS:
            kind = KIND_REMINDER
        else:
            return None

        self.sequence += 1 if kind != KIND_ALERT else 0
        if LEVEL_PRIORITY.get(level, 3) > LEVEL_PRIORITY.get(self.max_sent_level or "", 0):
            self.max_sent_level = level
        self.last_sent = now
        event.kind, event.incident_id, event.sequence = kind, self.incident_id, self.sequence
        return kind

    def acknowledge(self, incident_id: str, by: str, now: Optional[float] = None) -> bool:
        """Someone is handling it: stop reminders for this incident. False if it is not the active incident."""
        if incident_id != self.incident_id:
            return False
        self.acknowledged_by = by
        self.acknowledged_at = self.clock() if now is None else now
        return True

    def summary(self) -> Optional[Dict[str, object]]:
        """The active incident for status displays, or None."""
        if not self.active:
            return None
        return {
            "incident_id": self.incident_id,
            "level": self.max_sent_level,
            "started_at": self.started_at,
            "last_seen": self.last_seen,
            "messages_sent": self.sequence + 1,
            "acknowledged_by": self.acknowledged_by,
        }

    def tick(self, elephant_seen: bool, now: Optional[float] = None) -> Optional[AlertEvent]:
        """Called every frame. Sends and returns the ESCALATION or the ALL_CLEAR when they are due."""
        now = self.clock() if now is None else now
        if not self.active:
            return None
        if self._escalation_due(now):
            return self._escalate(now)
        dt = now - self._last_tick if self._last_tick is not None else 0.0
        self._last_tick = now
        if elephant_seen:
            self.last_seen = now
            self._blind_seconds = self._poor_seconds = 0.0
            return None
        state, why = self.view_state() if self.view_state else ("CLEAR", "")
        if state != "CLEAR":
            self._poor_seconds += dt
            self._poor_why = why or self._poor_why
        if state == "BLIND":
            self._blind_seconds += dt
            return None  # can't see: absence of detections proves nothing, so the quiet period waits
        if now - self.last_seen - self._blind_seconds < config.ALL_CLEAR_QUIET_SECONDS:
            return None

        q = config.ALL_CLEAR_QUIET_SECONDS
        quiet = f"{int(round(q / 60))} min" if q >= 60 else f"{int(round(q))} s"
        event = create_alert_event(
            confidence=0.0,
            event_id=f"{self.incident_id}-clear",
            timestamp=_iso(now),
            camera_id=self.camera_id,
            risk_info={"risk_level": self.max_sent_level or "HIGH"},
            kind=KIND_ALL_CLEAR,
            incident_id=self.incident_id,
            sequence=self.sequence + 1,
        )
        event.message = (
            f"No elephant seen for {quiet}. Incident began {local_time(datetime.fromtimestamp(self.started_at, timezone.utc))}"
            f", last seen {local_time(datetime.fromtimestamp(self.last_seen, timezone.utc), with_date=False)}"
            f", peak risk {self.max_sent_level or 'HIGH'}. Stay alert: elephants return."
        )
        if self._poor_seconds >= 60:
            event.message += (
                f" Visibility was poor ({self._poor_why or 'camera view'}) for {int(round(self._poor_seconds / 60))} min"
                " since then: the elephant may not have been visible."
            )
        self._blind_seconds = self._poor_seconds = 0.0
        self.incident_id = None
        self.max_sent_level = None
        self._safe_send(event)
        return event

    def _escalation_due(self, now: float) -> bool:
        after = config.ALERT_ESCALATE_AFTER_SECONDS
        if after <= 0 or self.escalated or self.acknowledged_by is not None or now - self.started_at < after:
            return False
        # Without the Acknowledge button nobody *can* acknowledge, so escalating would fire on every incident.
        return bool(config.TELEGRAM_BUTTONS and is_telegram_configured())

    def _escalate(self, now: float) -> AlertEvent:
        self.escalated = True
        self.sequence += 1
        level = self.max_sent_level or "HIGH"
        mins = max(1, int(round((now - self.started_at) / 60)))
        event = create_alert_event(
            confidence=0.0,
            event_id=f"{self.incident_id}-esc",
            timestamp=_iso(now),
            camera_id=self.camera_id,
            risk_info={"risk_level": level},
            kind=KIND_ESCALATION,
            incident_id=self.incident_id,
            sequence=self.sequence,
        )
        event.message = (
            f"A {level} elephant alert has not been acknowledged for {mins} min. Elephant last seen "
            f"{local_time(datetime.fromtimestamp(self.last_seen, timezone.utc), with_date=False)}. "
            "If someone is handling it, press Acknowledge."
        )
        self._safe_send(event)
        return event

    def system(self, subsystem: str, status: str, detail: str, now: Optional[float] = None) -> Optional[AlertEvent]:
        """Device health message, at most once per SYSTEM_ALERT_MIN_INTERVAL_SECONDS per (subsystem, status)."""
        now = self.clock() if now is None else now
        key = (subsystem, status)
        last = self._system_sent.get(key)
        if last is not None and now - last < config.SYSTEM_ALERT_MIN_INTERVAL_SECONDS:
            return None
        self._system_sent[key] = now
        event = AlertEvent(
            event_id=f"zogan-sys-{uuid.uuid4().hex[:12]}",
            timestamp=_iso(now),
            camera_id=config.DEVICE_ID,
            kind=KIND_SYSTEM,
            message=f"{subsystem.upper()} {status}: {detail}",
        )
        self._safe_send(event)
        return event

    def _safe_send(self, event: AlertEvent) -> None:
        try:
            self.send(event)
        except Exception as e:  # remote trouble must never reach the video loop
            print(f"[INCIDENT] Failed to send {event.kind}: {e}")
