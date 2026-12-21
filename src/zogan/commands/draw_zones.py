"""
Draw image-space risk zones on one frame from a camera, video or image, and
save them as IMAGE_ZONES in the per-device config.

    zogan zones --source 0                      # live camera
    zogan zones --source site.mp4 --frame 300   # a video frame
    zogan zones --source snapshot.jpg --out config/device.yaml

Controls (in the window):
    left click   add a point to the current zone
    v / b / f    current zone type: VILLAGE (protected) / BUFFER (warning) / FOREST (monitoring)
    Enter        close the current zone (needs 3+ points); the terminal then asks for a local name
                 ("school path") that alerts will show; Enter there keeps the automatic name
    u            undo the last point          d   delete the last closed zone
    s            save and quit                q   quit without saving

Draw the zones where elephants would stand: the pipeline uses the bottom-centre
of each elephant's box. Saving rewrites the YAML file, so comments in it are lost.
"""

from typing import Any, Dict
import argparse
import sys
from pathlib import Path

import cv2


from zogan import config
from zogan.ai.image_zones import load_image_zones
from zogan.config.device import DEFAULT_PATH, write_settings
from zogan.ai.renderer import ZONE_COLORS, draw_zones

TYPE_KEYS = {ord("v"): "VILLAGE", ord("b"): "BUFFER", ord("f"): "FOREST"}


def to_entry(points_px, zone_type: str, index: int, width: int, height: int) -> dict:
    """Pixel clicks → one IMAGE_ZONES entry in normalized coordinates."""
    polygon = [
        [round(min(max(x / width, 0.0), 1.0), 4), round(min(max(y / height, 0.0), 1.0), 4)] for x, y in points_px
    ]
    return {"name": f"{zone_type.lower()}_{index}", "type": zone_type, "polygon": polygon}


def save_zones(path: Path, entries: list, frame=None) -> None:
    """
    Validates the zones, then writes them into `path` as IMAGE_ZONES, keeping the file's other settings.
    With `frame`, also saves it next to `path` as the camera's reference view (VISIBILITY_REFERENCE_IMAGE):
    the visibility monitor compares live frames against it and reports MOVED when the zones no longer line up.
    """
    load_image_zones(entries)  # raises on anything the pipeline would reject
    updates: Dict[str, Any] = {"IMAGE_ZONES": entries}
    if frame is not None:
        ref = Path(path).parent / f"reference_{config.DEVICE_ID}.jpg"
        ref.parent.mkdir(parents=True, exist_ok=True)
        if cv2.imwrite(str(ref), frame):
            updates["VISIBILITY_REFERENCE_IMAGE"] = ref.as_posix()
    write_settings(path, updates)


def grab_frame(source, frame_index: int):
    if isinstance(source, str) and Path(source).suffix.lower() in {".jpg", ".jpeg", ".png", ".bmp"}:
        return cv2.imread(source)
    cap = cv2.VideoCapture(int(source) if str(source).isdigit() else source)
    if frame_index:
        cap.set(cv2.CAP_PROP_POS_FRAMES, frame_index)
    ok, frame = cap.read()
    cap.release()
    return frame if ok else None


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description="Draw image-space risk zones for one camera.")
    parser.add_argument("--source", default=str(config.CAMERA_INDEX), help="Camera index, video file/URL or image")
    parser.add_argument("--frame", type=int, default=0, help="Frame number to use from a video")
    parser.add_argument("--out", type=Path, default=DEFAULT_PATH, help="Device config to write")
    args = parser.parse_args(argv)

    frame = grab_frame(args.source, args.frame)
    if frame is None:
        print(f"ERROR: could not read a frame from {args.source!r}")
        return 1
    h, w = frame.shape[:2]
    entries = list(config.IMAGE_ZONES)  # start from the zones already configured
    current, zone_type = [], "VILLAGE"
    window = "Zogan zones: click points, v/b/f type, Enter close, s save, q quit"
    cv2.namedWindow(window)
    cv2.setMouseCallback(window, lambda ev, x, y, *_: current.append((x, y)) if ev == cv2.EVENT_LBUTTONDOWN else None)

    while True:
        view = frame.copy()
        draw_zones(view, load_image_zones(entries))
        color = ZONE_COLORS[zone_type]
        for p, q in zip(current, current[1:]):
            cv2.line(view, p, q, color, 2)
        for p in current:
            cv2.circle(view, p, 4, color, -1)
        cv2.putText(
            view, f"type: {zone_type}  points: {len(current)}  zones: {len(entries)}", (10, 25), 0, 0.7, color, 2
        )
        cv2.imshow(window, view)
        key = cv2.waitKey(30) & 0xFF
        if key in TYPE_KEYS:
            zone_type = TYPE_KEYS[key]
        elif key == 13 and len(current) >= 3:  # Enter
            entry = to_entry(current, zone_type, len(entries), w, h)
            # The window freezes while the terminal waits; that is fine for a one-off setup tool.
            name = input(f"Name for this {zone_type} zone as people say it (e.g. school path), Enter to skip: ").strip()
            entry["name"] = name or entry["name"]
            entries.append(entry)
            current.clear()
        elif key == ord("u") and current:
            current.pop()
        elif key == ord("d") and entries:
            entries.pop()
        elif key == ord("s"):
            save_zones(args.out, entries, frame)  # the clean frame, not the one with zones drawn on
            print(f"Saved {len(entries)} zone(s) to {args.out}")
            break
        elif key == ord("q"):
            print("Quit without saving.")
            break
    cv2.destroyAllWindows()
    return 0


if __name__ == "__main__":
    sys.exit(main())
