"""
Human review of alerts: the feedback loop that turns field false alarms into training data.

    zogan review list                         # alerts not yet reviewed (with thumbnails)
    zogan review list --all
    zogan review mark zogan-3f2a false_alarm --note "two cows at dusk"
    zogan review mark zogan-91bc elephant
    zogan review stats                        # false-alarm rate per model
    zogan review export --out /data/sources/zogan_hard_negatives
    zogan review pilot --sightings ranger_log.csv  # pilot numbers: recall, precision, false alarms per week

Verdicts go to logs/reviews.jsonl (append-only; the latest verdict per alert wins), so the
alert log itself is never rewritten. `export` turns the clips of false alarms into a
dataset source for src/zogan/ai/data/build_dataset.py: de-duplicated frames, an empty label per frame
(no elephant) and manifest.csv grouping frames by clip, so one clip never spans splits.
Mark an alert false_alarm only if no elephant appears anywhere in its clip.
"""

import argparse
import csv
import json
import sys
from collections import Counter, defaultdict
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

if hasattr(sys.stdout, "reconfigure"):
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")

from zogan import config
from zogan.ai.data.extract_frames import append_manifest, extract_video, group_id
from zogan.alerts.history import load_alerts
from zogan.alerts.messages import is_camera_sighting, parse_time

VERDICTS = ("elephant", "false_alarm", "unsure")


def load_reviews(path: Optional[str] = None) -> Dict[str, dict]:
    """event_id → latest review. Unreadable lines are skipped (a torn last line must not block reviewing)."""
    file = Path(path or config.ALERT_REVIEW_FILE)
    reviews: Dict[str, dict] = {}
    if file.is_file():
        for line in file.read_text(encoding="utf-8").splitlines():
            try:
                r = json.loads(line)
                reviews[r["event_id"]] = r
            except (ValueError, KeyError, TypeError):
                continue
    return reviews


def unique_alerts(alerts: List[dict]) -> List[dict]:
    """One record per event (an event can be logged again, e.g. on escalation); later non-empty fields win."""
    merged: Dict[str, dict] = {}
    for a in alerts:
        # Camera sightings only: the RESOLVED record (level LOW) would overwrite the alert's level, and all-clear,
        # system, escalation and people's reports are not detections to review.
        if not is_camera_sighting(a):
            continue
        if a.get("event_id"):
            merged.setdefault(a["event_id"], {}).update({k: v for k, v in a.items() if v is not None})
    return list(merged.values())


def resolve_event_id(prefix: str, alerts: List[dict]) -> str:
    """Accepts a full id or a unique prefix of one."""
    ids = {a["event_id"] for a in alerts if a.get("event_id")}
    if prefix in ids:
        return prefix
    matches = sorted(i for i in ids if i.startswith(prefix))
    if len(matches) != 1:
        raise ValueError(f"'{prefix}' matches {len(matches)} alerts" + (f": {matches[:5]}" if matches else ""))
    return matches[0]


def mark(event_id: str, verdict: str, note: str = "", path: Optional[str] = None) -> dict:
    if verdict not in VERDICTS:
        raise ValueError(f"verdict must be one of {VERDICTS}")
    review = {
        "event_id": event_id,
        "verdict": verdict,
        "note": note,
        "reviewed_at": datetime.now(timezone.utc).isoformat(),
    }
    file = Path(path or config.ALERT_REVIEW_FILE)
    file.parent.mkdir(parents=True, exist_ok=True)
    with open(file, "a", encoding="utf-8") as f:
        f.write(json.dumps(review) + "\n")
    return review


def stats(alerts: List[dict], reviews: Dict[str, dict]) -> Dict[str, Counter]:
    """Verdict counts per model (alerts from before the model field are grouped as 'unknown')."""
    out: Dict[str, Counter] = defaultdict(Counter)
    for a in alerts:
        verdict = reviews.get(a.get("event_id") or "", {}).get("verdict", "unreviewed")
        out[a.get("model") or "unknown"][verdict] += 1
    return dict(out)


def read_sightings(path: Path) -> List[dict]:
    """
    A ranger or village log as CSV: `time` (ISO, e.g. 2026-12-24 21:40; local time unless it has an offset), optional
    `in_view` (yes/no: was the elephant where the camera looks; default yes) and `note`. Rows without a readable
    time are reported, not guessed.
    """
    local = timezone(timedelta(minutes=config.ALERT_UTC_OFFSET_MINUTES))
    rows = []
    with open(path, newline="", encoding="utf-8-sig") as f:
        for n, row in enumerate(csv.DictReader(f), start=2):
            row = {(k or "").strip().lower(): (v or "").strip() for k, v in row.items()}
            try:
                when = datetime.fromisoformat(row.get("time", ""))
            except ValueError:
                raise ValueError(f"{path}, line {n}: time '{row.get('time', '')}' is not like 2026-12-24 21:40")
            rows.append(
                {
                    "time": when if when.tzinfo else when.replace(tzinfo=local),
                    "in_view": row.get("in_view", "yes").lower() not in ("no", "n", "false", "0"),
                    "note": row.get("note", ""),
                }
            )
    return rows


def pilot_report(
    alerts: List[dict],
    reviews: Dict[str, dict],
    sightings: Optional[List[dict]] = None,
    window_minutes: float = 30.0,
    start: Optional[datetime] = None,
    end: Optional[datetime] = None,
) -> Dict[str, Any]:
    """
    The pilot's numbers. `alerts` are unique camera incidents (unique_alerts). Precision and false alarms per week
    come from the verdicts; recall from the sightings log: a sighting in the camera's view counts as caught when an
    incident started within `window_minutes` of it. Without a log, recall is not reported (never guessed).
    """
    timed: List[Tuple[datetime, dict]] = []
    for a in alerts:
        t = parse_time(a.get("timestamp"))
        if t is not None:
            timed.append((t, a))
    if start is None and timed:
        start = min(t for t, _ in timed)
    if end is None and timed:
        end = max(t for t, _ in timed)
    in_period = [(t, a) for t, a in timed if (start is None or t >= start) and (end is None or t <= end)]
    verdicts = Counter(reviews.get(a.get("event_id") or "", {}).get("verdict", "unreviewed") for _, a in in_period)
    judged = verdicts["elephant"] + verdicts["false_alarm"]
    weeks = max((end - start).total_seconds() / (7 * 86400), 1 / 7) if start and end else None
    report: Dict[str, Any] = {
        "period_start": start.isoformat() if start else None,
        "period_end": end.isoformat() if end else None,
        "weeks": round(weeks, 2) if weeks else None,
        "incidents": len(in_period),
        "verdicts": dict(verdicts),
        "precision": round(verdicts["elephant"] / judged, 3) if judged else None,
        "false_alarms_per_week": round(verdicts["false_alarm"] / weeks, 2) if weeks else None,
        "recall": None,
        "sightings_in_view": None,
        "missed_sightings": [],
    }
    if sightings is not None:
        window = timedelta(minutes=window_minutes)
        in_view = [
            s
            for s in sightings
            if s["in_view"]
            and (start is None or s["time"] >= start - window)
            and (end is None or s["time"] <= end + window)
        ]
        starts = [t for t, a in in_period if reviews.get(a.get("event_id") or "", {}).get("verdict") != "false_alarm"]
        missed = [s for s in in_view if not any(abs(t - s["time"]) <= window for t in starts)]
        report["sightings_in_view"] = len(in_view)
        report["recall"] = round(1 - len(missed) / len(in_view), 3) if in_view else None
        report["missed_sightings"] = [f"{s['time'].isoformat()} {s['note']}".strip() for s in missed]
    return report


def export_hard_negatives(alerts: List[dict], reviews: Dict[str, dict], out_dir: Path, fps: float = 2.0) -> dict:
    """Writes frames of every false-alarm clip as background negatives. Already exported clips are skipped."""
    out_dir = Path(out_dir)
    (out_dir / "labels").mkdir(parents=True, exist_ok=True)
    (out_dir / "classes.txt").write_text("elephant\n", encoding="utf-8")  # names for build_dataset.py
    done = {p.name for p in (out_dir / "images").glob("*.jpg")} if (out_dir / "images").is_dir() else set()

    summary: Counter = Counter()
    for a in alerts:
        if reviews.get(a.get("event_id") or "", {}).get("verdict") != "false_alarm":
            continue
        clip = a.get("clip_path")
        if not clip or not Path(clip).is_file():
            summary["missing_clip"] += 1
            continue
        # Frames are named <clip group id>_f<n>.jpg, and the group keeps one clip inside one split.
        if any(d.startswith(group_id(Path(clip)) + "_f") for d in done):
            summary["already_exported"] += 1
            continue
        rows = extract_video(Path(clip), out_dir, fps=fps, source="field_false_alarm")
        for row in rows:  # empty label = background image: no elephant in this frame
            (out_dir / "labels" / Path(row["file"]).with_suffix(".txt").name).write_text("", encoding="utf-8")
        append_manifest(out_dir, rows)
        summary["clips"] += 1
        summary["frames"] += len(rows)
    return dict(summary)


def print_pilot_report(r: Dict[str, Any]) -> None:
    def pct(x):
        return "n/a" if x is None else f"{x:.0%}"

    v = r["verdicts"]
    print(f"Period: {r['period_start'] or '-'} to {r['period_end'] or '-'} ({r['weeks'] or 0} weeks)")
    print(
        f"Incidents: {r['incidents']}  (elephant {v.get('elephant', 0)}, false alarm {v.get('false_alarm', 0)}, ",
        end="",
    )
    print(f"unsure {v.get('unsure', 0)}, not reviewed {v.get('unreviewed', 0)})")
    print(f"Precision (real elephants among reviewed alerts): {pct(r['precision'])}")
    fa = r["false_alarms_per_week"]
    print(f"False alarms per week: {'n/a' if fa is None else fa}   (target: < 1 per camera per week)")
    if r["sightings_in_view"] is None:
        print("Recall: n/a (pass --sightings with the ranger log)")
    else:
        print(f"Recall (logged sightings in view that Zogan caught): {pct(r['recall'])} of {r['sightings_in_view']}")
        print("   (target: >= 95 %)")
        for s in r["missed_sightings"]:
            print(f"   missed: {s}")
    if v.get("unreviewed"):
        print(f"{v['unreviewed']} incident(s) not reviewed: the numbers above leave them out. zogan review list")


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description="Review alerts and export false alarms as training negatives.")
    parser.add_argument("--log-file", default=config.ALERT_LOG_FILE)
    parser.add_argument("--review-file", default=config.ALERT_REVIEW_FILE)
    sub = parser.add_subparsers(dest="cmd", required=True)
    ls = sub.add_parser("list", help="Alerts awaiting review")
    ls.add_argument("--all", action="store_true", help="Include reviewed alerts")
    mk = sub.add_parser("mark", help="Record a verdict for one alert")
    mk.add_argument("event_id", help="Event id or a unique prefix of it")
    mk.add_argument("verdict", choices=VERDICTS)
    mk.add_argument("--note", default="")
    sub.add_parser("stats", help="Verdicts per model")
    ex = sub.add_parser("export", help="False-alarm clips → hard-negative dataset source")
    ex.add_argument("--out", type=Path, required=True)
    ex.add_argument("--fps", type=float, default=2.0, help="Frames sampled per second of clip (default 2)")
    pi = sub.add_parser("pilot", help="Pilot numbers: recall, precision, false alarms per week")
    pi.add_argument("--sightings", type=Path, help="Ranger/village log CSV: time, in_view, note")
    pi.add_argument("--window-minutes", type=float, default=30.0, help="How close an incident must be to a sighting")
    pi.add_argument("--start", help="Period start, e.g. 2027-01-05 (default: the first alert)")
    pi.add_argument("--end", help="Period end, e.g. 2027-02-02 (default: the last alert)")
    pi.add_argument("--json", action="store_true", help="Print the report as JSON")
    args = parser.parse_args(argv)

    alerts = unique_alerts(load_alerts(args.log_file))
    reviews = load_reviews(args.review_file)

    if args.cmd == "list":
        shown = 0
        for a in alerts:
            r = reviews.get(a.get("event_id") or "")
            if r and not args.all:
                continue
            shown += 1
            verdict = r["verdict"] if r else "UNREVIEWED"
            print(f"{a.get('event_id')}  {a.get('timestamp', '')[:19]}  {a.get('risk_level') or '-':8}  {verdict}")
            print(f"    model: {a.get('model') or 'unknown'}   image: {a.get('thumbnail_path') or 'none'}")
        print(f"{shown} alert(s)." + ("" if args.all else " Mark them with: zogan review mark <id> <verdict>"))
    elif args.cmd == "mark":
        try:
            event_id = resolve_event_id(args.event_id, alerts)
        except ValueError as e:
            print(f"ERROR: {e}")
            return 1
        mark(event_id, args.verdict, args.note, args.review_file)
        print(f"{event_id}: {args.verdict}")
    elif args.cmd == "stats":
        for model, counts in stats(alerts, reviews).items():
            judged = counts["elephant"] + counts["false_alarm"]
            rate = f"{counts['false_alarm'] / judged:.0%} false alarms" if judged else "no verdicts yet"
            print(f"{model}: {dict(counts)}  ({rate})")
    elif args.cmd == "pilot":
        local = timezone(timedelta(minutes=config.ALERT_UTC_OFFSET_MINUTES))

        def when(text):
            if not text:
                return None
            t = datetime.fromisoformat(text)
            return t if t.tzinfo else t.replace(tzinfo=local)

        try:
            sightings = read_sightings(args.sightings) if args.sightings else None
            report = pilot_report(alerts, reviews, sightings, args.window_minutes, when(args.start), when(args.end))
        except (OSError, ValueError) as e:
            print(f"ERROR: {e}")
            return 1
        if args.json:
            print(json.dumps(report, indent=2))
            return 0
        print_pilot_report(report)
    elif args.cmd == "export":
        summary = export_hard_negatives(alerts, reviews, args.out, args.fps)
        print(f"Exported: {summary or 'nothing (no false alarms with clips)'}")
        print(f"Add {args.out} to a dataset spec as a source (license: own footage), then run build_dataset.py.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
