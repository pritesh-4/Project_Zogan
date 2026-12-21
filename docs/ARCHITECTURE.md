# Architecture

Zogan is one Python process per camera. It reads frames, confirms elephants, judges where they stand relative to
the village, and tells people, while logging everything locally first. Code lives in `src/zogan/`
(`ai`, `alerts`, `commands`, `config`, `monitoring`); `zogan <command>` (`src/zogan/cli.py`) runs every tool.

## What is real and what is not

- **Real:** YOLO detection and ByteTrack tracking on real frames; zones drawn on the camera image; the alert log;
  the channels; health and visibility measurements.
- **Simulated (demo only):** elephant GPS when no zones are drawn. A single camera cannot know an elephant's
  coordinates or its distance in metres without ground calibration, so image-zone distances are reported as not
  measured (`inf`), never invented.
- **Heuristic:** the risk score (`src/zogan/ai/risk_engine.py`) is rule-based decision support, not a validated
  model of elephant behaviour.

## The per-frame flow

```mermaid
flowchart TD
  CAM[Webcam / RTSP / video file] --> RD["latest_frame.open_capture<br/>(newest frame for live sources)"]
  RD --> P[ai.pipeline.Pipeline]
  P --> CLIP[ai.event_clips<br/>rolling buffer → clip + photo]
  P --> VIS[ai.visibility<br/>CLEAR / POOR / BLIND]
  P --> MOT{ai.motion gate<br/>anything moved? optional}
  MOT -- yes --> DET[YOLO / RF-DETR via model.track<br/>conf ≥ 0.70]
  DET --> UNC[ai.uncertain_frames<br/>0.40–0.70 → labelling folder]
  DET --> GATE{5 frames in a row?}
  GATE -- yes --> TRK[ai.tracking<br/>IDs, trails, direction]
  TRK --> ZONE["ai.image_zones (real)<br/>or ai.geofence (simulation)"]
  ZONE --> RISK[ai.risk_engine<br/>0–100 → LOW … CRITICAL]
  RISK --> POL[AlertPolicy + IncidentNotifier<br/>ALERT · UPDATE · REMINDER · ALL CLEAR · ESCALATION]
  POL --> DISP[alerts.dispatcher]
  DISP --> LOG[(logs/alerts.jsonl<br/>always first)]
  DISP --> CH[telegram · ntfy · sms · voice · webhook · local · plugins]
  CH -- failed --> Q[(alerts.queue<br/>retried up to 6 h)]
  P --> REN[ai.renderer<br/>HUD, boxes, banner]
  P --> HEALTH[monitoring.health<br/>HEALTHY / DEGRADED / OFFLINE]
```

1. **Capture.** `open_capture` (`src/zogan/ai/latest_frame.py`) wraps live sources in a reader that always hands
   over the newest frame, so a slow detector never falls behind the scene. A dead live camera is reconnected with
   backoff for as long as it takes; operators get OFFLINE once and RECOVERED when frames return.
2. **Detection.** `src/zogan/ai/model_manager.py` picks the weights (override → `models/elephant_v2/best.pt` →
   training output → COCO `yolo26n.pt`) and checks their SHA-256 pin. New model code goes through
   `src/zogan/ai/detector.py`, so an Apache-2.0 backend can replace Ultralytics (roadmap Track A). With
   `MOTION_GATE_ENABLED`, `MotionGate` (`src/zogan/ai/motion.py`) skips the detector on frames where nothing moved,
   but never for 30 s after motion or an elephant and never for more than 2 s. Frames with only below-threshold
   elephants go to `UncertainFrameSaver` (`src/zogan/ai/uncertain_frames.py`) as labelling data.
3. **Tracking.** `ElephantTracker` keeps one ID per elephant, a bounded trail and an image-space direction; a track
   is moving when its centre moved more than 10 % of its box height (4 px floor), so near and far elephants are
   judged alike.
4. **Where it stands.** With `IMAGE_ZONES` set, the bottom-centre of each box is classified into the drawn
   VILLAGE / BUFFER / FOREST polygons, and the zone's local name ("school path") goes into alerts. Without
   zones, simulated GPS feeds `src/zogan/ai/geofence.py`. With neither, risk and alerts are skipped.
5. **Risk.** `RiskEngine` scores zone, approach, group size, persistence, confidence and duration, with
   safeguards (single-frame detections capped at MEDIUM; CRITICAL needs persistence, confidence and proximity).
   See [RISK_ENGINE.md](RISK_ENGINE.md).
6. **Alerting.** `dispatch_alert` writes the local log first, then delivers on a background thread to the
   channels `ALERT_ROUTES` names for the level or kind. `IncidentNotifier` turns alert decisions into a short
   thread per incident. Failed deliveries are queued per channel and recipient and retried by `DeliveryWorker`.
   Remote failures never block or crash the video loop. See [ALERTING.md](ALERTING.md) and
   [FAILURE_RECOVERY.md](FAILURE_RECOVERY.md).
7. **People.** `TelegramBot` (long polling, no public IP needed) handles acknowledgements, review verdicts,
   linking other chats, `/report` sightings from people, and the SMS phone book (`/addphone`). See
   [TELEGRAM_BOT.md](TELEGRAM_BOT.md).
8. **Health.** `SystemHealthMonitor` tracks freshness, FPS and failures; `VisibilityMonitor` notices fog, dark,
   blur, a blocked or moved camera and a frozen stream; `SystemdNotifier` feeds the systemd watchdog. See
   [SYSTEM_HEALTH.md](SYSTEM_HEALTH.md).

## Configuration and secrets

Every tunable is a constant in `src/zogan/config/settings.py`. Each device overrides them in `config/device.yaml`
or the file `$ZOGAN_DEVICE_CONFIG` names; overrides are type-checked, and a partial `ALERT_ROUTES` changes only
the kinds it lists. Read settings as `config.NAME` at call time. Secrets (bot token, API keys, gateway login)
live only in `.env`; placeholders count as "not configured", and CI fails if a secret file is tracked.

## Where it runs

One process on a laptop, Raspberry Pi or Jetson next to the camera, kept alive by systemd
(`deploy/zogan.service`, with a watchdog) or the Windows task (`deploy/install_windows_task.ps1`). See
[DEPLOY.md](DEPLOY.md). Hardware, thermal and seismic sensing and a multi-site hub are planned in
[ROADMAP.md](ROADMAP.md).

## Testing

`pytest` runs the whole suite with no network and no real Telegram: `Pipeline` takes an injectable
`camera_factory` and any model with an Ultralytics-style `track()`, and `src/zogan/monitoring/test_doubles.py`
provides `FakeCamera`, `FakeClock` and faulty components. `zogan simulate` exercises the risk engine in CI.
