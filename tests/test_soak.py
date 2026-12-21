"""`zogan soak` (src/zogan/commands/soak.py): the pass/fail checks, the generated camera and the unplugged network."""

import json
import urllib.error
import urllib.request

import pytest

from zogan.commands.soak import Receiver, SoakCamera, evaluate, message_key, rss_mb


def _log(tmp_path, records):
    path = tmp_path / "alerts.jsonl"
    path.write_text("\n".join(json.dumps(r) for r in records) + "\n", encoding="utf-8")
    return path


RECORDS = [
    {"event_id": "a", "kind": "ALERT"},
    {"event_id": "a", "kind": "UPDATE", "sequence": 1},  # same incident, another message
    {"event_id": "a"},  # held locally: not a message
    {"event_id": "b", "kind": "ALL_CLEAR"},
]


def test_passes_when_every_message_arrived(tmp_path):
    received = {message_key(r): 1 for r in RECORDS if r.get("kind")}
    report = evaluate(_log(tmp_path, RECORDS), received, [(0, 100.0), (2000, 110.0)], 150, 10, True)

    assert report["passed"] and report["messages_to_send"] == 3 and report["duplicates"] == 0


def test_a_lost_message_fails_it(tmp_path):
    received = {message_key(RECORDS[0]): 2, message_key(RECORDS[3]): 1}  # the UPDATE never arrived
    report = evaluate(_log(tmp_path, RECORDS), received, [], 150, 10, True)

    assert not report["passed"] and not report["checks"]["no_lost_alerts"]
    assert report["lost_messages"] == ["a:UPDATE:1"] and report["duplicates"] == 1


def test_memory_growth_after_warm_up_fails_it(tmp_path):
    rss = [(0, 50.0), (1800, 300.0), (3600, 500.0)]  # the first half hour is warm-up
    report = evaluate(_log(tmp_path, []), {}, rss, 150, 0, True)

    assert report["rss_growth_mb"] == 200.0 and not report["checks"]["memory_stable"]


def test_a_crash_or_full_clip_folder_fails_it(tmp_path):
    assert not evaluate(_log(tmp_path, []), {}, [], 150, 0, False)["passed"]
    assert not evaluate(_log(tmp_path, []), {}, [], 150, 1e9, True)["checks"]["clips_under_quota"]


def test_camera_shows_the_elephant_then_an_empty_view_then_ends():
    now = [0.0]
    cam = SoakCamera(seconds=10.0, elephant_s=4.0, quiet_s=4.0, clock=lambda: now[0])
    ok, walking = cam.read()
    now[0] = 5.0
    _, empty = cam.read()
    now[0] = 10.0

    assert ok and walking.shape == (480, 640, 3)
    assert walking.std() > empty.std() + 5  # the photo, against a flat (noisy) background
    assert cam.read() == (False, None)


def test_receiver_refuses_connections_while_unplugged():
    r = Receiver()
    body = json.dumps({"event_id": "x", "kind": "ALERT"}).encode()
    with pytest.raises(urllib.error.URLError):
        urllib.request.urlopen(urllib.request.Request(r.url, body, method="POST"), timeout=2)
    r.plug()
    try:
        urllib.request.urlopen(urllib.request.Request(r.url, body, method="POST"), timeout=5)
    finally:
        r.unplug()
    assert r.received() == {"x:ALERT:0": 1}


def test_memory_can_be_read_here():
    assert rss_mb() is None or rss_mb() > 1
