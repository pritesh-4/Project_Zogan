"""
=============================================================================
🐘 PROJECT ZOGAN — CONFIGURATION PACKAGE
=============================================================================

Central configuration package. Re-exports all settings and constants from
config.settings for convenient access across the application.

Usage:
    from zogan import config
    print(config.CONFIDENCE_THRESHOLD)

Per-device overrides (config/device.yaml or $ZOGAN_DEVICE_CONFIG) are applied
to this package's attributes, so always read settings as `config.NAME` at call time.
`config.settings.NAME` and `from config.settings import NAME` give the
unmodified defaults and ignore the device file.
=============================================================================
"""

from zogan.config.settings import *  # noqa: F401, F403
from zogan.config.device import apply_device_overrides

DEVICE_CONFIG_PATH = apply_device_overrides(globals())
