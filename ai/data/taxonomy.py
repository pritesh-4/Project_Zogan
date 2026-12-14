"""
Zogan class taxonomy v2 and mappings from other label sets into it.

Only `elephant` drives alerts. The other classes exist so the detector learns
to tell elephants apart from the people, livestock and animals that cause
most false alarms near villages.
"""

from typing import Dict, Optional

CLASSES = ["elephant", "person", "cattle", "other_wildlife"]
CLASS_IDS: Dict[str, int] = {name: i for i, name in enumerate(CLASSES)}

DOMAINS = ["day", "night_ir", "thermal"]

# COCO class names → Zogan classes. COCO classes not listed here are ignored by
# auto-labeling (vehicles, furniture, ...). `cattle` means livestock in general.
COCO_TO_ZOGAN: Dict[str, str] = {
    "elephant": "elephant",
    "person": "person",
    "cow": "cattle",
    "sheep": "cattle",
    "horse": "cattle",
    "dog": "other_wildlife",
    "cat": "other_wildlife",
    "bird": "other_wildlife",
    "bear": "other_wildlife",
    "zebra": "other_wildlife",
    "giraffe": "other_wildlife",
}


def map_class_name(name: str) -> Optional[str]:
    """Maps a source class name (Zogan or COCO, case-insensitive) to a Zogan class, or None."""
    key = name.strip().lower()
    if key in CLASS_IDS:
        return key
    return COCO_TO_ZOGAN.get(key)


def data_yaml_names() -> Dict[int, str]:
    return {i: name for i, name in enumerate(CLASSES)}
