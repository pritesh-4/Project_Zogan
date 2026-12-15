"""
Zogan class taxonomy (v3: elephant only) and mappings from other label sets into it.

The detector has one class. Boxes of people, livestock and other animals are
dropped, but their images stay in the dataset as unlabeled background, so the
model still learns not to fire on the look-alikes that cause false alarms.
"""

from typing import Dict, Optional

CLASSES = ["elephant"]
CLASS_IDS: Dict[str, int] = {name: i for i, name in enumerate(CLASSES)}

DOMAINS = ["day", "night_ir", "thermal"]

# Source class names (COCO, Open Images, African Wildlife, the old v2 taxonomy)
# known to be "not an elephant": their boxes are dropped without a class_map entry.
# Anything else unknown still needs an explicit class_map decision.
BACKGROUND_CLASSES = {
    "person", "man", "woman", "boy", "girl",
    "cattle", "cow", "bull", "sheep", "goat", "horse",
    "dog", "cat", "bird", "bear", "zebra", "giraffe", "buffalo", "rhino",
    "other_wildlife",
}  # fmt: skip


def map_class_name(name: str) -> Optional[str]:
    """Maps a source class name (case-insensitive) to a Zogan class, or None if it is not one."""
    key = name.strip().lower()
    return key if key in CLASS_IDS else None


def is_background(name: str) -> bool:
    """True for known non-elephant classes whose boxes are dropped (image kept as background)."""
    return name.strip().lower() in BACKGROUND_CLASSES


def data_yaml_names() -> Dict[int, str]:
    return {i: name for i, name in enumerate(CLASSES)}
