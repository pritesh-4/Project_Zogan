"""
systemd service notifications (sd_notify), standard library only.

Under a unit with Type=notify and WatchdogSec=, systemd passes NOTIFY_SOCKET and WATCHDOG_USEC. The pipeline
says READY=1 once the camera is open, then WATCHDOG=1 from the frame loop at half the watchdog interval. If
the loop freezes (a camera read that never returns, a deadlock), the pings stop and systemd restarts the
service. Without systemd (Windows, a terminal, tests) every call is a no-op. Never raises.
"""

import os
import socket
import time
from typing import Callable, Mapping, Optional


class SystemdNotifier:
    def __init__(self, env: Mapping[str, str] = os.environ, clock: Callable[[], float] = time.monotonic, sender=None):
        self.address = env.get("NOTIFY_SOCKET") or None
        usec = env.get("WATCHDOG_USEC")
        self.interval: Optional[float] = int(usec) / 2e6 if usec and usec.isdigit() and int(usec) > 0 else None
        self.clock = clock
        self._send = sender or self._send_datagram
        self._last_ping: Optional[float] = None

    @property
    def enabled(self) -> bool:
        return self.address is not None

    def notify(self, state: str) -> bool:
        if not self.enabled:
            return False
        try:
            self._send(state)
            return True
        except Exception as e:  # a notification problem must never stop detection
            print(f"[WATCHDOG] systemd notify failed: {e}")
            return False

    def ready(self, status: str = "") -> bool:
        return self.notify("READY=1" + (f"\nSTATUS={status}" if status else ""))

    def ping(self, status: str = "") -> bool:
        """Call every frame; sends WATCHDOG=1 at most every interval."""
        if self.interval is None or not self.enabled:
            return False
        now = self.clock()
        if self._last_ping is not None and now - self._last_ping < self.interval:
            return False
        self._last_ping = now
        return self.notify("WATCHDOG=1" + (f"\nSTATUS={status}" if status else ""))

    def stopping(self) -> bool:
        return self.notify("STOPPING=1")

    def _send_datagram(self, state: str) -> None:
        addr = self.address
        assert addr is not None  # only sent when enabled
        if addr.startswith("@"):  # abstract namespace socket
            addr = "\0" + addr[1:]
        with socket.socket(socket.AF_UNIX, socket.SOCK_DGRAM) as sock:
            sock.connect(addr)
            sock.sendall(state.encode())
