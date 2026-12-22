# Alerting

How Project Zogan tells people about an elephant, and how to set up each channel.

The order never changes: every alert decision is written to `logs/alerts.jsonl` first, on the device. Remote delivery comes second, runs in the background, and its failures never slow or stop detection (see [FAILURE_RECOVERY.md](FAILURE_RECOVERY.md)).

## What recipients receive: incident threads

An elephant that stays near a village for an hour should produce a handful of useful messages, not 120. Remote channels get an **incident thread** (`src/zogan/alerts/incidents.py`):

| Message | When |
|---|---|
| **ALERT** | First HIGH or CRITICAL decision of an incident |
| **UPDATE** | Risk rose above anything already sent (e.g. HIGH → CRITICAL); sent at once |
| **REMINDER** | Still there at the same or a lower level; at most every `ALERT_REMINDER_SECONDS` (10 min) |
| **ALL CLEAR** | No elephant seen for `ALL_CLEAR_QUIET_SECONDS` (10 min) after an alerted incident |
| **SYSTEM** | The device went OFFLINE (camera or detector) or recovered; at most once per `SYSTEM_ALERT_MIN_INTERVAL_SECONDS` per status |

A sighting before the quiet period ends continues the same incident, so an elephant stepping behind a tree is not a new alert. MEDIUM and LOW decisions are logged but never sent. The local log keeps every decision, tagged with `kind`, `incident_id` and `sequence` when it was sent.

Every message names the place and the time:
- the camera (`DEVICE_ID`) and site (`SITE_NAME`);
- the zone's local name when you gave one in `zogan zones` (`Place: school path`);
- local time (`ALERT_UTC_OFFSET_MINUTES`, IST by default);
- optionally a map link to the camera's surveyed position (`SITE_MAP_URL`).

A message that goes out more than `ALERT_STALE_SECONDS` (2 min) after the sighting starts with `⏳ DELAYED: seen 14:32 IST (47 min ago)`, so nobody acts on an old alert as if it were live. Distances from image zones are not measured in metres and are never invented (see the README).

## Who gets what: routes

`ALERT_ROUTES` (in `config/device.yaml`) maps each message to channels:

```yaml
ALERT_ROUTES:
  CRITICAL:  [local, telegram, ntfy, sms, voice, webhook]
  HIGH:      [local, telegram, ntfy, sms, webhook]
  ALL_CLEAR: [local, telegram, ntfy, sms, webhook]
  SYSTEM:    [telegram, ntfy]        # maintenance: keep villagers out of device chatter
  ESCALATION: [telegram, ntfy, voice] # nobody acknowledged: wake someone up
  REPORT:    [telegram, ntfy, sms]   # a person's /report in the bot: nobody has checked it, so no siren
```

**Sighting reports.** Systems that worked in India (Valparai, Chhattisgarh's Gaj Sanket) rely on people reporting elephants as much as on sensors: one camera covers one spot. Any linked chat can send `/report 3 elephants near the school path` in the bot ([TELEGRAM_BOT.md](TELEGRAM_BOT.md)). It goes out on the `REPORT` route to every linked chat and the operators, titled "👀 ELEPHANT REPORTED BY A PERSON", with the reporter's name and time; CAP marks it `Observed`. It is logged like any alert, is not part of the camera's incident (no acknowledge, no ALL CLEAR), and each chat can report once per `REPORT_MIN_INTERVAL_SECONDS` (5 min). An operator removes a chat that misuses it with `/remove`.

**Escalation.** If nobody presses Acknowledge within `ALERT_ESCALATE_AFTER_SECONDS` (5 min) of an incident's first alert, one ⏫ "NOBODY HAS ACKNOWLEDGED" message goes out on the `ESCALATION` route: to operator chats only (with the Acknowledge button), as an urgent ntfy push (priority 5, rings through Do Not Disturb), and as a voice call to `ALERT_VOICE_RECIPIENTS`. It fires once per incident. It is skipped when Telegram or its buttons are off, because then nobody can acknowledge. Set the value to 0 to turn it off.

Behaviour:
- A channel that is not configured is skipped and shows as `not_configured` in the dispatch log line.
- An unknown channel name stops the program at startup, so a typo cannot silently drop alerts.
- Each channel, and each SMS/voice recipient, is a separate delivery that is retried on its own: one bad phone number never blocks the others, and a Telegram outage does not resend SMS.

## Shadow mode: a pilot that alerts nobody

Before a site trusts Zogan, run it in shadow mode for 2–4 weeks: `zogan run --shadow`, or `SHADOW_MODE: true` in
`config/device.yaml` for an unattended service. Everything runs as normal (detection, incidents, event clips,
uncertain frames, the bot's `/status` and review buttons) and every alert decision is written to `logs/alerts.jsonl`
with `"shadow": true`, but nothing is sent: no Telegram alert, SMS, call, push, webhook or siren. Two things still go out:

- **SYSTEM** messages (camera offline, view blind, clock wrong), to the operator chat only (never ntfy), so the
  pilot team knows the device is working.
- A person's **`/report`** in the bot, because a person checked it, not the camera.

`zogan health` shows the mode. At the end of the pilot, compare the shadow alerts with the ranger logs
([PILOT.md](PILOT.md)), tune thresholds, then set `SHADOW_MODE: false` to go live.

## Channels

### Telegram: two-way bot
**Setup**
1. Create a bot with @BotFather.
2. Press **Start** in a chat with it (or add it to a group and send a message).
3. Put `TELEGRAM_BOT_TOKEN` and `TELEGRAM_CHAT_ID` in `.env`.
   - `zogan bot --chats` lists the chats that messaged the bot, which is the easy way to find a group's ID (they start with `-`).
   - Extra chats that may use the bot go in `TELEGRAM_EXTRA_CHAT_IDS` (comma-separated).
4. Check it with `zogan bot --test`, which sends a labelled test alert.

**Buttons on alerts** (`src/zogan/alerts/telegram_bot.py`):
- **✅ Acknowledge**: someone is handling it.
  - Reminders for that incident stop; an UPDATE (risk rose) and the ALL CLEAR still come.
  - Who and when is recorded in `logs/acks.jsonl`.
- **🐘 Real elephant / ❌ False alarm**: a review verdict in `logs/reviews.jsonl`, the same file `src/zogan/alerts/review.py` uses. False alarms become training negatives.
  - Mark false alarm only if no elephant appears anywhere in the clip.

Alerts carry the event thumbnail (`TELEGRAM_SEND_THUMBNAIL`).

**Commands:**
- `/status`: health, camera, detector, FPS, model, delivery queue, current incident.
- `/incident`: the incident happening now.
- `/last`: latest alert with photo.
- `/clip`: video of the latest alert.
- `/stats`: real vs false alarms per model.
- `/help`.

**Letting other people link** (`src/zogan/alerts/subscribers.py`)
1. Anyone who finds the bot sends `/subscribe`; a group can link too (add the bot, send `/subscribe` there).
2. Every operator chat gets the request (name, username, chat ID) with **Approve / Reject** buttons.
3. Approved chats receive ALERT, UPDATE, REMINDER and ALL CLEAR, without buttons and without SYSTEM (device maintenance) messages.
   - They can use `/status`, `/incident`, `/last`, `/clip`, `/history [n]`, `/settings` and `/unsubscribe`.
   - `/settings` picks HIGH + CRITICAL or CRITICAL only, and snoozes for 1 or 8 hours. CRITICAL always gets through, even when snoozed or filtered. The ALL CLEAR carries the incident's peak level, so it reaches the people who were told.
   - Only operators can acknowledge, review, see `/stats`, list `/subscribers`, `/remove <chat id>`, `/broadcast <text>` to every linked chat, or send a `/test` alert.
   - Everyone can send `/id` to see the chat ID and its access level.
4. Each subscriber is a separate delivery, retried on its own. Someone who blocks the bot or removes it from their group is unlinked automatically.
   The alert photo is uploaded once; every other chat (and `/last`) gets it by Telegram's file reference, so 30 subscribers cost one upload on a slow uplink.

Alerts reveal where elephants are, and that is useful to poachers too, so approval is on by default (`TELEGRAM_SUBSCRIBE_APPROVAL`). Turning it off makes anyone who finds the bot a subscriber.

Linked chats are stored in `logs/telegram_subscribers.json`. It holds names and chat IDs, which are personal data: keep it on the device, out of git.

Strangers only see `/help` and `/subscribe`. Operators get the full command menu.

**How it runs**
- The bot long-polls Telegram, so the device needs no public IP or open port.
- It starts with the pipeline when Telegram is configured (`TELEGRAM_BOT_ENABLED`).
- `zogan bot` runs it without the camera; status then comes from the logs.
- Only one process may poll a token at a time: stop the standalone bot before starting the camera, or the second one waits (HTTP 409).

**Security**
- Only the configured chats can use commands or buttons; anyone else is told their chat ID and nothing more.
- Commands sent while the device was off are not answered later (`TELEGRAM_BOT_MAX_COMMAND_AGE_SECONDS`).

### ntfy: phone push that rings through Do Not Disturb
[ntfy](https://github.com/binwiederhier/ntfy) is open-source push notification (Android, iOS, web), free on ntfy.sh or self-hosted.
**Quick setup:** `zogan ntfy-setup`. It makes a long random topic, saves it as `NTFY_TOPIC` in `config/device.yaml` (keeping your other settings), prints the phone steps and sends a test alert. Run it again to send another test (`--level CRITICAL` for the urgent sound), `--new` to replace a leaked topic, or `--topic NAME` to use one you chose (16+ characters).

By hand:
1. Install the ntfy app and subscribe to a topic. Topics on ntfy.sh are public to anyone who knows the name, so use a long random one, or self-host with access control and put the token in `.env` as `NTFY_TOKEN`.
2. Set `NTFY_TOPIC` (and `NTFY_SERVER` when self-hosting) in `config/device.yaml`.
3. On Android, set ntfy's battery use to Unrestricted, or pushes can arrive late.

Priorities:
- CRITICAL is sent at priority 5 ("urgent"), which on Android can override Do Not Disturb; allow it in the app's notification settings.
- HIGH is sent at priority 4.
- ALL CLEAR and SYSTEM are sent at priority 3.

Thumbnails are attached.

### SMS without internet: an Android phone at the site
Many villages near forests have phone signal but no mobile data, which is exactly where an internet SMS service fails. Instead, an old Android phone at the site can send the SMS itself, over plain phone signal. It needs no internet, no Exotel account and no TRAI DLT registration, because the messages come from an ordinary SIM.

1. Put a SIM with an SMS pack in a spare Android phone (Android 5 or later). Keep it on a charger next to the device.
2. Install the free, open-source **SMS Gateway for Android** app (github.com/capcom6/android-sms-gateway, Apache-2.0). Turn on **Local Server** and tap **Start**. Note the username and password it shows.
3. Turn on the phone's Wi-Fi hotspot (mobile data can stay off) and connect the Pi to it. The phone is then usually at `192.168.43.1`; the app shows its address.
4. Settings:
   - `.env`: `SMS_GATEWAY_USER`, `SMS_GATEWAY_PASSWORD`;
   - `config/device.yaml`: `SMS_GATEWAY_URL: "http://192.168.43.1:8080"`.
5. Add villagers' numbers from the operator chat: `/addphone 98765 43210 Ravi`. A 10-digit Indian number becomes `+91...`. `/phones` lists them; `/removephone <number>` stops them. Numbers in `ALERT_SMS_RECIPIENTS` are sent to as well, each number once.

When `SMS_GATEWAY_URL` is set, the `sms` channel uses the phone instead of Exotel; routes do not change. Each number is a separate delivery, retried on its own if the phone does not answer.

Know the limits:
- **100 SMS a day per SIM** at pack rates in India (TRAI); beyond that operators charge about 50 paise each. Thirty families and three messages per incident is 90.
- The app answering means the phone **accepted** the message, not that it was delivered.
- Plain SIM messages can be slowed or filtered by operators when one number sends many identical texts.
- Tested only against a fake gateway, not a real phone. Send yourself a test (`/test` covers Telegram only, so trigger one with a sample video) before relying on it.

### SMS and voice calls (Exotel, India)
SMS and phone calls reach people without smartphones or data. This is the channel Valparai's early-warning system uses: bulk SMS to registered families within about 2 km of a sighting.

Indian commercial SMS needs **TRAI DLT registration**. Plan for weeks, and an Indian legal entity (an NGO or a forest-department partner):
1. Register the entity on a DLT portal (operator portals such as Jio, Airtel, Vi). You receive a **Principal Entity ID**.
2. Register a 6-letter **sender ID / header** (e.g. `ZOGANA`) for transactional or service messages.
3. Register the **message template**. The text sent must match it exactly, with variables where the template has them. The default is:
   `ZOGAN {kind}: elephant {level} near {place}, {site}, {time}. {action}`.
   Register your own wording, including in the local language, and put the identical text in `ALERT_SMS_TEMPLATE`. Placeholders available:
   - `{kind}`, `{level}`, `{site}`, `{camera}`, `{place}` (the zone's local name from `zogan zones`, or `cam <camera>`);
   - `{time}`, `{action}`, `{delayed}`, `{incident}`.
4. In Exotel, link the DLT entity and template, then fill in the settings:
   - `.env`: `EXOTEL_SID`, `EXOTEL_API_KEY`, `EXOTEL_API_TOKEN`;
   - `config/device.yaml`: `EXOTEL_SMS_FROM`, `EXOTEL_DLT_ENTITY_ID`, `EXOTEL_DLT_TEMPLATE_ID` and `ALERT_SMS_RECIPIENTS`.

**Voice:**
1. Build a call flow in Exotel that plays a recorded warning in the local language.
2. Set `EXOTEL_CALLER_ID`, `EXOTEL_VOICE_FLOW_URL` and `ALERT_VOICE_RECIPIENTS`.

Calls go to CRITICAL by default. A call is the hardest alert to sleep through.

**Phone numbers are personal data.** Keep them only in `config/device.yaml` and `logs/sms_recipients.json` (both git-ignored), collect consent when registering families, and give an easy way to opt out.

The SMS and voice code was tested only against fake servers. Verify with a real Exotel account and your approved template before relying on it.

### Local alarm: a siren or light at the site
Phones are not enough: at night, with no signal, or for families without smartphones, the warning has to be at
the village itself, as with the LED boards and sirens of existing early-warning systems. Zogan does not drive
hardware itself; it runs a command on the device, so anything a command can switch works: a USB relay, a
Raspberry Pi GPIO pin, a smart plug, a loudspeaker. It needs no internet.

```yaml
# config/device.yaml
LOCAL_ALARM_COMMAND: "python3 /home/pi/siren.py on"          # every routed alert (default: HIGH, CRITICAL)
LOCAL_ALARM_CLEAR_COMMAND: "python3 /home/pi/siren.py off"   # ALL CLEAR (optional)
# or a smart plug or relay board on the network:  "curl -s http://192.168.1.50/relay/0?turn=on"
```

- The command gets `ZOGAN_KIND`, `ZOGAN_LEVEL`, `ZOGAN_CAMERA`, `ZOGAN_INCIDENT` and `ZOGAN_EVENT_ID` as environment
  variables (never pasted into the command, so alert text cannot inject shell commands).
- It must return within the delivery timeout (10 s): start the siren and exit, and let your script switch it off
  after a set time if you set no clear command. A script that hangs is reported and left running.
- A failed command is reported and **not retried**: a queued retry could sound the siren hours after the elephant left.
- Reminders run the command again while the incident lasts. Run the command by hand once to test the wiring (the
  bot's `/test` only messages Telegram). Keep it out of the `SYSTEM` route, or camera trouble will sound the siren.

### Webhook: JSON or CAP 1.2 for other systems
Every routed message can be POSTed to one URL, for a dashboard, an EarthRanger-style system or a CAP aggregator. Set `WEBHOOK_URL` in `config/device.yaml`, and if the receiver needs a token, put it in `.env` as `WEBHOOK_TOKEN` (sent as `Authorization: Bearer ...`). Failures are queued and retried like every other channel; a 4xx answer counts as permanent.

`WEBHOOK_FORMAT` picks the body:
- `json` (default): the alert's own fields (as in `logs/alerts.jsonl`) plus `device_id` and `site`, without local file paths or retry bookkeeping.
- `cap`: [OASIS CAP 1.2](https://docs.oasis-open.org/emergency/cap/v1.2/CAP-v1.2-os.html) XML (`application/cap+xml`), the format NDMA's SACHET and many alert aggregators take in.

How Zogan maps to CAP:
- **ALERT** is `msgType Alert` with `responseType Avoid`. Urgency and severity follow the level: CRITICAL is Immediate/Severe, HIGH Immediate/Moderate, MEDIUM Expected/Minor.
- **UPDATE, REMINDER and ESCALATION** are `msgType Update`. They carry `<references>` to the incident's first alert, kept in `CAP_REFERENCES_FILE` (`logs/cap_references.json`) so the link survives a restart.
- **ALL CLEAR** is `msgType Update` with `responseType AllClear` and urgency Past.
- **SYSTEM** (camera health) is `status System`. Runs on simulated elephant GPS send `status Exercise`, so a demo never reads as a real alert.
- **Certainty** is always `Likely`: a confirmed detection is still a model's judgement, not a sighting by a person.
- **Area.** `areaDesc` is the site name and camera. A map circle is added only when you set `CAP_AREA_CIRCLE` to the surveyed site as `"lat,lon radius_km"`, so the demo coordinates never go out.
- **Sender.** `CAP_SENDER` defaults to `<DEVICE_ID>@zogan`; an alerting agency will assign its own.

The generated messages pass the official CAP 1.2 schema. They have not been sent to SACHET or EarthRanger: SACHET accepts CAP only from registered alerting agencies, and EarthRanger's own API uses a different event format (a Gundi connector is a separate roadmap item).

### Dead-man's switch: knowing the device is alive
A device that has lost power or crashed cannot report its own death. Instead:
1. Create a check on [Healthchecks.io](https://healthchecks.io) or a self-hosted Uptime Kuma "push" monitor.
2. Put its ping URL in `HEARTBEAT_URL`.

The delivery worker pings it every `HEARTBEAT_INTERVAL_SECONDS` (5 min) while the pipeline is not OFFLINE; a failed ping is retried after `HEARTBEAT_RETRY_SECONDS` (1 min). When pings stop, the monitor alerts you through its own channels (email, Telegram, SMS).

## Settings reference

All settings are in `src/zogan/config/settings.py` and can be overridden per device in `config/device.yaml`:

| Setting | Default | Meaning |
|---|---|---|
| `DEVICE_ID` / `SITE_NAME` / `SITE_MAP_URL` | `zogan-cam-01` / empty / empty | Identity on every message |
| `ALERT_UTC_OFFSET_MINUTES` / `ALERT_TIMEZONE_LABEL` | 330 / `IST` | Local time in messages |
| `ALERT_REMINDER_SECONDS` | 600 | Minimum gap between reminders |
| `ALL_CLEAR_QUIET_SECONDS` | 600 | Quiet time before ALL CLEAR; only time with camera frames counts |
| `ALL_CLEAR_MAX_FRAME_GAP_SECONDS` | 10 | A longer gap between two frames does not count as quiet time |
| `INCIDENT_STATE_FILE` | `logs/incident_state.json` | The open incident, so a restart continues it |
| `ALERT_ESCALATE_AFTER_SECONDS` | 300 | No acknowledgement this long → one ESCALATION (0 = off) |
| `SYSTEM_ALERT_MIN_INTERVAL_SECONDS` | 900 | Rate limit for device-health messages |
| `ALERT_STALE_SECONDS` | 120 | Older than this at send time → DELAYED |
| `ALERT_ROUTES` | see above | Channels per message |
| `SHADOW_MODE` | false | Pilot mode: log every alert, send none (see above); `zogan run --shadow` |
| `NTFY_SERVER` / `NTFY_TOPIC` | ntfy.sh / empty | ntfy push |
| `LOCAL_ALARM_COMMAND` / `LOCAL_ALARM_CLEAR_COMMAND` | empty / empty | Local siren or light: command for alerts, for ALL CLEAR |
| `WEBHOOK_URL` / `WEBHOOK_FORMAT` | empty / `json` | Webhook (`json` or `cap`); token in `.env` as `WEBHOOK_TOKEN` |
| `CAP_SENDER` / `CAP_AREA_CIRCLE` | `<DEVICE_ID>@zogan` / empty | CAP sender, and the site as `"lat,lon radius_km"` |
| `SMS_GATEWAY_URL` | empty | Android phone that sends SMS with no internet; login in `.env` |
| `SMS_RECIPIENTS_FILE` | `logs/sms_recipients.json` | Numbers added with `/addphone` (personal data) |
| `REPORT_MIN_INTERVAL_SECONDS` | 300 | One `/report` per chat in this time |
| `EXOTEL_*`, `ALERT_SMS_*`, `ALERT_VOICE_RECIPIENTS` | empty | SMS and voice |
| `HEARTBEAT_URL` / `HEARTBEAT_INTERVAL_SECONDS` / `HEARTBEAT_RETRY_SECONDS` | empty / 300 / 60 | Dead-man's switch |
| `TELEGRAM_BOT_ENABLED` / `TELEGRAM_BUTTONS` | true / true | Two-way bot with the pipeline; buttons on alerts |
| `ALERT_ACK_FILE` | `logs/acks.jsonl` | Who acknowledged which incident |
| `TELEGRAM_SUBSCRIPTIONS_ENABLED` / `TELEGRAM_SUBSCRIBE_APPROVAL` | true / true | Others can link with /subscribe; an operator approves |
| `TELEGRAM_SUBSCRIBERS_FILE` | `logs/telegram_subscribers.json` | Linked chats and their settings (personal data) |
| `TELEGRAM_MAX_PENDING_REQUESTS` | 50 | New link requests are refused beyond this many waiting (spam guard) |

Retry and queue settings are in [FAILURE_RECOVERY.md](FAILURE_RECOVERY.md).

## When the camera can't see

`src/zogan/ai/visibility.py` marks the camera view CLEAR / POOR / BLIND (fog, dust or smoke; too dark; blurred; lens blocked;
camera moved; video frozen), after the condition has held for `VISIBILITY_SUSTAIN_SECONDS` (2 min).

- **BLIND** sends a SYSTEM message ("camera view BLIND: … Zogan may miss elephants") and another when it recovers.
  SYSTEM messages go to operators only, with the usual `SYSTEM_ALERT_MIN_INTERVAL_SECONDS` rate limit.
- **No false ALL CLEAR.** While the view is BLIND the incident's quiet period stops counting: fog rolling in
  cannot close an incident. When the view was POOR or BLIND for a minute or more since the last sighting, the ALL
  CLEAR adds "Visibility was poor (…) for N min since then: the elephant may not have been visible."
- The same holds while there are no frames: camera down, Zogan stopped, or the device clock corrected. The ALL CLEAR
  then adds "There was no camera picture for N min since then: the elephant may have passed unseen." An elephant seen
  after such a gap of 10 min or more is a new ALERT, even if the earlier incident was acknowledged.
- POOR is shown in the operators' `/status` and on screen, not pushed.

Thresholds and how they were chosen: [SYSTEM_HEALTH.md](SYSTEM_HEALTH.md#camera-visibility).

## Not built yet
- SMS through a GSM modem wired to the Pi (the Android phone gateway above already works with no internet).
- Sending CAP to SACHET for real (it needs a registered alerting agency) and an EarthRanger connector through Gundi.
- WhatsApp.
- Multi-step escalation chains (first escalation → next person → district office); one escalation step is done.
- Local-language templates (the mechanism exists; the wording needs native speakers).

These are tracked in [ROADMAP.md](ROADMAP.md), Track G.
