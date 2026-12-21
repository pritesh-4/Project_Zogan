<div align="center">

<img src="https://raw.githubusercontent.com/pritesh-4/Project_Zogan/main/docs/assets/zogan-banner.jpg" alt="Zogan: open-source early warning for human–elephant conflict. A wild Asian elephant at the forest edge at dusk, framed by a detection box, while an alert reads: elephant near the village." width="100%">

<!-- A 10–15 s demo GIF (camera window + Telegram alert arriving) belongs under the badges: docs/assets/demo.gif -->

**A camera sees an elephant near a village. The people who need to move get a phone alert, with a photo, before it arrives.**

[![CI](https://github.com/pritesh-4/Project_Zogan/actions/workflows/ci.yml/badge.svg)](https://github.com/pritesh-4/Project_Zogan/actions/workflows/ci.yml)
[![Python](https://img.shields.io/badge/python-3.10%2B-blue.svg)](https://www.python.org/)
[![Code license](https://img.shields.io/badge/code-Apache--2.0-green.svg)](https://github.com/pritesh-4/Project_Zogan/blob/main/LICENSE)
[![Status](https://img.shields.io/badge/status-research%20prototype-orange.svg)](#whats-real-and-whats-not)
[![Code style: ruff](https://img.shields.io/badge/code%20style-ruff-000000.svg)](https://github.com/astral-sh/ruff)
[![PRs welcome](https://img.shields.io/badge/PRs-welcome-brightgreen.svg)](https://github.com/pritesh-4/Project_Zogan/blob/main/docs/CONTRIBUTING.md)

[Who it's for](#who-its-for) · [Quick start](#quick-start) · [How it works](#how-it-works) · [What's real](#whats-real-and-whats-not) · [Docs](#documentation) · [Roadmap](https://github.com/pritesh-4/Project_Zogan/blob/main/docs/ROADMAP.md) · [Contributing](#contributing)

</div>

---

## Why

Elephants and people increasingly share the same land at the forest edge, and most dangerous encounters happen
when nobody knew an elephant was close: at dusk, at night, on a path between fields. Camera traps already exist,
but their pictures are looked at days later.

Zogan turns an ordinary camera into a **live** warning. It confirms the sighting, judges where the elephant stands
relative to the village, and alerts the people who need to act, while staying honest about what one camera can
and cannot know.

## Who it's for

- 🌳 **Forest departments and rapid-response teams** who want a live heads-up from cameras they already have
- 🏡 **Villages and estates at the forest edge**, through the phones people already carry, including basic phones (SMS and voice)
- 🔬 **Researchers and conservation groups** who need a logged, reviewable record of every sighting and alert
- 🛠️ **Builders** who want to add a sensor, a model or an alert channel to a working pipeline instead of starting from zero

## What you get

| | |
|:--|:--|
| 🎯 **Detections you can trust** | YOLO plus a 5-frame confirmation, so one bad frame never wakes a village |
| 🧭 **Real risk, not GPS theatre** | Draw VILLAGE / BUFFER / FOREST zones on the camera's own image; risk comes from where the elephant actually stands |
| 📣 **Alerts people act on** | Telegram bot with photo, video clip and an Acknowledge button · ntfy push · SMS and voice calls for basic phones (SMS also through an Android phone, no internet needed) · webhook (JSON or CAP 1.2) · local siren or light through a relay · villagers report sightings with `/report` |
| 🔁 **Incidents, not spam** | ALERT → UPDATE → REMINDER → ALL CLEAR, and an escalation if nobody responds in 5 minutes |
| 🌫️ **Knows when it's blind** | Detects fog, dust, darkness, a blocked or knocked camera, and won't say ALL CLEAR while it can't see |
| 🔌 **Runs unattended** | One process on a laptop or Raspberry Pi; systemd watchdog or Windows Task Scheduler; alerts queued for 6 h when offline |
| 🧩 **Extensible** | Add an alert channel (WhatsApp, LoRa, a siren) with a four-member interface, from your own package |

An alert, as villagers and rangers receive it:

```
[photo of the elephant]
🚨 PROJECT ZOGAN ALERT

Site: Valparai north          Camera: zogan-cam-01
Risk: HIGH (67)               Confidence: 94%
Place: school path            Zone: BUFFER
Group size: 1
Time: 2026-12-15 18:49 IST

[ ✅ Acknowledge ]   [ 🐘 Real elephant ]   [ ❌ False alarm ]
```

## Try it in one command

> **Coming with the first PyPI release.** Until `zogan` is on [PyPI](https://pypi.org/project/zogan/), these commands
> cannot find the package: use [Quick start (from source)](#quick-start-from-source) below, then `zogan demo`.

No Python setup, camera or Telegram needed. The installer gets [uv](https://docs.astral.sh/uv/), installs Zogan with
its own Python 3.11 and CPU PyTorch (about 1 GB, all free), then runs `zogan demo`. The demo checks the
requirements, downloads the elephant model (checked against its SHA-256) and runs the whole pipeline on a sample: it
finds the elephant, tracks it into a village zone and raises HIGH, then CRITICAL alerts. Nothing is sent anywhere.

```bash
# Linux / macOS
curl -LsSf https://raw.githubusercontent.com/pritesh-4/Project_Zogan/main/install.sh | sh
# Windows (PowerShell)
powershell -ExecutionPolicy Bypass -c "irm https://raw.githubusercontent.com/pritesh-4/Project_Zogan/main/install.ps1 | iex"
```

Or install the [`zogan` package from PyPI](https://pypi.org/project/zogan/) yourself:

```bash
uvx zogan demo                 # with uv: run it without installing anything
uv tool install zogan          # with uv: install the `zogan` command
pipx install zogan             # with pipx
pip install zogan              # into an existing Python 3.10+ environment
zogan demo                     # then try it
```

Run it from the folder you want Zogan to use: `logs/`, `config/device.yaml` and
`.env` live there. On Linux, OpenCV needs `sudo apt-get install -y libgl1 libglib2.0-0`.
Remove it with `uv tool uninstall zogan` (or `pipx uninstall zogan`, `pip uninstall zogan`).

## Quick start (from source)

Python 3.10 or newer (CI tests 3.10 and 3.11). On Linux also run `sudo apt-get install -y libgl1 libglib2.0-0` (for OpenCV).

```bash
git clone https://github.com/pritesh-4/Project_Zogan.git
cd Project_Zogan
python -m venv venv && source venv/bin/activate      # Windows: .\venv\Scripts\Activate.ps1
pip install -e ".[dev]"

zogan demo                                    # end-to-end check on a sample: no camera needed, nothing sent
zogan health                                  # checks Python, OpenCV, model, config, Telegram
zogan detect tests/fixtures/elephant.jpg      # one image
zogan run --source my_video.mp4               # the full pipeline on a video (Q quits)
zogan run --simulate --source my_video.mp4    # demo risk scoring from simulated elephant GPS
zogan zones --source 0 && zogan run --headless   # a real camera: draw its zones first
```

Without Telegram set up, alerts still go to `logs/alerts.jsonl` (`zogan history` to browse them).
Next: [set up the Telegram bot](https://github.com/pritesh-4/Project_Zogan/blob/main/docs/TELEGRAM_BOT.md) (5 minutes) and [draw zones for your camera](https://github.com/pritesh-4/Project_Zogan/blob/main/docs/CAMERA_SETUP.md).

Run `zogan` alone to see every command: `demo`, `run`, `detect`, `zones`, `bot`, `simulate`, `train`, `evaluate`, `weather-benchmark` and more.

## How it works

```mermaid
flowchart LR
  A[Camera / RTSP / video] --> B[YOLO detector]
  B --> C{"conf ≥ 0.70 in<br/>5 frames in a row?"}
  C -- no --> X[ignore]
  C -- yes --> D[ByteTrack<br/>one ID per elephant]
  D --> E[Zones drawn on<br/>the camera image]
  E --> F[Risk engine<br/>0–100 → LOW … CRITICAL]
  F --> G[(Alert log on disk,<br/>always first)]
  G --> H[Incident thread]
  H --> I[Telegram bot]
  H --> J[ntfy · SMS · voice<br/>· webhook · your plugin]
```

Every confirmed elephant also gets a short **video clip** (5 s before to 10 s after) and a **photo**, sent with
the alert and kept as training data. Operators' review buttons turn false alarms into training examples for the
next model.

Deep dives: [Architecture](https://github.com/pritesh-4/Project_Zogan/blob/main/docs/ARCHITECTURE.md) · [Risk engine](https://github.com/pritesh-4/Project_Zogan/blob/main/docs/RISK_ENGINE.md) · [Alerting](https://github.com/pritesh-4/Project_Zogan/blob/main/docs/ALERTING.md) · [Health and recovery](https://github.com/pritesh-4/Project_Zogan/blob/main/docs/SYSTEM_HEALTH.md)

## Results

`elephant_v2` (YOLO26n, 5 MB) at the live threshold (confidence 0.70, IoU 0.5), on images not used for training:

| Test set | Elephants | Found | False boxes |
|:--|:--:|:--:|:--:|
| African Wildlife test (216 images) | 104 | 91 | 0 |
| `datasets/elephant` test (71 images) | 95 | 86 | 0 |
| Open Images sample (21 images) | 13 | 10 | 5 |

The first two sets come from the same source as the training data, and the third is very small. **Not yet tested
on night, thermal, Asian elephants or field camera footage**: that is the next milestone. Model card:
[models/elephant_v2](https://github.com/pritesh-4/Project_Zogan/blob/main/models/elephant_v2/README.md).

## What's real and what's not

| Part | Status |
|:--|:--|
| Detection and tracking | ✅ **Real.** YOLO and ByteTrack on real video frames |
| Zone of each elephant | ✅ **Real** when zones are drawn for the camera; simulated only with `--simulate` |
| Distance in metres | ❌ **Not measured.** One camera can't measure distance without ground calibration; shown as "not measured", never invented |
| Elephant GPS | ❌ **Simulated**, demo mode only. A camera cannot know an elephant's coordinates |
| Risk score | ⚠️ **Rule-based heuristic** (zone, approach, group size, persistence), not a validated model of elephant behaviour |
| Telegram bot and alert log | ✅ **Real**, tested end to end |
| ntfy, SMS, voice, webhook, local alarm | ⚠️ **Real code, tested against fake servers only** |
| Night | ❌ **Not covered.** An RGB camera reports BLIND in the dark; the model was never tested on IR night-vision footage. Most crop raids happen at night |
| Camera visibility (fog, dust, dark, blocked, moved, frozen) | ✅ **Real measurements**; dark and blur thresholds measured on synthetic weather; misses heavy rain, snow and compression |

> **Zogan is a research prototype, not a certified safety system.** Treat its alerts as an extra pair of eyes,
> never as a replacement for forest staff.

**Known limits:** daytime RGB only (nights need thermal or IR) · trained on African elephants (Asian elephants look
different) · fixed cameras only · one bot serves a site, but each camera runs its own process. Details and plans: [ROADMAP](https://github.com/pritesh-4/Project_Zogan/blob/main/docs/ROADMAP.md).

## Add your own alert channel

Channels are plugins. Implement four members and register the object, or ship it in your own package:

```python
from zogan.alerts.channels import register_channel


class SirenChannel:
    name = "siren"

    def is_configured(self) -> bool:
        return True

    def recipients(self, event):
        return [None]  # or phone numbers, chat IDs …

    def send(self, event, recipient, timeout):
        trigger_siren(event.alert_level)  # never raise; report the outcome instead
        return {"success": True, "status": "sent"}


register_channel(SirenChannel())
```

```toml
# or, in your package's pyproject.toml, so Zogan finds it when installed:
[project.entry-points."zogan.channels"]
siren = "my_package.siren:SirenChannel"
```

Then route to it in `config/device.yaml`: `ALERT_ROUTES: {CRITICAL: [telegram, siren]}`. Failed sends are queued
and retried per recipient, like the built-in channels.

## Documentation

| | |
|:--|:--|
| [Telegram bot](https://github.com/pritesh-4/Project_Zogan/blob/main/docs/TELEGRAM_BOT.md) | Set up the bot, roles, commands, privacy, and the ntfy / SMS / voice channels |
| [Camera setup](https://github.com/pritesh-4/Project_Zogan/blob/main/docs/CAMERA_SETUP.md) | Per-device settings, drawing zones, weather and visibility |
| [Run unattended](https://github.com/pritesh-4/Project_Zogan/blob/main/docs/DEPLOY.md) | systemd on Linux / Raspberry Pi, Task Scheduler on Windows |
| [Configuration](https://github.com/pritesh-4/Project_Zogan/blob/main/docs/CONFIGURATION.md) | The settings most sites change, with links to the full lists |
| [The model](https://github.com/pritesh-4/Project_Zogan/blob/main/docs/MODEL.md) · [Datasets](https://github.com/pritesh-4/Project_Zogan/blob/main/docs/DATASETS.md) | Training, evaluation and the data pipeline |
| [Project structure](https://github.com/pritesh-4/Project_Zogan/blob/main/docs/PROJECT_STRUCTURE.md) | Where everything lives |
| [Distribution plan](https://github.com/pritesh-4/Project_Zogan/blob/main/docs/DISTRIBUTION.md) | One-command install and landing page (planned, not built) |
| [Brand assets](https://github.com/pritesh-4/Project_Zogan/blob/main/docs/BRAND.md) | The mascot, banner, colours and how to use them |

## Contributing

The most valuable help right now:

- 🎥 **Field footage** of Asian elephants (day, IR night, thermal), with permission to use it for training
- 🧠 An **Apache-2.0 detector backend** to replace Ultralytics ([roadmap Track A](https://github.com/pritesh-4/Project_Zogan/blob/main/docs/ROADMAP.md))
- 📱 **Local-language** voice and SMS templates, and new alert channels

```bash
pytest            # the full test suite; no network, no real Telegram
ruff check . && ruff format --check .
```

Read [CONTRIBUTING](https://github.com/pritesh-4/Project_Zogan/blob/main/docs/CONTRIBUTING.md) and the [Code of Conduct](https://github.com/pritesh-4/Project_Zogan/blob/main/CODE_OF_CONDUCT.md). Found a security problem?
See [SECURITY](https://github.com/pritesh-4/Project_Zogan/blob/main/SECURITY.md); please don't open a public issue.

## Cite Zogan

If you use Zogan in research or a field deployment, please cite it. GitHub's **Cite this repository** button (from
[`CITATION.cff`](https://github.com/pritesh-4/Project_Zogan/blob/main/CITATION.cff)) gives APA and BibTeX.

## License

Code: [Apache-2.0](https://github.com/pritesh-4/Project_Zogan/blob/main/LICENSE). The current detector backend (Ultralytics) and weights trained with it, including
`elephant_v2`, are AGPL-3.0. See [NOTICE](https://github.com/pritesh-4/Project_Zogan/blob/main/NOTICE) and [docs/LICENSING.md](https://github.com/pritesh-4/Project_Zogan/blob/main/docs/LICENSING.md).

<div align="center">

<img src="https://raw.githubusercontent.com/pritesh-4/Project_Zogan/main/docs/assets/zogan-mascot.svg" alt="" width="72">

<sub>Built by <a href="https://github.com/pritesh-4">@pritesh-4</a>. If Zogan is useful to you, a ⭐ helps conservation teams find it.</sub>

</div>
