"""
=============================================================================
🐘 PROJECT ZOGAN — CENTRAL CONFIGURATION
=============================================================================

All configurable parameters for detection, tracking, geofencing, risk
assessment, and alerting.

⚠️ IMPORTANT NOTICES:
  - Camera coordinates below are SIMULATED / DEMO values.
  - Risk scores are prototype decision-support rules, NOT a validated
    wildlife behavioral model.
  - Camera location does NOT equal elephant location.
=============================================================================
"""

import os
from pathlib import Path

from zogan._paths import project_root

# =============================================================================
# 📁 PROJECT PATHS
# =============================================================================
PROJECT_ROOT: Path = project_root()

# =============================================================================
# 🤖 MODEL CONFIGURATION
# =============================================================================
CUSTOM_MODEL_PATH: str = "models/elephant_v2/best.pt"
FALLBACK_CUSTOM_PATH: str = "runs/detect/elephant_v2/weights/best.pt"
# SHA-256 of the approved weights at CUSTOM_MODEL_PATH (elephant_v2). Startup warns and marks the detector
# DEGRADED if the file differs, so a swapped or corrupted model never runs unnoticed. "" disables the check.
# When promoting a model, update both lines together (see models/README.md).
CUSTOM_MODEL_SHA256: str = "3674604550c13e1ef85fbf8c782a4d097dae07f1aac09274dd96bc0c439c49d4"
PRETRAINED_MODEL_PATH: str = "models/yolo26n.pt"
# An installed copy (pip / uv tool) has no models/ folder: the first run downloads the default weights (elephant_v2,
# AGPL-3.0) from this project's GitHub release into MODEL_CACHE_DIR and checks them against CUSTOM_MODEL_SHA256.
# "{version}" is the installed Zogan version. Empty: never download.
MODEL_DOWNLOAD_URL: str = "https://github.com/pritesh-4/Project_Zogan/releases/download/v{version}/elephant_v2.pt"
MODEL_CACHE_DIR: str = os.path.join("~", ".zogan", "models")
USE_CUSTOM_MODEL: bool = True

# Target class name to monitor
TARGET_CLASS: str = "elephant"

# =============================================================================
# 🎯 DETECTION CONFIGURATION
# =============================================================================
# Minimum confidence required to accept a detection (0.0 – 1.0)
CONFIDENCE_THRESHOLD: float = 0.70

# Number of consecutive frames required before confirming a detection
REQUIRED_DETECTIONS: int = 5

# =============================================================================
# 🚨 ALERT CONFIGURATION
# =============================================================================
# Seconds to wait before allowing another alert (prevents spam)
ALERT_COOLDOWN_SECONDS: int = 30

# Identity on every message: which camera, which place. SITE_MAP_URL links to the camera's surveyed location
# (left empty by default so demo coordinates never go out). Times in messages use ALERT_UTC_OFFSET_MINUTES
# (330 = IST; India has no daylight saving) and ALERT_TIMEZONE_LABEL.
DEVICE_ID: str = "zogan-cam-01"
SITE_NAME: str = ""
SITE_MAP_URL: str = ""
ALERT_UTC_OFFSET_MINUTES: int = 330
ALERT_TIMEZONE_LABEL: str = "IST"

# Incident threads (src/zogan/alerts/incidents.py): what remote channels receive. One ALERT per incident, an UPDATE at
# once if the level rises, a REMINDER at most every ALERT_REMINDER_SECONDS while it lasts, and an ALL_CLEAR
# after ALL_CLEAR_QUIET_SECONDS with no elephant seen (a sighting before that continues the incident).
# The local alert log still records every alert decision.
ALERT_REMINDER_SECONDS: float = 600.0
ALL_CLEAR_QUIET_SECONDS: float = 600.0
# Only time the camera was watching counts as quiet: a longer gap between two frames (camera down, clock corrected)
# proves nothing.
ALL_CLEAR_MAX_FRAME_GAP_SECONDS: float = 10.0
# The open incident and the last SYSTEM messages, so a restart keeps acknowledgements and still sends the ALL_CLEAR.
INCIDENT_STATE_FILE: str = os.path.join("logs", "incident_state.json")
# Nobody pressed Acknowledge this long after an incident began: one ESCALATION to operators on the louder
# channels of ALERT_ROUTES['ESCALATION'] (default includes a voice call). 0 turns it off. Needs Telegram buttons.
ALERT_ESCALATE_AFTER_SECONDS: float = 300.0
SYSTEM_ALERT_MIN_INTERVAL_SECONDS: float = 900.0  # Per subsystem: camera/detector OFFLINE and recovery messages

# Shadow mode, for a pilot's first weeks: everything runs and is logged (alerts, clips, incidents, reviews), but no
# alert leaves the device: no Telegram, SMS, call, push, webhook or siren. Only SYSTEM messages (camera offline,
# view blind, clock wrong) still reach the operator chat, and /report from a person still goes out, since a person
# checked it, not the camera. Logged alerts carry "shadow": true. `zogan run --shadow` turns it on for one run.
SHADOW_MODE: bool = False

# Which channels receive which messages (alerts/channels). Unconfigured channels are skipped and logged.
ALERT_ROUTES: dict = {
    "CRITICAL": ["local", "telegram", "ntfy", "sms", "voice", "webhook"],
    "HIGH": ["local", "telegram", "ntfy", "sms", "webhook"],
    "ALL_CLEAR": ["local", "telegram", "ntfy", "sms", "webhook"],
    "SYSTEM": ["telegram", "ntfy"],
    "ESCALATION": ["telegram", "ntfy", "voice"],
    # /report from a person in the bot: no siren or call by default, since nobody has checked it.
    "REPORT": ["telegram", "ntfy", "sms"],
}
REPORT_MIN_INTERVAL_SECONDS: float = 300.0  # One /report per chat in this time, against floods and mistakes

# ntfy phone push (https://ntfy.sh or self-hosted). Use a long random topic: public topics are guessable.
# The token, if the server needs one, goes in .env as NTFY_TOKEN.
NTFY_SERVER: str = "https://ntfy.sh"
NTFY_TOPIC: str = ""

# Local alarm at the site (siren, light board, relay, smart plug, loudspeaker): a command run on this device for
# every routed alert, and LOCAL_ALARM_CLEAR_COMMAND for ALL CLEAR. Works with no internet. The command gets
# ZOGAN_KIND, ZOGAN_LEVEL, ZOGAN_CAMERA, ZOGAN_INCIDENT and ZOGAN_EVENT_ID as environment variables; it should
# return quickly (start the siren in the background). A failed command is not retried.
LOCAL_ALARM_COMMAND: str = ""
LOCAL_ALARM_CLEAR_COMMAND: str = ""

# Webhook: every routed message POSTed to WEBHOOK_URL, as the alert's JSON or as OASIS CAP 1.2 XML (WEBHOOK_FORMAT
# "json" or "cap"), for dashboards, EarthRanger-style systems and CAP aggregators. A bearer token, if the receiver
# needs one, goes in .env as WEBHOOK_TOKEN. CAP_AREA_CIRCLE ("lat,lon radius_km" of the surveyed camera site) adds a
# map area to CAP messages; left empty, only the site name is sent. CAP_SENDER defaults to "<DEVICE_ID>@zogan".
WEBHOOK_URL: str = ""
WEBHOOK_FORMAT: str = "json"
CAP_SENDER: str = ""
CAP_AREA_CIRCLE: str = ""
# Each incident's first CAP message, so UPDATE / ALL CLEAR messages sent after a restart still carry <references>.
CAP_REFERENCES_FILE: str = os.path.join("logs", "cap_references.json")

# Exotel SMS and voice calls (India). Credentials in .env (EXOTEL_SID, EXOTEL_API_KEY, EXOTEL_API_TOKEN).
# SMS needs TRAI DLT registration: ALERT_SMS_TEMPLATE must match the approved template text exactly, with
# {placeholders} filled by src/zogan/alerts/messages.py. Phone numbers are personal data: keep them in device.yaml only.
EXOTEL_API_HOST: str = "api.in.exotel.com"
EXOTEL_SMS_FROM: str = ""
EXOTEL_DLT_ENTITY_ID: str = ""
EXOTEL_DLT_TEMPLATE_ID: str = ""
# {place} is the image zone's local name ("school path"), or "cam <camera>" when the zone has no name.
ALERT_SMS_TEMPLATE: str = "ZOGAN {kind}: elephant {level} near {place}, {site}, {time}. {action}"
ALERT_SMS_RECIPIENTS: list = []
# SMS without internet or DLT: an Android phone at the site with a SIM, running the open-source "SMS Gateway for
# Android" app (Local Server mode), e.g. "http://192.168.43.1:8080". When set, it sends the sms channel instead of
# Exotel. Its username and password go in .env (SMS_GATEWAY_USER, SMS_GATEWAY_PASSWORD). docs/ALERTING.md.
SMS_GATEWAY_URL: str = ""
SMS_RECIPIENTS_FILE: str = os.path.join("logs", "sms_recipients.json")  # numbers added with /addphone; stays local
EXOTEL_CALLER_ID: str = ""
EXOTEL_VOICE_FLOW_URL: str = ""  # Exotel call flow playing a recorded warning in the local language
ALERT_VOICE_RECIPIENTS: list = []

# Attach the event thumbnail (raw frame at confirmation) to Telegram alerts, so the recipient can see the
# animal. Falls back to a text alert if the image is missing. Set False on very slow / metered links.
TELEGRAM_SEND_THUMBNAIL: bool = True
# Two-way Telegram bot (src/zogan/alerts/telegram_bot.py): buttons on alerts (acknowledge, real / false alarm) and commands
# (/status, /last, /clip, /stats). It long-polls Telegram, so it needs no public IP. Only TELEGRAM_CHAT_ID and
# TELEGRAM_EXTRA_CHAT_IDS (.env) may use it. Run one poller per bot token: two would steal each other's updates.
TELEGRAM_BOT_ENABLED: bool = True
TELEGRAM_BUTTONS: bool = True
TELEGRAM_BOT_MAX_COMMAND_AGE_SECONDS: float = 600.0  # Commands queued while the device was off are not replayed
# Who acknowledged which incident, when (append-only audit next to the alert log)
ALERT_ACK_FILE: str = os.path.join("logs", "acks.jsonl")
# Other people and groups can link to the bot with /subscribe and receive alerts (no buttons, no SYSTEM messages).
# Alerts reveal where elephants are, so an admin approves each request unless TELEGRAM_SUBSCRIBE_APPROVAL is False.
TELEGRAM_SUBSCRIPTIONS_ENABLED: bool = True
TELEGRAM_SUBSCRIBE_APPROVAL: bool = True
TELEGRAM_SUBSCRIBERS_FILE: str = os.path.join("logs", "telegram_subscribers.json")  # personal data: stays local
TELEGRAM_MAX_PENDING_REQUESTS: int = 50  # Beyond this, new link requests are refused (spam guard)

# Duration in seconds to display visual alert banner on screen
ALERT_BANNER_DURATION_SECONDS: float = 4.0

# =============================================================================
# 📹 CAMERA CONFIGURATION
# =============================================================================
# Default webcam index (0 is usually the built-in or primary USB camera)
CAMERA_INDEX: int = 0
# Camera source when `zogan run` has no --source: a webcam index ("0") or a stream URL. Put an RTSP URL with a
# password here (device.yaml, readable only by the Zogan user) rather than on the command line, where it shows up in
# process lists, the systemd unit and the Windows task. Logs always show it with the password removed.
CAMERA_SOURCE: str = ""

# =============================================================================
# 🎯 TRACKING CONFIGURATION
# =============================================================================
TRACKER_CONFIG: str = "bytetrack.yaml"
# A track counts as moving when its centre moved more than the larger of these over SMOOTHING_WINDOW_FRAMES:
# a pixel floor against box jitter, and a share of the box height, so a near (large) elephant must move further in
# pixels than a far (small) one. Box height stands in for distance; it is not a measured speed.
MOVEMENT_THRESHOLD_PIXELS: float = 4.0
MOVEMENT_THRESHOLD_BOX_FRACTION: float = 0.1
MAX_POSITION_HISTORY: int = 20  # Bounded history per track
MAX_LOST_FRAMES: int = 30  # Frames before evicting lost track (~1s at 30fps)
SMOOTHING_WINDOW_FRAMES: int = 5  # Multi-frame smoothing window

# =============================================================================
# 📍 SIMULATED CAMERA LOCATION
# =============================================================================
# Demo coordinates — NOT a real user's private location
CAMERA_LATITUDE: float = 20.123456
CAMERA_LONGITUDE: float = 85.123456

# Simulated elephant GPS (demo only), used when no IMAGE_ZONES are drawn. Off: a real camera must never score risk
# from invented positions. `zogan run --simulate` turns it on for one run.
DEFAULT_SIMULATION_MODE: bool = False

# =============================================================================
# 🖼️ IMAGE-SPACE ZONES (real geometry; replaces simulated GPS when set)
# =============================================================================
# Per-camera polygons in normalized image coordinates (x, y in 0–1, y down).
# Draw them with: zogan zones --source <camera or video>
# Example entry: {"name": "village edge", "type": "VILLAGE", "polygon": [[0, 0.7], [1, 0.7], [1, 1], [0, 1]]}
# Types: VILLAGE (protected), BUFFER (warning), FOREST (monitoring). Empty = no image zones.
IMAGE_ZONES: list = []
# Approach trend: change in image distance to the VILLAGE zone, as a fraction of the frame diagonal,
# below which the elephant counts as STABLE (filters box jitter).
IMAGE_TREND_STABILITY_FRACTION: float = 0.02

# =============================================================================
# 🗺️ GEOFENCING ZONE DEFINITIONS (simulation / demo)
# =============================================================================
# Protected Village Center (approx. 600m South-West of camera)
VILLAGE_CENTER_LAT: float = 20.119000
VILLAGE_CENTER_LON: float = 85.119000
VILLAGE_RADIUS_METERS: float = 300.0

# Buffer Zone (concentric warning perimeter from village center)
BUFFER_RADIUS_METERS: float = 800.0

# Forest Monitoring Zone (concentric monitoring perimeter)
FOREST_RADIUS_METERS: float = 2000.0

# =============================================================================
# ⚖️ RULE-BASED RISK ENGINE 2.0 & THREAT ASSESSMENT CONFIGURATION (PHASE 7)
# =============================================================================
# Score-to-level threshold mapping (0–100)
RISK_LEVEL_LOW_MAX: int = 24  # 0 - 24:   LOW (Monitoring)
RISK_LEVEL_MEDIUM_MAX: int = 49  # 25 - 49:  MEDIUM (Warning)
RISK_LEVEL_HIGH_MAX: int = 74  # 50 - 74:  HIGH (Local Alert)
# 75 - 100: CRITICAL (Emergency)

# Multi-Signal Factor Point Caps (Bounded contribution per signal)
MAX_ZONE_POINTS: int = 40
MAX_PROXIMITY_POINTS: int = 25
MAX_TREND_POINTS: int = 20
MAX_PERSISTENCE_POINTS: int = 20
MAX_GROUP_POINTS: int = 10
MAX_CONFIDENCE_POINTS: int = 10
MAX_DURATION_POINTS: int = 10
MAX_HISTORY_POINTS: int = 5

# Temporal Persistence Thresholds (Frames)
PERSISTENCE_CONFIRMATION_FRAMES: int = 5  # Frames required to confirm detection
PERSISTENCE_STRONG_FRAMES: int = 10  # Frames for elevated persistence evidence

# Evidence Requirements & Safety Safeguards
CRITICAL_REQUIRES_PERSISTENCE: bool = True  # Single-frame detection cannot produce CRITICAL
CRITICAL_MIN_CONFIDENCE: float = 0.70  # Minimum confidence required for CRITICAL
CRITICAL_MAX_DISTANCE_METERS: float = 300.0  # Max distance to protected zone for CRITICAL
SINGLE_FRAME_RISK_CAP: str = "MEDIUM"  # Risk level ceiling for unconfirmed single-frame detections

# Duration Thresholds in Risk Area (Seconds)
DURATION_ELEVATED_SECONDS: float = 10.0  # Dwell time in risk area before duration points apply
DURATION_CRITICAL_SECONDS: float = 30.0  # Sustained dwell time threshold

# Herd Configuration
HERD_ENABLED: bool = True
HERD_THRESHOLD: int = 4  # Elephants tracked together that score as a large herd (2 or more score as a group)

# Movement Trend Configuration
MOVEMENT_RISK_ENABLED: bool = True
TREND_STABILITY_THRESHOLD_METERS: float = 15.0
TREND_WINDOW_SIZE: int = 4

# Alert Policy Configuration (Decoupled from Risk Engine)
ALERT_ON_LEVELS: list = ["HIGH", "CRITICAL"]
ESCALATION_COOLDOWN_BYPASS: bool = True  # Allow immediate alert if risk level escalates

# Stateful Event Lifecycle Configuration
EVENT_RESOLUTION_FRAMES: int = 30  # Consecutive missed frames before marking event RESOLVED (~1s at 30fps)
EVENT_RESOLUTION_SECONDS: float = 2.0  # Time without detection before closing event

# =============================================================================
# 🩺 SYSTEM HEALTH & OBSERVABILITY CONFIGURATION (PHASE 8)
# =============================================================================
# Frame Freshness Thresholds (seconds since last successful frame)
HEALTH_FRESHNESS_DEGRADED_SECONDS: float = 1.5  # Freshness latency above this marks pipeline DEGRADED
HEALTH_FRESHNESS_OFFLINE_SECONDS: float = 5.0  # Freshness latency above this marks camera OFFLINE

# FPS Thresholds & Smoothing
HEALTH_FPS_MINIMUM_HEALTHY: float = 12.0  # FPS below this threshold marks system DEGRADED
HEALTH_FPS_WINDOW_SIZE: int = 30  # Rolling frame window for stable FPS measurement

# Failure & Error Thresholds
HEALTH_MAX_CONSECUTIVE_FRAME_FAILURES: int = 5  # Consecutive frame read drops before DEGRADED
HEALTH_MAX_CONSECUTIVE_FRAME_FAILURES_OFFLINE: int = 20  # Read drops before marking camera OFFLINE
HEALTH_MAX_CONSECUTIVE_ERRORS_DEGRADED: int = 3  # Consecutive subsystem errors before DEGRADED
HEALTH_MAX_CONSECUTIVE_ERRORS_OFFLINE: int = 10  # Consecutive subsystem errors before OFFLINE
HEALTH_MAX_ERROR_HISTORY: int = 20  # Maximum bounded error records kept in memory

# Heartbeat & Logging
HEALTH_HEARTBEAT_TIMEOUT_SECONDS: float = 5.0  # Time without pipeline pulse before watchdog timeout

# =============================================================================
# 📊 LOGGING & OFFLINE QUEUE CONFIGURATION (PHASE 9)
# =============================================================================
LOG_DIR: str = "logs"
ALERT_LOG_FILE: str = os.path.join(LOG_DIR, "alerts.jsonl")
ALERT_QUEUE_FILE: str = os.path.join(LOG_DIR, "delivery_queue.jsonl")
# alerts.jsonl moves to alerts.jsonl.1 (then .2, ...) at this size, so an unattended device never fills its disk.
# History, the bot and `zogan review` read the backups too. 0 disables rotation.
ALERT_LOG_MAX_BYTES: int = 10_000_000
ALERT_LOG_BACKUPS: int = 5  # Older backups are deleted (at least 1 is kept)
OFFLINE_QUEUE_ENABLED: bool = True
ALERT_QUEUE_MAX_SIZE: int = (
    1000  # Bounded entries; finished deliveries are pruned first, then the oldest low-level ones
)
# Retries are bounded by age, not count: a rural link can be down for an hour, and the alert still matters.
ALERT_RETRY_LIMIT: int = 0  # Max attempts per delivery; 0 = no count limit (ALERT_MAX_DELIVERY_AGE_SECONDS applies)
ALERT_MAX_DELIVERY_AGE_SECONDS: float = 6 * 3600.0  # Give up on a delivery this long after it was queued
ALERT_RETRY_BASE_DELAY_SECONDS: float = 2.0  # Initial exponential backoff delay
ALERT_RETRY_BACKOFF_FACTOR: float = 2.0  # Exponential multiplier (2s, 4s, 8s, ...)
ALERT_RETRY_MAX_DELAY_SECONDS: float = 300.0  # Backoff cap, so a restored link is used within 5 minutes
ALERT_DELIVERY_TIMEOUT_SECONDS: float = 3.0  # Fast timeout so video processing is never blocked
ALERT_RETRY_POLL_SECONDS: float = 5.0  # Background delivery worker: how often it retries queued deliveries
ALERT_SHUTDOWN_FLUSH_SECONDS: float = 10.0  # On exit, time allowed to send what is still pending
ALERT_STALE_SECONDS: float = 120.0  # Messages delivered later than this are marked DELAYED with the sighting time

# Dead-man's switch: an external monitor (Healthchecks.io, self-hosted Uptime Kuma push monitor) expects a
# ping every interval and alerts when pings stop -- a dead device cannot report its own death. "" = off.
HEARTBEAT_URL: str = ""
HEARTBEAT_INTERVAL_SECONDS: float = 300.0
HEARTBEAT_RETRY_SECONDS: float = 60.0  # After a failed ping, try again this soon instead of a full interval

# =============================================================================
# CAMERA VISIBILITY ("can the camera see?", src/zogan/ai/visibility.py)
# =============================================================================
# In fog, dust, heavy rain, darkness or with a blocked/moved lens the detector sees nothing, which looks exactly
# like "no elephant". The monitor marks the view CLEAR / POOR / BLIND; BLIND tells operators (SYSTEM message),
# makes health DEGRADED and holds the ALL CLEAR. Contrast/sharpness thresholds are ratios to the reference view
# (VISIBILITY_REFERENCE_IMAGE, saved by src/zogan/commands/draw_zones.py); the ABS_ ones apply without a reference.
# DARK and SHARPNESS levels: where elephant_v2 lost 20 % (POOR) / 50 % (BLIND) of its elephants in `zogan
# weather-benchmark` (synthetic weather, 2026-12-16; models/elephant_v2/README.md). Synthetic fog and dust never cost
# 20 %, so CONTRAST stays at its cautious starting value; ABS_, BLOCKED and MOVED are untested starting values.
# Heavy rain, snow and compression hurt detection without moving these metrics. Tune per site from field footage.
VISIBILITY_ENABLED: bool = True
VISIBILITY_CHECK_SECONDS: float = 2.0  # Sample interval
VISIBILITY_SUSTAIN_SECONDS: float = 120.0  # A condition must hold this long before the state changes
VISIBILITY_REFERENCE_IMAGE: str = ""  # This camera's clear view; zones are drawn on it
VISIBILITY_DARK_POOR: float = 53.0  # Mean brightness (0-255) below which the view is POOR
VISIBILITY_DARK_BLIND: float = 40.0
VISIBILITY_CONTRAST_POOR: float = 0.5  # Contrast as a fraction of the reference view
VISIBILITY_CONTRAST_BLIND: float = 0.25
VISIBILITY_ABS_CONTRAST_POOR: float = 20.0  # Without a reference: RMS contrast of the gray image
VISIBILITY_ABS_CONTRAST_BLIND: float = 10.0
VISIBILITY_SHARPNESS_POOR: float = 0.23  # Sharpness (Laplacian variance) as a fraction of the reference view
VISIBILITY_SHARPNESS_BLIND: float = 0.11
VISIBILITY_ABS_SHARPNESS_POOR: float = 40.0
VISIBILITY_ABS_SHARPNESS_BLIND: float = 10.0
VISIBILITY_BLOCKED_POOR: float = 0.35  # Share of the view that is dark and textureless
VISIBILITY_BLOCKED_BLIND: float = 0.6
VISIBILITY_MOVED_SHIFT: float = 0.05  # View shifted by this fraction of the width against the reference
VISIBILITY_MOVED_MIN_MATCH: float = 0.05  # Or the view no longer correlates with the reference at all

# Event Clips (Phase 3): raw video around each confirmed elephant, for review and training data
EVENT_CLIPS_ENABLED: bool = True
EVENT_CLIP_DIR: str = os.path.join(LOG_DIR, "clips")
# Human verdicts on alerts (src/zogan/alerts/review.py), append-only next to the alert log, which is never rewritten.
ALERT_REVIEW_FILE: str = os.path.join(LOG_DIR, "reviews.jsonl")
EVENT_CLIP_PRE_SECONDS: float = 5.0  # Rolling buffer kept in memory (JPEG-encoded) before the trigger
EVENT_CLIP_POST_SECONDS: float = 10.0  # Keep recording this long after the elephant was last confirmed
EVENT_CLIP_MAX_SECONDS: float = 120.0  # Hard cap on one clip's length
EVENT_CLIP_MAX_DISK_MB: float = 2048.0  # Oldest clips deleted before a new one starts once over this

# Privacy (src/zogan/ai/privacy.py, docs/PRIVACY.md; India's DPDP Act 2023): people are pixelated in everything stored
# as a picture (event clips, alert thumbnails, uncertain frames), found with the COCO "person" class of
# PRIVACY_PERSON_MODEL at a low confidence, so doubt blurs. If that model cannot run, the image or clip is not kept.
# Best effort: a far, hidden or dark person can be missed. Clips, thumbnails and uncertain frames older than
# PRIVACY_RETENTION_DAYS are deleted (0 = keep until the disk quotas); copy what training needs before then.
PRIVACY_BLUR_PEOPLE: bool = True
PRIVACY_PERSON_MODEL: str = PRETRAINED_MODEL_PATH
# An installed copy downloads the default person model at startup, like MODEL_DOWNLOAD_URL, and keeps it only if it
# matches this SHA-256. Empty URL: never download.
PRIVACY_PERSON_MODEL_URL: str = "https://github.com/pritesh-4/Project_Zogan/releases/download/v{version}/yolo26n.pt"
PRIVACY_PERSON_MODEL_SHA256: str = "9b09cc8bf347f0fc8a5f7657480587f25db09b34bf33b0652110fb03a8ad4fef"
PRIVACY_PERSON_CONFIDENCE: float = 0.25
PRIVACY_DETECT_EVERY_N_FRAMES: int = 3  # In clips; boxes of the last two looks cover the frames between
PRIVACY_RETENTION_DAYS: float = 30.0

# Uncertain frames (src/zogan/ai/uncertain_frames.py): frames with a possible elephant below CONFIDENCE_THRESHOLD and
# no confirmed one, saved with pre-labels as a `zogan build-dataset` source for labelling and retraining. They stay on
# this device; the frames may show people, so treat the folder like the event clips.
UNCERTAIN_FRAMES_ENABLED: bool = True
UNCERTAIN_FRAME_DIR: str = os.path.join(LOG_DIR, "uncertain")
UNCERTAIN_MIN_CONFIDENCE: float = 0.40  # Below this a box is mostly noise
UNCERTAIN_MIN_INTERVAL_SECONDS: float = 5.0  # At most one frame per this many seconds
UNCERTAIN_REPEAT_SECONDS: float = 600.0  # Boxes at a spot saved within this long are not saved again
UNCERTAIN_MAX_DISK_MB: float = 500.0  # Oldest frames deleted once over this

# Motion gate (src/zogan/ai/motion.py): skip the detector on frames where nothing moved, to save CPU and power on
# solar/battery sites. Off by default: a skipped frame is one where an elephant cannot be seen. When on, the detector
# still runs on every frame for MOTION_GATE_HOLD_SECONDS after motion or any elephant, and at least every
# MOTION_GATE_MAX_SKIP_SECONDS on a still view (the most a still elephant's detection is delayed).
MOTION_GATE_ENABLED: bool = False
MOTION_GATE_WIDTH: int = 320  # Frames are compared at this width (grayscale, blurred)
MOTION_GATE_PIXEL_DELTA: int = 25  # Gray-level change (0-255) that counts as a changed pixel; above IR sensor noise
MOTION_GATE_MIN_AREA: float = 0.001  # Share of changed pixels that counts as motion (a far elephant is ~0.1 %)
MOTION_GATE_HOLD_SECONDS: float = 30.0
MOTION_GATE_MAX_SKIP_SECONDS: float = 2.0

# Camera Recovery Configuration
CAMERA_RECONNECT_ENABLED: bool = True
# Live cameras and streams: always process the newest frame (src/zogan/ai/latest_frame.py). Without it a detector
# slower than the camera works through queued frames and falls behind the live scene. Video files are unaffected.
CAMERA_LATEST_FRAME_ONLY: bool = True
# Live cameras: 0 = keep reconnecting forever (operators get OFFLINE once, then RECOVERED). A number stops the
# program after that many failed attempts, leaving the restart to systemd or the Windows task.
CAMERA_MAX_RECONNECT_ATTEMPTS: int = 0
CAMERA_RECONNECT_DELAY_SECONDS: float = 1.0  # First wait; doubles each attempt up to the maximum below
CAMERA_RECONNECT_MAX_DELAY_SECONDS: float = 60.0

# Detector Recovery Configuration
DETECTOR_MAX_CONSECUTIVE_FAILURES: int = 3  # Consecutive exceptions before marking FAILED

# =============================================================================
# 🎨 DISPLAY COLORS (BGR format for OpenCV)
# =============================================================================
COLOR_ALERT_RED = (0, 0, 255)
COLOR_WARN_YELLOW = (0, 215, 255)
COLOR_SAFE_GREEN = (0, 255, 0)
COLOR_OTHER_OBJ = (255, 180, 0)
COLOR_TEXT_WHITE = (255, 255, 255)
COLOR_OVERLAY_BG = (25, 25, 25)
