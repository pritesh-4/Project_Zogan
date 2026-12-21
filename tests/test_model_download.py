"""First-run download of the default model for installed copies (no models/ folder)."""

import hashlib
import threading
from pathlib import Path
from functools import partial
from http.server import HTTPServer, SimpleHTTPRequestHandler

import pytest

from zogan import config
from zogan.ai import model_manager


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
