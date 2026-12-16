"""Local alarm: a command on the device (relay, GPIO, smart plug, loudspeaker) that works with no internet."""

import sys
import time

import zogan.alerts.channels as channels
from zogan import config
from zogan.alerts.models import AlertEvent


def _event(kind="ALERT", level="CRITICAL"):
    return AlertEvent(event_id="z-1", alert_level=level, kind=kind, camera_id="cam-7", incident_id="inc-1")


def _script(tmp_path, body):
    script = tmp_path / "alarm.py"
    script.write_text(body, encoding="utf-8")
    return f'"{sys.executable}" "{script}"'


def test_unconfigured_local_alarm_is_skipped(monkeypatch):
    monkeypatch.setattr(config, "LOCAL_ALARM_COMMAND", "")
    assert not channels.CHANNELS["local"].is_configured()
    assert channels.send_local_alarm(_event())["status"] == "not_configured"


def test_alarm_command_runs_with_the_event_in_its_environment(tmp_path, monkeypatch):
    out = tmp_path / "out.txt"
    body = f"import os; open(r'{out}', 'w').write(os.environ['ZOGAN_KIND'] + ' ' + os.environ['ZOGAN_LEVEL'] + ' ' + os.environ['ZOGAN_CAMERA'])"
    monkeypatch.setattr(config, "LOCAL_ALARM_COMMAND", _script(tmp_path, body))
    assert channels.send_local_alarm(_event())["success"]
    assert out.read_text() == "ALERT CRITICAL cam-7"


def test_all_clear_runs_the_clear_command_or_nothing(tmp_path, monkeypatch):
    out = tmp_path / "out.txt"
    monkeypatch.setattr(config, "LOCAL_ALARM_COMMAND", _script(tmp_path, "raise SystemExit(9)"))
    monkeypatch.setattr(config, "LOCAL_ALARM_CLEAR_COMMAND", "")
    assert channels.send_local_alarm(_event("ALL_CLEAR", "LOW"))["status"] == "skipped"  # no clear command set

    clear = tmp_path / "clear.py"
    clear.write_text(f"open(r'{out}', 'w').write('off')", encoding="utf-8")
    monkeypatch.setattr(config, "LOCAL_ALARM_CLEAR_COMMAND", f'"{sys.executable}" "{clear}"')
    assert channels.send_local_alarm(_event("ALL_CLEAR", "LOW"))["success"]
    assert out.read_text() == "off"


def test_failed_alarm_is_permanent_so_a_siren_never_sounds_hours_late(tmp_path, monkeypatch):
    monkeypatch.setattr(
        config, "LOCAL_ALARM_COMMAND", _script(tmp_path, "import sys; sys.stderr.write('relay missing'); sys.exit(3)")
    )
    result = channels.send_local_alarm(_event())
    assert not result["success"] and result["permanent"]
    assert "exit 3" in result["error"] and "relay missing" in result["error"]

    monkeypatch.setattr(config, "LOCAL_ALARM_COMMAND", _script(tmp_path, "import time; time.sleep(5)"))
    started = time.monotonic()
    result = channels.send_local_alarm(_event(), timeout=0.5)
    assert not result["success"] and result["permanent"] and "timed out" in result["error"]
    assert time.monotonic() - started < 3  # a hung siren script never blocks alert delivery
