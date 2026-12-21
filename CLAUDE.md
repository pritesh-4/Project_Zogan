# CLAUDE.md

This file provides guidance to Claude Code (claude.ai/code) when working with code in this repository.

## Project

Project Zogan: a software-only research prototype for elephant detection (Ultralytics YOLO), ByteTrack tracking, zone-based risk scoring, and alerting (JSONL log + Telegram). Risk zones are either drawn on each camera's image (`IMAGE_ZONES`, real) or, only when asked for (`zogan run --simulate`), fed by **simulated** elephant GPS; a live camera with neither refuses to start — a monocular camera cannot produce GPS or metres without ground calibration, so image-zone distances are reported as unmeasured (`inf`), never invented. Keep that distinction honest in code and docs; don't describe the risk engine as a validated behavior model.

The code is Apache-2.0 (`LICENSE`, `NOTICE`). Ultralytics is AGPL-3.0 and so are weights trained with it (e.g. `models/elephant_v2`); import it only as a dependency (today `src/zogan/commands/run_camera.py`, `src/zogan/ai/detector.py` and the training/eval tools do), never copy its source into the repo, and route new runtime model code through `src/zogan/ai/detector.py` so roadmap Track A can swap in an Apache-2.0 backend.

## Commands

Windows dev setup uses `venv/` (`.\venv\Scripts\Activate.ps1`). Python 3.10/3.11; CI runs 3.11 on Ubuntu.

```bash
pip install -e ".[dev]"                  # installs the package from src/zogan and the `zogan` command

pytest                                   # full suite (tests/)
pytest tests/test_risk_engine.py              # one module
pytest tests/test_risk_engine.py::test_name   # one test

ruff check .                             # lint (only E4/E7/E9/F rules)
ruff format --check .                    # CI fails on unformatted code; fix with `ruff format .`
mypy                                     # CI type check (config in pyproject.toml); CI also gates coverage at 75 %

zogan demo             # end-to-end try-out on a bundled sample; nothing is sent
zogan health           # environment/dependency check
zogan simulate               # risk-engine scenario run (CI gate)

zogan run [--source video.mp4] [--headless] [--simulate]   # live pipeline (camera from CAMERA_SOURCE); Q quits
zogan detect img.jpg --conf 0.65 --save out.jpg --no-show
zogan history             # browse logs/alerts.jsonl
zogan review list             # review alerts: mark elephant / false_alarm, stats, export negatives
zogan soak --hours 24      # hours-long run with the network unplugged; checks no alert is lost (docs/SOAK_TEST.md)
```

Code lives in the `src/zogan/` package; import it as `zogan.ai…`, `zogan.alerts…`, `from zogan import config`. `zogan <command>` (`src/zogan/cli.py`) runs every tool; add new tools to its `COMMANDS` table. Tests are named by what they cover (see `docs/PROJECT_STRUCTURE.md`); pytest puts `src/` on the path, and CI runs the whole suite with `pytest`. Some tests write preview JPGs to the repo root (git-ignored). The venv's `pip` may point at the system Python on this machine; use `venv/Scripts/python.exe -m pip`.

## Architecture

`src/zogan/ai/pipeline.py` (`Pipeline`) is the per-frame orchestrator and the integration point for everything; `src/zogan/commands/run_camera.py` is only the CLI that resolves model and source (and re-exports names older tests import). `Pipeline` takes an injectable `camera_factory` and any model with an Ultralytics-style `track()`, so `tests/test_pipeline.py` drives it with `FakeCamera` and a fake model. Per frame:

1. **Detection** — optional `MotionGate` (`src/zogan/ai/motion.py`, `MOTION_GATE_ENABLED`, off by default) skips the detector on still frames (never within `MOTION_GATE_HOLD_SECONDS` of motion or any elephant, never longer than `MOTION_GATE_MAX_SKIP_SECONDS`); skipped frames run the rest of the pipeline as "nothing seen". Frames with only below-threshold elephants (≥ `UNCERTAIN_MIN_CONFIDENCE`) go to `src/zogan/ai/uncertain_frames.py`, which saves them with YOLO pre-labels as a `build_dataset` source under `logs/uncertain/` (rate-limited, deduplicated by spot, disk quota). `src/zogan/ai/model_manager.py` resolves weights in priority order: explicit override → `models/elephant_v2/best.pt` → `runs/detect/elephant_v2/weights/best.pt` → on an installed copy, `elephant_v2.pt` downloaded once from the GitHub release into `~/.zogan/models/` (SHA-256 checked) → `models/yolo26n.pt` (COCO) with `--pretrained`. `src/zogan/ai/detector.py` wraps YOLO into `Detection` dataclasses. Confidence gate (0.70) then a persistence gate (N consecutive frames) before anything is "confirmed".
2. **Tracking** — `src/zogan/ai/tracking.py` (`ElephantTracker`) holds track IDs, bounded centroid history, and image-space direction (moving = centre moved more than `MOVEMENT_THRESHOLD_BOX_FRACTION` of the box height, floor `MOVEMENT_THRESHOLD_PIXELS`).
3. **Spatial/risk** — if `config.IMAGE_ZONES` is set (normalized polygons per camera, drawn with `src/zogan/commands/draw_zones.py`), `src/zogan/ai/image_zones.py` classifies each track's box bottom-centre and derives a per-track approach trend from image distance to the VILLAGE zone; otherwise (sim mode, `--simulate` only) `src/zogan/ai/geofence.py` (Haversine, circle/polygon zones) runs on simulated coordinates; with neither, risk and alerts are skipped. Either path feeds `src/zogan/ai/risk_engine.py`, which produces a 0–100 score → LOW/MEDIUM/HIGH/CRITICAL with safeguards (e.g. single-frame detections capped at MEDIUM, CRITICAL needs persistence + confidence + proximity) and event lifecycle/resolution. See `docs/RISK_ENGINE.md`.
4. **Rendering** — `src/zogan/ai/renderer.py` draws HUD, boxes, trails, banners.
5. **Alerting** — `src/zogan/alerts/dispatcher.py:dispatch_alert` writes locally first (`src/zogan/alerts/event_logger.py` → `logs/alerts.jsonl`, atomic append), then delivers remotely on a background executor to the channels `config.ALERT_ROUTES` names for the level or kind: Telegram (`src/zogan/alerts/telegram.py`, patched in tests as `zogan.alerts.dispatcher.send_telegram_alert`) and ntfy / Exotel SMS / voice (`src/zogan/alerts/channels.py`, each a `Channel` registered with `register_channel`; third-party channels load from the `zogan.channels` entry point group). `src/zogan/alerts/incidents.py` (`IncidentNotifier`) decides which alert decisions go remote (ALERT, UPDATE, REMINDER, ESCALATION when nobody acknowledges, ALL_CLEAR, SYSTEM); every decision is still logged. Message text for all channels is `src/zogan/alerts/messages.py`. `src/zogan/alerts/telegram_bot.py` (`TelegramBot`, long polling, started by `Pipeline.run` when Telegram is configured) handles linking requests from other chats (`/subscribe`, admin approval, stored by `src/zogan/alerts/subscribers.py`; approved chats become extra Telegram recipients in the dispatcher), alert buttons (acknowledge → `IncidentNotifier.acknowledge`, review verdicts → `alerts/review.mark`) and commands; tests drive it with a fake `api`, and `tests/conftest.py` replaces real `.env` credentials with placeholders so no test can reach Telegram. Failed deliveries go to `src/zogan/alerts/queue.py` (`PersistentAlertQueue`, `logs/delivery_queue.jsonl`), one item per channel and recipient (`delivery_key`), retried by `DeliveryWorker` (started in `Pipeline.run`) for up to `ALERT_MAX_DELIVERY_AGE_SECONDS`. Remote failures must never block or crash the pipeline. See `docs/ALERTING.md` and `docs/FAILURE_RECOVERY.md`.
6. **Event clips** — `src/zogan/ai/event_clips.py` (`EventClipRecorder`) is fed every raw frame before rendering (rolling JPEG buffer); once an elephant is confirmed (`REQUIRED_DETECTIONS`, independent of the simulated risk path) it writes pre-roll + post-roll to `logs/clips/<timestamp>.mp4` + `.jpg` thumbnail, under a disk quota. `clip_path`/`thumbnail_path` go into the `AlertEvent`. Failures are logged, never raised. People are pixelated before anything is kept (`src/zogan/ai/privacy.py`, `PersonBlurrer`, COCO "person" class of `PRIVACY_PERSON_MODEL`): thumbnails at once, clips by a background worker from `<stem>.part.mp4`; if people cannot be looked for, the image or clip is dropped, never kept raw. Uncertain frames are pixelated the same way, and media older than `PRIVACY_RETENTION_DAYS` are pruned hourly. See `docs/PRIVACY.md`.
7. **Health** — `src/zogan/monitoring/health.py` (`SystemHealthMonitor`) tracks freshness, rolling FPS, consecutive failures, and HEALTHY/DEGRADED/OFFLINE transitions. `src/zogan/monitoring/watchdog.py` (`SystemdNotifier`) sends READY/WATCHDOG to systemd from `Pipeline.run` (no-op without systemd); unattended runs use `deploy/zogan.service` or `deploy/install_windows_task.ps1`. `src/zogan/ai/visibility.py` (`VisibilityMonitor`, fed the raw frame) marks the view CLEAR/POOR/BLIND (fog/dust, dark, blur, blocked, moved vs the reference frame `draw_zones.py` saves, frozen); not CLEAR degrades health, BLIND sends an operators-only SYSTEM message and pauses the incident's ALL CLEAR quiet period. `src/zogan/ai/weather.py` + `src/zogan/ai/weather_benchmark.py` measure detection under synthetic weather. `src/zogan/monitoring/test_doubles.py` provides `FakeClock`, `FakeCamera`, and faulty component doubles — use these in tests instead of real hardware/time. See `docs/SYSTEM_HEALTH.md`.

All tunables (thresholds, risk point caps, cooldowns, zone radii, demo coordinates, queue/retry limits, health thresholds) live as module constants in `src/zogan/config/settings.py`; add new knobs there rather than hardcoding. Per-device overrides come from `config/device.yaml` or `$ZOGAN_DEVICE_CONFIG` (`src/zogan/config/device.py`, validated against the defaults' types) and are applied to the `config` package, so always read settings as `config.NAME` at call time, never `config.settings.NAME` or a copied default. Telegram credentials come from `.env` (`TELEGRAM_BOT_TOKEN`, `TELEGRAM_CHAT_ID`; template in `.env.example`); alerting works without them.

Training tooling (`src/zogan/ai/train.py --data`, `src/zogan/ai/train_rfdetr.py` for the Apache-2.0 RF-DETR → ONNX path, `src/zogan/ai/validate_dataset.py --data`, `src/zogan/ai/evaluate_slices.py`) works on datasets built by `src/zogan/ai/data/build_dataset.py`; no training data is committed to git.

Next-generation data (roadmap phases 1–2) lives in `ai/data/`: `taxonomy.py` (one class, elephant; known look-alikes such as person/cattle/zebra in `BACKGROUND_CLASSES` have their boxes dropped and their images kept as background negatives; other unknown source classes need an explicit `class_map`), `extract_frames.py` (video → de-duplicated frames + `manifest.csv` with a content-hash video `group`), `autolabel.py` (YOLO pre-labels in the taxonomy, never overwrites existing labels), and `build_dataset.py` (merges sources from a spec like `datasets/specs/example.yaml`; every source needs a license; split assignment is a hash of the group so a video never spans splits and test sets stay stable across versions). Built datasets have no `path` key in `data.yaml` (Ultralytics resolves train/val/test relative to the file) and one `data_test_<domain>.yaml` per domain, because Ultralytics does not resolve custom split keys relative to the YAML. `src/zogan/ai/evaluate_slices.py` evaluates on those slices; `notebooks/train_colab.ipynb` is the Colab workflow (data and checkpoints on Google Drive, `src/zogan/ai/train.py --resume` after disconnects). Large data never goes into git.

The plan to make the system field-ready (open source but adoption-grade, India / Asian elephants, camera + thermal + seismic fusion, Apache-2.0 default detector), with decisions, north-star targets and per-item status, is `docs/ROADMAP.md`; check it before proposing new work and update its status table when an item ships.

Further docs: `docs/ALERTING.md`, `docs/ARCHITECTURE.md`, `docs/PROJECT_STRUCTURE.md`, `docs/CONTRIBUTING.md`.

Packaging: `zogan` on PyPI, installed with `install.sh` / `install.ps1` or `uvx zogan demo` (see `docs/DISTRIBUTION.md`); `.github/workflows/release.yml` publishes on a `vX.Y.Z` tag. The version lives in `pyproject.toml`, `src/zogan/__init__.py` and `CITATION.cff`. Package data (the demo photo) is in `src/zogan/assets/`.
