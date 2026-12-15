"""The project folder: where Zogan looks for config/device.yaml and, when they are not in the working
directory, the model weights under models/.

Order: $ZOGAN_HOME, then the source checkout this package was installed from (`pip install -e .`), then the
current directory. Runtime output (logs/) is still written relative to the working directory, so run Zogan
from the project folder (the systemd unit and Windows task do).
"""

import os
from pathlib import Path


def project_root() -> Path:
    env = os.environ.get("ZOGAN_HOME")
    if env:
        return Path(env).expanduser().resolve()
    checkout = Path(__file__).resolve().parents[2]
    if (checkout / "pyproject.toml").is_file() and (checkout / "src" / "zogan").is_dir():
        return checkout
    return Path.cwd().resolve()
