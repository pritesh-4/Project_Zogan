"""
Image-space zones: risk zones drawn on each camera's own image.

A fixed camera does not need GPS per elephant. Each camera gets polygons in
normalized image coordinates (x, y in 0–1, y pointing down), configured as
`IMAGE_ZONES` in `config/device.yaml` (draw them with `src/zogan/commands/draw_zones.py`).
An elephant's position is the bottom-centre of its box, where it stands on the
ground.

Zone types are the ones the risk engine already scores: VILLAGE (protected),
BUFFER (warning) and FOREST (monitoring). Distances here are in image units
(fraction of the frame diagonal), not metres: they drive the approach trend,
never the metre-based proximity rules.
"""

import math
import re
from dataclasses import dataclass
from typing import Iterable, List, Optional, Sequence, Tuple

from zogan.ai.geofence import ZONE_PRIORITY_ORDER, ZONE_TYPE_OUTSIDE, ZONE_TYPE_PROTECTED

Point = Tuple[float, float]


@dataclass(frozen=True)
class ImageZone:
    name: str
    zone_type: str
    polygon: Tuple[Point, ...]  # normalized (x, y)

    def pixels(self, width: int, height: int) -> List[Tuple[int, int]]:
        return [(round(x * width), round(y * height)) for x, y in self.polygon]

    def contains(self, point: Point) -> bool:
        """Ray casting on normalized coordinates (aspect ratio does not matter for inside/outside)."""
        x, y = point
        inside = False
        n = len(self.polygon)
        for i in range(n):
            (x1, y1), (x2, y2) = self.polygon[i], self.polygon[(i + 1) % n]
            if (y1 > y) != (y2 > y) and x < (x2 - x1) * (y - y1) / (y2 - y1) + x1:
                inside = not inside
        return inside

    def distance(self, point: Point, width: int, height: int) -> float:
        """Distance to the zone edge as a fraction of the frame diagonal; 0 inside."""
        if self.contains(point):
            return 0.0
        px, py = point[0] * width, point[1] * height
        pts = [(x * width, y * height) for x, y in self.polygon]
        nearest = min(_point_segment(px, py, pts[i], pts[(i + 1) % len(pts)]) for i in range(len(pts)))
        return nearest / math.hypot(width, height)


def _point_segment(px: float, py: float, a: Point, b: Point) -> float:
    (ax, ay), (bx, by) = a, b
    dx, dy = bx - ax, by - ay
    seg2 = dx * dx + dy * dy
    t = 0.0 if seg2 == 0 else max(0.0, min(1.0, ((px - ax) * dx + (py - ay) * dy) / seg2))
    return math.hypot(px - (ax + t * dx), py - (ay + t * dy))


def load_image_zones(entries: Optional[Iterable[dict]]) -> List[ImageZone]:
    """Validates IMAGE_ZONES config entries. Bad zones stop startup: a silently ignored zone hides elephants."""
    zones = []
    for i, entry in enumerate(entries or []):
        if not isinstance(entry, dict):
            raise ValueError(f"IMAGE_ZONES[{i}] must be a mapping with name, type and polygon")
        zone_type = str(entry.get("type", "")).upper()
        if zone_type not in ZONE_PRIORITY_ORDER:
            raise ValueError(f"IMAGE_ZONES[{i}] type must be one of {ZONE_PRIORITY_ORDER}, got {entry.get('type')!r}")
        raw = entry.get("polygon") or []
        try:
            polygon = tuple((float(x), float(y)) for x, y in raw)
        except (TypeError, ValueError):
            raise ValueError(f"IMAGE_ZONES[{i}] polygon must be a list of [x, y] pairs") from None
        if len(polygon) < 3:
            raise ValueError(f"IMAGE_ZONES[{i}] polygon needs at least 3 points, got {len(polygon)}")
        if any(not (0.0 <= v <= 1.0) for p in polygon for v in p):
            raise ValueError(f"IMAGE_ZONES[{i}] coordinates must be normalized to 0–1 (fractions of width/height)")
        zones.append(ImageZone(str(entry.get("name") or f"{zone_type.lower()}_{i}"), zone_type, polygon))
    return zones


_AUTO_NAME = re.compile(r"(forest|buffer|village|outside)_\d+")


def place_name(points: Sequence[Point], zones: Sequence[ImageZone]) -> Optional[str]:
    """Name of the most severe zone containing any point, for alerts ("school path"); None for auto names."""
    inside = sorted(
        (z for z in zones if any(z.contains(p) for p in points)), key=lambda z: ZONE_PRIORITY_ORDER.index(z.zone_type)
    )
    return next((z.name for z in inside if not _AUTO_NAME.fullmatch(z.name.lower())), None)


def foot_point(bbox: Sequence[float], width: int, height: int) -> Point:
    """Bottom-centre of a pixel box, normalized: where the animal touches the ground."""
    x1, _, x2, y2 = bbox
    return (min(max((x1 + x2) / 2 / width, 0.0), 1.0), min(max(y2 / height, 0.0), 1.0))


def classify(point: Point, zones: Sequence[ImageZone]) -> str:
    """Most severe zone containing the point (VILLAGE > BUFFER > FOREST), else OUTSIDE."""
    found = {z.zone_type for z in zones if z.contains(point)}
    return next((t for t in ZONE_PRIORITY_ORDER if t in found), ZONE_TYPE_OUTSIDE)


def distance_to_protected(point: Point, zones: Sequence[ImageZone], width: int, height: int) -> float:
    """Image distance (fraction of diagonal) to the nearest VILLAGE zone; inf if none is configured."""
    protected = [z for z in zones if z.zone_type == ZONE_TYPE_PROTECTED]
    return min((z.distance(point, width, height) for z in protected), default=float("inf"))
