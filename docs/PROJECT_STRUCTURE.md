# Project structure

```text
Project_Zogan/
├── src/zogan/                 the installable package (`pip install -e .` gives the `zogan` command)
│   ├── cli.py                 `zogan <command>`: one entry point for every tool below
│   ├── ai/                    detection, tracking, zones, risk engine, event clips, uncertain frames, motion gate,
│   │                          visibility, weather, training tools
│   │   └── data/              dataset tools: frame extraction, auto-labelling, dataset builder, taxonomy
│   ├── alerts/                alert log, incidents, dispatcher, retry queue, channels (plugin interface),
│   │                          Telegram client and bot, subscribers, review loop, history
│   ├── commands/              run_camera, detect_image, draw_zones, health_check, setup_ntfy
│   ├── config/                settings.py (all defaults) and device.py (per-device overrides)
│   └── monitoring/            system health, systemd watchdog, test doubles
├── config/                    per-device files: device.example.yaml, zones.example.yaml (device.yaml is git-ignored)
├── models/                    model cards and weights (elephant_v2 is the default)
├── datasets/specs/            dataset recipes, each source with its license
├── deploy/                    systemd unit (Linux) and Task Scheduler installer (Windows); Dockerfile at the root
├── notebooks/                 Colab training workflow
├── docs/                      guides and design notes (history/ keeps older reports, assets/ the mascot and banner)
├── tests/                     pytest suite, no network and no real Telegram
└── logs/                      runtime output (git-ignored): alerts, clips, uncertain frames, queue, acks, reviews,
                               subscribers
```

## Where to start reading

1. `src/zogan/ai/pipeline.py`: the per-frame orchestrator; everything else plugs into it.
2. `src/zogan/ai/risk_engine.py`: how a tracked elephant becomes a LOW … CRITICAL score ([RISK_ENGINE.md](RISK_ENGINE.md)).
3. `src/zogan/alerts/dispatcher.py` and `incidents.py`: what gets sent, to whom, and how failures are retried ([ALERTING.md](ALERTING.md)).
4. `src/zogan/alerts/channels.py`: the `Channel` interface for new alert channels.

## Settings

Defaults live in `src/zogan/config/settings.py`. A device overrides them in `config/device.yaml` (or the file named by
`$ZOGAN_DEVICE_CONFIG`). Code always reads `config.NAME` at call time, so overrides apply everywhere. Zogan looks for
`config/device.yaml`, and for model weights not found in the working directory, in the source checkout it was
installed from; set `$ZOGAN_HOME` to use another folder. `logs/` is written relative to the working directory, so
run Zogan from the project folder.

## Tests

| File | Covers |
|:--|:--|
| `test_detection_gate.py` | Confidence and persistence gate, cooldown, HUD |
| `test_tracking.py` | Track IDs, history, direction |
| `test_geofence_risk.py` | Haversine geofence and the first risk rules |
| `test_risk_engine.py` | Risk engine scenarios and safeguards |
| `test_image_zones.py` | Zones drawn on the camera image |
| `test_alert_events.py`, `test_alerts.py` | Alert events, the local log, Telegram formatting |
| `test_alert_delivery.py` | Channels, plugins, routing, retry queue, delivery worker |
| `test_alert_escalation.py` | Incidents, reminders, escalation |
| `test_telegram_*.py` | The bot, photos, subscribers |
| `test_health.py`, `test_offline_recovery.py` | Health states, offline-first delivery and recovery |
| `test_visibility.py`, `test_weather.py` | Blind-camera detection, synthetic weather |
| `test_motion_gate.py`, `test_uncertain_frames.py` | Skipping still frames, saving uncertain frames for labelling |
| `test_detector_backends.py` | ONNX RF-DETR backend, IoU tracker, RF-DETR training |
| `test_model_selection.py`, `test_model_pin.py` | Model resolution and the pinned weights hash |
| `test_dataset_validator.py`, `test_data_tools.py` | Dataset validation and data tools |
| `test_pipeline.py`, `test_event_clips.py`, `test_deploy.py`, `test_device_config.py`, `test_review.py`, `test_cli.py` | Pipeline, clips, unattended running, device config, review loop, the `zogan` command |
