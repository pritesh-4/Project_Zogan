"""
=============================================================================
🐘 PROJECT ZOGAN — REAL-TIME DETECTION, TRACKING & RISK SYSTEM (CLI)
=============================================================================

Resolves the model and video source, then runs `ai.pipeline.Pipeline`.

Usage:
    zogan run                           # CAMERA_SOURCE, else webcam CAMERA_INDEX; needs IMAGE_ZONES (zogan zones)
    zogan run --source elephant.mp4     # Video file replay
    zogan run --headless                # No display window (edge devices)
    zogan run --pretrained              # Pretrained baseline
    zogan run --model path/to/model.pt  # Custom weights
    zogan run --simulate                # Demo: simulated elephant GPS instead of drawn zones
    zogan run --simulate --sim-lat 20.1205 --sim-lon 85.1205

Per-device settings: see config/device.example.yaml.

Controls:
    Press 'Q' or 'q' to exit safely.

⚠️ Risk needs zones drawn on the camera image (IMAGE_ZONES). Simulated elephant GPS is for demos only
   (--simulate) and is never used unless asked for. Risk scores are a rule-based index, not probabilities.
=============================================================================
"""

import argparse
import sys
from pathlib import Path


from zogan import config
from zogan.ai.detector import load_model
from zogan.ai.model_manager import check_model_pin, file_sha256, resolve_model_path
from zogan.ai.pipeline import (
    Pipeline,
    SimulatedElephantCoordinates,
    build_health_monitor,
    is_stream_url,
    redact_url,
    trigger_alert,
)
from zogan.ai.renderer import draw_alert_banner, draw_bounding_box, draw_hud
from zogan.ai.risk_engine import RISK_CRITICAL, RISK_HIGH, RISK_LOW, RISK_MEDIUM
from zogan.monitoring import SUBSYSTEM_DEGRADED, SUBSYSTEM_FAILED, SUBSYSTEM_READY

# Ensure UTF-8 output on Windows
if hasattr(sys.stdout, "reconfigure"):
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")
if hasattr(sys.stderr, "reconfigure"):
    sys.stderr.reconfigure(encoding="utf-8", errors="replace")

# =============================================================================
# 🔄 BACKWARD COMPATIBILITY EXPORTS (imported by tests as `scripts.run_camera`)
# =============================================================================
__all__ = [
    "main",
    "trigger_alert",
    "SimulatedElephantCoordinates",
    "draw_alert_banner",
    "draw_bounding_box",
    "draw_hud",
    "resolve_active_model",
]
MODEL_PATH = config.PRETRAINED_MODEL_PATH
CUSTOM_MODEL_PATH = config.CUSTOM_MODEL_PATH
FALLBACK_CUSTOM_PATH = config.FALLBACK_CUSTOM_PATH
PRETRAINED_MODEL_PATH = config.PRETRAINED_MODEL_PATH
USE_CUSTOM_MODEL = config.USE_CUSTOM_MODEL
TARGET_CLASS = config.TARGET_CLASS
CONFIDENCE_THRESHOLD = config.CONFIDENCE_THRESHOLD
REQUIRED_DETECTIONS = config.REQUIRED_DETECTIONS
ALERT_COOLDOWN_SECONDS = config.ALERT_COOLDOWN_SECONDS
ALERT_BANNER_DURATION_SECONDS = config.ALERT_BANNER_DURATION_SECONDS
CAMERA_INDEX = config.CAMERA_INDEX
MOVEMENT_THRESHOLD_PIXELS = config.MOVEMENT_THRESHOLD_PIXELS
TRACKER_CONFIG = config.TRACKER_CONFIG
COLOR_ALERT_RED = config.COLOR_ALERT_RED
COLOR_WARN_YELLOW = config.COLOR_WARN_YELLOW
COLOR_SAFE_GREEN = config.COLOR_SAFE_GREEN
COLOR_OTHER_OBJ = config.COLOR_OTHER_OBJ
COLOR_TEXT_WHITE = config.COLOR_TEXT_WHITE
COLOR_OVERLAY_BG = config.COLOR_OVERLAY_BG

resolve_active_model = resolve_model_path


def _print_error_box(*lines):
    print("\n" + "=" * 60)
    for line in lines:
        print(line)
    print("=" * 60 + "\n")


def main(
    use_custom=None,
    model_override=None,
    camera_idx=None,
    conf_thresh=None,
    source=None,
    movement_threshold=None,
    tracker_config=None,
    no_show=False,
    max_frames=None,
    sim_mode=None,
    sim_lat=None,
    sim_lon=None,
    min_alert_risk=None,
):
    """Resolves model and source, builds the Pipeline, and runs it. Returns True on clean exit."""
    camera_idx = config.CAMERA_INDEX if camera_idx is None else camera_idx
    conf_thresh = config.CONFIDENCE_THRESHOLD if conf_thresh is None else conf_thresh
    movement_threshold = config.MOVEMENT_THRESHOLD_PIXELS if movement_threshold is None else movement_threshold
    tracker_config = config.TRACKER_CONFIG if tracker_config is None else tracker_config
    sim_mode = config.DEFAULT_SIMULATION_MODE if sim_mode is None else sim_mode

    health = build_health_monitor()

    # 1. Resolve and load model
    use_custom_flag = config.USE_CUSTOM_MODEL if use_custom is None else use_custom
    model_path, model_label = resolve_model_path(use_custom_flag, model_override)
    if not model_path or not Path(model_path).exists():
        health.record_detector_status(SUBSYSTEM_FAILED, "Model file not found")
        _print_error_box(
            "ERROR: Model not found.",
            f"Expected: {config.CUSTOM_MODEL_PATH} or {config.FALLBACK_CUSTOM_PATH}",
            "Installed copy: connect to the internet once so the model can download.",
            "Or train one (zogan train), or use the general-purpose model: zogan run --pretrained",
        )
        return False

    try:
        model = load_model(model_path)
        pin_error = check_model_pin(model_path)
        if pin_error:
            # Keep running: an unverified detector still beats none in the field, but stay DEGRADED.
            health.record_detector_status(SUBSYSTEM_DEGRADED, pin_error)
            _print_error_box(
                "WARNING: active model is not the approved file.", pin_error, "Restore it or update the pin."
            )
        else:
            health.record_detector_status(SUBSYSTEM_READY)
        model_label = f"{model_label} @{file_sha256(model_path)[:12]}"
    except Exception as e:
        health.record_detector_status(SUBSYSTEM_FAILED, str(e))
        print(f"\nERROR: Failed to load model from '{model_path}': {e}")
        return False

    # 2. Verify target class exists
    target_class_id = next(
        (cid for cid, name in model.names.items() if name.lower() == config.TARGET_CLASS.lower()), None
    )
    if target_class_id is None:
        _print_error_box(
            f"ERROR: Model does not contain '{config.TARGET_CLASS}' class.",
            f"Model: {model_path}",
            f"Available: {model.names}",
        )
        return False

    # 3. Resolve input source
    input_source = source if source is not None else (config.CAMERA_SOURCE or camera_idx)
    if isinstance(input_source, str) and input_source.isdigit():
        input_source = int(input_source)
    is_file = isinstance(input_source, str) and not is_stream_url(input_source)
    if not config.IMAGE_ZONES and not sim_mode and not is_file:
        # Fail closed: a live camera without zones would confirm elephants but could never score risk or alert.
        _print_error_box(
            "ERROR: No zones are drawn for this camera, so Zogan cannot judge risk or send alerts.",
            "Draw them on the camera image:   zogan zones --source <camera>",
            "Demo with simulated elephant GPS instead (never for a real site):   zogan run --simulate",
        )
        return False
    if is_stream_url(input_source):
        source_desc = f"Network Stream: {redact_url(input_source)}"
    elif isinstance(input_source, str):
        if not Path(input_source).is_file():
            print(f"\nERROR: Video source file not found: {input_source!r}")
            return False
        source_desc = f"Video Replay: {input_source}"
    else:
        source_desc = f"Webcam Index: {input_source}"

    print("=" * 60)
    print("🐘 PROJECT ZOGAN — DETECTION, TRACKING & RISK SYSTEM")
    print(f"Source:               {source_desc}")
    print(f"Model:                {model_label}")
    print(f"Weights:              {model_path}")
    print(f"Target Class:         {config.TARGET_CLASS} (Class ID: {target_class_id})")
    print(f"Confidence Threshold: {round(conf_thresh * 100)}%")
    print(
        f"Tracker:              {'IoU tracker' if model_path.lower().endswith('.onnx') else f'ByteTrack ({tracker_config})'}"
    )
    print(
        f"Movement Threshold:   {movement_threshold} px or {config.MOVEMENT_THRESHOLD_BOX_FRACTION:.0%} of box height"
    )
    print(f"Motion Gate:          {'ON' if config.MOTION_GATE_ENABLED else 'OFF'}")
    if config.IMAGE_ZONES:
        print(f"Geofencing Mode:      IMAGE ZONES ({len(config.IMAGE_ZONES)} drawn on this camera's view)")
    else:
        print(
            f"Geofencing Mode:      {'SIMULATED ELEPHANT GPS (demo only)' if sim_mode else 'NONE: detection only, no risk or alerts'}"
        )
    if sim_mode and not config.IMAGE_ZONES:
        print(f"Sim Camera GPS:       ({config.CAMERA_LATITUDE:.6f}, {config.CAMERA_LONGITUDE:.6f})")
    print(f"Required Detections:  {config.REQUIRED_DETECTIONS} frames")
    print(f"Alert Cooldown:       {config.ALERT_COOLDOWN_SECONDS}s")
    print("=" * 60)

    pipeline = Pipeline(
        model,
        model_label,
        input_source,
        source_desc,
        conf_thresh=conf_thresh,
        movement_threshold=movement_threshold,
        tracker_config=tracker_config,
        show=not no_show,
        sim_mode=sim_mode,
        sim_lat=sim_lat,
        sim_lon=sim_lon,
        min_alert_risk=min_alert_risk,
        max_frames=max_frames,
        health_monitor=health,
        model_warning=pin_error,
    )
    return pipeline.run()


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description="Real-Time Elephant Detection, Tracking & Risk System")
    parser.add_argument(
        "--source",
        type=str,
        default=None,
        help="Video source: camera index (0), video file path, or stream URL (rtsp://...)",
    )
    parser.add_argument("--pretrained", action="store_true", help="Force using pretrained yolo26n.pt model")
    parser.add_argument("--model", type=str, default=None, help="Explicit custom weights path")
    parser.add_argument(
        "--camera", type=int, default=config.CAMERA_INDEX, help=f"Camera index (default: {config.CAMERA_INDEX})"
    )
    parser.add_argument(
        "--conf",
        type=float,
        default=config.CONFIDENCE_THRESHOLD,
        help=f"Confidence threshold (default: {config.CONFIDENCE_THRESHOLD})",
    )
    parser.add_argument(
        "--thresh-px",
        type=float,
        default=config.MOVEMENT_THRESHOLD_PIXELS,
        help=f"Movement pixel floor; the box-height share MOVEMENT_THRESHOLD_BOX_FRACTION applies above it (default: {config.MOVEMENT_THRESHOLD_PIXELS})",
    )
    parser.add_argument(
        "--tracker",
        type=str,
        default=config.TRACKER_CONFIG,
        help=f"Tracker configuration (default: {config.TRACKER_CONFIG})",
    )
    parser.add_argument(
        "--no-show", "--headless", dest="no_show", action="store_true", help="Run without a display window"
    )
    parser.add_argument(
        "--simulate", action="store_true", help="Demo only: score risk from simulated elephant GPS (no zones needed)"
    )
    parser.add_argument("--no-sim", action="store_true", help=argparse.SUPPRESS)  # old flag: simulation is now off
    parser.add_argument("--sim-lat", type=float, default=None, help="Simulated elephant latitude")
    parser.add_argument("--sim-lon", type=float, default=None, help="Simulated elephant longitude")
    parser.add_argument(
        "--min-risk",
        type=str,
        default=None,
        choices=[RISK_LOW, RISK_MEDIUM, RISK_HIGH, RISK_CRITICAL],
        help="Minimum risk level to trigger alerts",
    )
    parser.add_argument("--max-frames", type=int, default=None, help="Stop after N frames (testing/soak runs)")
    args = parser.parse_args()

    ok = main(
        use_custom=False if args.pretrained else None,
        model_override=args.model,
        camera_idx=args.camera,
        conf_thresh=args.conf,
        source=args.source,
        movement_threshold=args.thresh_px,
        tracker_config=args.tracker,
        no_show=args.no_show,
        max_frames=args.max_frames,
        sim_mode=True if args.simulate else (False if args.no_sim else None),
        sim_lat=args.sim_lat,
        sim_lon=args.sim_lon,
        min_alert_risk=args.min_risk,
    )
    sys.exit(0 if ok else 1)
