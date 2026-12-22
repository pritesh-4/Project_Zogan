"""
Try Zogan end to end on this computer, with no camera, no Telegram and nothing sent anywhere.

    zogan demo [--out zogan-demo]

1. Requirements: Python, OpenCV, PyTorch, Ultralytics.
2. Model: the elephant model (downloaded once on an installed copy, checked against its SHA-256).
3. Detection: finds the elephant in a bundled photo (African Wildlife dataset, CC BY 4.0).
4. Full pipeline: a short generated clip of that elephant walking into a VILLAGE zone drawn on the image goes
   through `zogan run` (detection, tracking, zones, risk, event clip). Alerts are only written to the output
   folder, never sent.

Exit code 0 when every step passes. Output (annotated photo, clip, alert log, run log) goes to --out.
"""

import argparse
import contextlib
import json
import sys
from importlib import resources
from pathlib import Path
from typing import Callable, List, Tuple

import cv2
import numpy as np

from zogan import config

if hasattr(sys.stdout, "reconfigure"):
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")

VILLAGE_TOP = 0.7  # the bottom 30 % of the demo frame is the village
FRAMES = 60


def sample_photo() -> np.ndarray:
    data = resources.files("zogan").joinpath("assets/elephant.jpg").read_bytes()
    photo = cv2.imdecode(np.frombuffer(data, np.uint8), cv2.IMREAD_COLOR)
    if photo is None:
        raise OSError("the bundled sample photo is unreadable; reinstall Zogan")
    return photo


def make_clip(photo: np.ndarray, path: Path, size: Tuple[int, int] = (640, 480)) -> None:
    """The photo sliding down the frame, so the elephant's feet end inside the VILLAGE zone."""
    w, h = size
    scale = 300 / photo.shape[1]
    small = cv2.resize(photo, (300, int(photo.shape[0] * scale)))
    sh, sw = small.shape[:2]
    writer = cv2.VideoWriter(str(path), cv2.VideoWriter.fourcc(*"mp4v"), 10, (w, h))
    for i in range(FRAMES):
        frame = np.full((h, w, 3), (40, 70, 50), np.uint8)
        y = int(5 + (h - sh - 10) * i / (FRAMES - 1))
        frame[y : y + sh, (w - sw) // 2 : (w - sw) // 2 + sw] = small
        writer.write(frame)
    writer.release()


def isolate(out: Path) -> None:
    """Everything the demo writes stays in `out`, and no alert leaves the computer."""
    config.ALERT_LOG_FILE = str(out / "alerts.jsonl")
    config.ALERT_QUEUE_FILE = str(out / "delivery_queue.jsonl")
    config.ALERT_ACK_FILE = str(out / "acks.jsonl")
    config.INCIDENT_STATE_FILE = str(out / "incident_state.json")
    config.CAP_REFERENCES_FILE = str(out / "cap_references.json")
    config.EVENT_CLIP_DIR = str(out / "clips")
    config.UNCERTAIN_FRAME_DIR = str(out / "uncertain")
    config.TELEGRAM_BOT_ENABLED = False
    config.MOTION_GATE_ENABLED = False
    levels = ["LOW", "MEDIUM", "HIGH", "CRITICAL", *config.ALERT_ROUTES]
    config.ALERT_ROUTES = {k: [] for k in levels}  # logged locally only: no Telegram, SMS, siren or webhook
    config.IMAGE_ZONES = [
        {"type": "VILLAGE", "polygon": [[0, VILLAGE_TOP], [1, VILLAGE_TOP], [1, 1], [0, 1]]},
        {"type": "BUFFER", "polygon": [[0, 0.45], [1, 0.45], [1, VILLAGE_TOP], [0, VILLAGE_TOP]]},
    ]


def step(n: int, title: str, check: Callable[[], Tuple[bool, str]]) -> bool:
    print(f"\n[{n}/4] {title}")
    try:
        ok, detail = check()
    except Exception as e:  # a demo reports, it does not crash
        ok, detail = False, f"{type(e).__name__}: {e}"
    print(f"      {'PASS' if ok else 'FAIL'}  {detail}")
    return ok


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description="Try Zogan end to end with a sample photo; nothing is sent.")
    parser.add_argument("--out", type=Path, default=Path("zogan-demo"), help="Output folder (default: zogan-demo)")
    args = parser.parse_args(argv)
    out: Path = args.out.resolve()
    out.mkdir(parents=True, exist_ok=True)
    isolate(out)
    print("Zogan demo: no camera, no Telegram, nothing leaves this computer.")
    print(f"Output: {out}")
    state: dict = {}

    def requirements():
        from zogan.commands.health_check import check_opencv, check_torch, check_ultralytics

        problems: List[str] = []
        if sys.version_info < (3, 10):
            problems.append(f"Python 3.10 or newer needed (this is {sys.version.split()[0]})")
        results = {"OpenCV": check_opencv(), "PyTorch": check_torch(), "Ultralytics": check_ultralytics()}
        problems += [f"{k}: {v}" for k, v in results.items() if not v.startswith("OK")]
        summary = ", ".join(f"{k} {v[4:-1]}" for k, v in results.items() if v.startswith("OK"))
        return not problems, "; ".join(problems) or f"Python {sys.version.split()[0]}, {summary}"

    def model():
        from zogan.ai.model_manager import person_model_path, resolve_model_path

        path, label = resolve_model_path(use_custom=True)
        if not path or not Path(path).is_file():
            return False, "no model: connect to the internet once so it can download, then run zogan demo again"
        state["model"] = path
        person_model_path()  # so the demo's clip is kept: without it people could not be blurred
        return True, f"{label}: {path}"

    def detection():
        from zogan.ai.weather_benchmark import detector_predict

        photo = sample_photo()
        boxes = detector_predict(state["model"])(photo)
        for conf, (x1, y1, x2, y2) in boxes:
            cv2.rectangle(photo, (x1, y1), (x2, y2), (0, 0, 255), 2)
            cv2.putText(photo, f"elephant {conf:.0%}", (x1, max(15, y1 - 5)), 0, 0.6, (0, 0, 255), 2)
        cv2.imwrite(str(out / "detected.jpg"), photo)
        if not boxes:
            return False, f"no elephant found at the {config.CONFIDENCE_THRESHOLD:.0%} threshold"
        best = max(c for c, _ in boxes)
        return True, f"{len(boxes)} elephant(s), best confidence {best:.0%} -> {out / 'detected.jpg'}"

    def pipeline():
        from zogan.commands import run_camera

        clip = out / "demo_clip.mp4"
        make_clip(sample_photo(), clip)
        log = out / "run.log"
        with open(log, "w", encoding="utf-8") as f, contextlib.redirect_stdout(f), contextlib.redirect_stderr(f):
            finished = run_camera.main(source=str(clip), no_show=True, model_override=state["model"])
        alerts = []
        if Path(config.ALERT_LOG_FILE).is_file():
            text = Path(config.ALERT_LOG_FILE).read_text(encoding="utf-8")
            alerts = [json.loads(line) for line in text.splitlines() if line.strip()]
        levels = [a.get("alert_level") or a.get("risk_info", {}).get("risk_level") for a in alerts]
        if not finished or not alerts:
            return False, f"the elephant reached the village but no alert was raised; see {log}"
        return True, f"elephant tracked into the VILLAGE zone, alerts logged: {' -> '.join(map(str, levels))}"

    checks = [("Requirements", requirements), ("Elephant model", model), ("Detection on a sample photo", detection)]
    checks.append(("Full pipeline: tracking, zones, risk, alerts", pipeline))
    passed = True
    for n, (title, check) in enumerate(checks, start=1):
        if not step(n, title, check):
            passed = False
            break

    print()
    if passed:
        print("All 4 steps passed. Zogan works on this computer.")
        print("Next: draw the zones for your camera with `zogan zones --source <camera>`, then `zogan run`.")
        print("Alerts to your phone: https://github.com/pritesh-4/Project_Zogan/blob/main/docs/TELEGRAM_BOT.md")
        return 0
    print("The demo stopped at the failed step above. `zogan health` shows more.")
    return 1


if __name__ == "__main__":
    sys.exit(main())
