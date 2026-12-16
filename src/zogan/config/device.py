"""
Per-device setting overrides.

Each edge device can ship a YAML file whose keys are setting names from
src/zogan/config/settings.py (case-insensitive). Values replace the defaults at import
time. The file is `config/device.yaml`, or the path in $ZOGAN_DEVICE_CONFIG.

Unknown keys and wrong types fail loudly at startup: a silently ignored typo
in a threshold on an unattended device is worse than a crash on boot.
"""

import os
from pathlib import Path
from typing import Any, Dict, Optional

import yaml

from zogan._paths import project_root

ENV_VAR = "ZOGAN_DEVICE_CONFIG"
DEFAULT_PATH = project_root() / "config" / "device.yaml"
PROTECTED_KEYS = {"PROJECT_ROOT"}


def _check_type(key: str, default: Any, value: Any) -> Any:
    if isinstance(default, bool):
        ok = isinstance(value, bool)
    elif isinstance(default, float):
        ok = isinstance(value, (int, float)) and not isinstance(value, bool)
        value = float(value) if ok else value
    elif isinstance(default, int):
        ok = isinstance(value, int) and not isinstance(value, bool)
    elif isinstance(default, (list, tuple)):
        ok = isinstance(value, (list, tuple))
        value = type(default)(value) if ok else value
    else:
        ok = isinstance(value, type(default))
    if not ok:
        raise ValueError(
            f"Device config: '{key}' must be {type(default).__name__}, got {type(value).__name__} ({value!r})"
        )
    return value


def resolve_device_config_path() -> Optional[Path]:
    """Returns the override file to use, or None if there is none."""
    env_path = os.environ.get(ENV_VAR)
    if env_path:
        path = Path(env_path)
        if not path.is_file():
            raise FileNotFoundError(f"{ENV_VAR} points to a missing file: {path}")
        return path
    return DEFAULT_PATH if DEFAULT_PATH.is_file() else None


def load_overrides(path: Path, defaults: Dict[str, Any]) -> Dict[str, Any]:
    """Reads and validates overrides from `path` against the `defaults` namespace."""
    data = yaml.safe_load(path.read_text(encoding="utf-8")) or {}
    if not isinstance(data, dict):
        raise ValueError(f"Device config {path} must be a mapping of SETTING_NAME: value")

    overrides = {}
    for raw_key, value in data.items():
        key = str(raw_key).upper()
        if key in PROTECTED_KEYS or key.startswith("_") or key not in defaults:
            raise ValueError(f"Device config {path}: unknown or protected setting '{raw_key}'")
        overrides[key] = _check_type(key, defaults[key], value)
        if isinstance(defaults[key], dict):  # ALERT_ROUTES: {CRITICAL: [...]} changes CRITICAL, keeps the rest
            overrides[key] = {**defaults[key], **overrides[key]}
    return overrides


def write_settings(path: Path, updates: Dict[str, Any]) -> None:
    """Sets `updates` in the YAML file at `path`, keeping its other settings (comments are not kept)."""
    data = yaml.safe_load(path.read_text(encoding="utf-8")) if path.is_file() else {}
    data = data or {}
    if not isinstance(data, dict):
        raise ValueError(f"{path} is not a mapping of SETTING_NAME: value")
    upper = {k.upper() for k in updates}
    data = {k: v for k, v in data.items() if str(k).upper() not in upper}
    data.update(updates)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(yaml.safe_dump(data, sort_keys=False, allow_unicode=True), encoding="utf-8")


def apply_device_overrides(namespace: Dict[str, Any]) -> Optional[Path]:
    """Applies overrides into `namespace` (the config package globals). Returns the file used."""
    path = resolve_device_config_path()
    if path is None:
        return None
    namespace.update(load_overrides(path, namespace))
    return path
