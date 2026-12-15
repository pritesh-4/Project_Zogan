"""The `zogan` command: every subcommand points at a real module, and help works without heavy imports."""

from pathlib import Path

import pytest

from zogan import __version__, cli


@pytest.mark.parametrize("name", list(cli.COMMANDS))
def test_every_command_points_at_a_module(name):
    module, text = cli.COMMANDS[name]
    # Checked on disk so this test needs no heavy imports (OpenCV, Ultralytics).
    src = Path(__file__).resolve().parent.parent / "src"
    assert (src / (module.replace(".", "/") + ".py")).is_file(), module
    assert text


def test_help_lists_every_command(capsys):
    assert cli.main([]) == 0
    out = capsys.readouterr().out
    for name in cli.COMMANDS:
        assert name in out


def test_version(capsys):
    assert cli.main(["--version"]) == 0
    assert __version__ in capsys.readouterr().out


def test_unknown_command_fails(capsys):
    assert cli.main(["fly"]) == 2
    assert "unknown command" in capsys.readouterr().err


def test_runs_a_module_with_its_own_arguments(monkeypatch):
    seen = {}

    def fake_run_module(module, run_name, alter_sys):
        import sys

        seen["module"], seen["argv"] = module, list(sys.argv)
        raise SystemExit(3)

    monkeypatch.setattr(cli.runpy, "run_module", fake_run_module)
    monkeypatch.setattr("sys.argv", ["pytest"])  # main() rewrites sys.argv; restore it afterwards
    assert cli.main(["detect", "img.jpg", "--no-show"]) == 3
    assert seen == {"module": "zogan.commands.detect_image", "argv": ["zogan detect", "img.jpg", "--no-show"]}
