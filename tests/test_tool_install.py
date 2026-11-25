"""`nupm i <tool> <version>` installs external tools via onboarding."""
from __future__ import annotations

import argparse
import io
from contextlib import redirect_stdout

from nupm import cli, commands, onboard


def test_versioned_steps_pin_winget():
    req = onboard.requirements()["python"]
    steps = onboard.steps_for_version(req, "windows", "user", "3.13.2")
    command = steps[0].command
    assert "--version" in command and "3.13.2" in command
    assert "Python.Python.3.13" in command


def test_versioned_steps_annotate_manual():
    req = onboard.requirements()["cargo"]
    steps = onboard.steps_for_version(req, "windows", "user", "1.80.0")
    assert "1.80.0" in steps[0].note


def test_parser_accepts_tool_version():
    args = cli.build_parser().parse_args(["i", "python", "3.13.2"])
    assert args.package == "python"
    assert args.version == "3.13.2"
    args = cli.build_parser().parse_args(["install", "uv@0.5.0"])
    assert args.package == "uv@0.5.0"


def test_cmd_install_external_tool(monkeypatch):
    monkeypatch.setattr(onboard, "detect", lambda req: {
        "installed": False, "ok": False, "version": "", "label": req.label})
    monkeypatch.setattr(onboard, "platform_key", lambda: "windows")
    calls = []

    def fake_run(argv, **kwargs):
        calls.append(argv)
        return type("P", (), {"returncode": 0, "stdout": "", "stderr": ""})()

    monkeypatch.setattr(onboard.subprocess, "run", fake_run)
    args = argparse.Namespace(package="python", version="3.13.2",
                              install_global=False, global_yes=True,
                              global_json=False, json=False, registry="")
    out = io.StringIO()
    with redirect_stdout(out):
        rc = commands.cmd_install(args)
    assert rc == 0
    assert any("--version" in argv and "3.13.2" in argv for argv in calls)
    assert "3.13.2" in out.getvalue()


def test_cmd_install_unknown_spec_falls_through(monkeypatch):
    monkeypatch.setattr(commands, "cmd_add", lambda args: 42)
    args = argparse.Namespace(package="not-a-tool", version="", install_global=False,
                              global_yes=False, global_json=False, json=False,
                              registry="")
    assert commands.cmd_install(args) == 42
