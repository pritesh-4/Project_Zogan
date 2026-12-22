"""First-run download of the default model for installed copies (no models/ folder)."""

import hashlib
import threading
from pathlib import Path
from functools import partial
from http.server import HTTPServer, SimpleHTTPRequestHandler
from types import SimpleNamespace

import numpy as np
import pytest

from zogan import config
from zogan.ai import detector, model_manager, privacy
from zogan.ai.privacy import PersonBlurrer
from zogan.commands import health_check


@pytest.fixture
def served(tmp_path, monkeypatch):
    """A local HTTP server with one weights file, and an install with no models/ folder."""
    root = tmp_path / "release"
    root.mkdir()
    weights = b"fake elephant weights"
    (root / "elephant_v2.pt").write_bytes(weights)
    handler = partial(SimpleHTTPRequestHandler, directory=str(root))
    handler.log_message = lambda *a: None  # type: ignore[attr-defined]
    server = HTTPServer(("127.0.0.1", 0), handler)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    monkeypatch.chdir(tmp_path)
    monkeypatch.setattr(config, "PROJECT_ROOT", tmp_path)
    monkeypatch.setattr(config, "FALLBACK_CUSTOM_PATH", "runs/none.pt")
    monkeypatch.setattr(config, "MODEL_DOWNLOAD_URL", f"http://127.0.0.1:{server.server_port}/elephant_v2.pt")
    monkeypatch.setattr(config, "CUSTOM_MODEL_SHA256", hashlib.sha256(weights).hexdigest())
    yield weights
    server.shutdown()


def test_downloads_verifies_and_reuses_the_default_model(served, monkeypatch):
    path, label = model_manager.resolve_model_path(use_custom=True)
    assert label == "elephant_v2 (Custom, downloaded)"
    assert Path(path).read_bytes() == served
    assert model_manager.check_model_pin(path) is None  # the cached file is the pinned one

    monkeypatch.setattr(config, "MODEL_DOWNLOAD_URL", "http://127.0.0.1:9/offline.pt")
    assert model_manager.resolve_model_path(use_custom=True)[0] == path  # offline later: the cache is used


def test_a_file_with_the_wrong_checksum_is_never_kept(served, monkeypatch):
    monkeypatch.setattr(config, "CUSTOM_MODEL_SHA256", "0" * 64)
    assert model_manager.resolve_model_path(use_custom=True)[0] is None
    assert list(model_manager.cached_model_path().parent.iterdir()) == []  # no partial or bad file left


def test_a_custom_model_path_is_never_replaced_by_the_download(served, monkeypatch):
    monkeypatch.setattr(config, "CUSTOM_MODEL_PATH", "models/my_model/best.pt")
    assert model_manager.resolve_model_path(use_custom=True)[0] is None


# ------------------------------------------------------------------ the model that finds people to blur


@pytest.fixture
def person(served, tmp_path, monkeypatch):
    """The same release also has the person model; its loader is faked."""
    weights = b"fake person weights"
    (tmp_path / "release" / "yolo26n.pt").write_bytes(weights)
    monkeypatch.setattr(config, "PRIVACY_PERSON_MODEL_SHA256", hashlib.sha256(weights).hexdigest())
    url = config.MODEL_DOWNLOAD_URL.replace("elephant_v2.pt", "yolo26n.pt")
    monkeypatch.setattr(config, "PRIVACY_PERSON_MODEL_URL", url)
    loads = []
    monkeypatch.setattr(detector, "load_model", lambda p: loads.append(p) or SimpleNamespace(names={0: "person"}))
    monkeypatch.setattr(detector, "detect_class_boxes", lambda *a: [])
    return loads


def test_person_model_is_downloaded_verified_and_loaded_before_the_first_elephant(person, tmp_path):
    blurrer = PersonBlurrer.from_config()
    blurrer.prepare().join(10)
    assert [Path(p).resolve() for p in person] == [(tmp_path / "models" / "yolo26n.pt").resolve()]
    assert blurrer.blur(np.zeros((8, 8, 3), np.uint8)) == 0 and len(person) == 1


def test_a_person_model_with_the_wrong_checksum_is_never_loaded(person, monkeypatch):
    monkeypatch.setattr(config, "PRIVACY_PERSON_MODEL_SHA256", "0" * 64)
    assert model_manager.person_model_path() is None
    assert person == [] and list(model_manager.cached_model_path().parent.iterdir()) == []


def test_the_frame_loop_never_waits_for_a_download(person, monkeypatch):
    asked = []
    monkeypatch.setattr(model_manager, "_download_release_model", lambda *a: asked.append(a))
    with pytest.raises(FileNotFoundError):
        PersonBlurrer.from_config().blur(np.zeros((8, 8, 3), np.uint8))
    assert asked == [] and person == []  # nor may Ultralytics fetch the file itself, unverified


def test_a_download_that_failed_is_tried_again_in_the_background(person, monkeypatch):
    good = config.PRIVACY_PERSON_MODEL_URL
    monkeypatch.setattr(config, "PRIVACY_PERSON_MODEL_URL", "http://127.0.0.1:9/offline.pt")
    monkeypatch.setattr(privacy, "LOAD_RETRY_SECONDS", 0.05)
    tries = []
    real = model_manager._download_release_model

    def flaky(*args):
        tries.append(1)
        if len(tries) == 2:
            monkeypatch.setattr(config, "PRIVACY_PERSON_MODEL_URL", good)  # the link is back for the third try
        return real(*args)

    monkeypatch.setattr(model_manager, "_download_release_model", flaky)
    PersonBlurrer.from_config().prepare().join(20)
    assert len(tries) == 3 and len(person) == 1


def test_health_check_reads_an_onnx_model_through_the_shared_loader(tmp_path, monkeypatch):
    model = tmp_path / "rfdetr.onnx"
    model.write_bytes(b"onnx")
    monkeypatch.setattr(config, "CUSTOM_MODEL_PATH", str(model))
    monkeypatch.setattr(detector, "load_model", lambda p: SimpleNamespace(names={0: "elephant"}))
    assert health_check.check_model_class() == "OK (elephant, class_id=0)"


def test_health_check_shows_whether_people_can_be_blurred(person, monkeypatch):
    assert health_check.check_person_model().startswith("DISABLED")
    monkeypatch.setattr(config, "PRIVACY_BLUR_PEOPLE", True)
    assert health_check.check_person_model().startswith("OK")
    monkeypatch.setattr(config, "PRIVACY_PERSON_MODEL", "models/other.pt")
    assert health_check.check_person_model().startswith("NOT FOUND")


def test_detect_command_finds_the_downloaded_model(served):
    from zogan.ai.predict_custom import resolve_model_weights

    assert resolve_model_weights().read_bytes() == served
