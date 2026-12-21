# Set up a camera

Per-device settings go in **`config/device.yaml`** (git-ignored; start from `config/device.example.yaml`):

```yaml
DEVICE_ID: zogan-cam-01
SITE_NAME: Valparai north
ALERT_UTC_OFFSET_MINUTES: 330   # IST, for times in messages
```

**Draw the risk zones on the camera's own image.** This is what makes risk real instead of simulated:

```bash
zogan zones --source rtsp://...    # or a video file or photo from that camera
```

Click points around each area, press `v` / `b` / `f` for VILLAGE / BUFFER / FOREST, Enter to close a zone, `s` to save into `config/device.yaml`. The elephant's zone is where the bottom of its box stands.

After Enter, the terminal asks for the zone's name as people there say it ("school path", "temple tank"). Alerts and SMS then say "near school path" instead of only the zone type. Press Enter to skip; unnamed zones show the camera instead.

Saving also stores the frame as the camera's **reference view** (`config/reference_<DEVICE_ID>.jpg`). The visibility
monitor compares the live view against it: fog and blur are judged against this scene's own clear picture, and if
the camera gets knocked off its aim you are told that the drawn zones no longer match.

Without drawn zones, `zogan run` on a live camera refuses to start, and a video file runs with detection only.
**Simulation mode** (fake elephant GPS, for demos) is only ever on when you ask for it: `zogan run --simulate`.
Simulate risk scenarios without a camera:

```bash
zogan simulate
```

## Mounting the camera

A quick checklist for the site; the model only sees what the camera is pointed at.

- **Aim at where elephants come out:** the forest edge, a known crossing, the path to the fields, not the open
  sky or the village. Draw the zones on that view afterwards.
- **High and out of reach:** elephants pull down poles, wires and boxes they can reach with their trunk. Mount
  well above that (a tall pole, a building, a watchtower) and run the cable out of reach too.
- **Big enough in the frame:** an elephant at the distance you care about should be clearly visible, not a few
  pixels. Check by running `zogan detect` on a frame from the camera with a known object (a person, a cow) at that
  distance.
- **No sun in the lens:** avoid facing due east or west (sunrise and sunset glare); use a sunshade.
- **Little moving clutter:** branches and tall grass close to the lens move in the wind and hide the view; trim them.
- **Weather and power:** an outdoor-rated (IP66) camera, cables sealed against rain, and power that survives cuts
  (UPS or solar with battery, see [DEPLOY.md](DEPLOY.md)). Clean the lens regularly: dust and spider webs build up.
- **Night:** an ordinary camera sees nothing at night, and IR night vision is untested with the model. Plan for
  daytime coverage only until IR or thermal is validated ([roadmap](ROADMAP.md)).
- **Then test:** record a few minutes of the real view and run `zogan run --source clip.mp4` before relying on it.

## Two cameras at one site

Each camera is its own `zogan run`. Only one program may use the Telegram bot token, and each needs its own
`logs/` folder (alerts, delivery queue and clips are written relative to the working folder). Run the second
camera from its own folder with its own device file:

```yaml
# /opt/zogan-cam2/device.yaml   (run from /opt/zogan-cam2 with ZOGAN_DEVICE_CONFIG=/opt/zogan-cam2/device.yaml)
DEVICE_ID: zogan-cam-02
TELEGRAM_BOT_ENABLED: false          # camera 1 runs the bot; camera 2 still sends its alerts
TELEGRAM_BUTTONS: false              # button presses would reach camera 1's bot, not this one
ALERT_ESCALATE_AFTER_SECONDS: 0      # without buttons nobody can acknowledge, so no escalation
```

Draw camera 2's zones with the same file (`ZOGAN_DEVICE_CONFIG` set, `zogan zones --source ...`). Camera 2's
alerts have no Acknowledge button, and `/status` and `/history` in the bot show camera 1 only. One bot for many
cameras is on the [roadmap](ROADMAP.md) (Track G).

## Weather and visibility

Code cannot see through fog, and neither can the camera. The danger is silence: in fog, dust or heavy rain the
detector finds nothing, and "nothing" looks exactly like "no elephant". So Zogan does two things.

**It knows when it can't see.** Every two seconds `src/zogan/ai/visibility.py` measures the live image (brightness, contrast,
sharpness, how much of the view is blocked, whether it still lines up with the frame the zones were drawn on, and
whether a live feed has frozen) and marks the view **CLEAR**, **POOR** or **BLIND**. A condition must last two
minutes before the state changes, so a passing dust cloud does nothing. When the view goes BLIND:

- **operators** get one message, e.g. *"camera view BLIND: fog, dust or smoke since 05:10 IST. Zogan may miss
  elephants until it clears."*, and another when it recovers (linked chats are not told);
- health turns DEGRADED, and `/status` and the screen show the view;
- an open incident **gets no ALL CLEAR while the camera is blind**. The quiet period counts only time the camera
  could see, and the ALL CLEAR says when visibility was poor in between.

**It measures what weather does to the model.** `zogan weather-benchmark` re-runs the test set under synthetic fog,
dust, rain, water drops, darkness, blur, glare, snow, a dirty lens and heavy compression at five strengths. For
elephant_v2 ([results](../models/elephant_v2/README.md#weather-robustness-synthetic)), fog, dust and a dirty lens cost
little; darkness, motion blur, heavy rain, snow and heavy compression cost most of the elephants, and the visibility
monitor cannot recognise rain, snow or compression. To measure your own model:

```bash
zogan weather-benchmark --weights models/elephant_v2/best.pt --data path/to/data.yaml --markdown weather.md
```

For night and dense fog the real answer is a thermal camera ([roadmap](ROADMAP.md), Track F); code can only
say honestly that it is blind.
