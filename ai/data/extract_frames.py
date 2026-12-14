"""
Extract training frames from videos.

Samples frames at a fixed rate, drops near-duplicates (a perceptual hash
compared with the last kept frame, so a static scene yields one frame), and
writes a manifest so every frame stays tied to its source video. Datasets are
later split by that video (`group`), never by frame.

Usage:
    python ai/data/extract_frames.py VIDEO_OR_DIR [...] --out frames/ --fps 1
    python ai/data/extract_frames.py clips/ --out frames/ --domain thermal --source drone
"""

import argparse
import csv
import hashlib
import sys
from pathlib import Path
from typing import Iterable, List, Optional

import cv2
import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parent.parent.parent))

from ai.data.taxonomy import DOMAINS

VIDEO_EXTS = {".mp4", ".avi", ".mov", ".mkv", ".m4v", ".mpg", ".mpeg", ".wmv"}
MANIFEST_FIELDS = ["file", "group", "source_video", "frame_idx", "timestamp_s", "domain", "source"]


def dhash(frame: np.ndarray, size: int = 8) -> int:
    """64-bit difference hash: robust to compression noise and small lighting changes."""
    gray = cv2.cvtColor(frame, cv2.COLOR_BGR2GRAY) if frame.ndim == 3 else frame
    small = cv2.resize(gray, (size + 1, size), interpolation=cv2.INTER_AREA)
    bits = (small[:, 1:] > small[:, :-1]).flatten()
    return int(sum(1 << i for i, b in enumerate(bits) if b))


def hamming(a: int, b: int) -> int:
    return bin(a ^ b).count("1")


def guess_domain(frame: np.ndarray) -> str:
    """Day colour footage vs. night IR, from colour saturation."""
    # shortcut: IR footage is near-grayscale, so low saturation → night_ir. Thermal palettes are
    # colourful and would read as "day": pass --domain thermal for thermal clips.
    if frame.ndim == 2:
        return "night_ir"
    saturation = cv2.cvtColor(frame, cv2.COLOR_BGR2HSV)[:, :, 1].mean()
    return "night_ir" if saturation < 12 else "day"


def group_id(video: Path) -> str:
    """Stable ID for a video on any machine: name plus a hash of its size and first, middle and last 1 MB."""
    chunk = 1 << 20
    size = video.stat().st_size
    sha = hashlib.sha1(str(size).encode("utf-8"))
    with open(video, "rb") as f:  # sampling, not hashing GBs: different recordings differ in content somewhere
        for offset in (0, max(0, size // 2 - chunk // 2), max(0, size - chunk)):
            f.seek(offset)
            sha.update(f.read(chunk))
    digest = sha.hexdigest()[:8]
    return f"{video.stem}-{digest}"


def find_videos(inputs: Iterable[Path]) -> List[Path]:
    videos = []
    for p in inputs:
        if p.is_dir():
            videos.extend(sorted(f for f in p.rglob("*") if f.suffix.lower() in VIDEO_EXTS))
        elif p.is_file():
            videos.append(p)
        else:
            raise FileNotFoundError(p)
    return videos


def extract_video(
    video: Path,
    out_dir: Path,
    fps: float = 1.0,
    dedupe_threshold: int = 6,
    domain: str = "auto",
    source: str = "unknown",
    max_frames: Optional[int] = None,
) -> List[dict]:
    """Writes sampled, de-duplicated frames of one video to out_dir/images. Returns manifest rows."""
    cap = cv2.VideoCapture(str(video))
    if not cap.isOpened():
        raise IOError(f"Cannot open video: {video}")
    native_fps = cap.get(cv2.CAP_PROP_FPS) or 30.0
    step = max(1, round(native_fps / fps))
    gid = group_id(video)
    images_dir = out_dir / "images"
    images_dir.mkdir(parents=True, exist_ok=True)

    rows, last_hash, idx = [], None, -1
    try:
        while True:
            ok, frame = cap.read()
            if not ok:
                break
            idx += 1
            if idx % step:
                continue
            h = dhash(frame)
            if dedupe_threshold > 0 and last_hash is not None and hamming(h, last_hash) <= dedupe_threshold:
                continue
            last_hash = h
            name = f"{gid}_f{idx:07d}.jpg"
            if not cv2.imwrite(str(images_dir / name), frame):
                raise IOError(f"Failed to write {images_dir / name}")
            rows.append(
                {
                    "file": f"images/{name}",
                    "group": gid,
                    "source_video": str(video),
                    "frame_idx": idx,
                    "timestamp_s": round(idx / native_fps, 3),
                    "domain": guess_domain(frame) if domain == "auto" else domain,
                    "source": source,
                }
            )
            if max_frames and len(rows) >= max_frames:
                break
    finally:
        cap.release()
    return rows


def append_manifest(out_dir: Path, rows: List[dict]) -> Path:
    path = out_dir / "manifest.csv"
    new = not path.exists()
    with open(path, "a", newline="", encoding="utf-8") as f:
        writer = csv.DictWriter(f, fieldnames=MANIFEST_FIELDS)
        if new:
            writer.writeheader()
        writer.writerows(rows)
    return path


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description="Extract de-duplicated training frames from videos.")
    parser.add_argument("inputs", nargs="+", type=Path, help="Video files and/or folders (searched recursively)")
    parser.add_argument("--out", type=Path, required=True, help="Output folder (images/ + manifest.csv)")
    parser.add_argument("--fps", type=float, default=1.0, help="Frames sampled per second of video (default 1)")
    parser.add_argument(
        "--dedupe", type=int, default=6, help="Max hash distance treated as duplicate; 0 keeps all (default 6)"
    )
    parser.add_argument("--domain", choices=["auto", *DOMAINS], default="auto", help="Footage domain (default auto)")
    parser.add_argument("--source", default="unknown", help="Footage source tag, e.g. camera_trap, drone, phone")
    parser.add_argument("--max-frames", type=int, default=None, help="Cap frames kept per video")
    args = parser.parse_args(argv)

    videos = find_videos(args.inputs)
    if not videos:
        print("No videos found.")
        return 1
    done = set()
    manifest = args.out / "manifest.csv"
    if manifest.exists():
        with open(manifest, newline="", encoding="utf-8") as f:
            done = {row["group"] for row in csv.DictReader(f)}

    total, failed = 0, []
    for video in videos:
        gid = group_id(video)
        if gid in done:
            print(f"[SKIP] {video} (already extracted)")
            continue
        try:
            rows = extract_video(video, args.out, args.fps, args.dedupe, args.domain, args.source, args.max_frames)
        except IOError as e:  # one bad file must not stop a batch of GBs of video
            print(f"[ERROR] {video}: {e}")
            failed.append(video)
            continue
        append_manifest(args.out, rows)
        done.add(gid)
        total += len(rows)
        print(f"[OK] {video}: {len(rows)} frames")
    print(f"Done: {total} new frames in {args.out / 'images'}; manifest {manifest}")
    if failed:
        print(f"{len(failed)} video(s) failed: {[str(v) for v in failed]}")
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main())
