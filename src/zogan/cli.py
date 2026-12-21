"""The `zogan` command.

Each subcommand runs one of Zogan's tools exactly as `python -m <module>` would, with the
remaining arguments passed through, so `zogan run --help` shows that tool's own options.
"""

import runpy
import sys
from typing import Dict, List, Optional, Tuple

from zogan import __version__

# name -> (module, one-line help). Order is the order shown in `zogan --help`.
COMMANDS: Dict[str, Tuple[str, str]] = {
    "demo": ("zogan.commands.demo", "Try Zogan end to end on a sample: no camera needed, nothing is sent"),
    "run": ("zogan.commands.run_camera", "Run the live pipeline on a webcam, RTSP camera or video file"),
    "detect": ("zogan.commands.detect_image", "Detect elephants in one image"),
    "zones": ("zogan.commands.draw_zones", "Draw VILLAGE / BUFFER / FOREST zones on a camera image"),
    "health": ("zogan.commands.health_check", "Check Python, OpenCV, model, config and Telegram"),
    "bot": ("zogan.alerts.telegram_bot", "Run only the Telegram bot (or --test, --chats)"),
    "ntfy-setup": ("zogan.commands.setup_ntfy", "Create an ntfy topic for loud phone push alerts"),
    "history": ("zogan.alerts.history_cli", "Browse past alerts in logs/alerts.jsonl"),
    "review": ("zogan.alerts.review", "Review alerts and export false alarms as training data"),
    "simulate": ("zogan.ai.simulate_risk", "Run risk-engine scenarios without a camera"),
    "soak": ("zogan.commands.soak", "Hours-long run with the network unplugged: checks that no alert is lost"),
    "train": ("zogan.ai.train", "Train a detector on a built dataset"),
    "train-rfdetr": ("zogan.ai.train_rfdetr", "Train an Apache-2.0 RF-DETR detector and export it to ONNX"),
    "evaluate": ("zogan.ai.evaluate_slices", "Evaluate a model per domain (day, night IR, thermal)"),
    "promote": ("zogan.ai.promote", "Promote a candidate model only if it wins on every test slice"),
    "weather-benchmark": ("zogan.ai.weather_benchmark", "Measure detection under synthetic weather"),
    "compare": ("zogan.ai.compare_models", "Compare the baseline and custom model on an image"),
    "validate-dataset": ("zogan.ai.validate_dataset", "Check a YOLO dataset's structure and labels"),
    "extract-frames": ("zogan.ai.data.extract_frames", "Video to de-duplicated training frames"),
    "autolabel": ("zogan.ai.data.autolabel", "Pre-label frames to correct in CVAT or Label Studio"),
    "build-dataset": ("zogan.ai.data.build_dataset", "Build a dataset from a spec in datasets/specs/"),
}


def usage() -> str:
    width = max(len(name) for name in COMMANDS)
    lines = [
        f"zogan {__version__}: early warning for human–elephant conflict",
        "",
        "usage: zogan <command> [options]      (zogan <command> --help for its options)",
        "",
        "commands:",
    ]
    lines += [f"  {name.ljust(width)}  {text}" for name, (_, text) in COMMANDS.items()]
    return "\n".join(lines)


def main(argv: Optional[List[str]] = None) -> int:
    args = list(sys.argv[1:] if argv is None else argv)
    if not args or args[0] in ("-h", "--help", "help"):
        print(usage())
        return 0
    if args[0] in ("-V", "--version"):
        print(f"zogan {__version__}")
        return 0
    name, rest = args[0], args[1:]
    if name not in COMMANDS:
        print(f"zogan: unknown command '{name}'\n\n{usage()}", file=sys.stderr)
        return 2
    module, _ = COMMANDS[name]
    sys.argv = [f"zogan {name}", *rest]
    try:
        runpy.run_module(module, run_name="__main__", alter_sys=True)
    except SystemExit as exc:
        code = exc.code
        if code is None:
            return 0
        return code if isinstance(code, int) else 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
