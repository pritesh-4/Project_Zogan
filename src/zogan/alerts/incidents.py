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
in cannot produce an ALL_CLEAR; if the view was poor during it, the ALL_CLEAR says so. Nor does it run while there are
no frames (camera down, program stopped) or when the device clock is corrected: only watched time counts. An elephant
seen after such a gap of ALL_CLEAR_QUIET_SECONDS or more is a new ALERT, not a silent part of an old incident.

With a state_file the open incident survives a restart: acknowledgement, reminders and the ALL_CLEAR (which also
switches a siren off, LOCAL_ALARM_COMMAND) carry on.

A sighting before the quiet period ends continues the same incident, so an elephant that steps behind a tree
for a few seconds is not a new alert. The local alert log still records every decision; this only gates remote
delivery. The risk engine and AlertPolicy are unchanged.
"""

import json
import threading
import time
import uuid
from datetime import datetime, timezone
from pathlib import Path
from typing import Callable, Dict, Optional, Tuple, Union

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
from zogan.alerts.queue import write_durably
from zogan.alerts.telegram import is_telegram_configured

LEVEL_PRIORITY = {"LOW": 1, "MEDIUM": 2, "HIGH": 3, "CRITICAL": 4}
STATE_SAVE_SECONDS = 60.0  # how much of an open incident's progress a crash may lose
SAVED_FIELDS = (
    "incident_id",
    "started_at",
    "last_seen",
    "last_sent",
    "max_sent_level",
    "sequence",
    "camera_id",
    "acknowledged_by",
    "acknowledged_at",
    "escalated",
)
ViewState = Callable[[], Tuple[str, str]]  # () -> (CLEAR / POOR / BLIND, reason text)


def _iso(ts: float) -> str:
    return datetime.fromtimestamp(ts, timezone.utc).isoformat()


class IncidentNotifier:
    def __init__(
        self,
        send: Callable[[AlertEvent], object],
        clock: Callable[[], float] = time.time,
        view_state: Optional[ViewState] = None,
        state_file: Optional[Union[str, Path]] = None,
    ):
        self.send = send  # dispatches one remote message (dispatch_alert in the pipeline)
        self.clock = clock
        self.view_state = view_state  # camera visibility; None = always assumed clear
        self.state_file = Path(state_file) if state_file else None  # None: kept in memory only
        self._save_lock = threading.Lock()  # acknowledgements arrive on the bot's thread
        self._saved_at = 0.0
        self._save_failed = False
        self._last_tick: Optional[float] = None
        self._reset_quiet()
        self._poor_why = ""
        self._stale = False  # an elephant was seen again after a long gap without frames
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
        self._restore()

    def _reset_quiet(self) -> None:
        """Starts counting anew from a sighting."""
        self._quiet_seconds = 0.0  # watched with a usable view and no elephant
        self._unwatched_seconds = 0.0  # no frames
        self._poor_seconds = 0.0  # view POOR or BLIND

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
        self.last_seen = self._last_tick = now
        self._reset_quiet()
        if self._stale:
            if event.event_id == self.incident_id:  # else the queue would merge it into the old, still unsent ALERT
                event.event_id = f"{event.event_id}-{int(now)}"
            self.incident_id = self.max_sent_level = None
        self._stale = False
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
        self._save(now)
        return kind

    def acknowledge(self, incident_id: str, by: str, now: Optional[float] = None) -> bool:
        """Someone is handling it: stop reminders for this incident. False if it is not the active incident."""
        if incident_id != self.incident_id:
            return False
        self.acknowledged_by = by
        self.acknowledged_at = self.clock() if now is None else now
        self._save(self.acknowledged_at)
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
        dt = now - self._last_tick if self._last_tick is not None else 0.0
        self._last_tick = now
        if not self.active:
            return None
        if dt < 0:  # the clock was set back: move the incident with it, or reminders and escalation would wait
            self.started_at += dt
            self.last_sent += dt
            self.last_seen += dt
        elif dt > config.ALL_CLEAR_MAX_FRAME_GAP_SECONDS:
            self._unwatched_seconds += dt
        watched = dt if 0 < dt <= config.ALL_CLEAR_MAX_FRAME_GAP_SECONDS else 0.0
        if not 0 <= now - self._saved_at < STATE_SAVE_SECONDS:
            self._save(now)
        escalation = self.check_escalation(now)
        if escalation:
            return escalation
        if elephant_seen:
            self.last_seen = now
            self._stale = self._stale or self._unwatched_seconds >= config.ALL_CLEAR_QUIET_SECONDS
            self._reset_quiet()
            return None
        state, why = self.view_state() if self.view_state else ("CLEAR", "")
        if state != "CLEAR":
            self._poor_seconds += watched
            self._poor_why = why or self._poor_why
        if state == "BLIND":
            return None  # can't see: absence of detections proves nothing, so the quiet period waits
        self._quiet_seconds += watched
        if self._quiet_seconds < config.ALL_CLEAR_QUIET_SECONDS:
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
        if self._unwatched_seconds >= 60:
            event.message += (
                f" There was no camera picture for {int(round(self._unwatched_seconds / 60))} min since then:"
                " the elephant may have passed unseen."
            )
        self._reset_quiet()
        self._stale = False
        self.incident_id = None
        self.max_sent_level = None
        self._safe_send(event)
        self._save(now)
        return event

    def check_escalation(self, now: Optional[float] = None) -> Optional[AlertEvent]:
        """Sends the ESCALATION if it is due. Needs no frame, so it also runs while the camera is down."""
        now = self.clock() if now is None else now
        return self._escalate(now) if self.active and self._escalation_due(now) else None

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
        self._save(now)
        return event

    def system(self, subsystem: str, status: str, detail: str, now: Optional[float] = None) -> Optional[AlertEvent]:
        """Device health message, at most once per SYSTEM_ALERT_MIN_INTERVAL_SECONDS per (subsystem, status)."""
        now = self.clock() if now is None else now
        key = (subsystem, status)
        last = self._system_sent.get(key)
        if last is not None and 0 <= now - last < config.SYSTEM_ALERT_MIN_INTERVAL_SECONDS:
            return None
        self._system_sent[key] = now
        self._save(now)
        event = AlertEvent(
            event_id=f"zogan-sys-{uuid.uuid4().hex[:12]}",
            timestamp=_iso(now),
            camera_id=config.DEVICE_ID,
            kind=KIND_SYSTEM,
            message=f"{subsystem.upper()} {status}: {detail}",
        )
        self._safe_send(event)
        return event

    def _save(self, now: float) -> None:
        """Best effort: a full or broken disk must not stop alerts, so it is reported once and tried again later."""
        self._saved_at = now
        if self.state_file is None:
            return
        with self._save_lock:
            state = {
                "saved_at": now,
                "shadow": config.SHADOW_MODE,
                "incident": {name: getattr(self, name) for name in SAVED_FIELDS} if self.active else None,
                "system": [[*key, sent] for key, sent in self._system_sent.items()],
            }
            try:
                write_durably(self.state_file, json.dumps(state, ensure_ascii=False))
                self._save_failed = False
            except OSError as e:
                if not self._save_failed:
                    print(f"[INCIDENT] State not saved to {self.state_file}, a restart would forget the incident: {e}")
                self._save_failed = True

    def _restore(self) -> None:
        if self.state_file is None or not self.state_file.exists():
            return
        try:
            state = json.loads(self.state_file.read_text(encoding="utf-8"))
            saved_at = float(state["saved_at"])
            incident = {name: state["incident"][name] for name in SAVED_FIELDS} if state["incident"] else None
            self._system_sent = {(str(sub), str(status)): float(t) for sub, status, t in state["system"]}
        except (OSError, ValueError, TypeError, KeyError) as e:
            print(f"[INCIDENT] Unreadable state in {self.state_file}, starting without it: {type(e).__name__}: {e}")
            return
        # As old as a delivery that would be given up on: whatever happened then is over.
        if incident is None or self.clock() - saved_at >= config.ALERT_MAX_DELIVERY_AGE_SECONDS:
            return
        if state.get("shadow") != config.SHADOW_MODE:
            return  # in shadow mode nobody was told, so the first alert after it must go out
        for name, value in incident.items():
            setattr(self, name, value)
        self._last_tick = saved_at  # the time since then was not watched
        print(f"[INCIDENT] Continuing incident {self.incident_id} from before the restart")

    def _safe_send(self, event: AlertEvent) -> None:
        try:
            self.send(event)
        except Exception as e:  # remote trouble must never reach the video loop
            print(f"[INCIDENT] Failed to send {event.kind}: {e}")
