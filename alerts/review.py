"""
Human review of alerts: the feedback loop that turns field false alarms into training data.

    python alerts/review.py list                         # alerts not yet reviewed (with thumbnails)
    python alerts/review.py list --all
    python alerts/review.py mark zogan-3f2a false_alarm --note "two cows at dusk"
    python alerts/review.py mark zogan-91bc elephant
    python alerts/review.py stats                        # false-alarm rate per model
    python alerts/review.py export --out /data/sources/zogan_hard_negatives

Verdicts go to logs/reviews.jsonl (append-only; the latest verdict per alert wins), so the
alert log itself is never rewritten. `export` turns the clips of false alarms into a
dataset source for ai/data/build_dataset.py: de-duplicated frames, an empty label per frame
(no elephant) and manifest.csv grouping frames by clip, so one clip never spans splits.
Mark an alert false_alarm only if no elephant appears anywhere in its clip.
"""

import argparse
import json
import sys
from collections import Counter, defaultdict
from datetime import datetime, timezone
from pathlib import Path
from typing import Dict, List, Optional

if hasattr(sys.stdout, "reconfigure"):
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")
# Run as a script, sys.path[0] is alerts/, where queue.py would shadow the stdlib queue that torch imports.
if sys.path and Path(sys.path[0]).resolve() == Path(__file__).resolve().parent:
    sys.path[0] = str(Path(__file__).resolve().parent.parent)
else:
    sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

import config
from ai.data.extract_frames import append_manifest, extract_video, group_id
from alerts.history import load_alerts

VERDICTS = ("elephant", "false_alarm", "unsure")


def load_reviews(path: Optional[str] = None) -> Dict[str, dict]:
    """event_id → latest review. Unreadable lines are skipped (a torn last line must not block reviewing)."""
    path = Path(path or config.ALERT_REVIEW_FILE)
    reviews: Dict[str, dict] = {}
    if path.is_file():
        for line in path.read_text(encoding="utf-8").splitlines():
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
        # Sightings only: the RESOLVED record (level LOW) would overwrite the alert's level, and all-clear /
        # system messages are not detections to review.
        if a.get("event_state") == "RESOLVED" or a.get("kind") in ("ALL_CLEAR", "SYSTEM"):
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
    path = Path(path or config.ALERT_REVIEW_FILE)
    path.parent.mkdir(parents=True, exist_ok=True)
    with open(path, "a", encoding="utf-8") as f:
        f.write(json.dumps(review) + "\n")
    return review


def stats(alerts: List[dict], reviews: Dict[str, dict]) -> Dict[str, Counter]:
    """Verdict counts per model (alerts from before the model field are grouped as 'unknown')."""
    out: Dict[str, Counter] = defaultdict(Counter)
    for a in alerts:
        verdict = reviews.get(a.get("event_id"), {}).get("verdict", "unreviewed")
        out[a.get("model") or "unknown"][verdict] += 1
    return dict(out)


def export_hard_negatives(alerts: List[dict], reviews: Dict[str, dict], out_dir: Path, fps: float = 2.0) -> dict:
    """Writes frames of every false-alarm clip as background negatives. Already exported clips are skipped."""
    out_dir = Path(out_dir)
    (out_dir / "labels").mkdir(parents=True, exist_ok=True)
    (out_dir / "classes.txt").write_text("elephant\n", encoding="utf-8")  # names for build_dataset.py
    done = {p.name for p in (out_dir / "images").glob("*.jpg")} if (out_dir / "images").is_dir() else set()

    summary = Counter()
    for a in alerts:
        if reviews.get(a.get("event_id"), {}).get("verdict") != "false_alarm":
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
    args = parser.parse_args(argv)

    alerts = unique_alerts(load_alerts(args.log_file))
    reviews = load_reviews(args.review_file)

    if args.cmd == "list":
        shown = 0
        for a in alerts:
            r = reviews.get(a.get("event_id"))
            if r and not args.all:
                continue
            shown += 1
            verdict = r["verdict"] if r else "UNREVIEWED"
            print(f"{a.get('event_id')}  {a.get('timestamp', '')[:19]}  {a.get('risk_level') or '-':8}  {verdict}")
            print(f"    model: {a.get('model') or 'unknown'}   image: {a.get('thumbnail_path') or 'none'}")
        print(
            f"{shown} alert(s)." + ("" if args.all else " Mark them with: python alerts/review.py mark <id> <verdict>")
        )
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
    elif args.cmd == "export":
        summary = export_hard_negatives(alerts, reviews, args.out, args.fps)
        print(f"Exported: {summary or 'nothing (no false alarms with clips)'}")
        print(f"Add {args.out} to a dataset spec as a source (license: own footage), then run build_dataset.py.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
