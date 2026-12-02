"""`nupm i <tool> <version>` installs external tools via onboarding."""
from __future__ import annotations

import argparse
import io
from contextlib import redirect_stdout

from nupm import cli, commands, onboard


def test_versioned_steps_use_engine():
    req = onboard.requirements()["python"]
    # On Linux (non-Windows) Python uses the engine install path.
    steps = onboard.steps_for_version(req, "linux", "user", "3.13.2")
    assert steps[0].engine_key == "python"
    assert steps[0].version == "3.13.2"
    assert "3.13.2" in steps[0].display


def test_versioned_steps_use_winget_on_windows():
    req = onboard.requirements()["python"]
    # On Windows Python uses winget (full installer), not the engine zip.
    steps = onboard.steps_for_version(req, "windows", "user", "3.13.2")
    assert steps[0].engine_key == ""
    assert steps[0].version == ""  # version is embedded in winget command, not step attribute
    assert steps[0].command[0] == "winget"
    assert "--version" in steps[0].command
    assert "3.13.2" in steps[0].command
    assert "--id" in steps[0].command
    assert "Python.Python.3.13" in steps[0].command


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
    monkeypatch.setattr(onboard, "platform_key", lambda: "linux")
    monkeypatch.setattr("nupm.commands._py_launcher_version", lambda version: "")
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


def test_parser_accepts_insecure_flag():
    args = cli.build_parser().parse_args(["i", "python", "3.14.0", "--insecure"])
    assert args.insecure is True


def test_py_launcher_version(monkeypatch):
    from nupm import commands as cmds

    monkeypatch.setattr(cmds.sys, "platform", "win32")

    def fake_run(argv, **kwargs):
        return type("P", (), {
            "returncode": 0 if argv[1] == "-3.14" else 1,
            "stdout": "3.14.0\n", "stderr": ""})()

    monkeypatch.setattr(cmds.subprocess, "run", fake_run)
    assert cmds._py_launcher_version("3.14.0") == "3.14.0"
    assert cmds._py_launcher_version("3.12.0") == ""


def test_py_launcher_accepts_matching_minor(monkeypatch):
    from nupm import commands as cmds

    monkeypatch.setattr(cmds.sys, "platform", "win32")

    def fake_run(argv, **kwargs):
        return type("P", (), {
            "returncode": 0, "stdout": "3.12.10\n", "stderr": ""})()

    monkeypatch.setattr(cmds.subprocess, "run", fake_run)
    assert cmds._py_launcher_version("3.12.15") == "3.12.10"


def test_parser_accepts_from_page():
    args = cli.build_parser().parse_args(["i", "--from-page", "https://x/dl", "--list"])
    assert args.from_page == "https://x/dl"
    assert args.list is True


def test_cmd_install_from_page(monkeypatch, tmp_path):
    candidates = [
        type("C", (), {"url": "https://x/tool-1.0.zip", "label": "tool 1.0",
                       "archive": "zip", "version": "1.0", "score": 30})(),
    ]
    monkeypatch.setattr("nupm.engine.discover_downloads", lambda url: candidates)
    calls = []

    def fake_custom(name, url, **kwargs):
        calls.append((name, url, kwargs))
        return {"version": kwargs.get("version", ""), "root": str(tmp_path)}

    monkeypatch.setattr("nupm.engine.install_custom", fake_custom)
    args = argparse.Namespace(from_page="https://x/dl", list=False, pick=1,
                              name="", flag_version="", version="", exe=[],
                              archive="", sha256="", install_global=False,
                              global_yes=False, global_json=False, json=False,
                              registry="", from_url="")
    out = io.StringIO()
    with redirect_stdout(out):
        rc = commands.cmd_install(args)
    assert rc == 0
    assert calls[0][0] == "tool" and calls[0][1].endswith("tool-1.0.zip")
    assert "installed tool 1.0" in out.getvalue()


def test_cmd_install_from_page_list_mode(monkeypatch):
    candidates = [
        type("C", (), {"url": "https://x/tool.zip", "label": "tool",
                       "archive": "zip", "version": "", "score": 1})(),
    ]
    monkeypatch.setattr("nupm.engine.discover_downloads", lambda url: candidates)
    monkeypatch.setattr("nupm.engine.install_custom",
                        lambda *a, **kw: pytest_fail("must not install"))
    args = argparse.Namespace(from_page="https://x/dl", list=True, pick=0,
                              name="", flag_version="", version="", exe=[],
                              archive="", sha256="", install_global=False,
                              global_yes=False, global_json=False, json=False,
                              registry="", from_url="")
    out = io.StringIO()
    with redirect_stdout(out):
        rc = commands.cmd_install(args)
    assert rc == 0 and "tool.zip" in out.getvalue()


def pytest_fail(message):
    raise AssertionError(message)


def test_cmd_install_from_page_invalid_pick(monkeypatch):
    candidates = [
        type("C", (), {"url": "https://x/tool.zip", "label": "tool",
                       "archive": "zip", "version": "", "score": 1})(),
    ]
    monkeypatch.setattr("nupm.engine.discover_downloads", lambda url: candidates)
    args = argparse.Namespace(from_page="https://x/dl", list=False, pick=9,
                              name="", flag_version="", version="", exe=[],
                              archive="", sha256="", install_global=False,
                              global_yes=False, global_json=False, json=False,
                              registry="", from_url="")
    with redirect_stdout(io.StringIO()):
        assert commands.cmd_install(args) == 1


def test_cmd_install_from_page_no_matches(monkeypatch):
    monkeypatch.setattr("nupm.engine.discover_downloads", lambda url: [])
    args = argparse.Namespace(from_page="https://x/dl", list=False, pick=0,
                              name="", flag_version="", version="", exe=[],
                              archive="", sha256="", install_global=False,
                              global_yes=False, global_json=False, json=False,
                              registry="", from_url="")
    assert commands.cmd_install(args) == 1


def test_cmd_install_unknown_spec_falls_through(monkeypatch):
    monkeypatch.setattr(commands, "cmd_add", lambda args: 42)
    args = argparse.Namespace(package="not-a-tool", version="", install_global=False,
                              global_yes=False, global_json=False, json=False,
                              registry="")
    assert commands.cmd_install(args) == 42
