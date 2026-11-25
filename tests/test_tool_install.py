"""`nupm i <tool> <version>` installs external tools via onboarding."""
from __future__ import annotations

import argparse
import io
from contextlib import redirect_stdout

from nupm import cli, commands, onboard


def test_versioned_steps_use_engine():
    req = onboard.requirements()["python"]
    steps = onboard.steps_for_version(req, "windows", "user", "3.13.2")
    assert steps[0].engine_key == "python"
    assert steps[0].version == "3.13.2"
    assert "3.13.2" in steps[0].display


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


def test_cmd_install_external_tool(monkeypatch, tmp_path):
    monkeypatch.setattr(onboard, "detect", lambda req: {
        "installed": False, "ok": False, "version": "", "label": req.label})
    monkeypatch.setattr(onboard, "platform_key", lambda: "windows")
    calls = []

    def fake_engine_install(key, version="", **kwargs):
        calls.append((key, version))
        return {"version": version, "root": str(tmp_path), "cached": False}

    monkeypatch.setattr("nupm.engine.install", fake_engine_install)
    args = argparse.Namespace(package="python", version="3.13.2",
                              install_global=False, global_yes=True,
                              global_json=False, json=False, registry="")
    out = io.StringIO()
    with redirect_stdout(out):
        rc = commands.cmd_install(args)
    assert rc == 0
    assert ("python", "3.13.2") in calls
    assert "3.13.2" in out.getvalue()


def test_parser_accepts_generic_install_flags():
    args = cli.build_parser().parse_args([
        "i", "--from-url", "https://x/tool.zip", "--name", "tool",
        "--exe", "bin/tool.exe", "--archive", "zip", "--version", "2.0",
    ])
    assert args.from_url == "https://x/tool.zip"
    assert args.name == "tool"
    assert args.exe == ["bin/tool.exe"]
    assert args.flag_version == "2.0"


def test_cmd_install_from_url(monkeypatch, tmp_path):
    calls = []

    def fake_custom(name, url, **kwargs):
        calls.append((name, url, kwargs))
        return {"version": kwargs.get("version", "custom"), "root": str(tmp_path),
                "exes": [str(tmp_path / "tool.exe")]}

    monkeypatch.setattr("nupm.engine.install_custom", fake_custom)
    args = argparse.Namespace(from_url="https://x/tool.zip", name="tool",
                              flag_version="2.0", version="", exe=["bin/tool.exe"],
                              archive="zip", sha256="", install_global=False,
                              global_yes=False, global_json=False, json=False,
                              registry="")
    out = io.StringIO()
    with redirect_stdout(out):
        rc = commands.cmd_install(args)
    assert rc == 0
    assert calls[0][0] == "tool" and calls[0][2]["version"] == "2.0"
    assert "installed tool 2.0" in out.getvalue()


def test_cmd_install_unknown_spec_falls_through(monkeypatch):
    monkeypatch.setattr(commands, "cmd_add", lambda args: 42)
    args = argparse.Namespace(package="not-a-tool", version="", install_global=False,
                              global_yes=False, global_json=False, json=False,
                              registry="")
    assert commands.cmd_install(args) == 42
