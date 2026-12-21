# Pilot kit: from one node to real numbers

This is for a forest division, NGO or company that wants to try Zogan at one site. A pilot answers one question:
**does Zogan catch the elephants that come past this camera, without crying wolf?** It runs in two phases:

1. **Shadow phase (2–4 weeks).** Zogan watches and logs everything but alerts nobody. You review what it saw
   and compare it with your own sightings log.
2. **Live phase.** If the numbers meet the targets, switch alerts on for a small group first (operators and a few
   village volunteers), then everyone.

Targets (from the [roadmap](ROADMAP.md)): **recall ≥ 95 %** of elephants seen in the camera's view, **fewer than one
false alarm per camera per week**, and an alert on a phone **within 30 seconds** of the elephant being confirmed.

## Before you start

| Who | Does what |
|---|---|
| **Operator** (forest staff or NGO field person) | Installs and looks after the node, reviews alerts, keeps the sightings log |
| **Ranger patrol or village volunteers** | Write down every elephant sighting near the site, with time and place |
| **Technical contact** | Sets up the computer and Telegram, reads `zogan health` when something looks wrong |

You also need permission for the site, a sign at the site that a camera is watching for elephants
([PRIVACY.md](PRIVACY.md)), and the hardware in [HARDWARE.md](HARDWARE.md).

## 1. Install (one day)

1. Install Zogan on the node and run `zogan demo`, which checks the computer end to end ([README](../README.md)).
2. Put the camera up ([CAMERA_SETUP.md](CAMERA_SETUP.md#mounting-the-camera)) and run `zogan zones --source rtsp://...`.
   Draw the VILLAGE, BUFFER and FOREST zones on the camera's own picture and give each the name people there use.
3. Create the Telegram bot and put its token and the operator chat in `.env` ([TELEGRAM_BOT.md](TELEGRAM_BOT.md)).
4. Turn on shadow mode for the service. In `config/device.yaml`:

   ```yaml
   DEVICE_ID: zogan-site-01
   SITE_NAME: Your site name
   SHADOW_MODE: true
   ```

5. Install it as a service that starts on boot and restarts itself ([DEPLOY.md](DEPLOY.md)).
6. `zogan health` must show every line ✓, with **Shadow Mode: ENABLED**.

In shadow mode the operator chat still gets SYSTEM messages (camera offline, view blind, clock wrong). So you know the
node is alive, and nobody else is disturbed.

## 2. Shadow phase (2–4 weeks)

**Every day (10 minutes), the operator:**

- Reviews the day's alerts. Shadow alerts are not sent, so they arrive in no chat. For the latest one, send `/last`
  in Telegram and press **🐘 Real elephant** or **❌ False alarm**. For all of them, on the device:

  ```bash
  zogan review list                               # alerts not yet reviewed, with their thumbnails
  zogan review mark zogan-3f2a elephant
  zogan review mark zogan-91bc false_alarm --note "two cows at dusk"
  ```

  Mark *false_alarm* only if no elephant appears anywhere in the clip (`logs/clips/`). Use *unsure* when you
  cannot tell.
- Checks the node is healthy: `/status` in the bot, or `zogan health`.

**Every sighting, the patrol or volunteers** write one line in a shared sheet. Save it as CSV:

```csv
time,in_view,note
2027-01-05 20:10,yes,herd of 4 crossing at the culvert
2027-01-06 01:30,no,heard near the tank (behind the camera)
```

- `time`: local time, as exact as you can (within half an hour is enough).
- `in_view`: `yes` if the elephant was somewhere the camera looks, `no` if not. Only `yes` rows count against Zogan.
- `note`: anything useful (how many, where, day or night).

**Also note** anything that could explain a miss: power cuts, the camera knocked or covered, fog, heavy rain.

## 3. Measure

At the end of the shadow phase, on the node:

```bash
zogan review pilot --sightings ranger_log.csv
```

```text
Period: 2027-01-05T14:30:00+00:00 to 2027-02-01T21:10:00+00:00 (3.9 weeks)
Incidents: 23  (elephant 19, false alarm 3, unsure 1, not reviewed 0)
Precision (real elephants among reviewed alerts): 86%
False alarms per week: 0.77   (target: < 1 per camera per week)
Recall (logged sightings in view that Zogan caught): 90% of 20
   (target: >= 95 %)
   missed: 2027-01-12T03:40:00+05:30 herd of 2, heavy rain
   missed: 2027-01-20T22:05:00+05:30 lone tusker, camera IR
```

How the numbers are made:

- **Incidents** are the camera's alerts in the period. Reminders and updates for the same elephant count once.
- **Precision** = elephant ÷ (elephant + false alarm). Unsure and unreviewed alerts are left out, so review everything.
- **False alarms per week** = false alarms ÷ weeks of the period. One camera, so this is per camera.
- **Recall** = sightings in view that had a Zogan incident within 30 minutes (`--window-minutes`) ÷ all sightings in
  view. Alerts marked false alarm do not count as catches. The missed sightings are listed: look at each one.
  Was the camera blind (SYSTEM messages)? Was it night? Was the elephant too far?
- `--start` / `--end` limit the period; `--json` prints the report for a spreadsheet.

**Latency** (sighting to phone) is not in the logs, so measure it once on site. Walk a large elephant photo or cutout
into the camera's view at a known time and note when the alert arrives. It should be under 30 seconds, with the
network as it is at the site.

## 4. Decide

| Result | Then |
|---|---|
| Targets met | Go live (below) |
| Too many false alarms | `zogan review export --out ...` turns the false alarms into training data for the next model ([DATASETS.md](DATASETS.md)). Redraw zones away from roads and cattle paths. Raise `CONFIDENCE_THRESHOLD` a little. Run two more weeks in shadow |
| Misses at night | Expected for now: detection on IR images is not validated. Tell villagers it covers daytime only, and send the night clips for the next model |
| Misses in daytime | Check the misses one by one: too far (move or zoom the camera), hidden (trim vegetation), camera blind (power, lens) |

Send your numbers and what went wrong (an issue, or the contact in the README). That is the most useful thing a pilot
can give back.

## 5. Go live

1. Set `SHADOW_MODE: false` in `config/device.yaml` and restart the service.
2. Start with the operators and a few village volunteers: approve their `/subscribe` requests in the bot, and add SMS
   numbers with `/addphone` ([ALERTING.md](ALERTING.md)).
3. Agree what people do when an alert comes (who checks, who warns whom, where people go). An alert nobody acts on
   protects nobody.
4. Keep reviewing alerts and keep the sightings log: the numbers should hold after go-live too.
