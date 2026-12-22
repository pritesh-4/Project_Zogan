# Changelog

All notable changes to Zogan. The format follows [Keep a Changelog](https://keepachangelog.com/en/1.1.0/), and
versions follow [Semantic Versioning](https://semver.org/).

## [Unreleased]

## [1.0.1] - 2026-12-22

Fixes from an audit of 1.0.0, all about what happens around an outage, a restart or a power cut. Upgrading is
recommended for anyone running 1.0.0.

### Fixed
- **False ALL CLEAR.** After a camera outage or a clock correction of 10 minutes or more, one empty frame sent "No
  elephant seen for 10 min". Only time with camera frames counts now (`ALL_CLEAR_MAX_FRAME_GAP_SECONDS`), the message
  says how long there was no picture, and an elephant seen after such a gap is a new ALERT.
- **Old alerts sent as news.** A queued alert older than 6 hours was still sent once after a restart. It is now
  dropped first, also when its channel is no longer configured. A clock correction no longer expires or stalls fresh
  alerts.
- **Silent stop.** When the detector failed, the program crashed or a camera was given up on, nobody was told and the
  exit code was 0. Operators now get one SYSTEM message and the exit code is 1.
- **A restart forgot the incident**: no ALL CLEAR was sent, Acknowledge did nothing, and a siren stayed on. The open
  incident is now kept in `logs/incident_state.json`.
- Escalation was not checked while the camera was reconnecting.
- `systemctl stop`, a reboot and `docker stop` ended Zogan without sending queued alerts. SIGTERM now shuts down as
  Ctrl+C does, and alerts go out before clips are finished.
- **Lost contacts**: a subscriber or phone list damaged by a power cut was overwritten by the next request. The lists
  are written durably, and a damaged file is kept as `<file>.corrupt-<time>`.
- **No photos or clips on installed copies**: the person model for privacy blurring was fetched, unchecked, at the
  first elephant while detection waited. It now comes from the GitHub release, is checked against its SHA-256 and is
  prepared in the background at startup. `zogan health` shows it.
- `zogan health` reads an ONNX model with the ONNX backend; `zogan detect` without an image works on installed copies.
- Git ignores everything in `logs/`. The subscriber and phone lists there were not ignored, so `git add -A` in a source
  checkout could have committed people's contacts. **Check that you never pushed them.**
- The one-line installers use the wheel on the GitHub release, so they work before Zogan is on PyPI.

### Changed
- `ultralytics>=8.4.0,<9` (YOLO26 support starts at 8.4.0) and `opencv-python<6`.
- CI also runs every Monday and on demand.

### Removed
- Eight settings that nothing read, so changing them had no effect: `MIN_BOX_AREA_PIXELS`, `CAMERA_HEADING_DEGREES`,
  `RISK_ENGINE_ENABLED`, `ALERT_TRIGGER_RISK_LEVEL`, `ALERT_ESCALATION_ENABLED`, `HEALTH_MONITOR_ENABLED`,
  `HEALTH_FPS_EXPECTED` and `HEALTH_LOG_TRANSITIONS_ONLY`. **If your `config/device.yaml` sets one of them, delete that
  line before upgrading:** Zogan refuses to start on an unknown setting.
- Unused code: `calculate_bearing`, `Detector.filter_target`, `RollingFPS.min_fps` and `RollingFPS.max_fps`.

## [1.0.0] - 2026-12-21

The pilot-ready checkpoint ([roadmap](docs/ROADMAP.md#checkpoint-v10-pilot-ready-then-feature-freeze)): a forest
division or NGO can install one node and run a shadow pilot. After this release only bug fixes and what a real
partner or user asks for are built.

### Added
- **Shadow mode** (`SHADOW_MODE`, `zogan run --shadow`): everything runs and is logged with `"shadow": true`, but no
  alert is sent. SYSTEM messages still reach the operator chat (only), and a person's `/report` still goes out.
  `zogan health` shows the mode.
- **Privacy** ([docs/PRIVACY.md](docs/PRIVACY.md)): people are pixelated in event clips, alert thumbnails and
  uncertain frames before they are kept, found with the COCO person class of `PRIVACY_PERSON_MODEL`. Clips are
  blurred by a background worker, and leftovers from a crash are processed at the next start. If people cannot be
  looked for, the image or clip is not kept. Stored media older than `PRIVACY_RETENTION_DAYS` (30) are deleted
  hourly.
- **`zogan soak`**: an hours-long run of the real pipeline on a generated camera, with the network unplugged for
  hours at a time. It checks that every message reached the receiver, memory stayed flat and clips stayed under
  quota ([docs/SOAK_TEST.md](docs/SOAK_TEST.md)).
- **Pilot kit** ([docs/PILOT.md](docs/PILOT.md)) and **`zogan review pilot`**: precision, false alarms per week and
  recall against a ranger sightings log (CSV), with every missed sighting listed.
- **Reference hardware** ([docs/HARDWARE.md](docs/HARDWARE.md)): a camera node's parts, power budget and solar
  sizing. It is an untested paper design.

### Changed
- Track A is closed for 1.0: no Apache-2.0 model has been trained on the dataset yet, so `elephant_v2` (YOLO,
  AGPL-3.0) stays the default. [docs/LICENSING.md](docs/LICENSING.md) says what AGPL-3.0 means for a deployment and
  how to run the Apache-2.0 ONNX path today.

### Fixed
- Tests: a background alert send could outlive its test and run with the real `.env` Telegram token, reaching a
  real chat. Tests now wait for in-flight sends, and fail if any are left.

## [0.10.0] - 2026-12-21 (not published; its changes ship in 1.0.0)

### Added
- **One-command install and try-out.** `install.sh` (Linux/macOS) and `install.ps1` (Windows) install uv if
  needed, then Zogan with its own Python 3.11 and CPU PyTorch, then run `zogan demo`. With uv already installed:
  `uvx zogan demo`. Published to PyPI as `zogan`.
- `zogan demo`: checks the requirements, gets the model, detects the elephant in a bundled sample photo and runs the
  full pipeline on a generated clip (tracking, drawn zones, risk, alerts logged locally; nothing is sent). Exit
  code 0 when all four steps pass.
- An installed copy with no `models/` folder downloads `elephant_v2` once from the GitHub release
  (`MODEL_DOWNLOAD_URL`) into `~/.zogan/models/`, and keeps it only if it matches `CUSTOM_MODEL_SHA256`.
- Release workflow: a version tag builds the package, runs `zogan demo` from the wheel, creates the GitHub release
  with the model and publishes to PyPI via Trusted Publishing.
- Apache-2.0 detector path (roadmap Track A, step 1): `zogan run --model model.onnx` runs an RF-DETR model exported
  to ONNX with ONNX Runtime (`pip install -e ".[onnx]"`), with class names from `classes.txt` beside it and a small
  IoU tracker for track IDs. `.pt` files still use Ultralytics YOLO; `zogan.ai.detector.load_model` picks the backend
  by file type. Ultralytics is now imported only when a YOLO model is loaded.
- `zogan promote` and `zogan weather-benchmark` accept RF-DETR `.onnx` models, so a license-free candidate can be
  compared with `elephant_v2` slice by slice. `zogan evaluate` (mAP via Ultralytics) says to use `zogan promote` for
  them.
- `zogan train-rfdetr`: trains RF-DETR (nano/small/medium, Apache-2.0) on a `zogan build-dataset` dataset and
  exports `rfdetr-<size>.onnx` plus `classes.txt`, ready for `zogan promote` and `zogan run`
  (`pip install -e ".[rfdetr]"`). The Colab notebook has an optional step 10 that trains it and runs promote
  against the YOLO model.
- Uncertain frames (`src/zogan/ai/uncertain_frames.py`, on by default): frames with a possible elephant between
  `UNCERTAIN_MIN_CONFIDENCE` (0.40) and the alert threshold, and no confirmed one, are saved to `logs/uncertain/`
  with YOLO pre-labels and a manifest, ready to review and add as a `zogan build-dataset` source. At most one frame
  per 5 s, one per spot per 10 min (a rock flagged all day is saved once per window), 500 MB disk quota.
- Motion gate (`src/zogan/ai/motion.py`, `MOTION_GATE_ENABLED`, off by default): skips the detector on frames where
  nothing moved, for solar and battery sites. After motion or any elephant it runs on every frame for 30 s, and at
  least every 2 s on a still view. On a test clip with 6 s of empty view the detector ran on 42 % of frames and the
  elephant was still confirmed and alerted.
- `Dockerfile` (CPU, amd64/arm64) and `.dockerignore`; a workflow builds the image and smoke-tests it.
- CI: mypy type check (clean, `[tool.mypy]` in `pyproject.toml`), a 75 % coverage gate (now 78.7 %), CodeQL
  security scanning and Dependabot for pip, GitHub Actions and the Docker base image.

- `CAMERA_SOURCE` setting: the camera when `zogan run` has no `--source`. An RTSP password goes in
  `config/device.yaml`, not on a command line where other users can read it.
- Docker CI builds and smoke-tests the arm64 image too, on a native arm64 runner.
- `build_dataset` writes per-domain val slices (`data_val_<domain>.yaml`) as well as test slices.

### Changed
- **Simulation is opt-in.** `zogan run` no longer falls back to simulated elephant GPS when no zones are drawn: a
  live camera without zones stops with an error saying to run `zogan zones`, and a video file runs detection only.
  `zogan run --simulate` (or `DEFAULT_SIMULATION_MODE: true`) turns the demo on; `--no-sim` is accepted and ignored.
- Stream URLs are logged without their password (`rtsp://***@host/...`). The systemd unit and the Windows task no
  longer take the camera URL on the command line; the Windows installer refuses a `-Source` with a password.
- `zogan promote` compares candidates on the val split (`--split`, default `val`); run `--split test` once on the
  model you mean to release, so the test set stays an independent final check.
- Image-zone approach trend is tracked per elephant: a second elephant appearing nearer the village no longer reads
  as the first one approaching.
- `HERD_THRESHOLD` (now 4, the value the code used), `PERSISTENCE_STRONG_FRAMES`, `DURATION_ELEVATED_SECONDS` and
  `DURATION_CRITICAL_SECONDS` now change the risk score; they were defined but the cut-offs were hard-coded.
- CAP `<references>` to an incident's first alert are kept in `logs/cap_references.json` and survive a restart.
- Movement direction threshold scales with distance: a track is moving when its centre moved more than
  `MOVEMENT_THRESHOLD_BOX_FRACTION` (10 %) of its box height, with `MOVEMENT_THRESHOLD_PIXELS` (now 4 px, was 10)
  as a floor against jitter. A near elephant no longer reads as moving from box jitter, and a far one walking no
  longer reads as stationary.
- `Channel.name` in the channel plugin protocol is a read-only property; plugins with a plain `name` attribute
  still match.

### Fixed
- Offline alert queue: saves go through a unique temp file with fsync (a power cut can no longer leave a torn
  file); a failed save keeps the deliveries in memory and marks alert delivery health DEGRADED instead of only
  printing; unreadable lines are moved to `delivery_queue.jsonl.corrupt`; a full queue never drops an alert to make
  room for a lower-level one. `logs/alerts.jsonl` is fsynced after each line.
- An event clip no longer fails as a whole when one buffered frame cannot be decoded; that frame is skipped.
- `IoUTracker` (ONNX backend) shadowed its IoU helper inside `update`; one IoU function (`detector.iou`) now
  serves the tracker, the weather benchmark and uncertain frames.

## [0.9.0] - 2026-12-16

First tagged release.

### Added
- `zogan promote`: compares a candidate model with the active one on every test slice and promotes it (model
  path and SHA-256 pin together) only if it finds at least as many elephants and gives no more false boxes on all
  of them.
- Log rotation: `logs/alerts.jsonl` moves to `.1` … `.5` at 10 MB (`ALERT_LOG_MAX_BYTES`, `ALERT_LOG_BACKUPS`) and
  history reads the backups too; the Windows task rotates `logs/service.log` between runs.
- Webhook channel: every routed message POSTed to `WEBHOOK_URL` as JSON or OASIS CAP 1.2 XML (`WEBHOOK_FORMAT`),
  with an optional bearer token; CAP messages pass the official schema.
- Weather robustness results for `elephant_v2` in its model card (synthetic weather on the African Wildlife test set).
- Local alarm channel (`local`): runs `LOCAL_ALARM_COMMAND` on the device for alerts and `LOCAL_ALARM_CLEAR_COMMAND`
  for ALL CLEAR, to drive a siren, light, relay or smart plug with no internet. Failures are not retried.
- Clock check: `zogan health` shows the clock, and operators get a SYSTEM message at startup when it reads earlier
  than this release or than the last logged alert (a Raspberry Pi after a power cut).
- Place names: `zogan zones` asks for each zone's local name ("school path"), and alerts and SMS say "near school
  path". The default SMS template changed to `ZOGAN {kind}: elephant {level} near {place}, {site}, {time}. {action}`.
- Sighting reports: `/report <what, where>` in the bot warns every linked chat and the operators (route `REPORT`:
  Telegram, ntfy, SMS), marked as seen by a person, with the reporter's name; one per chat every 5 minutes.
- SMS with no internet: set `SMS_GATEWAY_URL` to an Android phone running the open-source SMS Gateway app and the
  `sms` channel sends through its SIM (no Exotel, no DLT). Operators add basic phones from the bot with `/addphone`,
  `/removephone`, `/phones`.
- `elephant_v2` detector (YOLO26n on the African Wildlife dataset) as the default, pinned by SHA-256; `elephant_v3` as a candidate.
- Risk zones drawn on each camera's own image (`zogan zones`), replacing simulated GPS when set.
- Event clips (5 s before to 10 s after) and photos for every confirmed elephant.
- Incident threads: ALERT, UPDATE, REMINDER, ESCALATION and ALL CLEAR instead of one message per detection.
- Offline-safe delivery: every alert is logged locally first, then retried per channel and recipient for up to 6 hours.
- Two-way Telegram bot: acknowledge and review buttons, linking requests with operator approval, `/status`,
  `/incident`, `/clip`, `/history`, `/settings`, `/broadcast` and more.
- ntfy push, Exotel SMS and voice call channels, and one-command ntfy setup.
- Review loop that exports false alarms as hard negatives for retraining.
- Camera visibility monitor (fog, dust, dark, blur, blocked, moved, frozen) that blocks ALL CLEAR while blind.
- Synthetic weather corruptions and a weather robustness benchmark.
- Unattended running: systemd unit with watchdog, Windows Task Scheduler installer.
- Dataset tooling: frame extraction, auto-labelling, a spec-driven dataset builder with per-source licenses, per-domain evaluation, Colab notebook.
- Alert channel plugin interface: `Channel`, `FunctionChannel`, `register_channel()`, and discovery of third-party
  channels through the `zogan.channels` entry point group.
- `$ZOGAN_HOME` to choose the project folder for `config/device.yaml` and model weights; default weights are now
  found (and still SHA-256 checked) when Zogan is started from another folder.
- Code of Conduct, security policy, issue and pull request templates.
- Citation file (`CITATION.cff`), mascot, README banner and brand guide (`docs/BRAND.md`).
- Credits in `NOTICE` for the pretrained YOLO26n weights and the African Wildlife and NESTLER datasets.

### Changed
- Camera visibility thresholds measured by the weather benchmark: DARK POOR/BLIND 45/20 → 53/40, BLUR (sharpness ratio) 0.3/0.1 →
  0.23/0.11. The monitor does not recognise heavy rain, snow or compression; the docs now say so.
- CI tests Python 3.10 and 3.11.
- Code moved into an installable package, `src/zogan/`. Install with `pip install -e .`.
- One `zogan` command replaces the individual scripts: `zogan run`, `detect`, `zones`, `bot`, `health`, `simulate`,
  `train`, `evaluate` and more (`zogan` alone lists them). `python scripts/run_camera.py` becomes `zogan run`.
- `deploy/zogan.service` and `deploy/install_windows_task.ps1` start `zogan run`.
- README rewritten as an overview; the full Telegram, camera, deployment, configuration and model guides moved to `docs/`.
- Tests renamed by what they cover (`test_phase7.py` → `test_risk_engine.py`, and so on).
- Code licensed under Apache-2.0 (Ultralytics backend and trained weights remain AGPL-3.0; see NOTICE).
- Taxonomy is elephant-only; look-alike animals are kept as background negatives.

### Fixed
- Live cameras fell behind the scene when the detector was slower than the camera: a 5 FPS detector on a 25 FPS
  stream was analysing frames 22 s old after 30 s. Live sources now always give the pipeline the newest frame
  (`CAMERA_LATEST_FRAME_ONLY`); video files still process every frame.
- A live camera that stopped sending frames made Zogan exit after 3 tries, and one that was down at start made it
  exit with no message. Under systemd this restarted every ~45 s, sent operators one OFFLINE message per restart
  and never RECOVERED. Live sources now reconnect in the same process for as long as it takes (1 s doubling to
  60 s, `CAMERA_RECONNECT_MAX_DELAY_SECONDS`), keep the watchdog fed, and send OFFLINE once and RECOVERED when frames
  return. `CAMERA_MAX_RECONNECT_ATTEMPTS` now defaults to 0 (forever).
- A partial `ALERT_ROUTES` in `device.yaml` (for example only `CRITICAL`) replaced the whole table, so every other
  kind fell back to Telegram only. It now changes only the kinds it lists.
- `/last`, `/clip` and `zogan review` no longer treat escalations or people's `/report` messages as camera sightings.
- Queued retries are dropped once the chat unsubscribes or the phone number is removed, instead of reaching them
  for up to 6 hours. Delivered items are removed from the queue file at each retry pass.
- `zogan health` checks `ALERT_ROUTES` and `IMAGE_ZONES` the way `zogan run` does, shows whether zones are drawn
  (instead of always "GPS: SIMULATION") and lists the alert channels that are set up.
- Error text kept by the health monitor no longer stores Telegram bot tokens, URL passwords (for example RTSP
  camera logins), `Authorization` headers or `token=` / `"password": "…"`-style secrets. An unquoted secret value is
  removed up to the next `,` `;` `&` or the end of the line, because nothing marks where a multi-word value ends.
- Alert delivery health returns to HEALTHY once the offline queue is delivered, instead of staying DEGRADED.
- A failed dead-man's-switch ping is retried after `HEARTBEAT_RETRY_SECONDS` (60 s), not a full interval later.
- The dataset validator reports, instead of crashing on, image folders outside the dataset root and list-valued
  splits in `data.yaml`, and reads a `manifest.csv` saved with a byte-order mark (Excel).
- `--min-risk` now means "this level or higher": CRITICAL no longer lets HIGH through, and LOW no longer drops MEDIUM.
- A single-frame detection capped to a lower level also gets a score inside that level.
- `telegram_sent` in a dispatch result describes the operator chat, not whichever subscriber was sent last.
- An empty split path in `data.yaml` is a validation error instead of meaning the dataset folder itself.
- A subscriber is unlinked only when Telegram answers HTTP 403 (blocked or removed), not when "403" appears
  anywhere in an error message.
- A plugin channel that raises while listing recipients no longer stops the channels routed after it.

### Removed
- `elephant_v1` model and its dataset.

[Unreleased]: https://github.com/pritesh-4/Project_Zogan/compare/v1.0.1...HEAD
[1.0.1]: https://github.com/pritesh-4/Project_Zogan/releases/tag/v1.0.1
[1.0.0]: https://github.com/pritesh-4/Project_Zogan/releases/tag/v1.0.0
[0.10.0]: https://github.com/pritesh-4/Project_Zogan/compare/v0.9.0...e8ee9ab
[0.9.0]: https://github.com/pritesh-4/Project_Zogan/releases/tag/v0.9.0
