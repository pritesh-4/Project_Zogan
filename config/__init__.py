"""
=============================================================================
🐘 PROJECT ZOGAN — CONFIGURATION PACKAGE
=============================================================================

Central configuration package. Re-exports all settings and constants from
config.settings for convenient access across the application.

Usage:
    import config
    print(config.CONFIDENCE_THRESHOLD)

    from config import settings
    from config.settings import VILLAGE_RADIUS_METERS

Per-device overrides (config/device.yaml or $ZOGAN_DEVICE_CONFIG) are applied
to this package's attributes, so always read settings as `config.NAME`;
`config.settings.NAME` keeps the unmodified defaults.
=============================================================================
"""

from config.settings import *  # noqa: F401, F403
from config.device import apply_device_overrides

DEVICE_CONFIG_PATH = apply_device_overrides(globals())
