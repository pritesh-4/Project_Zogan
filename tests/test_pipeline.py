"""
pipeline_mod.Pipeline tests: ai.pipeline.Pipeline driven by FakeCamera and a fake model,
with no real camera, GPU, display, log files or network.
"""

import sys
from pathlib import Path
from types import SimpleNamespace

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from zogan import config
import zogan.ai.pipeline as pipeline_mod
from zogan.monitoring.test_doubles import FakeCamera

VILLAGE = (config.VILLAGE_CENTER_LAT, config.VILLAGE_CENTER_LON)


def _box(cls_id, conf, xyxy, track_id=None):
    return SimpleNamespace(cls=[cls_id], conf=[conf], xyxy=[xyxy], id=None if track_id is None else [track_id])


class FakeModel:
    """Ultralytics-style model: track() returns one result with the given boxes each call."""

    names = {0: "elephant", 1: "person"}

    def __init__(self, boxes=None, fail=False):
        self.boxes = boxes or []
        self.fail = fail
        self.calls = 0

    def track(self, frame, **kwargs):
        self.calls += 1
        if self.fail:
            raise RuntimeError("injected inference failure")
        return [SimpleNamespace(boxes=self.boxes, names=self.names)]


@pytest.fixture
def alerts(monkeypatch, tmp_path):
    """Captures alerts instead of writing logs or calling Telegram; event clips go to tmp_path."""
    monkeypatch.setattr(config, "EVENT_CLIP_DIR", str(tmp_path / "clips"))
    sent = {"alerts": [], "dispatched": []}
    monkeypatch.setattr(pipeline_mod, "trigger_alert", lambda conf, **kw: sent["alerts"].append(kw))
    monkeypatch.setattr(pipeline_mod, "dispatch_alert", lambda event, **kw: sent["dispatched"].append(event))
    monkeypatch.setattr(config, "OFFLINE_QUEUE_ENABLED", False)
    monkeypatch.setattr(config, "CAMERA_RECONNECT_DELAY_SECONDS", 0.0)
    return sent


def make_pipeline(model, camera=None, source="clip.mp4", **kwargs):
    camera = camera or FakeCamera()
    kwargs.setdefault("show", False)
    kwargs.setdefault("sim_mode", True)  # most tests score risk from simulated GPS; the default is off
    return pipeline_mod.Pipeline(
        model,
        "fake-model",
        source,
        f"test source {source}",
        conf_thresh=0.7,
        movement_threshold=10.0,
        tracker_config="bytetrack.yaml",
        camera_factory=lambda src: camera,
        **kwargs,
    )


def test_video_file_stops_at_end_of_stream(alerts):
    model = FakeModel()
    p = make_pipeline(model, FakeCamera(fail_after_frames=4))
    assert p.run() is True
    assert model.calls == 4
    assert p.frame_number == 4
    assert alerts["alerts"] == []


def test_max_frames_limits_run(alerts):
    model = FakeModel()
    p = make_pipeline(model, max_frames=3)
    assert p.run() is True
    assert model.calls == 3


def test_confirmed_elephant_near_village_triggers_one_alert(alerts):
    model = FakeModel([_box(0, 0.95, (100, 100, 300, 300), track_id=7)])
    p = make_pipeline(model, max_frames=20, sim_lat=VILLAGE[0], sim_lon=VILLAGE[1])
    assert p.run() is True

    assert p.consecutive_elephant_frames == 20
    assert p.current_risk_assessment is not None
    # Cooldown (30s) allows exactly one alert in a short run.
    assert len(alerts["alerts"]) == 1
    assert alerts["alerts"][0]["tracked_info"][0]["id"] == 7

    # The confirmed elephant started an event clip, and the alert points at it.
    clip = alerts["alerts"][0]["clip"]
    assert clip and Path(clip["clip_path"]).is_file() and Path(clip["thumbnail_path"]).is_file()
    assert Path(clip["clip_path"]).parent == Path(config.EVENT_CLIP_DIR)


def test_no_clip_without_a_confirmed_elephant(alerts):
    p = make_pipeline(FakeModel([_box(0, 0.40, (0, 0, 50, 50))]), max_frames=10)
    p.run()
    assert not Path(config.EVENT_CLIP_DIR).exists()


def test_clip_path_reaches_the_logged_alert_event():
    from zogan.alerts.models import AlertEvent, create_alert_event

    event = create_alert_event(confidence=0.9, clip_path="logs/clips/a.mp4", thumbnail_path="logs/clips/a.jpg")
    restored = AlertEvent.from_dict(event.to_dict())  # the offline queue round-trips events this way
    assert (restored.clip_path, restored.thumbnail_path) == ("logs/clips/a.mp4", "logs/clips/a.jpg")


def test_low_confidence_and_other_classes_are_not_tracked(alerts):
    model = FakeModel([_box(0, 0.40, (0, 0, 50, 50)), _box(1, 0.99, (10, 10, 90, 90))])
    p = make_pipeline(model, max_frames=10, sim_lat=VILLAGE[0], sim_lon=VILLAGE[1])
    p.run()
    assert p.consecutive_elephant_frames == 0
    assert p.current_risk_assessment is None
    assert alerts["alerts"] == []


def test_untracked_detections_get_fallback_ids(alerts):
    p = make_pipeline(FakeModel())
    dets = p._assign_track_ids(
        [{"id": None, "bbox": (0, 0, 1, 1), "conf": 0.9}, {"id": 5, "bbox": (0, 0, 1, 1), "conf": 0.9}]
    )
    assert [d["id"] for d in dets] == [-1, 5]


def test_no_sim_mode_skips_risk_and_alerts(alerts):
    model = FakeModel([_box(0, 0.95, (100, 100, 300, 300), track_id=1)])
    p = make_pipeline(model, max_frames=10, sim_mode=False)
    p.run()
    assert p.consecutive_elephant_frames == 10
    assert p.current_risk_assessment is None
    assert alerts["alerts"] == []


def test_detector_failure_halts_safely_without_all_clear(alerts):
    model = FakeModel(fail=True)
    p = make_pipeline(model)
    p.consecutive_elephant_frames = 4  # elephant was being followed before the failure
    assert p.run() is False  # exit code 1; the operators are told (tests/test_incident_recovery.py)
    assert model.calls == config.DETECTOR_MAX_CONSECUTIVE_FAILURES
    assert p.consecutive_elephant_frames == 4  # not reset to an invented all-clear


def test_live_camera_reconnects_after_drop(alerts):
    cameras = [FakeCamera(fail_after_frames=2), FakeCamera()]
    model = FakeModel()
    p = make_pipeline(model, source=0, max_frames=5)
    p.camera_factory = lambda src: cameras.pop(0) if cameras else FakeCamera()
    assert p.run() is True
    assert model.calls == 5
    assert cameras == []


def test_live_camera_gives_up_after_max_reconnects(alerts, monkeypatch):
    monkeypatch.setattr(config, "CAMERA_MAX_RECONNECT_ATTEMPTS", 3)
    model = FakeModel()
    p = make_pipeline(model, source=0)
    p.camera_factory = lambda src: FakeCamera(opened=False) if p.camera else FakeCamera(fail_after_frames=1)
    assert p.run() is False
    assert model.calls == 1
    assert "CAMERA LOST" in alerts["dispatched"][-1].message


def test_unopened_source_returns_false(alerts):
    p = make_pipeline(FakeModel(), FakeCamera(opened=False))
    assert p.run() is False


def test_failed_reconnect_attempts_release_their_camera(alerts, monkeypatch):
    monkeypatch.setattr(config, "CAMERA_MAX_RECONNECT_ATTEMPTS", 3)
    opened = []

    def factory(src):
        cam = FakeCamera(fail_after_frames=1) if not opened else FakeCamera(fail_after_frames=0)
        opened.append(cam)
        return cam

    p = make_pipeline(FakeModel(), source=0)
    p.camera_factory = factory
    p.run()
    assert len(opened) == 1 + config.CAMERA_MAX_RECONNECT_ATTEMPTS
    assert all(not cam.isOpened() for cam in opened), "a camera handle was left open"


class _CountingWatchdog:
    def __init__(self):
        self.pings = 0

    def ready(self, *a):
        pass

    def ping(self, *a):
        self.pings += 1

    def stopping(self, *a):
        pass


def _flaky_factory(failures):
    """First camera drops after 2 frames; the next `failures` opens fail; then a working camera."""
    state = {"n": 0}

    def factory(src):
        state["n"] += 1
        if state["n"] == 1:
            return FakeCamera(fail_after_frames=2)
        return FakeCamera(opened=False) if state["n"] <= 1 + failures else FakeCamera()

    return factory, state


def test_live_camera_keeps_reconnecting_and_reports_offline_then_recovered(alerts):
    factory, state = _flaky_factory(failures=8)  # past the old limit of 3
    model = FakeModel()
    p = make_pipeline(model, source=0, max_frames=30)  # errors fade one per good frame, then RECOVERED
    p.camera_factory = factory
    p.watchdog = _CountingWatchdog()
    sent = []
    p.notifier.system = lambda subsystem, status, detail, now=None: sent.append((subsystem, status))
    assert p.run() is True
    assert model.calls == 30 and state["n"] == 10
    assert sent.count(("device", "OFFLINE")) == 1 and ("device", "RECOVERED") in sent
    assert p.watchdog.pings >= 8  # fed during the waits, so systemd does not kill a waiting process


def test_live_camera_down_at_start_is_waited_for(alerts):
    cams = [FakeCamera(opened=False), FakeCamera(opened=False), FakeCamera()]
    model = FakeModel()
    p = make_pipeline(model, source=0, max_frames=3)
    p.camera_factory = lambda src: cams.pop(0)
    assert p.run() is True
    assert model.calls == 3


def test_stream_url_is_treated_as_live_camera(alerts):

    assert (
        pipeline_mod.is_stream_url("rtsp://cam/stream")
        and not pipeline_mod.is_stream_url("clip.mp4")
        and not pipeline_mod.is_stream_url(0)
    )
    cameras = [FakeCamera(fail_after_frames=2), FakeCamera()]
    model = FakeModel()
    p = make_pipeline(model, source="rtsp://cam/stream", max_frames=4)
    p.camera_factory = lambda src: cameras.pop(0)
    assert p.is_video_file is False
    assert p.run() is True
    assert model.calls == 4  # reconnected instead of stopping at "end of file"


@pytest.mark.parametrize("bad_source", ["", "ai"])
def test_cli_rejects_empty_or_directory_source(bad_source, capsys):
    import zogan.commands.run_camera as rc

    assert rc.main(source=bad_source, no_show=True) is False
    assert "not found" in capsys.readouterr().out


def test_fallback_ids_never_collide_with_tracker_ids(alerts):
    p = make_pipeline(FakeModel())
    first = p._assign_track_ids([{"id": None, "bbox": (0, 0, 1, 1), "conf": 0.9}])
    second = p._assign_track_ids(
        [{"id": 1, "bbox": (0, 0, 1, 1), "conf": 0.9}, {"id": None, "bbox": (0, 0, 1, 1), "conf": 0.9}]
    )
    ids = [d["id"] for d in first + second]
    assert ids == [-1, 1, -2]
    assert len(set(ids)) == len(ids)


def test_confidence_banner_rounds_percentage(capsys, monkeypatch):
    import zogan.commands.run_camera as rc

    monkeypatch.setattr(rc, "Pipeline", lambda *a, **k: type("P", (), {"run": lambda self: True})())
    assert rc.main(source="tests/fixtures/elephant.jpg", conf_thresh=0.29, no_show=True) is True
    assert "Confidence Threshold: 29%" in capsys.readouterr().out


def test_live_camera_without_zones_refuses_to_start(capsys, monkeypatch):
    import zogan.commands.run_camera as rc

    monkeypatch.setattr(config, "IMAGE_ZONES", [])
    monkeypatch.setattr(rc, "Pipeline", lambda *a, **k: pytest.fail("must not start"))
    assert rc.main(source="rtsp://cam/stream", no_show=True) is False
    assert "No zones are drawn" in capsys.readouterr().out


def test_simulation_is_opt_in(capsys, monkeypatch):
    import zogan.commands.run_camera as rc

    built = {}
    monkeypatch.setattr(config, "IMAGE_ZONES", [])
    monkeypatch.setattr(rc, "Pipeline", lambda *a, **k: built.update(k) or type("P", (), {"run": lambda s: True})())
    assert rc.main(source="rtsp://cam/stream", no_show=True, sim_mode=True) is True
    assert built["sim_mode"] is True
    assert rc.main(source="tests/fixtures/elephant.jpg", no_show=True) is True  # a file is a demo: allowed
    assert built["sim_mode"] is False


def test_stream_password_never_printed(capsys, monkeypatch):
    import zogan.commands.run_camera as rc

    assert pipeline_mod.redact_url("rtsp://admin:s3cret@10.0.0.5:554/live?channel=1&password=x") == (
        "rtsp://***@10.0.0.5:554/live?channel=1&password=***"
    )
    built = {}
    monkeypatch.setattr(config, "CAMERA_SOURCE", "rtsp://admin:s3cret@10.0.0.5/live")
    monkeypatch.setattr(rc, "Pipeline", lambda *a, **k: built.update(src=a) or type("P", (), {"run": lambda s: True})())
    assert rc.main(no_show=True, sim_mode=True) is True
    assert "s3cret" not in capsys.readouterr().out and "s3cret" not in built["src"][3]  # source_desc
    assert built["src"][2] == "rtsp://admin:s3cret@10.0.0.5/live"  # the camera itself still gets the real URL
