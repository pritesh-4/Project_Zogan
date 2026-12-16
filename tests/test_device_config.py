"""Tests for per-device setting overrides (src/zogan/config/device.py)."""

import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from zogan.config import device

DEFAULTS = {
    "CONFIDENCE_THRESHOLD": 0.7,
    "REQUIRED_DETECTIONS": 5,
    "HERD_ENABLED": True,
    "ALERT_ON_LEVELS": ["HIGH"],
    "TARGET_CLASS": "elephant",
    "PROJECT_ROOT": Path("."),
}


def _write(tmp_path, text):
    path = tmp_path / "device.yaml"
    path.write_text(text, encoding="utf-8")
    return path


def test_valid_overrides_are_typed_and_case_insensitive(tmp_path):
    path = _write(tmp_path, "confidence_threshold: 1\nREQUIRED_DETECTIONS: 8\nalert_on_levels: [CRITICAL]\n")
    out = device.load_overrides(path, DEFAULTS)
    assert out == {"CONFIDENCE_THRESHOLD": 1.0, "REQUIRED_DETECTIONS": 8, "ALERT_ON_LEVELS": ["CRITICAL"]}
    assert isinstance(out["CONFIDENCE_THRESHOLD"], float)


def test_empty_file_means_no_overrides(tmp_path):
    assert device.load_overrides(_write(tmp_path, ""), DEFAULTS) == {}


@pytest.mark.parametrize(
    "text",
    [
        "CONFIDENCE_TRESHOLD: 0.5\n",  # typo
        "PROJECT_ROOT: /tmp\n",  # protected
        "REQUIRED_DETECTIONS: 5.5\n",  # float for int
        "REQUIRED_DETECTIONS: true\n",  # bool for int
        "HERD_ENABLED: 1\n",  # int for bool
        "CONFIDENCE_THRESHOLD: high\n",  # str for float
        "- not a mapping\n",
    ],
)
def test_bad_overrides_fail_loudly(tmp_path, text):
    with pytest.raises(ValueError):
        device.load_overrides(_write(tmp_path, text), DEFAULTS)


def test_env_var_selects_file_and_missing_file_errors(tmp_path, monkeypatch):
    path = _write(tmp_path, "REQUIRED_DETECTIONS: 9\n")
    monkeypatch.setenv(device.ENV_VAR, str(path))
    ns = dict(DEFAULTS)
    assert device.apply_device_overrides(ns) == path
    assert ns["REQUIRED_DETECTIONS"] == 9

    monkeypatch.setenv(device.ENV_VAR, str(tmp_path / "missing.yaml"))
    with pytest.raises(FileNotFoundError):
        device.apply_device_overrides(dict(DEFAULTS))


def test_no_file_leaves_defaults_untouched(tmp_path, monkeypatch):
    monkeypatch.delenv(device.ENV_VAR, raising=False)
    monkeypatch.setattr(device, "DEFAULT_PATH", tmp_path / "absent.yaml")
    ns = dict(DEFAULTS)
    assert device.apply_device_overrides(ns) is None
    assert ns == DEFAULTS


def test_partial_alert_routes_keep_the_other_defaults(tmp_path):
    defaults = {"ALERT_ROUTES": {"CRITICAL": ["telegram", "sms"], "HIGH": ["telegram", "local"]}}
    path = _write(tmp_path, "ALERT_ROUTES:\n  CRITICAL: [telegram, siren]\n")
    assert device.load_overrides(path, defaults)["ALERT_ROUTES"] == {
        "CRITICAL": ["telegram", "siren"],
        "HIGH": ["telegram", "local"],  # not silently dropped to Telegram only
    }
