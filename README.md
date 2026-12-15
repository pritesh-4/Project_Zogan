# 🐘 Project Zogan

**An early-warning system that watches a camera for elephants near a village and alerts people on Telegram.**

[![CI](https://github.com/pritesh-4/Project_Zogan/actions/workflows/ci.yml/badge.svg)](https://github.com/pritesh-4/Project_Zogan/actions/workflows/ci.yml)
[![Python](https://img.shields.io/badge/python-3.10%20%7C%203.11-blue.svg)](https://www.python.org/)
[![License](https://img.shields.io/badge/license-Apache--2.0-green.svg)](LICENSE)
[![Code style: ruff](https://img.shields.io/badge/code%20style-ruff-000000.svg)](https://github.com/astral-sh/ruff)

Zogan runs next to a camera (a laptop today, an edge device later). It:

1. **detects** elephants in the video (YOLO),
2. **confirms** a sighting over several frames so a single bad frame doesn't raise an alarm,
3. **tracks** each elephant and judges how risky the situation is from where it stands,
4. **alerts** people: a Telegram bot with photos, video clips, buttons and a sign-up flow for villagers, plus optional phone push, SMS and voice calls.

> **Status: research prototype.** Zogan is not a certified safety system. Treat its alerts as an extra pair of eyes, never as a replacement for forest staff. See [What is real and what is not](#what-is-real-and-what-is-not).

---

## Contents

- [How it works](#how-it-works)
- [Quick start](#quick-start)
- [The Telegram bot](#the-telegram-bot)
  - [Who can do what](#who-can-do-what)
  - [Set up the bot (operator)](#set-up-the-bot-operator)
  - [Get alerts (everyone else)](#get-alerts-everyone-else)
  - [What alerts look like](#what-alerts-look-like)
  - [All commands](#all-commands)
  - [Privacy and safety](#privacy-and-safety)
- [Other alert channels](#other-alert-channels)
- [Set up a camera](#set-up-a-camera)
- [Run it all the time](#run-it-all-the-time)
- [What is real and what is not](#what-is-real-and-what-is-not)
- [The model](#the-model)
- [Configuration](#configuration)
- [Project layout](#project-layout)
- [Development](#development)
- [Limitations](#limitations)
- [Roadmap, contributing, license](#roadmap)

---

## How it works

```
 Camera / video
      │
      ▼
 YOLO detector ── confidence ≥ 0.70 ── seen in 5 frames in a row? ── no ──► ignore
      │ yes
      ▼
 ByteTrack (one ID per elephant, its trail and direction)
      │
      ▼
 Zones drawn on the camera image (VILLAGE / BUFFER / FOREST)
      │
      ▼
 Risk engine: score 0–100 → LOW / MEDIUM / HIGH / CRITICAL
      │
      ▼
 Alert log on disk (always, first)  ──►  Incident thread  ──►  Telegram bot (operators + linked chats)
                                          ALERT, UPDATE,         ntfy push · SMS · voice call
                                          REMINDER, ALL CLEAR    retried for up to 6 h if offline
```

Every confirmed elephant also gets a short **video clip** (5 s before to 10 s after) and a **photo**, which go out with the alert and are kept as training data.

Alerts are grouped into **incidents**, so people are not spammed:

| Message | When |
|:---|:---|
| 🚨 **ALERT** | The first HIGH or CRITICAL sighting of an incident |
| ⬆️ **UPDATE** | Immediately, when the risk rises (HIGH → CRITICAL) |
| 🔁 **REMINDER** | At most every 10 minutes while the elephant is still there, until someone acknowledges |
| ✅ **ALL CLEAR** | When no elephant has been seen for 10 minutes |
| ⏫ **ESCALATION** | Nobody pressed Acknowledge within 5 minutes: once, to operators, as an urgent push and a voice call |
| 🛠 **SYSTEM** | The camera or detector went offline or recovered (operators only) |

More detail: [docs/ARCHITECTURE.md](docs/ARCHITECTURE.md), [docs/RISK_ENGINE.md](docs/RISK_ENGINE.md), [docs/ALERTING.md](docs/ALERTING.md).

---

## Quick start

You need Python 3.10 or 3.11 and Git. On Linux also run `sudo apt-get install -y libgl1 libglib2.0-0` (for OpenCV).

```bash
git clone https://github.com/pritesh-4/Project_Zogan.git
cd Project_Zogan

python -m venv venv
# Windows:      .\venv\Scripts\Activate.ps1
# macOS/Linux:  source venv/bin/activate

python -m pip install -r requirements.txt -r requirements-dev.txt
python scripts/health_check.py          # checks Python, OpenCV, model, config, Telegram
```

Then try it:

```bash
# A still image
python scripts/detect_image.py tests/fixtures/elephant.jpg

# A video file (press Q to quit)
python scripts/run_camera.py --source my_video.mp4

# The webcam, or an RTSP camera; --headless runs without a window
python scripts/run_camera.py
python scripts/run_camera.py --source rtsp://user:pass@192.168.1.20/stream --headless
```

Without Telegram set up, alerts are still written to `logs/alerts.jsonl`. Browse them with `python alerts/history_cli.py`.

---

## The Telegram bot

The bot is how people receive alerts and talk to the device. It uses long polling, so the device needs internet but **no public IP, domain or open port**.

### Who can do what

| | **Anyone** | **Linked chat** (approved) | **Operator** |
|:---|:---:|:---:|:---:|
| Learn what the bot is (`/help`), see the chat ID (`/id`) | ✅ | ✅ | ✅ |
| Ask to receive alerts (`/subscribe`) | ✅ | | |
| Receive ALERT, UPDATE, REMINDER, ALL CLEAR | | ✅ | ✅ |
| Receive SYSTEM (device offline / recovered) | | | ✅ |
| `/status`, `/incident`, `/last`, `/clip`, `/history` | | ✅ | ✅ |
| Choose alert level and snooze (`/settings`), `/unsubscribe` | | ✅ | |
| Buttons on alerts: ✅ Acknowledge, 🐘 Real elephant / ❌ False alarm | | | ✅ |
| Approve or reject link requests, `/subscribers`, `/remove` | | | ✅ |
| `/broadcast` a message to all linked chats, `/stats`, `/test` | | | ✅ |

- **Operators** are the chats in `.env`: `TELEGRAM_CHAT_ID` plus any in `TELEGRAM_EXTRA_CHAT_IDS`. Typically the person running the device, forest staff or a ranger group.
- **Linked chats** are people or groups who sent `/subscribe` and were approved by an operator, for example villagers, farmers or a village WhatsApp-style Telegram group.
- Each role sees its own command menu in Telegram's `/` list.

### Set up the bot (operator)

**1. Create the bot.** In Telegram, open [@BotFather](https://t.me/BotFather), send `/newbot`, pick a name and a username ending in `bot`. BotFather gives you a **token** like `123456789:AA...`. Keep it secret: anyone with it controls the bot.

**2. Find your chat ID.** Send any message to your new bot, then run:

```bash
python alerts/telegram_bot.py --chats
```

It lists the chats that recently messaged the bot with their IDs. Group IDs start with `-`. To use a group as the operator chat, add the bot to the group and send a message there first.

**3. Put both in `.env`** (in the project folder; git ignores it). Copy `.env.example` and fill in:

```ini
TELEGRAM_BOT_TOKEN=123456789:AA...your token...
TELEGRAM_CHAT_ID=123456789
# More operator chats, comma-separated (optional)
TELEGRAM_EXTRA_CHAT_IDS=-1001234567890
```

**4. Send a test alert:**

```bash
python alerts/telegram_bot.py --test
```

You should get a "🧪 TEST ALERT" with buttons.

**5. Run it.** The bot starts by itself with the camera:

```bash
python scripts/run_camera.py --source rtsp://... --headless
```

To run only the bot, without a camera (for example to approve people or check `/status` from logs):

```bash
python alerts/telegram_bot.py
```

> Only **one** program can run a given bot at a time. Stop the standalone bot before starting `run_camera.py`, or the camera's bot will wait and retry every 30 s.

**6. Let people join.** Share the bot's link (`https://t.me/<your_bot_username>`). When someone sends `/subscribe`, every operator chat receives:

```
📝 Linking request
Ravi Kumar (@ravi_k)
Chat ID: 555123 (private)
Approve to send them elephant alerts from zogan-cam-01 (Valparai north).
[ ✅ Approve ]  [ ❌ Reject ]
```

Tap a button; the person is told either way. Manage people later with `/subscribers`, `/remove <chat id>` and `/broadcast <message>`.

### Get alerts (everyone else)

1. Open the bot link the operator shared, or search for the bot's name in Telegram.
2. Press **Start**, then send **`/subscribe`**.
3. Wait for the operator to approve. You will get a "✅ Linked" message.
4. That's it. Alerts arrive with a photo. Useful commands:
   - `/last`: the latest alert again, with its photo
   - `/clip`: the video of the latest alert
   - `/incident`: is an elephant around right now?
   - `/settings`: get **CRITICAL alerts only**, or **snooze** for 1 or 8 hours. **CRITICAL alerts always come through**, even when snoozed.
   - `/unsubscribe`: stop alerts

For a **group**: add the bot to the group and send `/subscribe` in the group. Once approved, the whole group gets alerts.

### What alerts look like

```
[photo of the elephant]
🚨 PROJECT ZOGAN ALERT

Site: Valparai north
Camera: zogan-cam-01

Risk: HIGH
Score: 67
Confidence: 94%

Track: #1
Group Size: 1

Zone: BUFFER

Time: 2026-12-15 18:49 IST

[ ✅ Acknowledge ]                       ← operators only
[ 🐘 Real elephant ] [ ❌ False alarm ]
```

- **✅ Acknowledge**: "I'm handling it." Reminders stop and no escalation is sent; a risk increase and the all-clear still arrive. Who acknowledged is recorded in `logs/acks.jsonl`.
- **🐘 Real elephant / ❌ False alarm**: a review verdict (`logs/reviews.jsonl`). False alarms become training examples for the next model (`python alerts/review.py`). Mark "false alarm" only if no elephant appears anywhere in the clip.
- An alert delivered late (for example after the internet came back) starts with **DELAYED: seen 14:32 IST (47 min ago)**.

### All commands

| Command | Who | What it does |
|:---|:---|:---|
| `/start`, `/help` | everyone | What the bot is and the commands for your role |
| `/id` | everyone | This chat's ID and access level |
| `/subscribe` | everyone | Ask an operator to link this chat |
| `/status` | linked, operator | Device health, camera, model, FPS, delivery queue, last alert |
| `/incident` | linked, operator | The incident happening now: peak risk, start, last seen, acknowledged by |
| `/last` | linked, operator | The latest alert again, with photo |
| `/clip` | linked, operator | Video clip of the latest alert (up to 50 MB) |
| `/history [n]` | linked, operator | The last *n* alerts (default 10, max 30) |
| `/settings` | linked | Alert level (HIGH+CRITICAL or CRITICAL only) and snooze |
| `/unsubscribe` | linked | Stop receiving alerts |
| `/stats` | operator | Reviewed alerts per model: real vs. false alarms |
| `/subscribers` | operator | Linked, pending and declined chats |
| `/remove <chat id>` | operator | Unlink a chat |
| `/broadcast <text>` | operator | Send a message to every linked chat (e.g. "Road closed near the school") |
| `/test` | operator | Send a test alert to this chat |

Commands sent while the device was off are ignored if they are more than 10 minutes old, so nobody gets a confusing late answer.

### Privacy and safety

- **Approval is on by default.** Alerts say where elephants are, and that is useful to poachers too. Approve only people you trust. Open sign-up exists (`TELEGRAM_SUBSCRIBE_APPROVAL: false`) but is not recommended.
- **Anyone in an operator group is an operator.** Use a small, trusted group for operators.
- Linked chats are stored in `logs/telegram_subscribers.json` (names, usernames, chat IDs). This is personal data: it stays on the device and is never committed.
- If someone blocks the bot or removes it from their group, they are unlinked automatically.
- At most 50 requests can wait for approval at once (`TELEGRAM_MAX_PENDING_REQUESTS`), to stop spam.
- Never paste the bot token into a chat, issue or commit. If it leaks, send `/revoke` to @BotFather and update `.env`.

---

## Other alert channels

Telegram needs a smartphone and data. For villages that need more, Zogan can also send:

| Channel | Good for | Setup |
|:---|:---|:---|
| **ntfy** push | A loud phone notification; CRITICAL rings through Do Not Disturb on Android | `python scripts/setup_ntfy.py`, then subscribe to the printed topic in the ntfy app |
| **SMS** (Exotel) | Basic phones, no data | Exotel account + TRAI DLT registration (India) |
| **Voice call** (Exotel) | People who don't read SMS; recorded message in the local language | Exotel call flow |
| **Heartbeat** | Knowing when the device itself is dead | A free [Healthchecks.io](https://healthchecks.io) or self-hosted Uptime Kuma URL in `HEARTBEAT_URL` |

Which channels get which messages is set by `ALERT_ROUTES` (by default: CRITICAL → all, HIGH → Telegram, ntfy, SMS). ntfy, SMS and voice are tested against fake servers only so far. Full setup: [docs/ALERTING.md](docs/ALERTING.md).

---

## Set up a camera

Per-device settings go in **`config/device.yaml`** (git-ignored; start from `config/device.example.yaml`):

```yaml
DEVICE_ID: zogan-cam-01
SITE_NAME: Valparai north
ALERT_UTC_OFFSET_MINUTES: 330   # IST, for times in messages
```

**Draw the risk zones on the camera's own image.** This is what makes risk real instead of simulated:

```bash
python scripts/draw_zones.py --source rtsp://...    # or a video file or photo from that camera
```

Click points around each area, press `v` / `b` / `f` for VILLAGE / BUFFER / FOREST, Enter to close a zone, `s` to save into `config/device.yaml`. The elephant's zone is where the bottom of its box stands.

Saving also stores the frame as the camera's **reference view** (`config/reference_<DEVICE_ID>.jpg`). The visibility
monitor compares the live view against it: fog and blur are judged against this scene's own clear picture, and if
the camera gets knocked off its aim you are told that the drawn zones no longer match.

Without drawn zones, Zogan runs in **simulation mode** (fake elephant GPS, for demos). Simulate risk scenarios without a camera:

```bash
python ai/simulate_risk.py
```

---

## Run it all the time

The bot and the detection run together in one program on the device next to the camera; there is no separate server to host. Telegram is reached by long polling, so the device only needs ordinary internet. What the device needs is to **start on boot and come back by itself** after a crash, a power cut or a lost camera.

**Linux (Raspberry Pi, Jetson, any Linux box): systemd**

1. Edit the three `EDIT` lines in [`deploy/zogan.service`](deploy/zogan.service): user, project folder, camera.
2. Install and start it:
   ```bash
   sudo cp deploy/zogan.service /etc/systemd/system/
   sudo systemctl daemon-reload
   sudo systemctl enable --now zogan
   journalctl -u zogan -f        # live log;  systemctl status zogan   # is it up?
   ```

It restarts 10 s after any exit, never gives up, and has a **watchdog**: the frame loop checks in with systemd, and if no frame is processed for 60 s (a frozen camera read, a hang), systemd restarts it.

**Windows laptop: Task Scheduler**

In an **Administrator** PowerShell, from the project folder:

```powershell
.\deploy\install_windows_task.ps1 -Source "rtsp://user:pass@192.168.1.20/stream"   # or -Source 0 for a webcam
Start-ScheduledTask ProjectZogan          # start now instead of at the next boot
.\deploy\install_windows_task.ps1 -Uninstall
```

It starts at boot (no login needed), restarts 10 s after any exit, and logs to `logs\service.log`. Add `-DryRun` to see what would be registered. Set the laptop to **never sleep when plugged in**, or detection stops.

**Either way:**
- Only one program may run the bot token: don't also run `python alerts/telegram_bot.py` by hand.
- A UPS or battery covers short power cuts. Alerts that can't go out are queued for up to 6 hours.
- A device can't report its own death: put a free [Healthchecks.io](https://healthchecks.io) ping URL in `HEARTBEAT_URL`, and it messages you when the pings stop.

---

## What is real and what is not

| Part | Reality |
|:---|:---|
| Detection and tracking | **Real.** YOLO and ByteTrack on real video frames |
| Zone of each elephant | **Real** when zones are drawn for the camera; simulated otherwise |
| Distance in metres | **Not measured.** A single camera cannot measure distance without ground calibration; shown as "not measured", never invented |
| Elephant GPS | **Simulated** (demo mode only). A camera cannot know an elephant's coordinates |
| Risk score | **Rule-based heuristic** (zone, approach, group size, persistence). Not a validated model of elephant behaviour |
| Telegram bot and alert log | **Real**, tested end to end |
| ntfy, SMS, voice | **Real code, tested against fake servers only** |
| Camera visibility (fog, dust, dark, blocked, moved, frozen) | **Real measurements** of the live image; thresholds set from synthetic weather, not yet from field footage |

### Weather and visibility

Code cannot see through fog, and neither can the camera. The danger is silence: in fog, dust or heavy rain the
detector finds nothing, and "nothing" looks exactly like "no elephant". So Zogan does two things.

**It knows when it can't see.** Every two seconds `ai/visibility.py` measures the live image (brightness, contrast,
sharpness, how much of the view is blocked, whether it still lines up with the frame the zones were drawn on, and
whether a live feed has frozen) and marks the view **CLEAR**, **POOR** or **BLIND**. A condition must last two
minutes before the state changes, so a passing dust cloud does nothing. When the view goes BLIND:

- **operators** get one message, e.g. *"camera view BLIND: fog, dust or smoke since 05:10 IST. Zogan may miss
  elephants until it clears."*, and another when it recovers (linked chats are not told);
- health turns DEGRADED, and `/status` and the screen show the view;
- an open incident **gets no ALL CLEAR while the camera is blind**. The quiet period counts only time the camera
  could see, and the ALL CLEAR says when visibility was poor in between.

**It measures what weather does to the model.** `ai/weather_benchmark.py` re-runs the test set under synthetic fog,
dust, rain, water drops, darkness, blur, glare, snow, a dirty lens and heavy compression at five strengths. The
results for elephant_v2 are in [its model card](models/elephant_v2/README.md#weather-robustness):

```bash
python ai/weather_benchmark.py --weights models/elephant_v2/best.pt --data path/to/data.yaml --markdown weather.md
```

For night and dense fog the real answer is a thermal camera ([roadmap](docs/ROADMAP.md), Track F); code can only
say honestly that it is blind.

---

## The model

The default detector is **`elephant_v2`** (`models/elephant_v2/best.pt`), a YOLO26n trained on the Ultralytics African Wildlife dataset; it alerts on elephants only. Details and metrics: [models/elephant_v2/README.md](models/elephant_v2/README.md). Fallback: COCO-pretrained `models/yolo26n.pt`.

The weights are pinned by hash (`CUSTOM_MODEL_SHA256`); a changed file is reported at startup. Every alert records which model produced it.

**Improving it.** The training workflow builds datasets from video (split by video so tests stay honest), pre-labels them, trains in Colab and evaluates per domain (day, night IR, thermal):

```bash
python ai/data/extract_frames.py ...    # video → de-duplicated frames
python ai/data/autolabel.py ...         # pre-labels to correct in CVAT / Label Studio
python ai/data/build_dataset.py datasets/specs/example.yaml
python ai/train.py --data datasets/zogan_v2/data.yaml --name zogan_v2
python ai/evaluate_slices.py --weights runs/detect/zogan_v2/weights/best.pt --dataset datasets/zogan_v2
```

Reviewed false alarms (from the Telegram buttons or `alerts/review.py`) can be exported as background images for the next retrain. See [docs/DATASETS.md](docs/DATASETS.md) and `notebooks/train_colab.ipynb`. No training data is stored in git.

---

## Configuration

All defaults live in `config/settings.py`. Override them per device in `config/device.yaml` (or a file named by `$ZOGAN_DEVICE_CONFIG`); values are type-checked. Secrets go only in `.env`.

| Setting | Default | Meaning |
|:---|:---|:---|
| `CONFIDENCE_THRESHOLD` | 0.70 | Minimum detection confidence |
| `REQUIRED_DETECTIONS` | 5 | Frames in a row before a sighting is confirmed |
| `IMAGE_ZONES` | `[]` | Zones drawn on the image (`scripts/draw_zones.py`) |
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

Full list of alert settings: [docs/ALERTING.md](docs/ALERTING.md). Health thresholds: [docs/SYSTEM_HEALTH.md](docs/SYSTEM_HEALTH.md).

---

## Project layout

```
ai/            detection, tracking, zones, risk engine, event clips, visibility, weather benchmark, pipeline
ai/data/       dataset tools: frame extraction, auto-labelling, dataset builder
alerts/        alert log, incidents, dispatcher, retry queue, channels, Telegram bot,
               subscribers, review loop, history CLI
config/        settings.py (defaults), device.yaml (per device), device.py (loader)
monitoring/    system health, systemd watchdog, test doubles
scripts/       run_camera.py, detect_image.py, draw_zones.py, setup_ntfy.py, health_check.py
deploy/        systemd service (Linux) and Task Scheduler installer (Windows)
models/        elephant_v2 and baseline weights
docs/          architecture, alerting, risk engine, health, datasets, roadmap
tests/         pytest suite
logs/          runtime output (git-ignored): alerts, clips, queue, acks, reviews, subscribers
```

More: [docs/PROJECT_STRUCTURE.md](docs/PROJECT_STRUCTURE.md).

---

## Development

```bash
pytest                        # full suite (299 tests)
ruff check .                  # lint
ruff format --check .         # formatting (CI fails if unformatted; fix with `ruff format .`)
python ai/simulate_risk.py    # risk-engine scenarios (CI gate)
```

Tests never touch real Telegram or your real logs: `tests/conftest.py` replaces credentials with placeholders and points every log file at a temp folder. The bot is tested against a fake Bot API. CI runs on Python 3.11 / Ubuntu for every push.

---

## Limitations

1. **No distance in metres.** A single camera sees in 2D; zones say *where* an elephant is, not how far.
2. **Daytime RGB only.** Night, fog and heavy rain degrade detection; nights need thermal or IR cameras.
3. **African training data.** Asian elephants look different (ears, body, forest backgrounds); expect lower confidence until the Asian dataset is built.
4. **Fixed camera.** A moving or panning camera breaks the direction estimates.
5. **No behaviour model.** The risk score is geometry and rules, not elephant intent.
6. **One bot per camera.** One bot serving many cameras needs a central hub (planned).

---

## Roadmap

The full plan, with status per item, is [docs/ROADMAP.md](docs/ROADMAP.md). Next up: an Apache-2.0 detector, an Asian-elephant and night dataset, thermal and seismic sensors, edge hardware (Jetson), one bot for many cameras, and multi-step escalation chains (first escalation → next person → district office).

## Contributing

Contributions from conservation technologists, CV researchers and engineers are welcome. Branch, keep `ruff` and `pytest` green, add tests for new logic, and read [docs/CONTRIBUTING.md](docs/CONTRIBUTING.md).

## License

- **Code:** [Apache License 2.0](LICENSE). See [NOTICE](NOTICE).
- **Ultralytics YOLO (AGPL-3.0):** the current detector backend and training tools use [Ultralytics](https://github.com/ultralytics/ultralytics), which is AGPL-3.0, and Ultralytics treats models trained with it (including `elephant_v2`) as AGPL-3.0 too. A deployment using that backend must meet AGPL-3.0 or hold an Ultralytics license. An Apache-2.0 backend is planned ([roadmap Track A](docs/ROADMAP.md)).
- **Data:** `elephant_v2` was trained on the Ultralytics African Wildlife dataset (CC-BY-4.0). Every dataset source records its license in `datasets/specs/`.
- Built with [PyTorch](https://pytorch.org/), [OpenCV](https://opencv.org/) and [ByteTrack](https://github.com/ifzhang/ByteTrack).
