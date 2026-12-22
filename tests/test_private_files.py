"""Runtime files hold phone numbers, chat IDs and elephant positions: git must never offer to commit them."""

import shutil
import subprocess
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent


@pytest.mark.skipif(not (ROOT / ".git").exists() or not shutil.which("git"), reason="needs a git checkout")
@pytest.mark.parametrize(
    "name",
    [
        "telegram_subscribers.json",
        "sms_recipients.json",
        "sms_recipients.json.corrupt-1",
        "delivery_queue.jsonl.corrupt",
        "incident_state.json",
        "clips/a.mp4",
        "uncertain/images/a.jpg",
    ],
)
def test_git_ignores_everything_in_logs(name):
    assert subprocess.run(["git", "check-ignore", "-q", f"logs/{name}"], cwd=ROOT).returncode == 0
