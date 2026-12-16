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

Saving also stores the frame as the camera's **reference view** (`config/reference_<DEVICE_ID>.jpg`). The visibility
monitor compares the live view against it: fog and blur are judged against this scene's own clear picture, and if
the camera gets knocked off its aim you are told that the drawn zones no longer match.

Without drawn zones, Zogan runs in **simulation mode** (fake elephant GPS, for demos). Simulate risk scenarios without a camera:

```bash
zogan simulate
```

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
