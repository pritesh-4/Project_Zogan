# Soak test

`zogan soak` runs the real pipeline for hours on a synthetic camera while the network is unplugged and plugged
back in on a schedule, then checks that every alert that should have gone out did, exactly once.

```bash
zogan soak --hours 24                     # the release check on the target board
zogan soak --hours 1 --outage-hours 0.4 --online-hours 0.1 --drain-minutes 10   # a short run on a laptop
```

## What it does

- **Camera:** a synthetic view with an elephant for `--elephant-minutes`, then an empty view for `--quiet-minutes`,
  repeated. Frames go through the normal `Pipeline` with the real detector (`elephant_v2` by default).
- **Network:** remote alerts go to a local HTTP receiver that the soak switches off for `--outage-hours` and on for
  `--online-hours`, in cycles. While it is off, deliveries fail and wait in `delivery_queue.jsonl`.
- **Drain:** after the run the receiver stays on for `--drain-minutes` so the queue can empty.

## What it checks

| Check | Passes when |
|---|---|
| `pipeline_finished` | The pipeline ran to the end without crashing |
| `no_lost_alerts` | Every message the incident notifier decided to send reached the receiver, with no duplicates |
| `memory_stable` | Resident memory after warm-up grew by less than `--max-growth-mb` (150 MB) |
| `clips_under_quota` | Event clips stayed under the disk quota |

The report is written to `<out>/soak_report.json`, next to `alerts.jsonl`, the clips and `run.log`.

## Results

### 1 hour, Windows laptop, 2026-12-21

`zogan soak --hours 1 --outage-hours 0.4 --online-hours 0.1 --elephant-minutes 2 --quiet-minutes 12 --drain-minutes 10`

| | |
|---|---|
| Result | **Passed** (all four checks) |
| Platform | Windows, 16 CPUs, `elephant_v2` |
| Frames | 29,030 at 8.1 FPS mean |
| Network | Unplugged 0–24 min and 30–54 min; online 0.2 h in total |
| Messages to send / received | 7 / 7 (1 ALERT, 1 UPDATE, 4 REMINDER, 1 SYSTEM), 0 duplicates, 0 lost |
| Queue at the end | 0 pending |
| Memory | 228 MB at start, 516 MB peak, 203 MB at the end (no growth) |
| Clips | 29.7 MB |

Five of the seven (the ALERT, the UPDATE, the SYSTEM message and two REMINDERs) were raised while the network was
unplugged; they waited in the queue and arrived once it came back.

**Not exercised in this run:** the ALL CLEAR message. Between visits the synthetic camera shows a plain frame,
which the visibility monitor reads as BLIND (fog, dust or smoke). By design a blind camera pauses the all-clear
quiet period, so the hour stayed one incident with reminders. Delivery of queued messages after an outage is what
this run verifies; the all-clear path, including the pause while blind, is covered by unit tests
(`tests/test_alert_delivery.py`, `tests/test_visibility.py`).

### 24 hours on the target board

Not run yet. It is the remaining release check for a field node ([HARDWARE.md](HARDWARE.md), step 5).
