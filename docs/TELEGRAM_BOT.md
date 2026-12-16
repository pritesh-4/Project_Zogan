# The Telegram bot

The bot is how people receive alerts and talk to the device. It uses long polling, so the device needs internet but **no public IP, domain or open port**.

## Who can do what

| | **Anyone** | **Linked chat** (approved) | **Operator** |
|:---|:---:|:---:|:---:|
| Learn what the bot is (`/help`), see the chat ID (`/id`) | ✅ | ✅ | ✅ |
| Ask to receive alerts (`/subscribe`) | ✅ | | |
| Receive ALERT, UPDATE, REMINDER, ALL CLEAR | | ✅ | ✅ |
| Receive SYSTEM (device offline / recovered) | | | ✅ |
| Warn everyone about an elephant you saw (`/report`) | | ✅ | ✅ |
| `/status`, `/incident`, `/last`, `/clip`, `/history` | | ✅ | ✅ |
| Choose alert level and snooze (`/settings`), `/unsubscribe` | | ✅ | |
| Buttons on alerts: ✅ Acknowledge, 🐘 Real elephant / ❌ False alarm | | | ✅ |
| Approve or reject link requests, `/subscribers`, `/remove` | | | ✅ |
| `/broadcast` a message to all linked chats, `/stats`, `/test` | | | ✅ |
| Add basic phones for SMS alerts: `/addphone`, `/removephone`, `/phones` | | | ✅ |

- **Operators** are the chats in `.env`: `TELEGRAM_CHAT_ID` plus any in `TELEGRAM_EXTRA_CHAT_IDS`. Typically the person running the device, forest staff or a ranger group.
- **Linked chats** are people or groups who sent `/subscribe` and were approved by an operator, for example villagers, farmers or a village WhatsApp-style Telegram group.
- Each role sees its own command menu in Telegram's `/` list.

## Set up the bot (operator)

**1. Create the bot.** In Telegram, open [@BotFather](https://t.me/BotFather), send `/newbot`, pick a name and a username ending in `bot`. BotFather gives you a **token** like `123456789:AA...`. Keep it secret: anyone with it controls the bot.

**2. Find your chat ID.** Send any message to your new bot, then run:

```bash
zogan bot --chats
```

It lists the chats that recently messaged the bot with their IDs. Group IDs start with `-`. To use a group as the operator chat, add the bot to the group and send a message there first.

**3. Put both in `.env`** (in the project folder; git ignores it). Copy `.env.example` and fill in:

```ini
TELEGRAM_BOT_TOKEN=123456789:AA...your token...
TELEGRAM_CHAT_ID=123456789
# More operator chats, comma-separated (optional)
TELEGRAM_EXTRA_CHAT_IDS=-1001234567890
```

**4. Send a test alert:**

```bash
zogan bot --test
```

You should get a "🧪 TEST ALERT" with buttons.

**5. Run it.** The bot starts by itself with the camera:

```bash
zogan run --source rtsp://... --headless
```

To run only the bot, without a camera (for example to approve people or check `/status` from logs):

```bash
zogan bot
```

> Only **one** program can run a given bot at a time. Stop the standalone bot (`zogan bot`) before starting `zogan run`, or the camera's bot will wait and retry every 30 s.

**6. Let people join.** Share the bot's link (`https://t.me/<your_bot_username>`). When someone sends `/subscribe`, every operator chat receives:

```
📝 Linking request
Ravi Kumar (@ravi_k)
Chat ID: 555123 (private)
Approve to send them elephant alerts from zogan-cam-01 (Valparai north).
[ ✅ Approve ]  [ ❌ Reject ]
```

Tap a button; the person is told either way. Manage people later with `/subscribers`, `/remove <chat id>` and `/broadcast <message>`.

## Get alerts (everyone else)

1. Open the bot link the operator shared, or search for the bot's name in Telegram.
2. Press **Start**, then send **`/subscribe`**.
3. Wait for the operator to approve. You will get a "✅ Linked" message.
4. That's it. Alerts arrive with a photo. Useful commands:
   - `/report 3 elephants near the school path`: **you saw an elephant**. Everyone linked is warned at once, marked "reported by a person, not the camera", with your name. One report per chat every 5 minutes.
   - `/last`: the latest alert again, with its photo
   - `/clip`: the video of the latest alert
   - `/incident`: is an elephant around right now?
   - `/settings`: get **CRITICAL alerts only**, or **snooze** for 1 or 8 hours. **CRITICAL alerts always come through**, even when snoozed.
   - `/unsubscribe`: stop alerts

For a **group**: add the bot to the group and send `/subscribe` in the group. Once approved, the whole group gets alerts.

## What alerts look like

```
[photo of the elephant]
🚨 PROJECT ZOGAN ALERT

Site: Valparai north
Camera: zogan-cam-01

Risk: HIGH
Score: 67
Confidence: 94%

Track: #1
Group Size: 1

Zone: BUFFER

Time: 2026-12-15 18:49 IST

[ ✅ Acknowledge ]                       ← operators only
[ 🐘 Real elephant ] [ ❌ False alarm ]
```

- **✅ Acknowledge**: "I'm handling it." Reminders stop and no escalation is sent; a risk increase and the all-clear still arrive. Who acknowledged is recorded in `logs/acks.jsonl`.
- **🐘 Real elephant / ❌ False alarm**: a review verdict (`logs/reviews.jsonl`). False alarms become training examples for the next model (`zogan review`). Mark "false alarm" only if no elephant appears anywhere in the clip.
- An alert delivered late (for example after the internet came back) starts with **DELAYED: seen 14:32 IST (47 min ago)**.

## All commands

| Command | Who | What it does |
|:---|:---|:---|
| `/start`, `/help` | everyone | What the bot is and the commands for your role |
| `/id` | everyone | This chat's ID and access level |
| `/subscribe` | everyone | Ask an operator to link this chat |
| `/report <what, where>` | linked, operator | Warn every linked chat and the operators about an elephant you saw (`ALERT_ROUTES['REPORT']`: Telegram, ntfy, SMS; no siren or call by default). Logged with your name; one per chat per `REPORT_MIN_INTERVAL_SECONDS` (5 min) |
| `/status` | linked, operator | Device health, camera, model, FPS, delivery queue, last alert |
| `/incident` | linked, operator | The incident happening now: peak risk, start, last seen, acknowledged by |
| `/last` | linked, operator | The latest alert again, with photo |
| `/clip` | linked, operator | Video clip of the latest alert (up to 50 MB) |
| `/history [n]` | linked, operator | The last *n* alerts (default 10, max 30) |
| `/settings` | linked | Alert level (HIGH+CRITICAL or CRITICAL only) and snooze |
| `/unsubscribe` | linked | Stop receiving alerts |
| `/stats` | operator | Reviewed alerts per model: real vs. false alarms |
| `/subscribers` | operator | Linked, pending and declined chats |
| `/remove <chat id>` | operator | Unlink a chat |
| `/addphone <number> <name>` | operator | Send SMS alerts to a basic phone (needs SMS set up, [ALERTING.md](ALERTING.md)) |
| `/removephone <number>`, `/phones` | operator | Stop SMS to a number; list the numbers |
| `/broadcast <text>` | operator | Send a message to every linked chat (e.g. "Road closed near the school") |
| `/test` | operator | Send a test alert to this chat |

Commands sent while the device was off are ignored if they are more than 10 minutes old, so nobody gets a confusing late answer.

## Privacy and safety

- **Approval is on by default.** Alerts say where elephants are, and that is useful to poachers too. Approve only people you trust. Open sign-up exists (`TELEGRAM_SUBSCRIBE_APPROVAL: false`) but is not recommended.
- **Anyone in an operator group is an operator.** Use a small, trusted group for operators.
- Linked chats are stored in `logs/telegram_subscribers.json` (names, usernames, chat IDs). This is personal data: it stays on the device and is never committed.
- If someone blocks the bot or removes it from their group, they are unlinked automatically.
- At most 50 requests can wait for approval at once (`TELEGRAM_MAX_PENDING_REQUESTS`), to stop spam.
- Never paste the bot token into a chat, issue or commit. If it leaks, send `/revoke` to @BotFather and update `.env`.

## Other alert channels

Telegram needs a smartphone and data. For villages that need more, Zogan can also send:

| Channel | Good for | Setup |
|:---|:---|:---|
| **ntfy** push | A loud phone notification; CRITICAL rings through Do Not Disturb on Android | `zogan ntfy-setup`, then subscribe to the printed topic in the ntfy app |
| **SMS** (Exotel) | Basic phones, no data | Exotel account + TRAI DLT registration (India) |
| **Voice call** (Exotel) | People who don't read SMS; recorded message in the local language | Exotel call flow |
| **Heartbeat** | Knowing when the device itself is dead | A free [Healthchecks.io](https://healthchecks.io) or self-hosted Uptime Kuma URL in `HEARTBEAT_URL` |

Which channels get which messages is set by `ALERT_ROUTES` (by default: CRITICAL → all, HIGH → Telegram, ntfy, SMS). ntfy, SMS and voice are tested against fake servers only so far. Full setup: [docs/ALERTING.md](ALERTING.md).
