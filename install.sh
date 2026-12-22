#!/bin/sh
# Install Zogan and try it, on Linux or macOS. Free and open source; needs only an internet connection.
#   curl -LsSf https://raw.githubusercontent.com/pritesh-4/Project_Zogan/main/install.sh | sh
# It installs uv (https://docs.astral.sh/uv/) if missing, then Zogan with its own Python 3.11 and CPU PyTorch in an
# isolated environment, then runs `zogan demo`. Remove it all with: uv tool uninstall zogan
# ZOGAN_SPEC picks what to install, e.g. ZOGAN_SPEC="zogan==1.0.1" (from PyPI) or a wheel file.
set -eu
SPEC="${ZOGAN_SPEC:-zogan @ https://github.com/pritesh-4/Project_Zogan/releases/download/v1.0.1/zogan-1.0.1-py3-none-any.whl}"

if ! command -v uv >/dev/null 2>&1; then
    echo "==> Installing uv, the Python installer Zogan uses"
    curl -LsSf https://astral.sh/uv/install.sh | sh
    PATH="$HOME/.local/bin:$PATH"
    export PATH
fi

if [ "$(uname -s)" = "Linux" ] && ! (ldconfig -p 2>/dev/null | grep -q "libGL.so.1"); then
    echo "==> Note: OpenCV needs libGL. If the demo fails on 'libGL.so.1', run:"
    echo "    sudo apt install -y libgl1 libglib2.0-0"
fi

echo "==> Installing $SPEC (Python 3.11 and CPU PyTorch are downloaded if needed; about 1 GB)"
uv tool install --python 3.11 --torch-backend cpu --force "$SPEC"
uv tool update-shell >/dev/null 2>&1 || true

echo "==> Trying it: zogan demo"
"$(uv tool dir --bin)/zogan" demo
echo "==> Done. Open a new terminal and run 'zogan' to see every command."
