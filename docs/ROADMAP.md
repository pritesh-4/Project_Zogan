# Roadmap: from prototype to a field-ready edge system

Last updated: 2026-12-15. Update the status column when a phase item ships.

## Goal

"Industry ready" for Zogan means:

1. Measured **false-alarm rate and recall on real footage**, day and night.
2. Runs **unattended on edge hardware for weeks**.
3. Alerts **reach people without internet**.
4. **No simulated inputs** anywhere in the decision path.

## Decisions

| Topic | Decision |
|---|---|
| Deployment | One edge device per camera, offline, at the forest edge |
| First deployment | Pilot with 1–5 cameras |
| Model | **Elephant only** (one class). People, cattle and other animals stay in the data as unlabeled background images |
| Data | Day RGB video, night IR/thermal, camera-trap stills; stored on Google Drive (`MyDrive/zogan/`), never in git |
| Training | Google Colab (`notebooks/train_colab.ipynb`) |
| License | Undecided. Ultralytics is AGPL-3.0, so `ai/detector.Detector` stays the only code that touches the model library |
| Pace | No deadline; one phase per PR, merged and verified before the next |

## Status

| Phase | Item | Status |
|---|---|---|
| 0 Codebase prep | `ai/pipeline.py` split out, `--headless`, `config/device.yaml`, full pytest in CI, pyproject metadata | Done |
| 1 Data platform | Video → frames (`ai/data/extract_frames.py`), split by video, auto-labeling, dataset builder with licenses | Done |
| 1 Data platform | Taxonomy: elephant only, look-alikes as background negatives | Done |
| 2 Training | Colab notebook with resume, per-domain slice evaluation (`ai/evaluate_slices.py`) | Done |
| 2 Training | First real dataset spec (`datasets/specs/zogan_v2.yaml`), elephant_v2 as the default model | Done |
| 2 Training | Video-trained elephant-only model (elephant_v3), compared with v2 before it becomes the default | Waiting on the trained weights |
| 2 Training | Model registry: a model card per `models/elephant_vN/` and a version pin in config | To do |
| 2 Training | Promotion rule: a new model replaces the old one only if it wins on the fixed test set in every slice | To do |
| 3 Edge runtime | Event clips: pre-/post-event video + thumbnail, disk quota (`ai/event_clips.py`) | Done (branch `phase3-event-clips`) |
| 3 Edge runtime | Choose pilot hardware (recommended: Jetson Orin Nano; second choice Raspberry Pi 5 + Hailo-8L) | Decision needed |
| 3 Edge runtime | Export ONNX → TensorRT (or Hailo HEF) and benchmark FPS and latency on the device | To do, after hardware |
| 3 Edge runtime | Day/night handling: one model for both domains or switch on the IR signal (decide from slice metrics) | To do |
| 3 Edge runtime | Unattended operation: systemd service with auto-restart, health heartbeat, disk/thermal checks, log rotation | To do |
| 4 Alerts | SMS through a GSM modem, behind the same dispatcher as Telegram | To do |
| 4 Alerts | Optional siren/strobe via GPIO on CRITICAL only, with a manual mute | To do |
| 4 Alerts | Escalation lists per level in `device.yaml`; thumbnail attached to remote alerts | To do |
| 5 Real geometry | Zone polygons drawn in image space per camera (small calibration tool) replace simulated GPS | To do |
| 5 Real geometry | Optional ground-plane homography for approximate metres | To do |
| 6 Pilot | Shadow mode for 2–4 weeks: log everything, alert nobody | To do |
| 6 Pilot | Measure false alarms per camera per night, recall against ranger reports, detection-to-alert latency; tune thresholds; then switch alerts on | To do |

## Later (only after the pilot works)

- Hard-negative loop: false positives and event clips from deployed devices go back into the next dataset version.
- A small central server (events, clips, dashboard, device health, remote config), once there are more cameras than SSH can manage.
- OTA model updates using the registry and promotion rule.
- License decision: buy an Ultralytics enterprise license, or swap `Detector` for an Apache-2.0 detector (e.g. RT-DETR or YOLOX).

## Verification per phase

- Every phase: `pytest`, `ruff check .`, `ruff format --check .` and `python ai/simulate_risk.py` stay green. New modules get tests using `monitoring/test_doubles.py` instead of real hardware or time.
- Phase 2: a new model is promoted only with its slice table beating the current default.
- Phase 3: the benchmark reports FPS on the device; a 24-hour headless soak test with the network unplugged loses no events.
- Phase 6: field metrics from the shadow-mode logs.
