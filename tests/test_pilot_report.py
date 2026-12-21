"""`zogan review pilot` (src/zogan/alerts/review.py): recall, precision and false alarms per week for a pilot."""

from datetime import datetime, timedelta, timezone

import pytest

from zogan import config
from zogan.alerts.review import main, mark, pilot_report, read_sightings

IST = timezone(timedelta(minutes=330))
T0 = datetime(2027, 1, 5, 20, 0, tzinfo=IST)


def _alert(event_id, hours):
    return {"event_id": event_id, "timestamp": (T0 + timedelta(hours=hours)).astimezone(timezone.utc).isoformat()}


ALERTS = [_alert("a", 0), _alert("b", 24), _alert("c", 48), _alert("d", 14 * 24)]  # two weeks
REVIEWS = {
    "a": {"verdict": "elephant"},
    "b": {"verdict": "false_alarm"},
    "c": {"verdict": "elephant"},
}  # d not reviewed


def test_precision_and_false_alarms_per_week():
    r = pilot_report(ALERTS, REVIEWS)

    assert r["incidents"] == 4 and r["weeks"] == 2.0
    assert r["precision"] == round(2 / 3, 3)
    assert r["false_alarms_per_week"] == 0.5
    assert r["verdicts"]["unreviewed"] == 1
    assert r["recall"] is None  # never guessed without a sightings log


def test_recall_against_the_ranger_log():
    sightings = [
        {"time": T0 + timedelta(minutes=10), "in_view": True, "note": "herd of 4"},  # caught by a
        {"time": T0 + timedelta(hours=24, minutes=5), "in_view": True, "note": "tusker"},  # b was a false alarm
        {"time": T0 + timedelta(hours=100), "in_view": True, "note": "near tank"},  # nothing near
        {"time": T0 + timedelta(hours=101), "in_view": False, "note": "other side of hill"},  # not the camera's job
    ]
    r = pilot_report(ALERTS, REVIEWS, sightings)

    assert r["sightings_in_view"] == 3
    assert r["recall"] == round(1 / 3, 3)
    assert len(r["missed_sightings"]) == 2 and "tusker" in r["missed_sightings"][0]


def test_period_limits(tmp_path):
    r = pilot_report(ALERTS, REVIEWS, start=T0 + timedelta(hours=12), end=T0 + timedelta(days=3))
    assert r["incidents"] == 2 and r["false_alarms_per_week"] == round(1 / (2.5 / 7), 2)


def test_read_sightings_local_time_and_bad_rows(tmp_path):
    good = tmp_path / "log.csv"
    good.write_text("Time,In_View,Note\n2027-01-05 20:10,yes,herd\n2027-01-06 01:00,no,far\n", encoding="utf-8")
    rows = read_sightings(good)

    assert rows[0]["time"] == T0 + timedelta(minutes=10) and rows[0]["in_view"]
    assert not rows[1]["in_view"]

    bad = tmp_path / "bad.csv"
    bad.write_text("time,note\nyesterday evening,herd\n", encoding="utf-8")
    with pytest.raises(ValueError, match="line 2"):
        read_sightings(bad)


def test_command_prints_the_report(tmp_path, capsys):
    log = tmp_path / "alerts.jsonl"
    log.write_text(
        '{"event_id": "zogan-1", "timestamp": "2027-01-05T14:30:00+00:00", "alert_level": "HIGH", "kind": "ALERT"}\n',
        encoding="utf-8",
    )
    mark("zogan-1", "elephant", path=config.ALERT_REVIEW_FILE)
    sightings = tmp_path / "log.csv"
    sightings.write_text("time,note\n2027-01-05 20:05,herd\n", encoding="utf-8")

    assert main(["--log-file", str(log), "pilot", "--sightings", str(sightings)]) == 0
    out = capsys.readouterr().out
    assert "Precision (real elephants among reviewed alerts): 100%" in out
    assert "Recall (logged sightings in view that Zogan caught): 100% of 1" in out
