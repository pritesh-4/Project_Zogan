"""Alert review loop: verdicts, per-model stats, and false-alarm clips → hard negatives for build_dataset."""

import json

import cv2
import numpy as np
import pytest

from zogan.ai.data.build_dataset import build
from zogan.alerts import review


def _clip(path, frames=20):
    out = cv2.VideoWriter(str(path), cv2.VideoWriter_fourcc(*"mp4v"), 10.0, (64, 48))
    rng = np.random.default_rng(0)
    for _ in range(frames):  # different textured frames, so de-duplication keeps several
        out.write(np.repeat(rng.integers(0, 255, (6, 8, 3), dtype=np.uint8), 8, axis=0).repeat(8, axis=1))
    out.release()
    return path


@pytest.fixture
def logs(tmp_path):
    cows, herd = _clip(tmp_path / "20261215-010101-000.mp4"), _clip(tmp_path / "20261215-020202-000.mp4")
    alerts = [
        {"event_id": "zogan-aaa111", "risk_level": "HIGH", "model": "v2 @3674", "clip_path": str(cows)},
        {"event_id": "zogan-aaa111", "risk_level": "CRITICAL"},  # same event logged again on escalation
        {"event_id": "zogan-bbb222", "risk_level": "HIGH", "model": "v2 @3674", "clip_path": str(herd)},
        {"event_id": "zogan-ccc333", "risk_level": "HIGH", "model": "v2 @3674"},
    ]
    log = tmp_path / "alerts.jsonl"
    log.write_text("".join(json.dumps(a) + "\n" for a in alerts), encoding="utf-8")
    return log, tmp_path / "reviews.jsonl"


def test_mark_by_prefix_latest_verdict_wins_and_stats(logs, capsys):
    log, rev = logs
    base = ["--log-file", str(log), "--review-file", str(rev)]
    assert review.main([*base, "mark", "zogan-aaa", "elephant"]) == 0
    assert review.main([*base, "mark", "zogan-aaa", "false_alarm", "--note", "two cows"]) == 0
    assert review.main([*base, "mark", "zogan-bbb", "elephant"]) == 0
    assert review.main([*base, "mark", "zogan-", "elephant"]) == 1  # ambiguous prefix

    reviews = review.load_reviews(str(rev))
    assert reviews["zogan-aaa111"]["verdict"] == "false_alarm" and reviews["zogan-aaa111"]["note"] == "two cows"
    alerts = review.unique_alerts(review.load_alerts(str(log)))
    assert len(alerts) == 3 and alerts[0]["risk_level"] == "CRITICAL" and alerts[0]["clip_path"]
    assert review.stats(alerts, reviews)["v2 @3674"] == {"false_alarm": 1, "elephant": 1, "unreviewed": 1}

    capsys.readouterr()
    review.main([*base, "list"])
    assert "zogan-ccc333" in capsys.readouterr().out.split("alert(s)")[0]


def test_false_alarm_clips_become_negatives_in_build_dataset(logs, tmp_path):
    log, rev = logs
    review.mark("zogan-aaa111", "false_alarm", path=str(rev))
    review.mark("zogan-bbb222", "elephant", path=str(rev))  # confirmed elephants are never exported as negatives
    alerts, reviews = review.unique_alerts(review.load_alerts(str(log))), review.load_reviews(str(rev))

    src = tmp_path / "hard_negatives"
    first = review.export_hard_negatives(alerts, reviews, src, fps=10)
    assert first["clips"] == 1 and first["frames"] > 1
    assert review.export_hard_negatives(alerts, reviews, src, fps=10) == {"already_exported": 1}
    assert all("20261215-010101-000" in p.name for p in (src / "images").glob("*.jpg"))

    spec = {
        "name": "t",
        "splits": {"train": 0.8, "val": 0.1, "test": 0.1},
        "sources": [{"name": "field_fa", "path": str(src), "license": "own footage"}],
    }
    out = tmp_path / "ds"
    build(spec, out)
    labels = list((out / "labels").rglob("*.txt"))
    assert len(labels) == first["frames"] and all(p.read_text() == "" for p in labels)
    splits = {p.parent.name for p in labels}
    assert len(splits) == 1  # one clip never spans train/val/test


def test_torn_review_line_is_skipped(tmp_path):
    rev = tmp_path / "reviews.jsonl"
    rev.write_text('{"event_id": "a", "verdict": "elephant"}\n{"event_id": "b", "verd', encoding="utf-8")
    assert list(review.load_reviews(str(rev))) == ["a"]


def test_reports_and_escalations_are_not_sightings(tmp_path):
    from zogan.alerts.review import unique_alerts
    from zogan.alerts.telegram_bot import latest_sighting

    log = tmp_path / "a.jsonl"
    recs = [
        {"event_id": "cam-1", "kind": "ALERT", "risk_level": "HIGH", "timestamp": "2026-12-16T10:00:00+00:00"},
        {"event_id": "cam-1-esc", "kind": "ESCALATION", "risk_level": "HIGH"},
        {"event_id": "rep-1", "kind": "REPORT", "risk_level": "HIGH"},
    ]
    log.write_text("\n".join(__import__("json").dumps(r) for r in recs) + "\n", encoding="utf-8")
    assert latest_sighting(str(log))["event_id"] == "cam-1"
    assert [a["event_id"] for a in unique_alerts(recs)] == ["cam-1"]
