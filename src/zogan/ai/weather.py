"""
Synthetic weather and lens corruptions for measuring detector robustness (src/zogan/ai/weather_benchmark.py).

apply(image, kind, severity, seed) returns a corrupted copy of a BGR uint8 image. Severity runs 1 (light) to
5 (severe); the same seed gives the same result. These are approximations made with OpenCV and numpy, in the
spirit of ImageNet-C: good for ranking what hurts the model and by how much, not a substitute for footage
filmed in real fog, dust or monsoon rain.
"""

from typing import Callable, Dict

import cv2
import numpy as np

SEVERITIES = (1, 2, 3, 4, 5)


def _rng(seed: int) -> np.random.Generator:
    return np.random.default_rng(seed)


def _level(severity: int, values) -> float:
    if severity not in SEVERITIES:
        raise ValueError(f"severity must be 1-5, got {severity}")
    return values[severity - 1]


def _blend(img: np.ndarray, other: np.ndarray, alpha: np.ndarray) -> np.ndarray:
    out = img.astype(np.float32) * (1 - alpha) + other.astype(np.float32) * alpha
    return np.clip(out, 0, 255).astype(np.uint8)


def fog(img, severity, seed=0):
    """Blend towards bright atmospheric light, thicker towards the top (farther away) of the frame."""
    strength = _level(severity, (0.25, 0.4, 0.55, 0.7, 0.85))
    h, w = img.shape[:2]
    depth = np.linspace(1.0, 0.6, h, dtype=np.float32)[:, None, None]  # top of frame = farther = thicker
    noise = cv2.GaussianBlur(_rng(seed).random((h // 8 + 1, w // 8 + 1)).astype(np.float32), (0, 0), 2)
    noise = cv2.resize(noise, (w, h))[:, :, None] * 0.2 + 0.9
    alpha = np.clip(strength * depth * noise, 0, 0.95)
    return _blend(img, np.full_like(img, 225), alpha)


def haze_dust(img, severity, seed=0):
    """Dust or smoke: contrast loss with a brown-yellow cast."""
    strength = _level(severity, (0.2, 0.35, 0.5, 0.65, 0.8))
    dust = np.empty_like(img)
    dust[:] = (110, 160, 190)  # BGR sandy brown
    return _blend(img, dust, np.float32(strength))


def rain(img, severity, seed=0):
    """Falling rain: bright slanted streaks plus a slight darkening."""
    count, length = _level(severity, ((300, 10), (700, 14), (1200, 18), (2000, 22), (3000, 26)))
    h, w = img.shape[:2]
    scale = (h * w) / (640 * 480)
    layer = np.zeros((h, w), np.float32)
    rng = _rng(seed)
    for _ in range(int(count * scale)):
        x, y = int(rng.integers(0, w)), int(rng.integers(0, h))
        cv2.line(layer, (x, y), (x + length // 4, y + length), 1.0, 1)
    layer = cv2.GaussianBlur(layer, (3, 3), 0)[:, :, None]
    darker = (img.astype(np.float32) * (1 - 0.06 * severity)).astype(np.uint8)
    return _blend(darker, np.full_like(img, 210), np.clip(layer * 0.7, 0, 1))


def lens_drops(img, severity, seed=0):
    """Water drops on the lens: round patches showing a blurred, slightly magnified view."""
    count = int(_level(severity, (6, 12, 20, 30, 45)))
    h, w = img.shape[:2]
    blurred = cv2.GaussianBlur(img, (0, 0), 6)
    mask = np.zeros((h, w), np.float32)
    rng = _rng(seed)
    for _ in range(count):
        r = int(rng.integers(max(4, w // 60), max(6, w // 18)))
        cv2.circle(mask, (int(rng.integers(0, w)), int(rng.integers(0, h))), r, 1.0, -1)
    mask = cv2.GaussianBlur(mask, (0, 0), 3)[:, :, None]
    return _blend(img, blurred, np.clip(mask, 0, 1))


def low_light(img, severity, seed=0):
    """Dusk or night on an RGB camera: darker (gamma) with sensor noise."""
    gamma, noise = _level(severity, ((1.6, 3), (2.2, 5), (3.0, 8), (4.0, 11), (5.5, 14)))
    dark = 255.0 * (img.astype(np.float32) / 255.0) ** gamma
    dark += _rng(seed).normal(0, noise, img.shape)
    return np.clip(dark, 0, 255).astype(np.uint8)


def motion_blur(img, severity, seed=0):
    """Camera shake in wind or a fast-moving animal."""
    k = int(_level(severity, (5, 9, 13, 19, 27)))
    kernel = np.zeros((k, k), np.float32)
    kernel[k // 2, :] = 1.0 / k
    return cv2.filter2D(img, -1, kernel)


def defocus(img, severity, seed=0):
    """Condensation on the lens or a camera out of focus."""
    sigma = _level(severity, (1.5, 2.5, 4.0, 6.0, 9.0))
    return cv2.GaussianBlur(img, (0, 0), sigma)


def glare(img, severity, seed=0):
    """Low sun shining into the lens: a bright bloom that washes out part of the frame."""
    strength = _level(severity, (0.35, 0.5, 0.65, 0.8, 0.95))
    h, w = img.shape[:2]
    rng = _rng(seed)
    cx, cy = int(rng.integers(w // 4, 3 * w // 4)), int(rng.integers(0, h // 3))
    yy, xx = np.mgrid[0:h, 0:w].astype(np.float32)
    dist = np.sqrt((xx - cx) ** 2 + (yy - cy) ** 2) / max(h, w)
    alpha = np.clip(strength * np.exp(-((dist / 0.35) ** 2)), 0, 1)[:, :, None]
    return _blend(img, np.full_like(img, 255), alpha)


def snow(img, severity, seed=0):
    """Falling snow: white specks and a whitened scene (rare in elephant range; included for completeness)."""
    count, whiten = _level(severity, ((400, 0.1), (900, 0.18), (1600, 0.26), (2500, 0.34), (3600, 0.42)))
    h, w = img.shape[:2]
    layer = np.zeros((h, w), np.float32)
    rng = _rng(seed)
    for _ in range(int(count * (h * w) / (640 * 480))):
        cv2.circle(layer, (int(rng.integers(0, w)), int(rng.integers(0, h))), int(rng.integers(1, 3)), 1.0, -1)
    layer = cv2.GaussianBlur(layer, (3, 3), 0)[:, :, None]
    base = _blend(img, np.full_like(img, 235), np.float32(whiten))
    return _blend(base, np.full_like(img, 250), np.clip(layer, 0, 1))


def lens_dirt(img, severity, seed=0):
    """Mud, dust or insects on the lens: dark blurry blotches covering part of the view."""
    count = int(_level(severity, (3, 5, 8, 12, 16)))
    h, w = img.shape[:2]
    mask = np.zeros((h, w), np.float32)
    rng = _rng(seed)
    for _ in range(count):
        axes = (int(rng.integers(w // 20, w // 7)), int(rng.integers(h // 20, h // 7)))
        center = (int(rng.integers(0, w)), int(rng.integers(0, h)))
        cv2.ellipse(mask, center, axes, float(rng.integers(0, 180)), 0, 360, 1.0, -1)
    mask = cv2.GaussianBlur(mask, (0, 0), 8)[:, :, None]
    return _blend(img, np.full_like(img, 35), np.clip(mask * 0.9, 0, 1))


def jpeg(img, severity, seed=0):
    """A low-bitrate stream over a weak link: heavy compression blocks."""
    quality = int(_level(severity, (30, 18, 12, 8, 5)))
    ok, buf = cv2.imencode(".jpg", img, [cv2.IMWRITE_JPEG_QUALITY, quality])
    return cv2.imdecode(buf, cv2.IMREAD_COLOR) if ok else img.copy()


CORRUPTIONS: Dict[str, Callable] = {
    "fog": fog,
    "haze_dust": haze_dust,
    "rain": rain,
    "lens_drops": lens_drops,
    "low_light": low_light,
    "motion_blur": motion_blur,
    "defocus": defocus,
    "glare": glare,
    "snow": snow,
    "lens_dirt": lens_dirt,
    "jpeg": jpeg,
}


def apply(image: np.ndarray, kind: str, severity: int, seed: int = 0) -> np.ndarray:
    """Corrupted copy of a BGR uint8 image."""
    if kind not in CORRUPTIONS:
        raise ValueError(f"unknown corruption '{kind}'; choose from {', '.join(CORRUPTIONS)}")
    if image is None or image.ndim != 3 or image.dtype != np.uint8:
        raise ValueError("expected a BGR uint8 image")
    return CORRUPTIONS[kind](image, severity, seed)
