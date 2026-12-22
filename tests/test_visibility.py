"""'Can the camera see?': visibility states, hysteresis, operator messages and the ALL CLEAR hold."""

import cv2
import numpy as np
import pytest

from zogan import config
from zogan.ai import weather
from zogan.ai.visibility import BLIND, BLOCKED, CLEAR, DARK, FROZEN, HAZE, MOVED, POOR, VisibilityMonitor
from zogan.alerts.incidents import IncidentNotifier
from zogan.alerts.models import AlertEvent
from zogan.monitoring.test_doubles import FakeCamera
from tests.test_pipeline import FakeModel, alerts, make_pipeline  # noqa: F401  (alerts is a fixture)

IMG = cv2.imread("tests/fixtures/elephant.jpg")


@pytest.fixture(autouse=True)
def fast(monkeypatch):
    monkeypatch.setattr(config, "VISIBILITY_CHECK_SECONDS", 2.0)
    monkeypatch.setattr(config, "VISIBILITY_SUSTAIN_SECONDS", 120.0)


def _feed(mon, frames, start=0.0, step=2.0):
    t = start
    changes = []
    for f in frames:
        c = mon.update(f, now=t)
        if c:
            changes.append((t, c))
        t += step
    return changes, t


def _jitter(img, i):  # live cameras never deliver identical frames
    out = img.copy()
    out[0, 0, 0] = i % 255
    return out


def test_clear_view_stays_clear():
    mon = VisibilityMonitor(reference=IMG, clock=lambda: 0.0)
    changes, _ = _feed(mon, [_jitter(IMG, i) for i in range(100)])
    assert changes == [] and mon.state == CLEAR and mon.can_see


def test_heavy_dust_goes_blind_only_after_the_sustain_time():
    mon = VisibilityMonitor(reference=IMG, clock=lambda: 0.0)
    dusty = weather.apply(IMG, "haze_dust", 5)
    changes, _ = _feed(mon, [_jitter(dusty, i) for i in range(70)])
    assert changes == [(120.0, BLIND)] and mon.reasons == [HAZE] and not mon.can_see
    assert "fog, dust or smoke" in mon.describe()

    changes, _ = _feed(mon, [_jitter(IMG, i) for i in range(70)], start=200.0)
    assert changes == [(320.0, CLEAR)] and mon.can_see


def test_light_fog_is_poor_not_blind():
    mon = VisibilityMonitor(reference=IMG, clock=lambda: 0.0)
    _feed(mon, [_jitter(weather.apply(IMG, "fog", 4), i) for i in range(70)])
    assert mon.state == POOR and HAZE in mon.reasons


def test_darkness_and_blocked_lens():
    mon = VisibilityMonitor(reference=IMG, clock=lambda: 0.0)
    _feed(mon, [_jitter(np.zeros_like(IMG), i) for i in range(70)])
    assert mon.state == BLIND and mon.reasons[0] == DARK

    covered = IMG.copy()
    covered[:, : int(IMG.shape[1] * 0.8)] = 10  # most of the lens covered
    mon = VisibilityMonitor(reference=IMG, clock=lambda: 0.0)
    _feed(mon, [_jitter(covered, i) for i in range(70)])
    assert mon.state == BLIND and BLOCKED in mon.reasons


def test_camera_knocked_off_its_aim():
    moved = np.roll(IMG, int(IMG.shape[1] * 0.2), axis=1)
    mon = VisibilityMonitor(reference=IMG, clock=lambda: 0.0)
    _feed(mon, [_jitter(moved, i) for i in range(70)])
    assert mon.state == BLIND and mon.reasons == [MOVED] and "zones no longer match" in mon.describe()


def test_an_elephant_close_to_the_camera_is_not_a_moved_camera():
    occluded = IMG.copy()
    h, w = IMG.shape[:2]
    occluded[h // 5 :, w // 5 : 4 * w // 5] = (
        np.random.default_rng(0).random((h - h // 5, 3 * w // 5, 3)) * 60 + 60
    ).astype(np.uint8)  # a big textured animal covering 60% of the width
    mon = VisibilityMonitor(reference=IMG, clock=lambda: 0.0)
    _feed(mon, [_jitter(occluded, i) for i in range(70)])
    assert MOVED not in mon.reasons


def test_frozen_feed_only_counts_for_live_sources():
    live = VisibilityMonitor(reference=IMG, live=True, clock=lambda: 0.0)
    _feed(live, [IMG] * 70)
    assert live.state == BLIND and live.reasons[0] == FROZEN

    video = VisibilityMonitor(reference=IMG, live=False, clock=lambda: 0.0)
    _feed(video, [IMG] * 70)
    assert video.state == CLEAR


def test_flicker_shorter_than_sustain_never_changes_state():
    dusty = weather.apply(IMG, "haze_dust", 5)
    mon = VisibilityMonitor(reference=IMG, clock=lambda: 0.0)
    frames = [_jitter(dusty if (i // 20) % 2 else IMG, i) for i in range(200)]  # 40 s dust, 40 s clear, ...
    changes, _ = _feed(mon, frames)
    assert changes == [] and mon.state == CLEAR


def test_absolute_thresholds_without_a_reference():
    mon = VisibilityMonitor(reference=None, clock=lambda: 0.0)
    _feed(mon, [_jitter(weather.apply(IMG, "haze_dust", 5), i) for i in range(70)])
    assert mon.state != CLEAR


# ----------------------------------------------------------------------------- ALL CLEAR hold


def _incident(view):
    sent = []
    n = IncidentNotifier(send=sent.append, clock=lambda: 0.0, view_state=lambda: view[0])
    e = AlertEvent(alert_level="HIGH", event_id="zogan-1")
    n.classify(e, now=0)
    n.tick(True, now=0)
    return n, sent


def test_no_all_clear_while_blind_then_a_noted_all_clear(monkeypatch):
    monkeypatch.setattr(config, "ALL_CLEAR_QUIET_SECONDS", 600.0)
    view = [(BLIND, "fog, dust or smoke")]
    n, sent = _incident(view)
    for t in range(10, 3600, 10):  # an hour of fog: the detector sees nothing, which proves nothing
        n.tick(False, now=t)
    assert not [e for e in sent if e.kind == "ALL_CLEAR"] and n.active

    view[0] = (CLEAR, "")
    for t in range(3600, 4190, 10):
        n.tick(False, now=t)
    assert not [e for e in sent if e.kind == "ALL_CLEAR"]  # 590 s of clear view: not yet
    n.tick(False, now=4190)  # 3590 s blind + 600 s seen clear
    clear = [e for e in sent if e.kind == "ALL_CLEAR"]
    assert len(clear) == 1 and "Visibility was poor (fog, dust or smoke) for 60 min" in clear[0].message


def test_without_a_monitor_all_clear_is_unchanged(monkeypatch):
    monkeypatch.setattr(config, "ALL_CLEAR_QUIET_SECONDS", 600.0)
    sent = []
    n = IncidentNotifier(send=sent.append, clock=lambda: 0.0)
    n.classify(AlertEvent(alert_level="HIGH", event_id="zogan-2"), now=0)
    assert not [t for t in range(10, 600, 10) if n.tick(False, now=t)]
    assert n.tick(False, now=600).kind == "ALL_CLEAR" and "Visibility" not in sent[-1].message


# ----------------------------------------------------------------------------- pipeline


def test_pipeline_tells_operators_once_and_degrades_health(alerts, monkeypatch):  # noqa: F811
    monkeypatch.setattr(config, "VISIBILITY_CHECK_SECONDS", 0.0)
    monkeypatch.setattr(config, "VISIBILITY_SUSTAIN_SECONDS", 0.0)
    p = make_pipeline(FakeModel(), FakeCamera(fail_after_frames=6))  # FakeCamera frames are black
    assert p.run() is True
    system = [e for e in alerts["dispatched"] if e.kind == "SYSTEM"]
    assert len(system) == 1 and "CAMERA VIEW BLIND" in system[0].message and "too dark" in system[0].message
    snap = p.health.get_snapshot()
    assert snap.visibility_status == BLIND and any("Camera view BLIND" in r for r in snap.reasons)
    assert p._bot_status()["view"].startswith("BLIND: too dark")
