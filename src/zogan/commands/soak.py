"""
Soak test: run the real pipeline for hours with the network unplugged most of the time, then check that no alert
was lost, memory did not grow, and stored media stayed under their quotas.

    zogan soak --hours 24 [--outage-hours 4 --online-hours 1] [--out zogan-soak]

What runs: the elephant model, tracking, image zones, risk, incidents, event clips (with people blurred), the offline
delivery queue and its worker, exactly as `zogan run` does. The camera is generated: the bundled elephant photo walks
into a VILLAGE zone for `--elephant-minutes`, then the view stays empty for `--quiet-minutes` (long enough for an
ALL CLEAR), over and over, at 10 frames per second with sensor noise.

The "network" is a webhook receiver on this computer. Every alert route goes to it, so nothing leaves the machine.
It starts unplugged (connections refused) for `--outage-hours`, comes back for `--online-hours`, and so on; at the
end it is plugged in until the queue drains. Outages longer than ALERT_MAX_DELIVERY_AGE_SECONDS (6 h) lose alerts
by design, so keep `--outage-hours` below that.

Pass (exit 0) when:
  - the pipeline ran to the end without crashing,
  - every message the pipeline decided to send (alerts.jsonl records with a kind) reached the receiver,
  - resident memory grew by less than `--max-growth-mb` after the first half hour,
  - the clip folder stayed under EVENT_CLIP_MAX_DISK_MB.
The report goes to <out>/soak_report.json; docs/SOAK_TEST.md records runs.
"""

import argparse
import contextlib
import ctypes
import json
import os
import sys
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Dict, List, Optional, Tuple

import cv2
import numpy as np

from zogan import config
from zogan.commands.demo import VILLAGE_TOP, isolate, sample_photo

if hasattr(sys.stdout, "reconfigure"):
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")

FPS = 10.0
SIZE = (640, 480)


def rss_mb() -> Optional[float]:
    """Resident memory of this process in MB, or None where it cannot be read."""
    try:
        if sys.platform == "win32":

            class Counters(ctypes.Structure):
                _fields_ = [
                    ("cb", ctypes.c_ulong),
                    ("PageFaultCount", ctypes.c_ulong),
                    ("PeakWorkingSetSize", ctypes.c_size_t),
                    ("WorkingSetSize", ctypes.c_size_t),
                    ("QuotaPeakPagedPoolUsage", ctypes.c_size_t),
                    ("QuotaPagedPoolUsage", ctypes.c_size_t),
                    ("QuotaPeakNonPagedPoolUsage", ctypes.c_size_t),
                    ("QuotaNonPagedPoolUsage", ctypes.c_size_t),
                    ("PagefileUsage", ctypes.c_size_t),
                    ("PeakPagefileUsage", ctypes.c_size_t),
                ]

            kernel32 = ctypes.windll.kernel32  # type: ignore[attr-defined]
            kernel32.GetCurrentProcess.restype = ctypes.c_void_p  # a 64-bit handle, not the default int
            get_info = kernel32.K32GetProcessMemoryInfo
            get_info.argtypes = [ctypes.c_void_p, ctypes.POINTER(Counters), ctypes.c_ulong]
            c = Counters()
            c.cb = ctypes.sizeof(c)
            if get_info(kernel32.GetCurrentProcess(), ctypes.byref(c), c.cb):
                return c.WorkingSetSize / 2**20
            return None
        with open("/proc/self/status", encoding="ascii") as f:
            for line in f:
                if line.startswith("VmRSS:"):
                    return int(line.split()[1]) / 1024
    except (OSError, AttributeError, ValueError):
        pass
    return None


class SoakCamera:
    """A cv2.VideoCapture stand-in: elephant walks in, then an empty view, repeated, paced to FPS in real time."""

    def __init__(self, seconds: float, elephant_s: float, quiet_s: float, clock=time.monotonic):
        self.end = seconds
        self.elephant_s, self.cycle = elephant_s, elephant_s + quiet_s
        self.clock = clock
        self.start = clock()
        self.next_at = self.start
        self.frames = 0
        self._rng = np.random.default_rng(0)
        photo = sample_photo()
        self.small = cv2.resize(photo, (300, int(photo.shape[0] * 300 / photo.shape[1])))
        self.background = np.full((SIZE[1], SIZE[0], 3), (40, 70, 50), np.uint8)
        self._released = False

    def isOpened(self) -> bool:
        return not self._released

    def release(self) -> None:
        self._released = True

    def elapsed(self) -> float:
        return self.clock() - self.start

    def read(self) -> Tuple[bool, Optional[np.ndarray]]:
        wait = self.next_at - self.clock()
        if wait > 0:
            time.sleep(wait)
        self.next_at = max(self.next_at + 1 / FPS, self.clock())
        t = self.elapsed()
        if self._released or t >= self.end:
            return False, None
        frame = self.background.copy()
        phase = t % self.cycle
        if phase < self.elephant_s:  # walks down for the first half, then stands in the VILLAGE zone
            sh, sw = self.small.shape[:2]
            h, w = SIZE[1], SIZE[0]
            y = int(5 + (h - sh - 10) * min(1.0, phase / (self.elephant_s / 2)))
            frame[y : y + sh, (w - sw) // 2 : (w - sw) // 2 + sw] = self.small
        noise = self._rng.integers(-6, 7, frame.shape, dtype=np.int16)  # a frozen view would read as BLIND
        self.frames += 1
        return True, np.clip(frame.astype(np.int16) + noise, 0, 255).astype(np.uint8)


class Receiver:
    """The webhook end of the 'network'. plug()/unplug() open and close the port; posts are counted by event."""

    def __init__(self):
        probe = ThreadingHTTPServer(("127.0.0.1", 0), BaseHTTPRequestHandler)
        self.port = probe.server_address[1]
        probe.server_close()
        self.posts: List[dict] = []
        self._lock = threading.Lock()
        self._server: Optional[ThreadingHTTPServer] = None
        self.online_seconds = 0.0
        self._online_since: Optional[float] = None

    @property
    def plugged(self) -> bool:
        return self._server is not None

    @property
    def url(self) -> str:
        return f"http://127.0.0.1:{self.port}/alerts"

    def plug(self) -> None:
        if self._server is not None:
            return
        receiver = self

        class Handler(BaseHTTPRequestHandler):
            def do_POST(self):
                body = self.rfile.read(int(self.headers.get("Content-Length") or 0))
                with receiver._lock:
                    receiver.posts.append(json.loads(body or b"{}"))
                self.send_response(200)
                self.end_headers()

            def log_message(self, *args):  # quiet
                pass

        self._server = ThreadingHTTPServer(("127.0.0.1", self.port), Handler)
        threading.Thread(target=self._server.serve_forever, daemon=True, name="soak_receiver").start()
        self._online_since = time.monotonic()

    def unplug(self) -> None:
        if self._server is None:
            return
        self._server.shutdown()
        self._server.server_close()
        self._server = None
        if self._online_since is not None:
            self.online_seconds += time.monotonic() - self._online_since
            self._online_since = None

    def received(self) -> Dict[str, int]:
        with self._lock:
            counts: Dict[str, int] = {}
            for p in self.posts:
                counts[message_key(p)] = counts.get(message_key(p), 0) + 1
            return counts


def message_key(record: dict) -> str:
    return f"{record.get('event_id')}:{record.get('kind')}:{record.get('sequence') or 0}"


def folder_mb(path) -> float:
    p = Path(path)
    return sum(f.stat().st_size for f in p.rglob("*") if f.is_file()) / 2**20 if p.is_dir() else 0.0


def evaluate(
    alert_log: Path,
    received: Dict[str, int],
    rss: List[Tuple[float, float]],
    max_growth_mb: float,
    clip_mb: float,
    finished: bool,
) -> dict:
    """The pass/fail checks, from what the run left behind."""
    records = []
    if alert_log.is_file():
        records = [json.loads(line) for line in alert_log.read_text(encoding="utf-8").splitlines() if line.strip()]
    # One incident's ALERT, UPDATE, REMINDER and ALL CLEAR share its event_id: a message is (event_id, kind, sequence).
    sent = {message_key(r): r["kind"] for r in records if r.get("kind")}
    lost = sorted(k for k in sent if k not in received)
    warm = [m for t, m in rss if t >= 1800] or [m for _, m in rss]
    growth = (warm[-1] - warm[0]) if len(warm) > 1 else 0.0
    checks = {
        "pipeline_finished": finished,
        "no_lost_alerts": not lost,
        "memory_stable": growth < max_growth_mb,
        "clips_under_quota": clip_mb <= config.EVENT_CLIP_MAX_DISK_MB,
    }
    kinds: Dict[str, int] = {}
    for k in sent.values():
        kinds[k] = kinds.get(k, 0) + 1
    return {
        "passed": all(checks.values()),
        "checks": checks,
        "alert_decisions_logged": len(records),
        "messages_to_send": len(sent),
        "messages_by_kind": kinds,
        "messages_received": len(received),
        "duplicates": sum(n - 1 for n in received.values() if n > 1),
        "lost_messages": lost[:50],
        "rss_mb_start": round(warm[0], 1) if warm else None,
        "rss_mb_end": round(warm[-1], 1) if warm else None,
        "rss_mb_max": round(max(m for _, m in rss), 1) if rss else None,
        "rss_growth_mb": round(growth, 1),
        "clips_mb": round(clip_mb, 1),
    }


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description="Hours-long run with the network unplugged; checks no alert is lost.")
    parser.add_argument("--hours", type=float, default=24.0)
    parser.add_argument("--outage-hours", type=float, default=4.0, help="Unplugged time per cycle (keep below 6)")
    parser.add_argument("--online-hours", type=float, default=1.0, help="Plugged-in time per cycle")
    parser.add_argument("--elephant-minutes", type=float, default=2.0)
    parser.add_argument("--quiet-minutes", type=float, default=12.0, help="Empty view between visits (> ALL CLEAR)")
    parser.add_argument("--max-growth-mb", type=float, default=150.0, help="Allowed memory growth after warm-up")
    parser.add_argument("--drain-minutes", type=float, default=15.0, help="Plugged-in time after the run to drain")
    parser.add_argument("--model", type=str, default=None, help="Weights (default: the elephant model)")
    parser.add_argument("--out", type=Path, default=Path("zogan-soak"))
    args = parser.parse_args(argv)

    out: Path = args.out.resolve()
    out.mkdir(parents=True, exist_ok=True)
    isolate(out)  # demo's isolation: logs, clips and queue in `out`, bot off, image zones drawn
    receiver = Receiver()
    config.WEBHOOK_URL, config.WEBHOOK_FORMAT = receiver.url, "json"
    config.ALERT_ROUTES = {k: ["webhook"] for k in config.ALERT_ROUTES}
    config.SHADOW_MODE = False

    from zogan.ai.detector import load_model
    from zogan.ai.model_manager import resolve_model_path
    from zogan.ai.pipeline import Pipeline
    from zogan.alerts.dispatcher import get_alert_queue, process_delivery_queue

    model_path, label = (args.model, Path(args.model).stem) if args.model else resolve_model_path(use_custom=True)
    if not model_path or not Path(model_path).is_file():
        print("No model found; run `zogan demo` once while online.")
        return 2
    seconds = args.hours * 3600
    camera = SoakCamera(seconds, args.elephant_minutes * 60, args.quiet_minutes * 60)
    pipeline = Pipeline(
        load_model(model_path),
        label,
        "soak.mp4",  # a file-like source: the run ends when the generated camera does
        "generated soak camera",
        conf_thresh=config.CONFIDENCE_THRESHOLD,
        movement_threshold=config.MOVEMENT_THRESHOLD_PIXELS,
        tracker_config=config.TRACKER_CONFIG,
        show=False,
        camera_factory=lambda source: camera,
    )

    rss: List[Tuple[float, float]] = []
    phases: List[dict] = []
    stop = threading.Event()

    def scheduler():
        cycle = (args.outage_hours + args.online_hours) * 3600
        phases.append({"at_s": 0, "network": "unplugged"})
        while not stop.is_set():
            t = camera.elapsed()
            online = cycle <= 0 or (t % cycle) >= args.outage_hours * 3600
            if online != receiver.plugged:
                receiver.plug() if online else receiver.unplug()
                phases.append({"at_s": round(t), "network": "plugged" if online else "unplugged"})
            m = rss_mb()
            if m is not None:
                rss.append((t, m))
            stop.wait(30.0)

    threading.Thread(target=scheduler, daemon=True, name="soak_scheduler").start()
    print(f"Soak: {args.hours} h, network down {args.outage_hours} h / up {args.online_hours} h. Output: {out}")
    log = out / "run.log"
    started = time.time()
    with open(log, "w", encoding="utf-8") as f, contextlib.redirect_stdout(f), contextlib.redirect_stderr(f):
        try:
            finished = pipeline.run()
        except Exception as e:  # reported, not raised: the report says what happened
            print(f"Pipeline crashed: {type(e).__name__}: {e}")
            finished = False
    stop.set()

    receiver.plug()
    phases.append({"at_s": round(camera.elapsed()), "network": "plugged (drain)"})
    queue = get_alert_queue()
    deadline = time.monotonic() + args.drain_minutes * 60
    while queue.pending_count and time.monotonic() < deadline:
        process_delivery_queue(queue=queue)
        time.sleep(5.0)
    receiver.unplug()

    report = evaluate(
        Path(config.ALERT_LOG_FILE),
        receiver.received(),
        rss,
        args.max_growth_mb,
        folder_mb(config.EVENT_CLIP_DIR),
        finished,
    )
    report.update(
        hours=args.hours,
        wall_hours=round((time.time() - started) / 3600, 2),
        frames=camera.frames,
        mean_fps=round(camera.frames / max(camera.elapsed(), 1e-9), 2),
        network_online_hours=round(receiver.online_seconds / 3600, 2),
        queue_pending_at_end=queue.pending_count,
        phases=phases,
        model=label,
        platform=sys.platform,
        cpu_count=os.cpu_count(),
        village_top=VILLAGE_TOP,
    )
    (out / "soak_report.json").write_text(json.dumps(report, indent=2), encoding="utf-8")
    print(json.dumps({k: v for k, v in report.items() if k != "phases"}, indent=2))
    print(f"\nSOAK {'PASSED' if report['passed'] else 'FAILED'}  (report: {out / 'soak_report.json'})")
    return 0 if report["passed"] else 1


if __name__ == "__main__":
    sys.exit(main())
