# Roadmap: an open-source, field-grade elephant early-warning system for rural India

Last updated: 2026-12-22. Update the status column when an item ships.

## Resume here

**State on 2026-12-22:** 1.0.1 fixes the outage, restart and power-cut bugs found in an audit of 1.0.0
([CHANGELOG](../CHANGELOG.md)). Development is paused; CI still runs every Monday against the newest dependencies.

**What is not proven:** no field site has run Zogan. Recall on Asian elephants, at night and in Indian scenes is
unmeasured. The 24 h soak on a field board has not been done, and SMS, voice and ntfy were tested against fakes only.

**First steps when work resumes:**

1. Look at the latest CI and CodeQL runs and the open Dependabot pull requests; fix what broke during the pause.
   (GitHub turns scheduled runs off after 60 days without a commit; the Actions page has a button to turn them on.)
2. If `https://pypi.org/project/zogan/` does not exist, do the [one-time PyPI setup](DISTRIBUTION.md).
3. Find a field partner or licensed Asian-elephant footage, then measure before building anything: `zogan run --shadow`
   and [PILOT.md](PILOT.md).

## Goal

Zogan is open source, but built to the standard that a forest department, an
NGO or a company would adopt, and simple enough to run in rural India.

North-star targets, measured on held-out field footage and in the pilot:

- **Recall ≥ 95%** on elephants inside the monitored zone, day and night.
- **< 1 false alarm per camera per week** after sensor fusion.
- **Detection → alert on a phone in < 30 s**, with no internet (SMS / LoRa).
- **≥ 30 days unattended on solar**, with remote health checks.
- **No simulated inputs** in the decision path. Every alert carries its
  evidence (clip, thumbnail, sensor readings).
- **Adoptable**: Apache-2.0 code and default model, an install guide, a model
  card, a privacy policy and an EarthRanger integration.

For comparison, the best published field result in India (TrailGuard AI, West
Bengal) sent alerts in about 42 s and had night detection as its weak point.

## Decisions

| Topic | Decision |
|---|---|
| Purpose | Open source, adoption-grade (forest departments, NGOs, companies), practical in rural areas |
| Region | India, Asian elephants, forest-edge villages |
| Model | Elephant only (one class); people, cattle and other animals kept as background negatives |
| Sensors | Camera (RGB + IR) + low-cost thermal + seismic geophone, fused into one decision |
| Deployment | One solar-powered edge node per site, offline first; a self-hosted command centre is optional |
| Detector license | Ship an Apache-2.0 detector (RF-DETR or D-FINE) by default; Ultralytics YOLO (AGPL) stays an optional backend behind `ai/detector.Detector` |
| Data | Own field footage (with partners) + licensed public data; on Google Drive, never in git |
| Pace | No deadline. About 16 weeks for stages 1–4; one PR per item |

**Decided 2026-12-15:** the repo code is Apache-2.0 (`LICENSE`, `NOTICE`).
Until Track A ships, the default YOLO backend and `elephant_v2` weights remain
AGPL-3.0 through Ultralytics.

**Decided 2026-12-16:** ground-level basics before integrations. Items marked **After pilot** wait until a field
partner asks for them; until then the work goes to what a village needs on day one.

**Open decisions:** the edge board (decided by the Track F benchmark); a field partner (forest
division or NGO) for footage and the pilot.

## Checkpoint v1.0: pilot-ready, then feature freeze

**Decided 2026-12-21.** The software is ahead of the evidence: what is missing now is field footage, a partner and
pilot numbers, not features. v1.0 is the point where a forest division or NGO can install one node and run a
shadow pilot. After v1.0 only bug fixes and items a real partner or user asks for are built; everything marked
To do or After pilot below waits for that.

| Item | Status |
|---|---|
| Shadow mode: log every alert, send none (`SHADOW_MODE`, `zogan run --shadow`) | Done |
| Privacy minimum: blur people in stored clips, thumbnails and uncertain frames; retention limit ([PRIVACY.md](PRIVACY.md)) | Done |
| 24 h offline soak test: no lost events, result recorded | Partly: `zogan soak` built; a 1-hour run with two outages passed on a laptop (7 of 7 messages, 0 duplicates, no memory growth, [SOAK_TEST.md](SOAK_TEST.md)). The 24 h run on the target board waits for the hardware |
| Track A closed either way: RF-DETR becomes default only if `zogan promote` passes | Done: no RF-DETR candidate trained on the dataset yet (needs a Colab GPU run), so v1.0 ships YOLO `elephant_v2` by default with the AGPL terms spelled out in [LICENSING.md](LICENSING.md). Switching later needs only the training run and `zogan promote`, no code |
| `docs/HARDWARE.md`: reference parts list, marked untested | Done ([HARDWARE.md](HARDWARE.md)) |
| `docs/PILOT.md`: install, zones, what to log, how to measure recall and false alarms (`zogan review pilot`) | Done ([PILOT.md](PILOT.md)) |
| v1.0.0 release: PyPI, tag, release notes ([v1.0.0](releases/v1.0.0.md)) | Done: GitHub release; PyPI after the owner's one-time setup ([DISTRIBUTION.md](DISTRIBUTION.md)) |
| v1.0.1: fixes for outages, restarts and power cuts ([v1.0.1](releases/v1.0.1.md)) | Done |

## Done so far

| Item | Status |
|---|---|
| Codebase prep: `src/zogan/ai/pipeline.py`, `--headless`, `config/device.yaml`, full pytest in CI | Done |
| Data platform: video → frames, split by video, auto-labeling, dataset builder with licenses | Done |
| Elephant-only taxonomy with background negatives | Done |
| Colab training with resume, per-domain slice evaluation (`src/zogan/ai/evaluate_slices.py`) | Done |
| elephant_v2 (African Wildlife) as the default model | Done |
| Event clips: pre-/post-event video + thumbnail, disk quota (`src/zogan/ai/event_clips.py`) | Done (branch `phase3-event-clips`) |
| Repo code relicensed to Apache-2.0 | Done (branch `phase3-event-clips`) |

## Stage 1 (weeks 1–4): foundations for adoption

| Track | Item | Status |
|---|---|---|
| A. License-free model path | Backend interface in `src/zogan/ai/detector.py` (Ultralytics, or RF-DETR / D-FINE via ONNX Runtime / TensorRT) | In progress: `load_model` picks the backend by file type; an RF-DETR ONNX export (`.onnx` + `classes.txt`) runs in `zogan run` with an IoU tracker. `zogan promote` and the weather benchmark accept `.onnx` models (`zogan evaluate`'s mAP stays YOLO-only). `zogan train-rfdetr` trains and exports one (Colab step 10). To do: train it on the real dataset and make it the default if `zogan promote` passes |
| A | Model registry: model card per `models/elephant_vN/`, version pin in `src/zogan/config/settings.py` | Done for elephant_v2 (`CUSTOM_MODEL_SHA256`, model recorded on every alert) |
| A | Promotion rule: a new model wins on the val set in every slice, or it doesn't ship (`zogan promote`, `src/zogan/ai/promote.py`); the test set is used once, as the final check before a release (`--split test`) | Done |
| B. Real geometry | Calibration tool: click zone polygons on a camera frame, save them to `device.yaml` | Done (`src/zogan/commands/draw_zones.py`) |
| B | Image-space zones replace simulated GPS in the decision path when configured (`src/zogan/ai/image_zones.py`, `IMAGE_ZONES`) | Done |
| B | Homography to metres (ground calibration), so proximity points and the CRITICAL distance rule use real distances | To do |
| C. Asian elephant data | Field footage with a partner → `extract_frames.py` → teacher auto-labels (Grounding DINO / OWL in `autolabel.py`) → human review | To do |
| C | First elephant-only candidate `models/elephant_v3` stored and compared with v2: fewer cattle false alarms, lower recall; v2 stays active | Done |
| C | Uncertain-frame capture: below-threshold elephants saved with pre-labels as a dataset source (`src/zogan/ai/uncertain_frames.py`) | Done |
| C | Retrain v3 on a `build_dataset.py` dataset (video frames + cattle/people negatives, licenses recorded); promote only if it beats v2 on every test | To do |

## Stage 2 (weeks 5–9): the multi-sensor edge node

| Track | Item | Status |
|---|---|---|
| D. Hardware reference design | Bill of materials in `docs/HARDWARE.md`: board, RGB+IR camera, radiometric thermal module, geophone + ADC, PIR, solar + battery sizing, enclosure | Paper design done (camera node; thermal/seismic planning only); to be measured on a real board |
| E. Sensor fusion | `sensors/` package: thermal reader, seismic sampler, with fakes in `src/zogan/monitoring/test_doubles.py` | To do |
| E | Seismic rumble/footfall classifier (MFCC + light classifier, as in published Raspberry Pi work) | To do |
| E | Fusion layer in front of `src/zogan/ai/risk_engine.py`: seismic says "possible" early, vision/thermal confirms | To do |
| F. Edge runtime | TensorRT / Hailo export + FPS/latency/power benchmark that decides Jetson Orin Nano vs Pi 5 + Hailo-8 | To do |
| F | Night via thermal; PIR/seismic wake for power saving | To do |
| F | Software motion gate: skip the detector on still frames (`src/zogan/ai/motion.py`, `MOTION_GATE_ENABLED`) | Done (off by default; measure power on the chosen board) |
| F | Docker image (CPU, amd64/arm64) built and smoke-tested in CI | Done |
| F | Know when the camera can't see: visibility monitor (fog/dust, dark, blur, blocked, moved, frozen), operators told, no ALL CLEAR while blind (`src/zogan/ai/visibility.py`) | Done |
| F | Weather robustness benchmark: synthetic fog, dust, rain, dark, blur, glare, dirty lens (`src/zogan/ai/weather_benchmark.py`); full run on elephant_v2 recorded in its model card; DARK/BLUR thresholds set from it | Done |
| F | Weather-augmented retrain (the same corruptions in `build_dataset.py`), and dehaze/low-light enhancement only where the benchmark shows a gain | To do |
| F | Start on boot and restart: systemd service with watchdog (`deploy/zogan.service`, `src/zogan/monitoring/watchdog.py`), Windows Task Scheduler installer | Done |
| F | Log rotation: `alerts.jsonl` at 10 MB with 5 backups, Windows `service.log` between runs | Done |
| F | Newest-frame reading for live cameras (`src/zogan/ai/latest_frame.py`): a 5 FPS detector on a 25 FPS stream fell 22 s behind in 30 s; now under one frame | Done |
| F | Clock check: a clock before the release or behind the last alert is reported in `zogan health` and to operators | Done |
| F | Signed OTA model updates with rollback, disk/thermal/power health | After pilot |
| F | 24-hour soak test with the network unplugged: no lost events | Partly: `zogan soak`, 1 h laptop run passed ([SOAK_TEST.md](SOAK_TEST.md)); 24 h on the board to do |

## Stage 3 (weeks 10–13): alerts that reach villages

| Track | Item | Status |
|---|---|---|
| G. Alert channels | Incident threads (ALERT, UPDATE, REMINDER, ALL CLEAR, SYSTEM), camera/site/local time on every message, DELAYED marking ([ALERTING.md](ALERTING.md)) | Done |
| G | Offline-safe delivery: per-channel/recipient queue items, retries for 6 h with capped backoff, background worker, heartbeat URL (dead-man's switch) | Done |
| G | ntfy push and Exotel SMS / voice, routed per level in `ALERT_ROUTES` | Done in code, not yet tried with real accounts (SMS needs DLT registration) |
| G | SMS with no internet: Android phone gateway (`SMS_GATEWAY_URL`, numbers added with `/addphone`) done; GSM modem on the Pi, local-language SMS templates and IVR recordings (Tamil, Kannada, Malayalam, Odia, Bengali, Assamese) to do | Partly done |
| G | Two-way Telegram bot: acknowledge (stops reminders), real / false-alarm review buttons, /status /incident /last /clip /stats | Done |
| G | Others link to the bot with /subscribe; operator approves; alerts go to every linked chat (`src/zogan/alerts/subscribers.py`) | Done |
| G | One bot for many cameras: a central hub that the devices report to, with per-site subscriptions | To do |
| G | Escalation: nobody acknowledged in 5 min → urgent push + voice call to operators (`src/zogan/alerts/incidents.py`) | Done |
| G | Local alarm at the site: `local` channel runs a command (siren, light, relay, smart plug), no internet needed | Done |
| G | Place names in alerts: `zogan zones` asks each zone's local name; alerts and SMS say "near school path" | Done |
| G | Sighting reports from people: `/report` in the bot warns every linked chat, marked as not seen by the camera | Done |
| G | Multi-step escalation chains (next person, then district office) | After pilot |
| G | Webhook channel with JSON or CAP 1.2 XML (`src/zogan/alerts/cap.py`); passes the CAP 1.2 schema, not yet sent to SACHET (needs a registered agency) | Done |
| G | LoRa for short alert packets between nodes | After pilot |
| G | Thumbnail with Telegram alerts, behind `src/zogan/alerts/dispatcher.py` and the offline queue | Done |
| G | WhatsApp channel | After pilot |
| H. Command centre | Self-hosted dashboard: events, clips, device health, map | To do |
| H | EarthRanger connector through Gundi (events + image attachments) | After pilot |
| H | Hard-negative loop: event clips and false alarms flow into the next dataset version | Done (`src/zogan/alerts/review.py`; first use: the retrain in Track C) |
| I. Trajectory-aware risk | Per-track paths, approach speed and tortuosity features; risk calibrated on pilot data with uncertainty, still explainable | After pilot |

## Stage 4 (weeks 14–16+): field validation and openness

| Track | Item | Status |
|---|---|---|
| J. Pilot | 1–5 nodes in shadow mode for 2–4 weeks with a partner: log everything, alert nobody | To do |
| J | Measure recall against ranger logs, false alarms per night and latency; tune thresholds; go live | To do |
| K. Trust & safety | Privacy aligned with India's DPDP Act 2023: blur people in stored clips, retention limits, consent | Partly done: blurring and retention ([PRIVACY.md](PRIVACY.md)); consent and notices are the deploying partner's, guided there |
| K | Secure boot, encrypted storage, signed models, threat model | To do |
| K | Honesty statement: what Zogan can and cannot detect (README, "What's real and what's not") | Done |
| L. Open release | Open ground-level Asian-elephant RGB + thermal + seismic dataset (licensed, consented) and model card | To do |
| L | Optional paper (e.g. Conservation Science and Practice, Remote Sensing in Ecology and Conservation) | To do |
| L | PyPI install for developers (`uv tool install zogan`), model downloaded on first run ([DISTRIBUTION.md](DISTRIBUTION.md)) | Built (0.10.0): `install.sh` / `install.ps1`, `uvx zogan demo`, release workflow with Trusted Publishing; the installers use the wheel on the GitHub release. To do: the one-time PyPI setup |
| L | Landing page with "Get started" and "Install" ([DISTRIBUTION.md](DISTRIBUTION.md)) | Done: <https://zogan-landing.vercel.app/> |

## Later research (after the pilot works)

- Individual re-identification from ear patterns, human-in-the-loop (as in ElephantBook).
- Herd counting; behaviour cues (calves, musth).
- Randomised multi-modal deterrent trials, with an ethics review. Evidence shows elephants get used to single deterrents, so alerts to people stay primary.
- Synthetic thermal data to cover rare night conditions.
- OTA fleet management once there are more nodes than SSH can handle.

## Verification

- Every PR: `pytest`, `ruff check .`, `ruff format --check .` and `zogan simulate` stay green. New sensors are tested through fakes in `src/zogan/monitoring/test_doubles.py`, never real hardware or time.
- Models: promoted only with a per-slice table beating the current default.
- Edge: benchmark numbers on the device; the 24-hour network-off soak test.
- Pilot: the north-star metrics, measured against shadow-mode logs and ranger reports.

## Research basis

What each source changed in this plan:

- TrailGuard AI camera alerts in West Bengal, 266 events, about 42 s alerts, night was the weak spot: [Conservation Science and Practice 2025](https://conbio.onlinelibrary.wiley.com/doi/10.1111/csp2.70186), [preprint](https://www.preprints.org/manuscript/202406.2065/v2), [JICA project page](https://www.jica.go.jp/english/about/dx/goodpractice/dxlab/1570016_68036.html)
- Forest departments already run thermal AI command centres (Tamil Nadu, Gudalur): [The Better India](https://thebetterindia.com/wildlife/thermal-cameras-elephants-india-human-wildlife-conflict-11728218)
- Fibre-optic vibration sensing on Indian Railways (Gajraj): [The Better India](https://thebetterindia.com/wildlife/gajraj-ai-indian-railways-elephant-detection-forest-tracks-12256162), [RDSO specification](https://rdso.indianrailways.gov.in/uploads/2024-10-23-Signed%20specification%20EIDS.pdf)
- Seismic rumble detection on a Raspberry Pi: [arXiv 2312.02831](https://arxiv.org/pdf/2312.02831); long-range seismic event detection: [arXiv 2509.02920](https://arxiv.org/pdf/2509.02920); lightweight call classification: [Sensors 2025](https://www.ncbi.nlm.nih.gov/pmc/articles/PMC11768931/)
- Thermal elephant data gap: [EleThermal / Elemantra](https://arxiv.org/pdf/2310.15012), [InfraNet](https://djdhillxn.github.io/assets/pdf/InfraNet%20-%20AVSS%202025.pdf), [BIRDSAI](https://openaccess.thecvf.com/content_WACV_2020/papers/Bondi_BIRDSAI_A_Dataset_for_Detection_and_Tracking_in_Aerial_Thermal_WACV_2020_paper.pdf), [synthetic thermal](https://arxiv.org/pdf/2609.32944)
- Apache-2.0 real-time detectors: [RF-DETR paper](https://arxiv.org/html/2511.09554v2), [RF-DETR benchmarks](https://rfdetr.roboflow.com/develop/learn/benchmarks/), [comparison incl. D-FINE](https://blog.roboflow.com/rf-detr-vs-alternatives/); MegaDetector licensing: [model zoo](https://microsoft.github.io/MegaDetector/model_zoo/)
- Self-hosted camera-trap alerting with open-weight models: [arXiv 2611.18751](https://arxiv.org/pdf/2611.18751)
- Open-vocabulary teachers for auto-labeling: [DART](https://arxiv.org/pdf/2407.09174), [OpenWildlife](https://arxiv.org/html/2506.19204v1)
- Movement "staging" before crop incursions: [arXiv 2404.09024](https://arxiv.org/html/2404.09024v2)
- Edge power: [YOLO26 on Hailo vs Jetson at about 5 W](https://danieldubinsky.github.io/personal-site/case-studies/yolo26-jetson-vs-hailo/)
- LoRa mesh limits: [WILDLABS discussion](https://wildlabs.net/en/comment/13693)
- EarthRanger integration: [camera traps via Gundi](https://earthranger-support.helpjuice.com/en_US/camera-traps), [API](https://earthranger-support.helpjuice.com/en_US/earthranger-api)
- Deterrents and habituation: [strobe barriers, Botswana](https://cambridge.org/core/services/aop-cambridge-core/content/view/S0030605319001182), [review](https://link.springer.com/article/10.1007/s10344-022-01599-2)
- Individual re-ID: [ElephantBook](https://arxiv.org/pdf/2106.15083)
