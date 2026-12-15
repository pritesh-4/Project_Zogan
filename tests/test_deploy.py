"""Running unattended: systemd notifications/watchdog, and the one-command ntfy setup."""

import os
import socket
import sys
import tempfile

import pytest
import yaml

from zogan import config
from zogan.monitoring.test_doubles import FakeCamera
from zogan.monitoring.watchdog import SystemdNotifier
from tests.test_pipeline import FakeModel, alerts, make_pipeline  # noqa: F401  (alerts is a fixture)


def _notifier(**env):
    sent, now = [], [0.0]
    n = SystemdNotifier(env=env, clock=lambda: now[0], sender=sent.append)
    return n, sent, now


def test_no_systemd_means_no_op():
    n, sent, _ = _notifier()
    assert not n.enabled and n.ready() is False and n.ping() is False and n.stopping() is False
    assert sent == []


def test_watchdog_pings_at_half_the_interval():
    n, sent, now = _notifier(NOTIFY_SOCKET="/run/x", WATCHDOG_USEC="60000000")
    assert n.interval == 30.0
    n.ready("Watching cam")
    for t in (0, 10, 29.9, 30, 45, 60.5):
        now[0] = t
        n.ping()
    assert sent == ["READY=1\nSTATUS=Watching cam", "WATCHDOG=1", "WATCHDOG=1", "WATCHDOG=1"]


def test_notify_failure_never_raises():
    def broken(state):
        raise OSError("socket gone")

    n = SystemdNotifier(env={"NOTIFY_SOCKET": "/run/x"}, sender=broken)
    assert n.ready() is False


@pytest.mark.skipif(sys.platform == "win32" or not hasattr(socket, "AF_UNIX"), reason="Unix datagram sockets")
def test_real_datagram_reaches_the_socket():
    path = os.path.join(tempfile.mkdtemp(), "notify.sock")
    with socket.socket(socket.AF_UNIX, socket.SOCK_DGRAM) as server:
        server.bind(path)
        assert SystemdNotifier(env={"NOTIFY_SOCKET": path}).ready()
        assert server.recv(100) == b"READY=1"


def test_pipeline_reports_ready_pings_and_stopping(alerts):  # noqa: F811
    p = make_pipeline(FakeModel(), FakeCamera(fail_after_frames=3))
    sent = []
    p.watchdog = SystemdNotifier(env={"NOTIFY_SOCKET": "/run/x", "WATCHDOG_USEC": "2"}, sender=sent.append)
    assert p.run() is True
    assert sent[0].startswith("READY=1") and sent.count("WATCHDOG=1") >= 1 and sent[-1] == "STOPPING=1"


# ----------------------------------------------------------------------------- ntfy setup


@pytest.fixture
def device_file(tmp_path, monkeypatch):
    path = tmp_path / "device.yaml"
    path.write_text("DEVICE_ID: cam-9\n", encoding="utf-8")
    monkeypatch.setenv("ZOGAN_DEVICE_CONFIG", str(path))
    return path


def test_setup_ntfy_saves_a_secret_topic_keeps_other_settings_and_tests(device_file, monkeypatch):
    import zogan.commands.setup_ntfy as setup

    sent = []
    monkeypatch.setattr(setup, "send_ntfy", lambda e: sent.append(e) or {"success": True})
    assert setup.main([]) == 0
    saved = yaml.safe_load(device_file.read_text(encoding="utf-8"))
    topic = saved["NTFY_TOPIC"]
    assert saved["DEVICE_ID"] == "cam-9" and topic.startswith("zogan-") and len(topic) >= 20
    assert config.NTFY_TOPIC == topic and "TEST" in sent[0].message and sent[0].alert_level == "HIGH"

    assert setup.main(["--level", "CRITICAL"]) == 0  # second run reuses the saved topic
    assert yaml.safe_load(device_file.read_text(encoding="utf-8"))["NTFY_TOPIC"] == topic
    assert sent[1].alert_level == "CRITICAL"

    assert setup.main(["--new", "--no-test"]) == 0
    assert yaml.safe_load(device_file.read_text(encoding="utf-8"))["NTFY_TOPIC"] != topic


def test_setup_ntfy_rejects_a_guessable_topic(device_file, monkeypatch):
    import zogan.commands.setup_ntfy as setup

    assert setup.main(["--topic", "elephants", "--no-test"]) == 2
    assert "NTFY_TOPIC" not in device_file.read_text(encoding="utf-8")
