# Privacy

A camera at a forest edge films villagers, children on the school path and forest staff, not only elephants.
Zogan does not need any of them. This page says what it stores, how it protects people in it, and what the
organisation that deploys it still has to do. It is written with India's Digital Personal Data Protection Act,
2023 (DPDP Act) in mind. It is engineering guidance, not legal advice.

## What Zogan stores on the device

| What | Where | People in it? | Kept for |
|---|---|---|---|
| Event clips and alert thumbnails | `logs/clips/` | Pixelated | `PRIVACY_RETENTION_DAYS` (30), and the disk quota |
| Uncertain frames (training data) | `logs/uncertain/` | Pixelated | `PRIVACY_RETENTION_DAYS` (30), and the disk quota |
| Alert log, reviews, acknowledgements | `logs/*.jsonl` | Names of people who acknowledged or reported | Until deleted by the operator |
| Linked Telegram chats, SMS numbers | `logs/telegram_subscribers.json`, `logs/sms_recipients.json` | Names, chat IDs, phone numbers | Until the person unlinks or an operator removes them |

The live video is not stored. Only the seconds around a confirmed elephant (an event clip), and single frames
where the detector was unsure, are written to disk.

## Blurring people

Before an image or clip is kept, `src/zogan/ai/privacy.py` looks for people with the COCO "person" class of a
general detector (`PRIVACY_PERSON_MODEL`, by default `models/yolo26n.pt`) and pixelates each one, with a margin:

- **Thumbnails** (also the photo on Telegram alerts) are pixelated before they are written.
- **Clips** are recorded as `<time>.part.mp4`. When the clip closes, a background worker writes the pixelated
  `<time>.mp4` and deletes the part. People are looked for every `PRIVACY_DETECT_EVERY_N_FRAMES` frames (3), and
  the boxes from the last two looks cover the frames between. A part left by a crash or power cut is processed at
  the next start.
- **Uncertain frames** are pixelated before they are saved.

The confidence is low (`PRIVACY_PERSON_CONFIDENCE` 0.25), so the blur errs toward covering things.
**If the person model cannot run, nothing is kept unblurred**: the thumbnail and clip are not saved (the alert
still goes out, as text), and an uncertain frame is skipped. A model that fails to load is tried again after ten
minutes, not on every frame. An installed copy downloads the person model from the GitHub release when `zogan run`
starts (checked against its SHA-256), so connect the device to the internet once; `zogan health` shows whether it is
there.

**Limits.** This is best effort, not a guarantee. A person far away, half hidden in vegetation, or in a dark IR
frame can be missed. Treat both folders as personal data: keep the device locked, and review clips before you share
them. Pixelated training frames contain blocky shapes where people were; label those regions as background.

To switch blurring off (for example for footage recorded with everyone's written consent), set
`PRIVACY_BLUR_PEOPLE: false` in `config/device.yaml`. Do not do this at a village site.

## Retention

Every hour, and at start, clips, thumbnails and uncertain frames older than `PRIVACY_RETENTION_DAYS` are deleted,
an uncertain frame together with its label file. Set it to 0 to keep files until the disk quotas
(`EVENT_CLIP_MAX_DISK_MB`, `UNCERTAIN_MAX_DISK_MB`) push them out. Copy what you need for training to the
project's Google Drive before it expires.

## What the deploying organisation must do

Zogan cannot do these; the forest division, NGO or company that installs it should:

1. **Notice.** Put up a sign at the site, in the local language, that a camera watches for elephants, who runs it
   and whom to contact.
2. **Purpose.** Use the footage only for elephant early warning and for improving the detector.
3. **Consent** for linked chats and SMS numbers: add people who asked to be warned, and remove them when they ask.
   `/unsubscribe` and `/remove` in the bot do this.
4. **Access.** Only the operators should have the device's login and the bot's admin chat.
5. **Requests.** If someone asks to see or delete footage of themselves, the operator finds it by date and time in
   `logs/clips/` and deletes it.
