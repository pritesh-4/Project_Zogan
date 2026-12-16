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
| `DEVICE_ID`, `SITE_NAME` | | Shown in every message |

Full list of alert settings: [docs/ALERTING.md](ALERTING.md). Health thresholds: [docs/SYSTEM_HEALTH.md](SYSTEM_HEALTH.md).
