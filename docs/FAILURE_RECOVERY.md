# Project Zogan — Phase 9: Offline-First Operation & Failure Recovery

This document details the architectural reliability layer implemented in Phase 9 for **Project Zogan**.

The core objective is to ensure that temporary hardware, network, software, or remote API failures do not disrupt monitoring or result in lost incident data.

---

## 1. Fundamental Principle: Local-First Event Persistence

> **LOCAL EVENT DATA MUST NEVER DEPEND ON REMOTE NETWORK AVAILABILITY.**

When a confirmed elephant encounter occurs:
1. **Create the Event**: A structured `AlertEvent` is constructed with spatial risk analysis, track telemetry, and a stable UUID (`event_id`).
2. **Persist Locally First**: The event is synchronously written to local disk storage (`logs/alerts.jsonl`) via atomic append. At `ALERT_LOG_MAX_BYTES` (10 MB) the file moves to `alerts.jsonl.1` (up to `ALERT_LOG_BACKUPS`, 5, are kept, so the log never fills the disk); history, the bot and `zogan review` read the backups too.
3. **Attempt Remote Notification**: Only after local storage is guaranteed does the system attempt remote notifications (such as Telegram).

```
   Detection & Tracking
           ↓
   Risk Assessment Engine
           ↓
      Event Creation
           ↓
[1] LOCAL PERSISTENCE FIRST ──> logs/alerts.jsonl (Zero Network Dependency)
           ↓
[2] REMOTE TELEGRAM ATTEMPT ──> Timeout: 3.0s (Non-blocking)
           ↓
       (Failure?)
           ↓
[3] PERSISTENT OFFLINE QUEUE ──> logs/delivery_queue.jsonl
           ↓
[4] BACKGROUND RETRY WORKER ──> Capped exponential backoff (2s, 4s, ... 5 min), for up to 6 hours
```

If the internet is severed, Telegram servers are down, or API limits are exhausted:
- **Zero events are lost.**
- The incident is permanently recorded locally.
- The event is scheduled in the offline queue for deferred delivery.

---

## 2. Alert Delivery State Model

Delivery state is tracked separately from threat assessment. An event being `HIGH RISK` is completely orthogonal to whether remote notification succeeded.

The following delivery states are supported on `AlertEvent`:

| State | Description |
|---|---|
| `PENDING` | Created and persisted locally; awaiting initial remote delivery or enqueued in offline queue. |
| `SENT` | Successfully delivered to remote endpoint (e.g. Telegram confirmed HTTP 200). |
| `RETRYING` | Remote delivery attempt failed; awaiting next scheduled backoff retry. |
| `FAILED` | Given up: permanent error, too old (`ALERT_MAX_DELIVERY_AGE_SECONDS`) or attempt limit. |
| `NOT_CONFIGURED` | Remote service is not configured (e.g. missing environment credentials). |
| `SKIPPED` | Event risk level is below remote notification threshold (e.g. `LOW` or `MEDIUM`). |

Each `AlertEvent` maintains:
- `delivery_status`: One of the states above.
- `delivery_attempts`: Count of attempted deliveries.
- `last_delivery_attempt`: ISO-8601 timestamp of most recent attempt.
- `delivery_error`: Sanitized error message if delivery failed.

---

## 3. Persistent Offline Delivery Queue

The offline queue (`alerts.queue.PersistentAlertQueue`) manages deferred deliveries:

- **Disk Persistence**: Stored as JSON Lines in `logs/delivery_queue.jsonl`.
- **Process Restart Survival**: Survives process crashes and restarts. When Zogan starts up, any pending items are restored into memory.
- **Power-cut safe writes**: every change is written to a unique temp file, fsynced, then swapped in with `os.replace` (and the folder fsynced on Linux), under a reentrant lock. The file on disk is always one whole version. `logs/alerts.jsonl` is fsynced after every line too.
- **Failed saves are visible**: if the queue cannot be written (disk full, read-only card) the deliveries stay in memory and are still retried, and alert delivery health turns DEGRADED with "Offline queue not saved to disk" until a save works again.
- **Corrupt lines are kept**: lines that cannot be read at startup are moved to `logs/delivery_queue.jsonl.corrupt` with a warning, never silently dropped.
- **Why JSON Lines and not SQLite**: one process writes the queue, it holds at most `ALERT_QUEUE_MAX_SIZE` small items, and each write replaces the whole file atomically; SQLite would add a dependency and WAL tuning for no extra safety at this size.
- **One item per delivery**:
  - Items are keyed by `alerts.models.delivery_key`: the event id, plus the message kind and sequence for incident messages, plus the channel and recipient when not Telegram.
  - An incident's ALERT and its later UPDATE (HIGH → CRITICAL) are separate items, so an escalation is never swallowed while the first alert waits in the queue.
  - Each channel and phone number retries on its own.
  - Re-enqueuing the same delivery updates it rather than duplicating it.
  - Queue files written before channels existed load as Telegram items.
- **Bounded Capacity**:
  - `ALERT_QUEUE_MAX_SIZE` (default: 1000) is enforced by pruning finished (`SENT`/`FAILED`) items first.
  - Only then is an undelivered alert dropped: the oldest of the lowest level, with a warning in the log. A new alert never pushes out one of a higher level: if the queue is full of more urgent alerts, the new one is not queued (marked `FAILED`) instead.
- **Severity order**: When the link returns, CRITICAL deliveries go out before HIGH ones.

---

## 4. Retry Policy: Bounded by Age, Not Attempt Count

Rural links drop for minutes or hours, and an alert still matters when the link returns. The old policy marked an alert `FAILED` after 3 attempts, about 6 seconds offline; that is gone. Retries are now bounded by time:

- **Formula**:
  $$\text{Delay} = \min(\text{max\_delay}, \text{base\_delay} \times \text{backoff\_factor}^{(\text{attempts} - 1)})$$
- **Defaults**:
  - `ALERT_RETRY_BASE_DELAY_SECONDS = 2.0`
  - `ALERT_RETRY_BACKOFF_FACTOR = 2.0`
  - `ALERT_RETRY_MAX_DELAY_SECONDS = 300`: a restored link is used within 5 minutes.
  - `ALERT_MAX_DELIVERY_AGE_SECONDS = 21600`: after 6 hours the delivery is marked `FAILED`, before another attempt is made and whether or not its channel is still configured. So a device switched on after weeks does not send old alerts as news. If the device clock is corrected while Zogan runs, alerts queued in that run move with it.
  - `ALERT_RETRY_LIMIT = 0`: no attempt-count limit. Set a number to restore one.
- **Permanent errors fail at once**: HTTP 400/401/403/404 (bad token, unknown chat, bad request) cannot succeed on retry and are marked `FAILED` immediately, with the error in the queue file.
- **Rate limits are honoured**: a 429 response's `retry_after` (Telegram) or `Retry-After` header delays the next attempt at least that long.
- **Late delivery is labelled**: a message delivered more than `ALERT_STALE_SECONDS` after the sighting starts with `DELAYED: seen 14:32 IST (47 min ago)`.

---

## 5. Non-Blocking Execution Guarantee

Remote alert delivery must **never** stall the video detection loop. Waiting 10 seconds for a Telegram request would cause hundreds of camera frames to be dropped, compromising safety.

Zogan guarantees non-blocking operation via two mechanisms:
1. **Fast Delivery Timeouts**: Synchronous network calls are capped at `ALERT_DELIVERY_TIMEOUT_SECONDS = 3.0`.
2. **Asynchronous Dispatch Worker**: In `src/zogan/ai/pipeline.py`, alert dispatches use `async_delivery=True`, submitting remote network requests to a background `ThreadPoolExecutor`. The video frame capture and risk processing continue immediately without interruption.
3. **Background Delivery Worker**: `alerts.dispatcher.DeliveryWorker`, a thread started by `Pipeline.run()`, retries queued deliveries every `ALERT_RETRY_POLL_SECONDS` (5 s), independent of the video loop. Alerts therefore still go out when the link returns even if the camera has stalled. Its first pass at startup sends what a previous run left in the queue.
4. **Bounded shutdown flush**: `Pipeline.close()` gives in-flight sends and ready retries up to `ALERT_SHUTDOWN_FLUSH_SECONDS` (10 s); whatever is still undelivered stays in the queue for the next start. Ctrl+C and SIGTERM (`systemctl stop`, a reboot, `docker stop`) both do this. A first send that is still in flight when the power is cut is not in the queue yet: the local log keeps that alert, but the message can be lost.
5. **Heartbeat**: the worker pings `HEARTBEAT_URL` while the pipeline is not OFFLINE, so an external monitor notices a dead device (see [ALERTING.md](ALERTING.md)).

---

## 6. Camera Input Recovery

Live video capture is prone to temporary USB disconnections, network RTSP drops, or driver resets:

1. **Failure Detection**: When `camera.read()` returns `False`, the stream is flagged.
2. **Degraded State**: Health monitoring logs the drop and marks input status as `DEGRADED`.
3. **Recovery Loop**: If `CAMERA_RECONNECT_ENABLED = True`, Zogan releases the handle and reconnects, waiting `CAMERA_RECONNECT_DELAY_SECONDS` (1 s) and doubling the wait each attempt up to `CAMERA_RECONNECT_MAX_DELAY_SECONDS` (60 s). It keeps trying for as long as it takes (`CAMERA_MAX_RECONNECT_ATTEMPTS = 0`) and feeds the systemd watchdog while it waits. A camera that is down when Zogan starts is waited for the same way, with the bot and alert delivery already running.
4. **Operators are told once**: when health turns OFFLINE, operators get one SYSTEM message, and a RECOVERED message once frames flow again. Restarting the program instead would reset the rate limit (one OFFLINE per restart) and never send RECOVERED, which is why the loop stays in the process.
5. **Optional stop**: set `CAMERA_MAX_RECONNECT_ATTEMPTS` to a number to stop after that many failures and leave the restart to systemd or the Windows task.

*Note: For recorded video replay files (`.mp4`), end-of-file is detected naturally without initiating reconnection attempts.*

---

## 7. Detector Safe Failure

If the YOLO neural network encounters an inference exception (e.g., CUDA OOM, corrupted frame buffer, or memory allocation error):

1. **Consecutive Failure Tracking**: Zogan tracks consecutive inference failures and total failures.
2. **Subsystem Degradation**: A single exception flags the detector as `DEGRADED` in health monitoring.
3. **Critical Threshold**: If consecutive failures reach `DETECTOR_MAX_CONSECUTIVE_FAILURES = 3`, detector status transitions to `FAILED` and overall system health becomes `OFFLINE`.
4. **Safe Failure Semantics (No False "All Clear")**:
   - `consecutive_elephant_frames` is **NOT** reset to 0 (which would falsely report "Monitoring - No Elephant Detected").
   - The system does **NOT** invent a `LOW` risk assessment.
   - The HUD explicitly displays `DETECTOR DEGRADED` or `DETECTOR FAILED` in high-visibility colors.
5. **Operators are told**: when Zogan stops because of a fault (detector `FAILED`, an unexpected error, a camera given up on), it sends one SYSTEM message and exits with code 1, so systemd or the Windows task restarts it. The rate limit (`SYSTEM_ALERT_MIN_INTERVAL_SECONDS`) survives restarts, so a restart loop does not flood the operators.

### Incidents survive a restart

The open incident is kept in `logs/incident_state.json`. After a restart within 6 hours, acknowledgement, reminders and escalation carry on, and the ALL CLEAR is still sent (which also runs `LOCAL_ALARM_CLEAR_COMMAND`, so a siren is switched off). Up to a minute of progress can be lost. The time Zogan was not running never counts as quiet time.

### Contact lists

`logs/telegram_subscribers.json` and `logs/sms_recipients.json` are written with fsync and an atomic rename. A damaged file is renamed to `<file>.corrupt-<time>` with an error in the log, and never overwritten.

---

## 8. System Health & Observability Integration

Phase 9 integrates network and queue observability directly into the Phase 8 `SystemHealthMonitor`:

- **Natural Connectivity Detection**: Zogan avoids wasteful periodic internet pings. Network connectivity is inferred naturally from actual delivery results (`NETWORK_AVAILABLE` on success, `NETWORK_UNAVAILABLE` on failure).
- **Subsystem Metrics**:
  - `network_status`: `AVAILABLE` / `UNAVAILABLE` / `UNKNOWN`
  - `alert_delivery_status`: `HEALTHY` / `DEGRADED` / `FAILED`
  - `pending_alert_count`: Integer count of queued events
- **HUD Indicator**: The live video overlay dynamically displays offline status and pending alerts:
  ```
  SYS: DEGRADED (ONLINE) | NET:OFF | Q:3 | FPS: 28.4
  ```
  This immediately informs operators: *Local detection and tracking are operating normally, but remote alerts are currently queued for retry.*

---

## 9. Configuration Reference

All settings reside centrally in `src/zogan/config/settings.py` (with override support via environment variables):

```python
# -----------------------------------------------------------------------------
# OFFLINE QUEUE & RETRY POLICY (PHASE 9)
# -----------------------------------------------------------------------------
ALERT_QUEUE_FILE: str = "logs/delivery_queue.jsonl"
OFFLINE_QUEUE_ENABLED: bool = True
ALERT_QUEUE_MAX_SIZE: int = 1000
ALERT_RETRY_LIMIT: int = 0  # 0 = bounded by age only
ALERT_MAX_DELIVERY_AGE_SECONDS: float = 21600.0  # 6 hours
ALERT_RETRY_BASE_DELAY_SECONDS: float = 2.0
ALERT_RETRY_BACKOFF_FACTOR: float = 2.0
ALERT_RETRY_MAX_DELAY_SECONDS: float = 300.0
ALERT_DELIVERY_TIMEOUT_SECONDS: float = 3.0
ALERT_RETRY_POLL_SECONDS: float = 5.0
ALERT_SHUTDOWN_FLUSH_SECONDS: float = 10.0
ALERT_STALE_SECONDS: float = 120.0

# -----------------------------------------------------------------------------
# CAMERA RECOVERY POLICY (PHASE 9)
# -----------------------------------------------------------------------------
CAMERA_RECONNECT_ENABLED: bool = True
CAMERA_MAX_RECONNECT_ATTEMPTS: int = 0  # 0 = keep trying
CAMERA_RECONNECT_DELAY_SECONDS: float = 1.0  # first wait, doubles each attempt
CAMERA_RECONNECT_MAX_DELAY_SECONDS: float = 60.0

# -----------------------------------------------------------------------------
# DETECTOR RECOVERY POLICY (PHASE 9)
# -----------------------------------------------------------------------------
DETECTOR_MAX_CONSECUTIVE_FAILURES: int = 3
```

---

## 10. Automated Testing Coverage

The Phase 9 test suite (`tests/test_offline_recovery.py`) validates all 20 required resilience scenarios without requiring physical cameras, internet connectivity, or GPU hardware:

1. `test_1_event_saved_before_alert_delivery`: Verified local disk write strictly precedes remote call.
2. `test_2_successful_delivery`: Full delivery cycle with state `SENT`.
3. `test_3_network_failure`: Network timeouts preserve local data and enqueue for retry.
4. `test_4_telegram_api_failure`: API error handling and status tracking.
5. `test_5_missing_telegram_credentials`: Graceful non-crashing fallback with `NOT_CONFIGURED`.
6. `test_6_retry_mechanism`: Queue draining delivers pending items when connection returns.
7. `test_7_retry_limit_bounded`: Attempts strictly capped by `ALERT_RETRY_LIMIT`.
8. `test_8_exponential_backoff_behavior`: Mathematical verification of exponential delay growth.
9. `test_9_queue_file_persistence`: File-backed JSON Lines disk inspection.
10. `test_10_queue_recovery_after_restart`: Persistence across simulated process restarts.
11. `test_11_event_deduplication_stable_id`: Stable UUID preservation preventing duplicate alerts.
12. `test_12_queue_cleanup_and_bounds`: Queue capacity limiting and pruning.
13. `test_13_camera_temporary_failure_degraded`: Frame drop handling in health monitor.
14. `test_14_camera_recovery_healthy`: Stream reconnection restoring `ONLINE` health.
15. `test_15_detector_temporary_failure_safe`: Recoverable inference exception isolation.
16. `test_16_detector_repeated_failure_limit`: Repeated failure transitioning to `FAILED`.
17. `test_17_system_health_integration_offline_queue`: Degraded state tracking during network outages.
18. `test_18_no_event_loss_across_failures`: 100% event retention under network blackout.
19. `test_19_no_false_low_risk_after_detector_failure`: Safe failure semantics.
20. `test_20_detection_pipeline_continues_while_remote_delivery_fails`: Non-blocking async dispatch.

Run the whole suite with `pytest`.

---

## 11. Known Limitations & Future Improvements

1. **Single-Node Queue**: The queue is currently local to the edge device. In multi-camera edge clusters, a shared decentralized queue (e.g. SQLite WAL or MQTT edge broker) could coordinate alerts across physical devices.
2. **Cellular/Satellite Latency**: In extreme wilderness deployments with satellite backhaul, base delay and backoff factors may be adjusted to accommodate high-latency, intermittent uplink bursts.
