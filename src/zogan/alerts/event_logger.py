"""
=============================================================================
🐘 PROJECT ZOGAN — ALERT EVENT LOGGER (PHASE 6)
=============================================================================

This module provides persistent local logging of confirmed alert events
in JSON Lines (JSONL) format to:
  logs/alerts.jsonl

Safety & Reliability Requirements:
  - Automatically creates the logs/ directory if missing (safe against missing dirs).
  - Encodes each event as a single-line JSON string appended atomically.
  - Excludes non-existent/None attributes to prevent fabricated data.
  - Fail-safe exception handling so log failures never crash detection.
=============================================================================
"""

import json
import os
from pathlib import Path
from typing import Any, Dict, List, Optional, Union

from zogan import config
from zogan.alerts.models import AlertEvent

DEFAULT_LOG_FILE: str = "logs/alerts.jsonl"


def log_files(path: Union[str, Path]) -> List[Path]:
    """The log and its rotated backups that exist, oldest first (alerts.jsonl.N ... .1, alerts.jsonl)."""
    path = Path(path)
    backups = sorted(path.parent.glob(path.name + ".*"), key=lambda p: p.suffix[1:].zfill(6), reverse=True)
    files = [p for p in backups if p.suffix[1:].isdigit()] + [path]
    return [p for p in files if p.is_file()]


class AlertEventLogger:
    """
    Manages local persistent recording of alert events in JSON Lines format.
    """

    def __init__(self, log_file: Optional[Union[str, Path]] = None):
        # Read at call time so per-device ALERT_LOG_FILE overrides apply.
        self.log_file = Path(log_file or config.ALERT_LOG_FILE)

    def _ensure_directory(self) -> None:
        """
        Safely creates the destination log directory if it does not exist.
        """
        try:
            self.log_file.parent.mkdir(parents=True, exist_ok=True)
        except OSError as e:
            print(f"[EVENT LOGGER WARNING] Could not create directory '{self.log_file.parent}': {e}")

    def _rotate(self) -> None:
        """At ALERT_LOG_MAX_BYTES: alerts.jsonl -> .1 -> .2 ...; the backup past ALERT_LOG_BACKUPS is overwritten."""
        limit = config.ALERT_LOG_MAX_BYTES
        try:
            if limit <= 0 or not self.log_file.is_file() or self.log_file.stat().st_size < limit:
                return
            for i in range(max(config.ALERT_LOG_BACKUPS, 1), 0, -1):
                src = self.log_file if i == 1 else Path(f"{self.log_file}.{i - 1}")
                if src.is_file():
                    os.replace(src, f"{self.log_file}.{i}")
        except OSError as e:  # e.g. Windows while a reader has it open: log to the big file, retry next time
            print(f"[EVENT LOGGER WARNING] Could not rotate '{self.log_file}': {e}")

    def log(self, event: Union[AlertEvent, Dict[str, Any]]) -> Dict[str, Any]:
        """
        Appends a confirmed alert event to the JSONL log file.

        Inputs:
          event: AlertEvent object or equivalent dictionary

        Returns:
          Dictionary representing the serialized event data that was logged.
        """
        self._ensure_directory()

        if isinstance(event, AlertEvent):
            event_dict = event.to_dict(exclude_none=True)
        elif isinstance(event, dict):
            event_dict = {k: v for k, v in event.items() if v is not None}
        else:
            raise TypeError(f"Expected AlertEvent or dict, received: {type(event)}")

        line = json.dumps(event_dict, ensure_ascii=False)

        self._rotate()
        with open(self.log_file, "a", encoding="utf-8") as f:
            f.write(line + "\n")
            f.flush()
            os.fsync(f.fileno())  # the local record must survive a power cut right after the alert

        return event_dict


def log_alert(
    event: Union[AlertEvent, Dict[str, Any]],
    log_file: Optional[Union[str, Path]] = None,
) -> Dict[str, Any]:
    """
    Convenience function to log an alert event using AlertEventLogger.
    """
    logger = AlertEventLogger(log_file=log_file)
    return logger.log(event)
