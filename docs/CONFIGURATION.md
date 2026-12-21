# Configuration

All defaults live in `src/zogan/config/settings.py`. Override them per device in `config/device.yaml` (or a file named by `$ZOGAN_DEVICE_CONFIG`); values are type-checked. Secrets go only in `.env`.

| Setting | Default | Meaning |
|:---|:---|:---|
| `CONFIDENCE_THRESHOLD` | 0.70 | Minimum detection confidence |
| `REQUIRED_DETECTIONS` | 5 | Frames in a row before a sighting is confirmed |
| `IMAGE_ZONES` | `[]` | Zones drawn on the image (`zogan zones`) |
| `ALERT_ROUTES` | per level | Which channels get which messages |
| `ALERT_REMINDER_SECONDS` | 600 | Time between reminders |
| `ALL_CLEAR_QUIET_SECONDS` | 600 | Quiet time before the all-clear |
| `ALERT_ESCALATE_AFTER_SECONDS` | 300 | No acknowledgement this long → escalate (0 = off) |
| `ALERT_MAX_DELIVERY_AGE_SECONDS` | 21600 | How long failed deliveries are retried (6 h) |
| `TELEGRAM_BOT_ENABLED` | true | Start the bot with the camera |
| `TELEGRAM_BUTTONS` | true | Acknowledge / review buttons on operator alerts |
| `TELEGRAM_SUBSCRIPTIONS_ENABLED` | true | Allow `/subscribe` |
| `TELEGRAM_SUBSCRIBE_APPROVAL` | true | Operators approve each request |
| `EVENT_CLIP_*` | 5 s / 10 s | Clip length and disk quota |
| `UNCERTAIN_FRAMES_ENABLED` | true | Save below-threshold elephant frames for labelling (`logs/uncertain/`) |
| `UNCERTAIN_MIN_CONFIDENCE` | 0.40 | Lowest confidence saved; `UNCERTAIN_MAX_DISK_MB` (500) caps the folder |
| `MOTION_GATE_ENABLED` | false | Skip the detector on still frames to save power (`MOTION_GATE_*` tune it) |
| `MOVEMENT_THRESHOLD_BOX_FRACTION` | 0.1 | Moving = centre moved more than this share of the box height (floor: `MOVEMENT_THRESHOLD_PIXELS`, 4 px) |
| `DEVICE_ID`, `SITE_NAME` | | Shown in every message |
| `CAMERA_SOURCE` | empty | Camera when `zogan run` has no `--source`: an RTSP URL (keep its password here, not on the command line) or an index |
| `CAMERA_INDEX` | 0 | Webcam when there is no `--source` and no `CAMERA_SOURCE` |
| `DEFAULT_SIMULATION_MODE` | false | Simulated elephant GPS when no zones are drawn; demos only (`zogan run --simulate` for one run) |
| `HERD_THRESHOLD` | 4 | Elephants together that score as a large herd; `PERSISTENCE_STRONG_FRAMES` (10), `DURATION_ELEVATED_SECONDS` (10) and `DURATION_CRITICAL_SECONDS` (30) set the other risk cut-offs |
| `CAMERA_MAX_RECONNECT_ATTEMPTS` | 0 | 0 = reconnect a dead live camera forever (waits 1 s doubling to `CAMERA_RECONNECT_MAX_DELAY_SECONDS`, 60 s) |
| `CAMERA_LATEST_FRAME_ONLY` | true | Live sources always process the newest frame |
| `LOCAL_ALARM_COMMAND` | empty | Siren / light / relay command at the site |
| `SMS_GATEWAY_URL` | empty | Android phone that sends SMS with no internet |
| `WEBHOOK_URL` / `WEBHOOK_FORMAT` | empty / `json` | Send every routed message to another system (JSON or CAP 1.2) |
| `REPORT_MIN_INTERVAL_SECONDS` | 300 | One `/report` per chat in this time |

A partial `ALERT_ROUTES` (for example only `CRITICAL`) changes the kinds it lists and keeps the defaults for the
rest. `zogan health` checks routes and zones the same way `zogan run` does and lists the channels that are set up.

Every setting, with a comment, is in `src/zogan/config/settings.py`. Alert settings: [ALERTING.md](ALERTING.md).
Health and visibility thresholds: [SYSTEM_HEALTH.md](SYSTEM_HEALTH.md). Retry and queue settings:
[FAILURE_RECOVERY.md](FAILURE_RECOVERY.md). Camera, zones and clips: [CAMERA_SETUP.md](CAMERA_SETUP.md).
