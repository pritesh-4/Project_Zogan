"""Active-model pin: the approved elephant_v2 weights are verified by SHA-256 at startup."""

from zogan import config
from zogan.ai.model_manager import check_model_pin, file_sha256
from zogan.alerts.models import AlertEvent, create_alert_event
from tests.test_pipeline import FakeModel, _box, alerts, make_pipeline  # noqa: F401  (alerts is a fixture)


def test_committed_v2_weights_match_the_pin():
    assert file_sha256(config.CUSTOM_MODEL_PATH) == config.CUSTOM_MODEL_SHA256
    assert check_model_pin(config.CUSTOM_MODEL_PATH) is None


def test_changed_active_weights_are_reported(tmp_path, monkeypatch):
    fake = tmp_path / "best.pt"
    fake.write_bytes(b"not the approved model")
    monkeypatch.setattr(config, "CUSTOM_MODEL_PATH", str(fake))
    error = check_model_pin(str(fake))
    assert error and "does not match" in error


def test_override_models_and_empty_pin_are_not_checked(tmp_path, monkeypatch):
    other = tmp_path / "candidate.pt"
    other.write_bytes(b"candidate under evaluation")
    assert check_model_pin(str(other)) is None  # not the active path
    monkeypatch.setattr(config, "CUSTOM_MODEL_PATH", str(other))
    monkeypatch.setattr(config, "CUSTOM_MODEL_SHA256", "")
    assert check_model_pin(str(other)) is None


def test_unverified_model_keeps_detector_degraded(alerts):  # noqa: F811
    p = make_pipeline(FakeModel(), max_frames=3, model_warning="pin mismatch")
    p.run()
    assert p.health.get_snapshot().detector_status == "DEGRADED"


def test_alert_records_the_model_that_produced_it(alerts):  # noqa: F811
    p = make_pipeline(FakeModel([_box(0, 0.95, (100, 100, 300, 300), track_id=1)]), max_frames=10)
    p.model_label = "elephant_v2 (Custom) @367460550c13"
    p.run()
    assert alerts["alerts"][0]["model"] == "elephant_v2 (Custom) @367460550c13"

    event = create_alert_event(confidence=0.9, model="elephant_v2 @367460550c13")
    assert AlertEvent.from_dict(event.to_dict()).model == "elephant_v2 @367460550c13"


def test_default_weights_are_found_and_pinned_from_any_folder(tmp_path, monkeypatch):
    """`zogan run` started outside the project folder still uses (and checks) the project's weights."""
    from pathlib import Path

    from zogan.ai.model_manager import resolve_model_path

    monkeypatch.chdir(tmp_path)
    path, _ = resolve_model_path()
    assert path is not None
    assert Path(path).resolve() == (Path(config.PROJECT_ROOT) / config.CUSTOM_MODEL_PATH).resolve()
    assert check_model_pin(path) is None  # pinned and matching

    tampered = tmp_path / "models" / "elephant_v2" / "best.pt"
    tampered.parent.mkdir(parents=True)
    tampered.write_bytes(b"not the approved model")
    path, _ = resolve_model_path()  # a copy in the working directory wins, and is still pin-checked
    assert Path(path).resolve() == tampered.resolve()
    assert "does not match" in check_model_pin(path)
