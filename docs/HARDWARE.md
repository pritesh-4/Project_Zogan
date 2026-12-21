# Hardware: a reference node

> **Untested.** This is a paper design. No Zogan node has run in the field yet. The parts below are
> what the software supports today, and the power numbers are planning estimates to be replaced with measurements.
> Check prices and stock with local suppliers. Report what you built and what broke in an issue.

One node watches one spot (a forest edge, a crossing, the path to the fields) and runs offline. It needs a
computer, a camera, power that survives the night and the monsoon, and a way to send alerts.

## What the v1.0 software supports

| Part | Supported now | Not yet (roadmap) |
|---|---|---|
| Camera | Any USB webcam, any RTSP/HTTP IP camera, video files | IR night detection is untested with the model |
| Computer | Linux (x86-64 or ARM64) or Windows, CPU inference; Docker image for amd64/arm64 | Hailo / TensorRT acceleration (Track F) |
| Alerts | Telegram, ntfy, SMS through an Android phone, Exotel SMS/voice, webhook, a local siren command | GSM modem on the board, LoRa |
| Sensors | Camera only | Thermal camera, seismic geophone, PIR wake (Track E) |

So a v1.0 node is a **camera node**. The thermal and seismic parts in the last section are for planning only:
nothing in Zogan reads them yet.

## Parts for one camera node

| Part | What to look for | Why |
|---|---|---|
| **Computer** | Option A: Raspberry Pi 5 (8 GB) with active cooler. Option B: NVIDIA Jetson Orin Nano developer kit. Either with a 64 GB+ high-endurance microSD or, better, an NVMe SSD | Option A is cheaper, uses less power and is easier to get. Option B has a GPU and more headroom for a bigger model. The Track F benchmark decides; until then, start with A |
| **Camera** | Outdoor IP bullet camera with RTSP, IP66 or better, 2–4 MP, built-in IR illuminator, a lens that fits the distance (e.g. 6–12 mm for 30–80 m) | RTSP is what `zogan run --source rtsp://...` reads. IR gives a picture at night, but detection on IR images is not validated yet |
| **Network for alerts** | A 4G router with an external antenna, or an Android phone with a SIM for the [SMS gateway](ALERTING.md#sms-without-internet-an-android-phone-at-the-site) | Forest edges often have weak 4G but working SMS. Use both where possible: Telegram/ntfy over 4G, SMS over the phone |
| **Power** | Solar panel, charge controller (MPPT), LiFePO4 battery, 12 V → 5 V/5 A buck converter for the Pi (or the Jetson's own 9–20 V input), and a low-voltage cut-off | See the sizing below. LiFePO4 survives heat and many cycles better than lead-acid |
| **Enclosure** | IP65/IP66 box with cable glands, sun shield, vents with insect mesh, room for the battery or a separate battery box | Heat, dust, rain, insects and rodents kill electronics faster than anything else |
| **Mounting** | A pole or structure that puts the camera and box well out of an elephant's reach, with cables run up inside or out of reach | Elephants pull down what they can reach ([CAMERA_SETUP.md](CAMERA_SETUP.md#mounting-the-camera)) |
| **Local alarm (optional)** | A 12 V siren or strobe through a relay module, or a smart plug on the network | Triggered by `LOCAL_ALARM_COMMAND`, which needs no internet ([ALERTING.md](ALERTING.md#local-alarm-a-siren-or-light-at-the-site)) |
| **Small parts** | Surge protection on the camera cable, an earthing rod, fuses on the battery, a real-time clock (RTC) module or battery for the Pi | Lightning is common at forest edges. Without an RTC the clock is wrong after a power cut until the network returns, and alert times are then wrong (`zogan health` checks this) |

## Power: sizing the solar system

These are planning estimates for continuous operation. Measure the real draw with a USB or DC power meter and
redo the sums.

| Load | Estimate |
|---|---|
| Raspberry Pi 5 running detection continuously | 7–10 W |
| (Jetson Orin Nano instead: 10–15 W) | |
| IP camera, day / with IR on at night | 4 W / 6 W |
| 4G router | 3 W |
| **Average total (Pi option)** | **about 15 W, about 360 Wh per day** |

- **Battery.** Plan for 2 cloudy days with no charge (monsoon): 360 Wh × 2 = 720 Wh usable. A LiFePO4 battery can be
  used to about 80 %, so about 900 Wh: a 12.8 V 70–100 Ah battery.
- **Panel.** 360 Wh per day ÷ (4 peak sun hours × 0.7 system efficiency) ≈ 130 W. Use 200 W or more, so the
  battery recharges after cloudy days.
- **Cut less power, not corners.** The motion gate (`MOTION_GATE_ENABLED`) skips the detector on still frames.
  Measure how much it saves on your board before you shrink the panel or battery.

A node on mains power still needs a UPS: power cuts are frequent in rural areas, and an alert system that goes off with the
lights is not one.

## Bring-up checklist

1. Install the OS (Raspberry Pi OS 64-bit, or JetPack on Jetson), then Zogan (`install.sh`, see the README).
2. `zogan health`: everything ✓, especially Model, Clock and Channels.
3. Point the camera, then `zogan zones --source rtsp://...` and draw the zones.
4. Run as a service: [DEPLOY.md](DEPLOY.md) (systemd with watchdog).
5. Run the [soak test](SOAK_TEST.md) on this board for 24 hours: `zogan soak --hours 24`.
6. Measure power over a full day and night and fix the sizing above.
7. Start the pilot in shadow mode: [PILOT.md](PILOT.md).

## Later: thermal and seismic (planning only)

The roadmap's multi-sensor node (Track E) adds sensors that see elephants when the camera cannot. **No Zogan code
reads these yet.** Don't buy them for a v1.0 pilot.

| Part | Candidate | Note |
|---|---|---|
| Thermal camera | A radiometric module such as a 160×120 FLIR Lepton 3.5 on a USB board | Elephants are large and warm against cool night ground. Low resolution limits range |
| Seismic | A geophone (e.g. SM-24 class) with a 24-bit ADC on the Pi, buried near the path | Published Raspberry Pi work detects elephant footfall and rumbles; needs a classifier and site data |
| PIR | Outdoor PIR sensor | Wake the detector only when something moves, to save power |
