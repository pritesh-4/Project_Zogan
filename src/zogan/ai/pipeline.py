"""
=============================================================================
🐘 PROJECT ZOGAN — REAL-TIME PROCESSING PIPELINE
=============================================================================

Per-frame pipeline: capture → detect/track → geofence & risk → alert → render.

`Pipeline` owns the runtime state of one camera. `src/zogan/commands/run_camera.py` is
only the CLI that resolves the model and source and builds a Pipeline.

⚠️ Elephant GPS coordinates are SIMULATED (Camera GPS ≠ Elephant GPS).
   Risk scores are rule-based prototypes.
=============================================================================
"""

import math
import random
import re
import signal
import threading
import time
import urllib.parse
from datetime import datetime, timezone
from typing import Any, Callable, Dict, Optional, Union

import cv2

from zogan import config
from zogan.ai.event_clips import EventClipRecorder
from zogan.ai.geofence import (
    ZONE_PRIORITY_ORDER,
    ZONE_TYPE_OUTSIDE,
    classify_zone,
    create_default_zones,
    get_distance_to_protected_zone,
)
from zogan.ai.image_zones import classify, distance_to_protected, foot_point, load_image_zones, place_name
from zogan.ai.latest_frame import is_stream_url, open_capture
from zogan.ai.motion import MotionGate
from zogan.ai.renderer import draw_alert_banner, draw_bounding_box, draw_hud, draw_zones
from zogan.ai.risk_engine import (
    RISK_CRITICAL,
    RISK_HIGH,
    TREND_APPROACHING,
    TREND_UNKNOWN,
    AlertPolicy,
    EventLifecycleManager,
    MovementTrendTracker,
    RiskEngine,
    ThreatAssessment,
    risk_at_least,
)
from zogan.ai.tracking import DIRECTION_DOWN, DIRECTION_LEFT, DIRECTION_RIGHT, DIRECTION_UP, ElephantTracker
from zogan.ai.privacy import PersonBlurrer, prune_expired_media
from zogan.ai.uncertain_frames import UncertainFrameSaver
from zogan.alerts import DeliveryWorker, IncidentNotifier, create_alert_event, dispatch_alert, get_alert_queue
from zogan.alerts.dispatcher import flush_in_flight
from zogan.alerts.telegram import is_telegram_configured
from zogan.alerts.telegram_bot import TelegramBot
from zogan.alerts.models import DELIVERY_FAILED, DELIVERY_PENDING
from zogan.monitoring.health import clock_problem, redact_secrets
from zogan.monitoring.watchdog import SystemdNotifier
from zogan.ai.visibility import BLIND as VIEW_BLIND, CLEAR as VIEW_CLEAR, REASON_TEXT, VisibilityMonitor
from zogan.monitoring import HEALTH_OFFLINE, SUBSYSTEM_DEGRADED, SUBSYSTEM_FAILED, SUBSYSTEM_READY, SystemHealthMonitor

WINDOW_TITLE = "Elephant Detection & Tracking - Early Warning System"
MOVING_DIRECTIONS = (DIRECTION_RIGHT, DIRECTION_LEFT, DIRECTION_UP, DIRECTION_DOWN)


# =============================================================================
# 🚨 ALERT HANDLER
# =============================================================================


def trigger_alert(
    max_confidence,
    tracked_info=None,
    risk_info=None,
    health_monitor=None,
    async_delivery=False,
    clip=None,
    model=None,
    notifier=None,
):
    """
    Prints a terminal notice and dispatches a structured AlertEvent.
    Local persistence (JSONL) strictly precedes remote notification (Telegram).
    With a notifier (src/zogan/alerts/incidents.py) only the decisions it tags (ALERT, UPDATE, REMINDER) go to remote
    channels; every decision is still logged locally.
    """
    timestamp = time.strftime("%Y-%m-%d %H:%M:%S")
    conf_percent = max_confidence * 100
    print("\n" + "=" * 60)
    if risk_info and risk_info.get("risk_level") in (RISK_HIGH, RISK_CRITICAL):
        print(f"🚨 [ALERT {timestamp}] ELEPHANT EARLY WARNING! (Risk: {risk_info['risk_level']})")
    else:
        print(f"🚨 [ALERT {timestamp}] ELEPHANT CONFIRMED!")

    if risk_info:
        r_dist = risk_info.get("distance_to_protected_m", "N/A")
        print(
            f"   Risk Level:     {risk_info.get('risk_level', 'N/A')} (Score: {risk_info.get('risk_score', 'N/A')}/100)"
        )
        print(f"   Zone:           {risk_info.get('zone', 'N/A')}")
        print(f"   Protected Dist: {r_dist}m" if isinstance(r_dist, (int, float)) else f"   Protected Dist: {r_dist}")
        print(f"   Approach Trend: {risk_info.get('trend', 'N/A')}")
        print(f"   Group Size:     {risk_info.get('group_size', 1)}")
        print(f"   Geo Mode:       {risk_info.get('geo_mode', 'SIMULATION')}")
        if risk_info.get("reasons"):
            print(f"   Primary Reason: {risk_info['reasons'][0]}")

    if tracked_info:
        for t in tracked_info:
            tid = t.get("id", t.get("track_id", "N/A"))
            c = t.get("conf", t.get("confidence", max_confidence)) * 100
            print(f"   Track ID:       #{tid}")
            print(f"   Confidence:     {c:.1f}%")
            print(f"   Movement:       {t.get('movement', 'UNKNOWN')}")
    else:
        print(f"   Confidence:     {conf_percent:.1f}%")
    if clip:
        print(f"   Event Clip:     {clip['clip_path']}")
    print(f"   Cooldown initiated: {config.ALERT_COOLDOWN_SECONDS}s")
    print("=" * 60 + "\n")

    try:
        event = create_alert_event(
            confidence=max_confidence, tracked_info=tracked_info, risk_info=risk_info, model=model, **(clip or {})
        )

        def _record(result):
            if health_monitor and result:
                # Unconfigured channels are not failures; only deliveries left queued are, or a queue not on disk.
                ok = result.get("delivery_status") not in (DELIVERY_PENDING, DELIVERY_FAILED)
                ok = ok and not result.get("queue_error")
                health_monitor.record_delivery_result(
                    success=ok,
                    error=None
                    if ok
                    else (
                        (
                            f"Offline queue not saved to disk: {result['queue_error']}"
                            if result.get("queue_error")
                            else ""
                        )
                        or result.get("telegram_error")
                        or f"Delivery queued: {result.get('channels')}"
                    ),
                    pending_count=result.get("pending_count", get_alert_queue().pending_count),
                )

        remote = notifier is None or notifier.classify(event) is not None
        if not remote:
            print(f"   Remote: held (incident {notifier.incident_id} already alerted; next reminder or update)")
        res = dispatch_alert(
            event,
            send_telegram=remote,
            verbose=remote,
            async_delivery=async_delivery,
            callback=_record if async_delivery and remote else None,
        )
        if not async_delivery and remote:
            _record(res)
        return res
    except Exception as e:
        print(f"[ALERT DISPATCH ERROR] Failed to dispatch alert: {e}")
        if health_monitor:
            health_monitor.record_error("dispatcher", e)
        return None


# =============================================================================
# 🗺️ SIMULATED ELEPHANT COORDINATE GENERATOR
# =============================================================================


class SimulatedElephantCoordinates:
    """
    Simulated elephant GPS that drifts over time so geofence transitions are
    exercised without hardware. ⚠️ SIMULATION ONLY: Camera GPS ≠ Elephant GPS.
    """

    def __init__(self, base_lat: float, base_lon: float):
        self._current_lat = base_lat
        self._current_lon = base_lon
        self._step = 0
        self._drift_angle = random.uniform(0, 2 * math.pi)
        self._drift_rate = random.uniform(0.000015, 0.000035)  # degrees per step (~2-5m)

    def update(self) -> tuple:
        """Returns the next coordinate; drift direction shifts every ~100 steps."""
        self._step += 1
        if self._step % 100 == 0:
            self._drift_angle += random.uniform(-0.5, 0.5)
        self._current_lat += self._drift_rate * math.cos(self._drift_angle)
        self._current_lon += self._drift_rate * math.sin(self._drift_angle)
        return self._current_lat, self._current_lon

    def reset(self, lat: float, lon: float) -> None:
        self._current_lat = lat
        self._current_lon = lon
        self._step = 0


# =============================================================================
# 🔁 PIPELINE
# =============================================================================


_SECRET_PARAM = re.compile(r"pass|pwd|token|key|auth|secret|user", re.IGNORECASE)


def redact_url(url: str) -> str:
    """A stream URL safe to log: user:password@ and secret-looking query values replaced by ***."""
    try:
        parts = urllib.parse.urlsplit(url)
        netloc = parts.netloc
        if "@" in netloc:
            netloc = "***@" + netloc.rsplit("@", 1)[1]
        query = "&".join(
            f"{k}=***" if _SECRET_PARAM.search(k) else f"{k}={v}"
            for k, v in urllib.parse.parse_qsl(parts.query, keep_blank_values=True)
        )
        return urllib.parse.urlunsplit((parts.scheme, netloc, parts.path, query, parts.fragment))
    except ValueError:
        return "<stream URL hidden>"  # unparsable: show nothing rather than a possible password


def build_health_monitor() -> SystemHealthMonitor:
    return SystemHealthMonitor(
        fps_minimum=config.HEALTH_FPS_MINIMUM_HEALTHY,
        fps_window_size=config.HEALTH_FPS_WINDOW_SIZE,
        freshness_degraded_seconds=config.HEALTH_FRESHNESS_DEGRADED_SECONDS,
        freshness_offline_seconds=config.HEALTH_FRESHNESS_OFFLINE_SECONDS,
        max_consecutive_frame_failures=config.HEALTH_MAX_CONSECUTIVE_FRAME_FAILURES,
        max_consecutive_frame_failures_offline=config.HEALTH_MAX_CONSECUTIVE_FRAME_FAILURES_OFFLINE,
        max_consecutive_errors_degraded=config.HEALTH_MAX_CONSECUTIVE_ERRORS_DEGRADED,
        max_consecutive_errors_offline=config.HEALTH_MAX_CONSECUTIVE_ERRORS_OFFLINE,
    )


class Pipeline:
    """
    Runs detection, tracking, risk assessment, alerting and rendering for one
    video source. `model` is anything with an Ultralytics-style
    `track(frame, persist=, tracker=, verbose=)` method. `camera_factory`
    opens the source (defaults to open_capture: cv2.VideoCapture, newest-frame reading for live sources; tests
    pass FakeCamera).
    """

    def __init__(
        self,
        model: Any,
        model_label: str,
        source: Union[int, str],
        source_desc: str,
        *,
        conf_thresh: float,
        movement_threshold: float,
        tracker_config: str,
        show: bool = True,
        sim_mode: bool = False,
        sim_lat: Optional[float] = None,
        sim_lon: Optional[float] = None,
        min_alert_risk: Optional[str] = None,
        max_frames: Optional[int] = None,
        health_monitor: Optional[SystemHealthMonitor] = None,
        model_warning: Optional[str] = None,
        camera_factory: Callable[[Union[int, str]], Any] = open_capture,
    ):
        self.model = model
        self.model_label = model_label
        self.model_warning = model_warning  # e.g. weights failed the pin check: detector stays DEGRADED
        self.source = source
        self.source_desc = source_desc
        # Network streams behave like live cameras (reconnect on failure); files end at EOF.
        self.is_video_file = isinstance(source, str) and not is_stream_url(source)
        self.conf_thresh = conf_thresh
        self.tracker_config = tracker_config
        self.show = show
        self.sim_mode = sim_mode
        self.min_alert_risk = min_alert_risk
        self.max_frames = max_frames
        self.health = health_monitor or build_health_monitor()
        self.camera_factory = camera_factory
        self.camera = None

        self.tracker = ElephantTracker(
            max_history=config.MAX_POSITION_HISTORY,
            movement_threshold=movement_threshold,
            max_lost_frames=config.MAX_LOST_FRAMES,
            window_size=config.SMOOTHING_WINDOW_FRAMES,
            movement_box_fraction=config.MOVEMENT_THRESHOLD_BOX_FRACTION,
        )
        self.zones = create_default_zones(
            village_center=(config.VILLAGE_CENTER_LAT, config.VILLAGE_CENTER_LON),
            village_radius=config.VILLAGE_RADIUS_METERS,
            buffer_radius=config.BUFFER_RADIUS_METERS,
            forest_radius=config.FOREST_RADIUS_METERS,
        )
        self.risk_engine = RiskEngine(
            low_max=config.RISK_LEVEL_LOW_MAX,
            medium_max=config.RISK_LEVEL_MEDIUM_MAX,
            high_max=config.RISK_LEVEL_HIGH_MAX,
            alert_on_levels=config.ALERT_ON_LEVELS,
            confirmation_frames=config.PERSISTENCE_CONFIRMATION_FRAMES,
            critical_min_confidence=config.CRITICAL_MIN_CONFIDENCE,
            critical_max_distance=config.CRITICAL_MAX_DISTANCE_METERS,
            single_frame_risk_cap=config.SINGLE_FRAME_RISK_CAP,
            critical_requires_persistence=config.CRITICAL_REQUIRES_PERSISTENCE,
            herd_enabled=config.HERD_ENABLED,
            herd_threshold=config.HERD_THRESHOLD,
            persistence_strong_frames=config.PERSISTENCE_STRONG_FRAMES,
            duration_elevated_seconds=config.DURATION_ELEVATED_SECONDS,
            duration_critical_seconds=config.DURATION_CRITICAL_SECONDS,
            movement_enabled=config.MOVEMENT_RISK_ENABLED,
            max_zone_points=config.MAX_ZONE_POINTS,
            max_proximity_points=config.MAX_PROXIMITY_POINTS,
            max_trend_points=config.MAX_TREND_POINTS,
            max_persistence_points=config.MAX_PERSISTENCE_POINTS,
            max_group_points=config.MAX_GROUP_POINTS,
            max_confidence_points=config.MAX_CONFIDENCE_POINTS,
            max_duration_points=config.MAX_DURATION_POINTS,
            max_history_points=config.MAX_HISTORY_POINTS,
        )
        self.event_manager = EventLifecycleManager(
            confirmation_frames=config.PERSISTENCE_CONFIRMATION_FRAMES,
            resolution_frames=config.EVENT_RESOLUTION_FRAMES,
            resolution_seconds=config.EVENT_RESOLUTION_SECONDS,
        )
        self.alert_policy = AlertPolicy(
            alert_on_levels=config.ALERT_ON_LEVELS,
            cooldown_seconds=config.ALERT_COOLDOWN_SECONDS,
            allow_escalation_bypass=config.ESCALATION_COOLDOWN_BYPASS,
            confirmation_frames=config.PERSISTENCE_CONFIRMATION_FRAMES,
        )
        self.trend_tracker = MovementTrendTracker(
            window_size=config.TREND_WINDOW_SIZE,
            stability_threshold_meters=config.TREND_STABILITY_THRESHOLD_METERS,
        )
        base_lat = sim_lat if sim_lat is not None else (config.CAMERA_LATITUDE - 0.0020)
        base_lon = sim_lon if sim_lon is not None else (config.CAMERA_LONGITUDE - 0.0020)
        self.sim_coords = SimulatedElephantCoordinates(base_lat, base_lon)
        # Real geometry: zones drawn on this camera's image. When set, they replace the simulated GPS.
        self.image_zones = load_image_zones(config.IMAGE_ZONES)
        # One approach trend per elephant (track ID), so a different elephant becoming the nearest one cannot fake a
        # trend.
        self.image_trends: Dict[int, MovementTrendTracker] = {}
        self.blurrer = PersonBlurrer.from_config() if config.PRIVACY_BLUR_PEOPLE else None
        self._next_prune = 0.0  # PRIVACY_RETENTION_DAYS is applied at start, then hourly
        self.clips = (
            EventClipRecorder(
                config.EVENT_CLIP_DIR,
                pre_seconds=config.EVENT_CLIP_PRE_SECONDS,
                post_seconds=config.EVENT_CLIP_POST_SECONDS,
                max_seconds=config.EVENT_CLIP_MAX_SECONDS,
                max_disk_mb=config.EVENT_CLIP_MAX_DISK_MB,
                blurrer=self.blurrer,
            )
            if config.EVENT_CLIPS_ENABLED
            else None
        )
        self.uncertain_frames = (
            UncertainFrameSaver.from_config(blurrer=self.blurrer) if config.UNCERTAIN_FRAMES_ENABLED else None
        )
        self.motion_gate = MotionGate.from_config() if config.MOTION_GATE_ENABLED else None
        self.detector_idle = False  # this frame was skipped by the motion gate

        # Runtime state
        self.fallback_track_id = -1  # negative: never collides with tracker-assigned IDs (1, 2, ...)
        self.consecutive_elephant_frames = 0
        self.detector_consecutive_failures = 0
        self.detector_total_failures = 0
        self.last_alert_time = 0.0
        self.alert_banner_until = 0.0
        self.prev_frame_time = time.time()
        self.fps = 0.0
        self.frame_number = 0
        self.current_risk_assessment: Optional[ThreatAssessment] = None
        self.alerts_dispatched = 0
        # Can the camera see? Fog or a blocked lens looks exactly like "no elephant" to the detector.
        self.visibility = (
            VisibilityMonitor.from_config(live=not self.is_video_file) if config.VISIBILITY_ENABLED else None
        )
        self.notifier = IncidentNotifier(
            send=self._send_remote,
            view_state=self._view_state,
            state_file=None if self.is_video_file else config.INCIDENT_STATE_FILE,
        )
        self.failed = False  # stopped by a fault: run() returns False, so the exit code says so
        self.delivery_worker: Optional[DeliveryWorker] = None
        self.bot: Optional[TelegramBot] = None
        self._view_was_blind = False
        self.watchdog = SystemdNotifier()  # no-op unless run as a systemd Type=notify service

        self.health.record_tracker_status(SUBSYSTEM_READY)
        self.health.record_risk_engine_status(SUBSYSTEM_READY)

    @property
    def geo_mode(self) -> str:
        if self.image_zones:
            return "IMAGE_ZONES"
        return "SIMULATION" if self.sim_mode else "OFF"

    # ------------------------------------------------------------------
    # Lifecycle
    # ------------------------------------------------------------------

    def open(self) -> bool:
        if self.is_video_file:
            print(f"[INFO] Opening video file '{self.source}'...")
        else:
            print(f"[INFO] Opening {self.source_desc}...")
        self.camera = self.camera_factory(self.source)
        opened = self.camera.isOpened()
        self.health.record_camera_open(opened, self.source_desc)
        if not opened:
            print(f"ERROR: Unable to open {self.source_desc}.")
            if not self.is_video_file:
                print("Check that your camera is connected and not in use by another application.")
        return opened

    def run(self) -> bool:
        """Opens the source and processes frames until it ends or the user quits."""
        # A live camera that is down at start is waited for (with alerts and the bot running), not given up on.
        if not self.open() and (self.is_video_file or not config.CAMERA_RECONNECT_ENABLED):
            return False
        print("[INFO] Stream initialized. Press 'Q' to exit.\n")
        if config.SHADOW_MODE:
            print("[INFO] SHADOW MODE: alerts and clips are logged, no alert is sent to anyone.\n")
        clock_issue = clock_problem()
        if clock_issue:  # alert times would be wrong; tell the operators once (time sync: docs/DEPLOY.md)
            print(f"[WARNING] Device {clock_issue}.")
            self.notifier.system("clock", "WRONG", f"device {clock_issue}. Alert times are unreliable.")
        self.delivery_worker = DeliveryWorker(
            on_stats=self._on_delivery_stats,
            alive=lambda: self.health.get_snapshot().overall_status != HEALTH_OFFLINE,
        ).start()
        if config.TELEGRAM_BOT_ENABLED and is_telegram_configured():
            self.bot = TelegramBot(
                status_provider=self._bot_status,
                on_ack=lambda incident_id, who: self.notifier.acknowledge(incident_id, who),
                incident_provider=self.notifier.summary,
            ).start()
        if self.blurrer is not None:
            self.blurrer.prepare()
        self.watchdog.ready(f"Watching {self.source_desc}")
        in_main_thread = threading.current_thread() is threading.main_thread()  # only it may set signal handlers
        previous_handler = signal.signal(signal.SIGTERM, self._on_sigterm) if in_main_thread else None
        try:
            while True:
                frame = self._read_frame()
                if frame is None:
                    break
                self.frame_number += 1
                if self.max_frames and self.frame_number > self.max_frames:
                    print(f"\n[INFO] Reached max_frames ({self.max_frames}). Halting.")
                    break
                if not self.process_frame(frame):
                    break
                self.watchdog.ping()  # stops if this loop freezes, and systemd then restarts the service
        except KeyboardInterrupt:
            print("\n[INFO] Stop requested (Ctrl+C or SIGTERM). Exiting...")
        except Exception as e:
            self.health.record_error("pipeline", e, fatal=True)
            print(f"\nERROR: Unexpected error during execution: {e}")
            self._fail("pipeline", "STOPPED", f"{type(e).__name__}: {e}")
        finally:
            if in_main_thread:
                signal.signal(signal.SIGTERM, signal.SIG_IGN)  # already stopping: let the alert flush finish
            self.close()
            if in_main_thread:
                signal.signal(signal.SIGTERM, previous_handler)
        return not self.failed

    @staticmethod
    def _on_sigterm(_signum, _frame) -> None:
        """systemctl stop, a reboot and docker stop shut down as Ctrl+C does, so queued alerts still go out."""
        signal.signal(signal.SIGTERM, signal.SIG_IGN)  # a second one must not cut the shutdown short
        raise KeyboardInterrupt

    def _fail(self, subsystem: str, status: str, detail: str) -> None:
        """A fault is ending the run: tell the operators, because from now on nobody is watching."""
        self.failed = True
        self.notifier.system(
            subsystem, status, f"{redact_secrets(detail)}. Zogan has stopped watching {self.source_desc}."
        )

    def close(self) -> None:
        print("[INFO] Releasing video source and closing windows...")
        self.watchdog.stopping()
        if self.motion_gate is not None:
            print(
                f"[INFO] Motion gate: detector ran on {self.motion_gate.duty:.0%} of {self.motion_gate.frames} frames."
            )
        if self.uncertain_frames is not None and self.uncertain_frames.saved:
            print(f"[INFO] Saved {self.uncertain_frames.saved} uncertain frames to {config.UNCERTAIN_FRAME_DIR}.")
        if self.camera is not None:
            self.camera.release()
        if self.bot is not None:
            self.bot.stop()
        # Bounded: give queued and in-flight alerts a last chance, without hanging shutdown on a dead link.
        if self.delivery_worker is not None:
            self.delivery_worker.stop()
        else:
            flush_in_flight(config.ALERT_SHUTDOWN_FLUSH_SECONDS)
        if self.clips is not None:
            self.clips.close()  # after the alerts: blurring people can outlast the time systemd or Docker allows
        if self.show:
            cv2.destroyAllWindows()
        final = self.health.get_snapshot()
        print(
            f"[INFO] Final System Health: {final.overall_status} "
            f"(Uptime: {final.uptime_seconds:.1f}s, "
            f"Processed: {final.processed_frames}/{final.total_frames} frames, "
            f"Errors: {final.error_count})"
        )
        print("[INFO] Shutdown complete. Goodbye!")

    # ------------------------------------------------------------------
    # Capture & recovery
    # ------------------------------------------------------------------

    def _report_health_transition(self, now: float):
        """Evaluates health, prints any state transition, and returns the snapshot."""
        snapshot = self.health.evaluate(now)
        transition = self.health.check_transition(snapshot)
        if transition:
            old_st, new_st, reason = transition
            print(f"\n[SYSTEM HEALTH] {old_st} -> {new_st} (Reason: {reason})")
            if new_st == HEALTH_OFFLINE:
                self.notifier.system("device", "OFFLINE", reason, now)
            elif old_st == HEALTH_OFFLINE:
                self.notifier.system("device", "RECOVERED", f"now {new_st}", now)
        return snapshot

    def _read_frame(self):
        """Returns the next frame, or None when the stream ended or recovery failed."""
        now = time.time()
        success, frame = self.camera.read()
        self.health.record_frame_read(success, now=now)
        self.health.record_heartbeat(now=now)
        if success:
            return frame

        if self.is_video_file:
            self._report_health_transition(now)
            print(f"\n[INFO] End of video file '{self.source}'. Playback finished.")
            return None

        if not config.CAMERA_RECONNECT_ENABLED:
            print("\nWARNING: Failed to read frame from camera.")
            self._fail("camera", "LOST", "no frame, and reconnecting is turned off")
            return None
        return self._reconnect()

    def _reconnect(self):
        """
        Reopens a live source until it gives frames again. CAMERA_MAX_RECONNECT_ATTEMPTS = 0 (default) keeps trying,
        waiting longer each time up to CAMERA_RECONNECT_MAX_DELAY_SECONDS: a restart loop would reset the OFFLINE
        rate limit and never send RECOVERED. Operators get OFFLINE once and RECOVERED when frames return.
        """
        max_attempts = config.CAMERA_MAX_RECONNECT_ATTEMPTS
        limit = f"/{max_attempts}" if max_attempts > 0 else ""
        print(f"\n[WARNING] Camera read failed. Reconnecting{f' (max {max_attempts} attempts)' if limit else ''}...")
        attempt = 0
        while max_attempts <= 0 or attempt < max_attempts:
            attempt += 1
            self.health.record_error(
                "camera",
                f"Camera stream disconnected, reconnect attempt {attempt}{limit}",
                fatal=False,
                now=time.time(),
            )
            self.camera.release()
            delay = config.CAMERA_RECONNECT_DELAY_SECONDS * 2 ** min(attempt - 1, 16)
            self._wait(min(delay, config.CAMERA_RECONNECT_MAX_DELAY_SECONDS))
            print(f"[CAMERA RECOVERY] Reconnect attempt {attempt}{limit} on {self.source_desc}...")
            new_cam = self.camera_factory(self.source)
            ok, frame = new_cam.read() if new_cam.isOpened() else (False, None)
            if ok:
                self.camera = new_cam
                self.health.record_camera_open(True, self.source_desc, now=time.time())
                self.health.record_frame_read(True, now=time.time())
                print(f"[CAMERA RECOVERY SUCCESS] Camera reconnected on attempt {attempt}.")
                return frame
            new_cam.release()  # don't leak a handle per failed attempt
            self.camera = new_cam
            self.health.record_camera_open(False, self.source_desc, now=time.time())
            self._report_health_transition(time.time())  # sends OFFLINE once health says so
            self.notifier.check_escalation()  # an unanswered alert still escalates while there are no frames

        print(f"\n[ERROR] Camera disconnected and recovery failed after {max_attempts} attempts. Halting.")
        self._fail("camera", "LOST", f"no picture after {max_attempts} reconnect attempts")
        return None

    def _wait(self, seconds: float) -> None:
        """Sleeps in short steps that keep the systemd watchdog fed (WatchdogSec in deploy/zogan.service)."""
        end = time.monotonic() + seconds
        while True:
            self.watchdog.ping("reconnecting camera")
            left = end - time.monotonic()
            if left <= 0:
                return
            time.sleep(min(left, 5.0))

    # ------------------------------------------------------------------
    # Per-frame processing
    # ------------------------------------------------------------------

    def process_frame(self, frame) -> bool:
        """Processes one frame. Returns False when the pipeline should stop."""
        now = time.time()
        delta = now - self.prev_frame_time
        self.prev_frame_time = now
        if delta > 0:
            self.fps = 0.9 * self.fps + 0.1 * (1.0 / delta) if self.fps > 0 else (1.0 / delta)

        if now >= self._next_prune:
            self._next_prune = now + 3600.0
            try:
                prune_expired_media(now)
            except Exception as e:  # retention must never stop detection
                print(f"[WARNING] Expired media not deleted: {e}")
        if self.clips is not None:
            self.clips.add_frame(frame, now)  # raw frame, before anything draws on it
        if self.visibility is not None:
            changed = self.visibility.update(frame, now)  # raw frame too; samples every few seconds
            if changed is not None:
                self._on_visibility_change(changed, now)

        self.detector_idle = self.motion_gate is not None and not self.motion_gate.should_detect(frame, now)
        if self.detector_idle:
            results = []  # nothing moved and no elephant lately: the rest of the frame runs as "nothing seen"
        else:
            try:
                results = self.model.track(frame, persist=True, tracker=self.tracker_config, verbose=False)
                self.detector_consecutive_failures = 0
                # The pin warning itself was logged once at startup; per frame only the status is kept.
                self.health.record_detector_status(SUBSYSTEM_DEGRADED if self.model_warning else SUBSYSTEM_READY)
            except Exception as e:
                return self._handle_detector_failure(frame, e, now)

        candidates, low_conf, others = self._parse_results(results)
        if self.motion_gate is not None and (candidates or low_conf):
            self.motion_gate.keep_awake(now)
        if self.uncertain_frames is not None and low_conf and not candidates:
            self.uncertain_frames.offer(frame, low_conf, now)  # raw frame: _render draws on it next
        active_tracks = self.tracker.update(self._assign_track_ids(candidates), frame_idx=self.frame_number)
        self._assess_risk(active_tracks, now, frame.shape)
        self._render(frame, active_tracks, low_conf, others, now)

        self.health.record_frame_processed(detection_count=len(candidates), active_tracks=len(active_tracks), now=now)
        snapshot = self._report_health_transition(now)
        self._draw_status(frame, active_tracks, now, snapshot)
        return self._show(frame)

    def _on_delivery_stats(self, stats) -> None:
        """Delivery worker retry pass -> alert delivery health."""
        if stats.get("queue_error"):
            self.health.record_delivery_result(
                success=False,
                error=f"Offline queue not saved to disk: {stats['queue_error']}",
                pending_count=stats.get("pending_remaining", 0),
            )
        elif stats.get("attempted", 0) > 0:
            self.health.record_delivery_result(
                success=(stats.get("sent", 0) > 0),
                error=None if stats.get("failed", 0) == 0 else "Retry attempt failed",
                pending_count=stats.get("pending_remaining", 0),
            )
        else:
            self.health.update_pending_alerts(stats.get("pending_remaining", 0))

    def _bot_status(self) -> dict:
        """Live figures for the Telegram /status command."""
        snap = self.health.get_snapshot()
        return {
            "health": snap.overall_status,
            "reason": snap.reasons[0] if snap.reasons and snap.overall_status != "HEALTHY" else None,
            "camera": snap.input_status,
            "detector": snap.detector_status,
            "fps": snap.current_fps,
            "uptime_min": snap.uptime_seconds / 60,
            "frames": snap.processed_frames,
            "model": self.model_label,
            "geo_mode": self.geo_mode,
            "view": self.visibility.describe() if self.visibility is not None else None,
        }

    def _view_state(self):
        if self.visibility is None or self.visibility.state == VIEW_CLEAR:
            return VIEW_CLEAR, ""
        return self.visibility.state, ", ".join(REASON_TEXT.get(r, r) for r in self.visibility.reasons)

    def _on_visibility_change(self, state: str, now: float) -> None:
        visibility = self.visibility
        assert visibility is not None  # only called with a monitor
        desc = visibility.describe()
        self.health.record_visibility(state, desc)
        print(
            f"[VISIBILITY] Camera view {desc}"
            + (f" | metrics: {visibility.metrics.to_dict()}" if visibility.metrics else "")
        )
        if state == VIEW_BLIND:
            self._view_was_blind = True
            self.notifier.system("camera view", "BLIND", f"{desc}. Zogan may miss elephants until it clears.", now)
        elif self._view_was_blind:
            self._view_was_blind = False
            self.notifier.system("camera view", "RECOVERED", f"view is {desc} again.", now)

    def _send_remote(self, event) -> None:
        """Incident messages that no alert decision carries (ALL_CLEAR, SYSTEM): logged, then sent."""
        dispatch_alert(event, async_delivery=True)

    def _handle_detector_failure(self, frame, error: Exception, now: float) -> bool:
        # SAFE FAILURE: keep the persistence counter and last risk; never invent an all-clear.
        self.detector_consecutive_failures += 1
        self.detector_total_failures += 1
        n = self.detector_consecutive_failures
        max_fails = config.DETECTOR_MAX_CONSECUTIVE_FAILURES
        is_fatal = n >= max_fails
        self.health.record_detector_status(
            SUBSYSTEM_FAILED if is_fatal else SUBSYSTEM_DEGRADED,
            f"Inference exception ({n}/{max_fails}): {error}",
            now=now,
        )
        print(f"\n[DETECTOR ERROR] Inference failure #{n}: {error}")

        draw_hud(
            frame=frame,
            status_text=f"DETECTOR {'FAILED' if is_fatal else 'DEGRADED'} ({n})",
            status_color=config.COLOR_ALERT_RED if is_fatal else config.COLOR_WARN_YELLOW,
            detection_count=self.consecutive_elephant_frames,
            fps=self.fps,
            cooldown_remaining=max(0.0, config.ALERT_COOLDOWN_SECONDS - (now - self.last_alert_time)),
            model_name=self.model_label,
            tracking_summary=self.tracker.get_hud_summary(),
            tracked_count=len(self.tracker.tracks),
            risk_assessment=self.current_risk_assessment,
            geo_mode=self.geo_mode,
            health_snapshot=self.health.evaluate(now),
        )
        if not self._show(frame, announce_quit=False):
            return False
        if is_fatal:
            print(
                f"\n[CRITICAL] Detector failed {n} consecutive times. Halting safely to prevent unmonitored operation."
            )
            self._fail("detector", "FAILED", f"{n} failures in a row: {error}")
            return False
        return True

    def _parse_results(self, results):
        """Splits raw model output into confident elephants, low-confidence elephants and other objects."""
        candidates, low_conf, others = [], [], []
        target = config.TARGET_CLASS.lower()
        for result in results:
            for box in result.boxes:
                class_id = int(box.cls[0])
                confidence = float(box.conf[0])
                class_name = result.names.get(class_id, f"class_{class_id}")
                bbox = tuple(map(int, box.xyxy[0]))
                track_id = int(box.id[0]) if getattr(box, "id", None) is not None else None

                if class_name.lower() == target:
                    if confidence >= self.conf_thresh:
                        candidates.append({"id": track_id, "bbox": bbox, "conf": confidence})
                    else:
                        low_conf.append({"bbox": bbox, "conf": confidence})
                else:
                    others.append({"name": class_name, "bbox": bbox, "conf": confidence})
        return candidates, low_conf, others

    def _assign_track_ids(self, candidates):
        """Gives untracked candidates a negative local ID that cannot clash with tracker IDs."""
        detections = []
        for cand in candidates:
            tid = cand["id"]
            if tid is None:
                tid = self.fallback_track_id
                self.fallback_track_id -= 1
            detections.append({"id": tid, "bbox": cand["bbox"], "conf": cand["conf"]})
        return detections

    def _assess_risk(self, active_tracks, now: float, frame_shape=None) -> None:
        found = len(active_tracks) > 0
        self.notifier.tick(found, now)
        self.consecutive_elephant_frames = self.consecutive_elephant_frames + 1 if found else 0
        # Clips start at detection confirmation, independent of the (simulated) risk path, and extend while it lasts.
        if found and self.clips is not None and self.consecutive_elephant_frames >= config.REQUIRED_DETECTIONS:
            self.clips.trigger(now)

        if not found:
            self.current_risk_assessment = None
            self.image_trends.clear()
            self._update_event_cleared(now)
            return

        if self.image_zones and frame_shape is not None:
            zone, dist, trend, place = self._locate_in_image(active_tracks, frame_shape)
        elif self.sim_mode:
            lat, lon = self.sim_coords.update()
            zone = classify_zone(lat, lon, self.zones)
            dist = get_distance_to_protected_zone(lat, lon, self.zones)
            trend = self.trend_tracker.add_observation(dist)
            place = None
        else:
            return  # no zones and no simulation: detection and clips only, no risk or alerts

        max_conf = max(t.confidence for t in active_tracks)

        assessment = self.risk_engine.evaluate(
            zone=zone,
            distance_to_protected=dist,
            trend=trend,
            group_size=len(active_tracks),
            confidence=max_conf,
            persistence_frames=self.consecutive_elephant_frames,
            duration_seconds=self.event_manager.get_duration(now),
            tracked_objects=[t.track_id for t in active_tracks],
            event_id=self.event_manager.active_event_id,
        )
        self.current_risk_assessment = assessment

        transition = self.event_manager.update(elephant_detected=True, current_time=now, risk_assessment=assessment)
        if transition.event_id and not assessment.event_id:
            assessment.event_id = transition.event_id

        self.last_alert_time = min(self.last_alert_time, now)  # clock set back: the cooldown must not last for hours
        decision = self.alert_policy.evaluate(
            assessment=assessment,
            current_time=now,
            last_alert_time=self.last_alert_time,
            last_alert_level=self.event_manager.last_alert_level,
            is_escalated=transition.is_escalated,
        )
        if self.min_alert_risk and not risk_at_least(assessment.level, self.min_alert_risk):
            decision.should_dispatch = False

        if decision.should_dispatch:
            trigger_alert(
                max_conf,
                tracked_info=[{"id": t.track_id, "conf": t.confidence, "movement": t.movement} for t in active_tracks],
                risk_info={**assessment.to_dict(), "geo_mode": self.geo_mode, "place": place},
                health_monitor=self.health,
                async_delivery=True,
                clip=self.clips.current if self.clips is not None else None,
                model=self.model_label,
                notifier=self.notifier,
            )
            self.event_manager.record_alert(assessment.level, now)
            self.last_alert_time = now
            self.alert_banner_until = now + config.ALERT_BANNER_DURATION_SECONDS
            self.alerts_dispatched += 1

    def _locate_in_image(self, tracks, frame_shape):
        """Zone, metre distance (inf: not measured without ground calibration), trend and place name from image zones."""
        h, w = frame_shape[:2]
        feet = [foot_point(t.bbox, w, h) for t in tracks]
        found = {classify(p, self.image_zones) for p in feet}
        zone = next((z for z in ZONE_PRIORITY_ORDER if z in found), ZONE_TYPE_OUTSIDE)
        nearest, trend = math.inf, TREND_UNKNOWN
        trends = []
        for track, foot in zip(tracks, feet):
            d = distance_to_protected(foot, self.image_zones, w, h)
            if math.isinf(d):
                continue
            tracker = self.image_trends.get(track.track_id)
            if tracker is None:
                tracker = self.image_trends[track.track_id] = MovementTrendTracker(
                    window_size=config.TREND_WINDOW_SIZE,
                    stability_threshold_meters=config.IMAGE_TREND_STABILITY_FRACTION,  # unit-agnostic: diagonal share
                )
            own = tracker.add_observation(d)
            trends.append(own)
            if d < nearest:
                nearest, trend = d, own
        if TREND_APPROACHING in trends:
            trend = TREND_APPROACHING  # any elephant walking towards the village counts, not only the nearest
        live = set(self.tracker.tracks) | {t.track_id for t in tracks}
        for tid in [t for t in self.image_trends if t not in live]:
            del self.image_trends[tid]  # track expired
        return zone, float("inf"), trend, place_name(feet, self.image_zones)

    def _update_event_cleared(self, now: float) -> None:
        transition = self.event_manager.update(elephant_detected=False, current_time=now)
        if transition.transition_type != "RESOLVED":
            return
        print(
            f"\n[EVENT RESOLVED] Elephant left monitored scene. "
            f"Event ID: {transition.resolved_event_id} | Total Duration: {transition.duration:.1f}s | "
            f"Peak Risk: {transition.max_risk_level}"
        )
        resolved_event = create_alert_event(
            confidence=0.0,
            event_id=transition.resolved_event_id,
            risk_info={
                "risk_level": "LOW",
                "risk_score": 0,
                "event_state": "RESOLVED",
                "is_resolved": True,
                "resolution_time": datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
                "duration_seconds": round(transition.duration, 1),
            },
        )
        dispatch_alert(resolved_event, send_telegram=False, verbose=False)

    # ------------------------------------------------------------------
    # Rendering & display
    # ------------------------------------------------------------------

    def _render(self, frame, active_tracks, low_conf, others, now: float) -> None:
        if self.image_zones:
            draw_zones(frame, self.image_zones)
        for track in active_tracks:
            x1, y1, x2, y2 = map(int, track.bbox)
            mov = track.movement
            draw_bounding_box(
                frame=frame,
                x1=x1,
                y1=y1,
                x2=x2,
                y2=y2,
                label=f"ELEPHANT #{track.track_id} | {int(track.confidence * 100)}%",
                color=config.COLOR_ALERT_RED,
                is_target=True,
                sub_label=f"MOVING {mov}" if mov in MOVING_DIRECTIONS else mov,
                trajectory=list(track.history),
            )
        for low in low_conf:
            x1, y1, x2, y2 = low["bbox"]
            draw_bounding_box(
                frame,
                x1,
                y1,
                x2,
                y2,
                label=f"elephant (low conf): {int(low['conf'] * 100)}%",
                color=config.COLOR_WARN_YELLOW,
                is_target=False,
            )
        for obj in others:
            x1, y1, x2, y2 = obj["bbox"]
            draw_bounding_box(
                frame,
                x1,
                y1,
                x2,
                y2,
                label=f"{obj['name']}: {int(obj['conf'] * 100)}%",
                color=config.COLOR_OTHER_OBJ,
                is_target=False,
            )

    def _draw_status(self, frame, active_tracks, now: float, health_snapshot) -> None:
        n = self.consecutive_elephant_frames
        risk = self.current_risk_assessment
        if n >= config.REQUIRED_DETECTIONS:
            if risk and risk.level in (RISK_CRITICAL, RISK_HIGH):
                status_text = f"ELEPHANT CONFIRMED — RISK: {risk.level}"
            else:
                status_text = "ELEPHANT CONFIRMED"
            status_color = config.COLOR_ALERT_RED
        elif n > 0:
            status_text = f"POSSIBLE ELEPHANT ({n}/{config.REQUIRED_DETECTIONS})"
            status_color = config.COLOR_WARN_YELLOW
        else:
            view, why = self._view_state()
            if view != VIEW_CLEAR:  # "no elephant" means little when the camera can't see
                status_text = f"VIEW {view}: {why.upper()}"
                status_color = config.COLOR_WARN_YELLOW
            elif self.detector_idle:
                status_text = "MONITORING (No motion, detector idle)"
                status_color = config.COLOR_SAFE_GREEN
            else:
                status_text = "MONITORING (No Elephant Detected)"
                status_color = config.COLOR_SAFE_GREEN

        since_alert = now - self.last_alert_time
        draw_hud(
            frame=frame,
            status_text=status_text,
            status_color=status_color,
            detection_count=n,
            fps=self.fps,
            cooldown_remaining=max(0.0, config.ALERT_COOLDOWN_SECONDS - since_alert),
            model_name=self.model_label,
            tracking_summary=self.tracker.get_hud_summary(),
            tracked_count=len(active_tracks),
            risk_assessment=risk,
            geo_mode=self.geo_mode,
            health_snapshot=health_snapshot,
        )
        if now < self.alert_banner_until:
            draw_alert_banner(frame, risk_level=risk.level if risk else None)

    def _show(self, frame, announce_quit: bool = True) -> bool:
        """Displays the frame when not headless. Returns False if the user pressed Q."""
        if not self.show:
            return True
        cv2.imshow(WINDOW_TITLE, frame)
        if (cv2.waitKey(1) & 0xFF) in (ord("q"), ord("Q")):
            if announce_quit:
                print("\n[INFO] User requested shutdown. Exiting...")
            return False
        return True
