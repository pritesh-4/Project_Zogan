# CLAUDE.md

This file provides guidance to Claude Code (claude.ai/code) when working with code in this repository.

## Project

Project Zogan: a software-only research prototype for elephant detection (Ultralytics YOLO), ByteTrack tracking, zone-based risk scoring, and alerting (JSONL log + Telegram). Risk zones are either drawn on each camera's image (`IMAGE_ZONES`, real) or, when none are set, fed by **simulated** elephant GPS — a monocular camera cannot produce GPS or metres without ground calibration, so image-zone distances are reported as unmeasured (`inf`), never invented. Keep that distinction honest in code and docs; don't describe the risk engine as a validated behavior model.

The code is Apache-2.0 (`LICENSE`, `NOTICE`). Ultralytics is AGPL-3.0 and so are weights trained with it (e.g. `models/elephant_v2`); import it only as a dependency (today `scripts/run_camera.py`, `ai/detector.py` and the training/eval tools do), never copy its source into the repo, and route new runtime model code through `ai/detector.py` so roadmap Track A can swap in an Apache-2.0 backend.

## Commands

Windows dev setup uses `venv/` (`.\venv\Scripts\Activate.ps1`). Python 3.10/3.11; CI runs 3.11 on Ubuntu.

```bash
pip install -r requirements.txt -r requirements-dev.txt

pytest                                   # full suite (tests/)
pytest tests/test_phase7.py              # one module
pytest tests/test_phase7.py::test_name   # one test

ruff check .                             # lint (only E4/E7/E9/F rules)
ruff format --check .                    # CI fails on unformatted code; fix with `ruff format .`

python scripts/health_check.py           # environment/dependency check
python ai/simulate_risk.py               # risk-engine scenario run (CI gate)

python scripts/run_camera.py [--source video.mp4] [--headless]   # live pipeline; Q quits
python scripts/detect_image.py img.jpg --conf 0.65 --save out.jpg --no-show
python alerts/history_cli.py             # browse logs/alerts.jsonl
python alerts/review.py list             # review alerts: mark elephant / false_alarm, stats, export negatives
```

Older tests are numbered by development phase (`test_phase2` … `test_phase9`, plus `test_alerts`); CI runs the whole suite with `pytest`. Some tests write preview JPGs to the repo root (git-ignored). The venv's `pip` may point at the system Python on this machine; use `venv/Scripts/python.exe -m pip`.

## Architecture

`ai/pipeline.py` (`Pipeline`) is the per-frame orchestrator and the integration point for everything; `scripts/run_camera.py` is only the CLI that resolves model and source (and re-exports names older tests import). `Pipeline` takes an injectable `camera_factory` and any model with an Ultralytics-style `track()`, so `tests/test_pipeline.py` drives it with `FakeCamera` and a fake model. Per frame:

1. **Detection** — `ai/model_manager.py` resolves weights in priority order: explicit override → `models/elephant_v2/best.pt` → `runs/detect/elephant_v2/weights/best.pt` → `models/yolo26n.pt` (COCO). `ai/detector.py` wraps YOLO into `Detection` dataclasses. Confidence gate (0.70) then a persistence gate (N consecutive frames) before anything is "confirmed".
2. **Tracking** — `ai/tracking.py` (`ElephantTracker`) holds track IDs, bounded centroid history, and image-space direction.
3. **Spatial/risk** — if `config.IMAGE_ZONES` is set (normalized polygons per camera, drawn with `scripts/draw_zones.py`), `ai/image_zones.py` classifies each track's box bottom-centre and derives the approach trend from image distance to the VILLAGE zone; otherwise (sim mode) `ai/geofence.py` (Haversine, circle/polygon zones) runs on simulated coordinates; with neither, risk and alerts are skipped. Either path feeds `ai/risk_engine.py`, which produces a 0–100 score → LOW/MEDIUM/HIGH/CRITICAL with safeguards (e.g. single-frame detections capped at MEDIUM, CRITICAL needs persistence + confidence + proximity) and event lifecycle/resolution. See `docs/RISK_ENGINE.md`.
4. **Rendering** — `ai/renderer.py` draws HUD, boxes, trails, banners.
5. **Alerting** — `alerts/dispatcher.py:dispatch_alert` writes locally first (`alerts/event_logger.py` → `logs/alerts.jsonl`, atomic append), then delivers remotely on a background executor to the channels `config.ALERT_ROUTES` names for the level or kind: Telegram (`alerts/telegram.py`, patched in tests as `alerts.dispatcher.send_telegram_alert`) and ntfy / Exotel SMS / voice (`alerts/channels.py`). `alerts/incidents.py` (`IncidentNotifier`) decides which alert decisions go remote (ALERT, UPDATE, REMINDER, ESCALATION when nobody acknowledges, ALL_CLEAR, SYSTEM); every decision is still logged. Message text for all channels is `alerts/messages.py`. `alerts/telegram_bot.py` (`TelegramBot`, long polling, started by `Pipeline.run` when Telegram is configured) handles linking requests from other chats (`/subscribe`, admin approval, stored by `alerts/subscribers.py`; approved chats become extra Telegram recipients in the dispatcher), alert buttons (acknowledge → `IncidentNotifier.acknowledge`, review verdicts → `alerts/review.mark`) and commands; tests drive it with a fake `api`, and `tests/conftest.py` replaces real `.env` credentials with placeholders so no test can reach Telegram. Failed deliveries go to `alerts/queue.py` (`PersistentAlertQueue`, `logs/delivery_queue.jsonl`), one item per channel and recipient (`delivery_key`), retried by `DeliveryWorker` (started in `Pipeline.run`) for up to `ALERT_MAX_DELIVERY_AGE_SECONDS`. Remote failures must never block or crash the pipeline. See `docs/ALERTING.md` and `docs/FAILURE_RECOVERY.md`.
6. **Event clips** — `ai/event_clips.py` (`EventClipRecorder`) is fed every raw frame before rendering (rolling JPEG buffer); once an elephant is confirmed (`REQUIRED_DETECTIONS`, independent of the simulated risk path) it writes pre-roll + post-roll to `logs/clips/<timestamp>.mp4` + `.jpg` thumbnail, under a disk quota. `clip_path`/`thumbnail_path` go into the `AlertEvent`. Failures are logged, never raised.
7. **Health** — `monitoring/health.py` (`SystemHealthMonitor`) tracks freshness, rolling FPS, consecutive failures, and HEALTHY/DEGRADED/OFFLINE transitions. `monitoring/watchdog.py` (`SystemdNotifier`) sends READY/WATCHDOG to systemd from `Pipeline.run` (no-op without systemd); unattended runs use `deploy/zogan.service` or `deploy/install_windows_task.ps1`. `ai/visibility.py` (`VisibilityMonitor`, fed the raw frame) marks the view CLEAR/POOR/BLIND (fog/dust, dark, blur, blocked, moved vs the reference frame `draw_zones.py` saves, frozen); not CLEAR degrades health, BLIND sends an operators-only SYSTEM message and pauses the incident's ALL CLEAR quiet period. `ai/weather.py` + `ai/weather_benchmark.py` measure detection under synthetic weather. `monitoring/test_doubles.py` provides `FakeClock`, `FakeCamera`, and faulty component doubles — use these in tests instead of real hardware/time. See `docs/SYSTEM_HEALTH.md`.

All tunables (thresholds, risk point caps, cooldowns, zone radii, demo coordinates, queue/retry limits, health thresholds) live as module constants in `config/settings.py`; add new knobs there rather than hardcoding. Per-device overrides come from `config/device.yaml` or `$ZOGAN_DEVICE_CONFIG` (`config/device.py`, validated against the defaults' types) and are applied to the `config` package, so always read settings as `config.NAME` at call time, never `config.settings.NAME` or a copied default. Telegram credentials come from `.env` (`TELEGRAM_BOT_TOKEN`, `TELEGRAM_CHAT_ID`; template in `.env.example`); alerting works without them.

Training tooling (`ai/train.py --data`, `ai/validate_dataset.py --data`, `ai/evaluate_slices.py`) works on datasets built by `ai/data/build_dataset.py`; no training data is committed to git.

Next-generation data (roadmap phases 1–2) lives in `ai/data/`: `taxonomy.py` (one class, elephant; known look-alikes such as person/cattle/zebra in `BACKGROUND_CLASSES` have their boxes dropped and their images kept as background negatives; other unknown source classes need an explicit `class_map`), `extract_frames.py` (video → de-duplicated frames + `manifest.csv` with a content-hash video `group`), `autolabel.py` (YOLO pre-labels in the taxonomy, never overwrites existing labels), and `build_dataset.py` (merges sources from a spec like `datasets/specs/example.yaml`; every source needs a license; split assignment is a hash of the group so a video never spans splits and test sets stay stable across versions). Built datasets have no `path` key in `data.yaml` (Ultralytics resolves train/val/test relative to the file) and one `data_test_<domain>.yaml` per domain, because Ultralytics does not resolve custom split keys relative to the YAML. `ai/evaluate_slices.py` evaluates on those slices; `notebooks/train_colab.ipynb` is the Colab workflow (data and checkpoints on Google Drive, `ai/train.py --resume` after disconnects). Large data never goes into git.

The plan to make the system field-ready (open source but adoption-grade, India / Asian elephants, camera + thermal + seismic fusion, Apache-2.0 default detector), with decisions, north-star targets and per-item status, is `docs/ROADMAP.md`; check it before proposing new work and update its status table when an item ships.

Further docs: `docs/ALERTING.md`, `docs/ARCHITECTURE.md`, `docs/PROJECT_STRUCTURE.md`, `docs/CONTRIBUTING.md`.
