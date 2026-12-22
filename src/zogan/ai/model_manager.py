"""
=============================================================================
🐘 PROJECT ZOGAN — MODEL MANAGER
=============================================================================

Resolves, validates, and manages model paths with clean fallback logic.
Replaces scattered path resolution code that was duplicated across multiple
files.
=============================================================================
"""

import hashlib
import logging
import os
import tempfile
import urllib.request
from pathlib import Path
from typing import Optional, Tuple

from zogan import config

logger = logging.getLogger(__name__)


def locate(path: str) -> Path:
    """A configured model path: as given if it exists from the working directory, else under the project folder.

    The project folder is config.PROJECT_ROOT ($ZOGAN_HOME, or the source checkout), so `zogan run` finds the
    default weights wherever it is started from. Returns the path as given when neither exists.
    """
    p = Path(path)
    if p.is_absolute() or p.exists():
        return p
    under_root = Path(config.PROJECT_ROOT) / p
    return under_root if under_root.exists() else p


DEFAULT_CUSTOM_MODEL = "models/elephant_v2/best.pt"
DEFAULT_PERSON_MODEL = "models/yolo26n.pt"


def cached_model_path() -> Path:
    """Where an installed copy keeps the downloaded default weights."""
    return Path(config.MODEL_CACHE_DIR).expanduser() / "elephant_v2.pt"


def download_default_model() -> Optional[Path]:
    """
    The default weights for an installed copy without models/: from the cache, else downloaded once from the GitHub
    release and kept only if they match CUSTOM_MODEL_SHA256. None when that is not possible (offline, no pin, or the
    configured model is not the default one); the caller then falls back as before.
    """
    if Path(config.CUSTOM_MODEL_PATH).as_posix() != DEFAULT_CUSTOM_MODEL or not config.MODEL_DOWNLOAD_URL:
        return None
    pin = config.CUSTOM_MODEL_SHA256.strip().lower()
    target = cached_model_path()
    if target.is_file() and (not pin or file_sha256(str(target)) == pin):
        return target
    return _download_release_model(target, pin, config.MODEL_DOWNLOAD_URL, "elephant model")


def person_model_path(download: bool = True) -> Optional[Path]:
    """
    The model that finds people to blur (PRIVACY_PERSON_MODEL): the local file, else, for the default model only, the
    verified copy from the GitHub release. None when it is not here (and could not be downloaded).
    """
    local = locate(config.PRIVACY_PERSON_MODEL)
    if local.is_file():
        return local
    if Path(config.PRIVACY_PERSON_MODEL).as_posix() != DEFAULT_PERSON_MODEL:
        return None
    pin = config.PRIVACY_PERSON_MODEL_SHA256.strip().lower()
    target = cached_model_path().with_name("yolo26n.pt")
    if target.is_file() and pin and file_sha256(str(target)) == pin:
        return target
    if not download or not config.PRIVACY_PERSON_MODEL_URL:
        return None
    return _download_release_model(target, pin, config.PRIVACY_PERSON_MODEL_URL, "person model (for privacy blurring)")


def _download_release_model(target: Path, pin: str, url: str, what: str) -> Optional[Path]:
    """Downloads weights from the GitHub release to `target`, kept only if they match `pin`; None on any failure."""
    if not pin:
        return None  # never run unverified downloaded weights

    from zogan import __version__

    url = url.format(version=__version__)
    print(f"[MODEL] Downloading the {what}, about 5 MB, AGPL-3.0 weights, from\n        {url}")
    target.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp = tempfile.mkstemp(prefix=f"{target.stem}.", suffix=".part", dir=target.parent)
    try:
        with os.fdopen(fd, "wb") as f, urllib.request.urlopen(url, timeout=60) as response:
            while chunk := response.read(1 << 16):
                f.write(chunk)
        actual = file_sha256(tmp)
        if actual != pin:
            raise ValueError(f"checksum mismatch (expected {pin[:12]}, got {actual[:12]})")
        os.replace(tmp, target)
        print(f"[MODEL] Saved to {target}")
        return target
    except Exception as e:
        logger.warning("Could not download the model from %s: %s", url, e)
        print(f"[MODEL] Download failed ({e}). Check the internet connection and try again.")
        return None
    finally:
        if os.path.exists(tmp):
            os.unlink(tmp)


def resolve_model_path(
    use_custom: bool = True,
    override_path: Optional[str] = None,
) -> Tuple[Optional[str], str]:
    """
    Resolves the active model path and human-readable label.

    Priority:
      1. Explicit override path (if provided)
      2. Custom model path (if use_custom=True)
      3. Fallback custom path
      4. Pretrained model path

    Returns:
        (model_path, model_label) — path may be None if not found
    """
    if override_path:
        p = Path(override_path)
        if p.exists():
            return str(p), f"Custom ({p.name})"
        logger.warning("Override model path not found: %s", override_path)
        return str(p), f"Custom ({p.name})"

    if use_custom:
        primary = locate(config.CUSTOM_MODEL_PATH)
        fallback = locate(config.FALLBACK_CUSTOM_PATH)

        if primary.exists():
            return str(primary), f"{primary.parent.name} (Custom)"
        if fallback.exists():
            return str(fallback), "elephant_v2 (Custom)"
        downloaded = download_default_model()
        if downloaded:
            return str(downloaded), "elephant_v2 (Custom, downloaded)"

        logger.warning(
            "Custom model not found at '%s' or '%s'",
            config.CUSTOM_MODEL_PATH,
            config.FALLBACK_CUSTOM_PATH,
        )
        return None, "Custom"

    pretrained = locate(config.PRETRAINED_MODEL_PATH)
    if pretrained.exists():
        return str(pretrained), "yolo26n (Pretrained)"

    logger.warning("Pretrained model not found: %s", config.PRETRAINED_MODEL_PATH)
    return str(pretrained), "yolo26n (Pretrained)"


def file_sha256(path: str) -> str:
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for chunk in iter(lambda: f.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def check_model_pin(model_path: str) -> Optional[str]:
    """
    Compares the approved active model against its pinned SHA-256.

    Returns an error message on mismatch, else None. Only the configured active path is pinned:
    an explicit --model override (e.g. a candidate under evaluation) is the operator's choice.
    """
    pin = config.CUSTOM_MODEL_SHA256.strip().lower()
    pinned = {locate(config.CUSTOM_MODEL_PATH).resolve(), cached_model_path().resolve()}
    if not pin or Path(model_path).resolve() not in pinned:
        return None
    actual = file_sha256(model_path)
    if actual != pin:
        return f"Model file {model_path} does not match CUSTOM_MODEL_SHA256 (expected {pin[:12]}, got {actual[:12]})"
    return None


def verify_model(model_path: str) -> bool:
    """
    Verifies that a model file exists and is a non-empty file.

    Returns:
        True if the model file is valid
    """
    p = Path(model_path)
    if not p.exists():
        logger.error("Model file does not exist: %s", model_path)
        return False
    if not p.is_file():
        logger.error("Model path is not a file: %s", model_path)
        return False
    if p.stat().st_size == 0:
        logger.error("Model file is empty: %s", model_path)
        return False
    return True
