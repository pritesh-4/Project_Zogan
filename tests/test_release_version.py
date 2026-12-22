"""One version everywhere: the installers would otherwise fetch another release's wheel."""

import re
from pathlib import Path

import pytest

import zogan

ROOT = Path(__file__).resolve().parent.parent


@pytest.mark.parametrize(
    "file, pattern",
    [
        ("pyproject.toml", r'^version = "(.+)"'),
        ("CITATION.cff", r"^version: (.+)"),
        ("install.sh", r"releases/download/v(.+)/zogan-\1-py3-none-any\.whl"),
        ("install.ps1", r"releases/download/v(.+)/zogan-\1-py3-none-any\.whl"),
    ],
)
def test_version_matches_the_package(file, pattern):
    found = re.search(pattern, (ROOT / file).read_text(encoding="utf-8"), re.MULTILINE)
    assert found and found.group(1) == zogan.__version__
