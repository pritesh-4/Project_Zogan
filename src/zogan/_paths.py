"""Where Zogan keeps its working files (models/, logs/, config/device.yaml, datasets/).

Order: $ZOGAN_HOME, then the source checkout this package was installed from (editable install or
`pip install -e .`), then the current directory. A device that installs Zogan from a wheel should set
ZOGAN_HOME to the folder holding models/ and config/.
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
