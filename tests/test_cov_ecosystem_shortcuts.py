"""Coverage for the Novium ecosystem shortcut helpers in ``nupm/commands.py``.

Targets:
  * ``_novium_workspace_root`` / ``_novium_ecosystem_project`` /
    ``_read_project_version``
  * ``_install_novium_ecosystem_spec`` (agent-improve, unknown/missing specs,
    skill + dataset kinds, json_out, lockfile merge)
  * ``_find_ecosystem_entrypoint`` and ``_x_novium_ecosystem_spec``
  * the ``cmd_install`` / ``cmd_x`` dispatch branches for ecosystem specs
"""
from __future__ import annotations

import argparse
import json
import subprocess
from pathlib import Path
from unittest import mock

from nupm import commands


class _Result:
    def __init__(self, returncode=0):
        self.returncode = returncode


def _install_args(package: str, **overrides) -> argparse.Namespace:
    args = argparse.Namespace(
        package=package, registry="", dev=False, usual=False,
        no_dev=False, no_usual=False, pin=False, platform="",
        from_file="", from_page="", from_url="", list=False, pick=0,
        name="", flag_version="", version="", archive="", exe="",
        sha256="", install_global=False, estimate=False, via="",
        insecure=False, background=False, json=False, dry_run=False,
        offline=False, yes=False, interactive=False, missing_only=False,
        to="", target="", reinstall=False, no_source=False, jobs=8,
        frozen=False, require_signature=False, publisher_key="",
        editable=False,
    )
    for key, value in overrides.items():
        setattr(args, key, value)
    return args


# ---------------------------------------------------------------------------
# Workspace root / project resolution / version reading
# ---------------------------------------------------------------------------


def test_novium_workspace_root():
    assert commands._novium_workspace_root() == Path(commands.__file__).resolve().parents[2]


def test_novium_ecosystem_project(tmp_path, monkeypatch):
    monkeypatch.setattr(commands, "_novium_workspace_root", lambda: tmp_path)
    skill = tmp_path / "Novium Agent skill"
    skill.mkdir()
    assert commands._novium_ecosystem_project("agent-skill") == skill
    assert commands._novium_ecosystem_project("dataset-compiler") is None


def test_read_project_version(tmp_path):
    assert commands._read_project_version(tmp_path) == "0.0.0"

    meta = tmp_path / "novium.json"
    meta.write_text(json.dumps({"name": "x", "version": "2.3.4"}), encoding="utf-8")
    assert commands._read_project_version(tmp_path) == "2.3.4"

    meta.write_text(json.dumps({"name": "x"}), encoding="utf-8")
    assert commands._read_project_version(tmp_path) == "0.0.0"

    meta.write_text("{not json", encoding="utf-8")
    assert commands._read_project_version(tmp_path) == "0.0.0"


# ---------------------------------------------------------------------------
# _install_novium_ecosystem_spec
# ---------------------------------------------------------------------------


def test_install_ecosystem_spec_unknown(capsys):
    assert commands._install_novium_ecosystem_spec("unknown", _install_args("unknown"), False) == 2
    assert "unknown ecosystem spec" in capsys.readouterr().err
    assert commands._install_novium_ecosystem_spec("unknown", _install_args("unknown"), True) == 2
    assert capsys.readouterr().err == ""


def test_install_ecosystem_spec_missing_project(tmp_path, monkeypatch, capsys):
    monkeypatch.setattr(commands, "_novium_workspace_root", lambda: tmp_path)
    monkeypatch.setattr(commands, "_novium_ecosystem_project", lambda spec: None)
    assert commands._install_novium_ecosystem_spec(
        "agent-skill", _install_args("agent-skill"), False) == 1
    assert "project not found in workspace" in capsys.readouterr().err
    assert commands._install_novium_ecosystem_spec(
        "agent-skill", _install_args("agent-skill"), True) == 1
    assert capsys.readouterr().err == ""


def _patch_ecosystem_install(monkeypatch, tmp_path, *, existing_lock=True):
    """Install a fake ecosystem project and stub all heavy collaborators."""
    monkeypatch.chdir(tmp_path)
    project = tmp_path / "workspace-project"
    project.mkdir()
    monkeypatch.setattr(commands, "_novium_ecosystem_project", lambda spec: project)
    monkeypatch.setattr(commands, "_read_project_version", lambda path: "1.2.3")
    monkeypatch.setattr(commands, "_materialize_environment", lambda *a, **k: None)

    class _Manifest:
        def __init__(self):
            self.skill_dependencies = [{"name": "agent-skill", "version": "^0.0.1", "source": "old"}]
            self.dataset_dependencies = []

        def save(self, p_dir):
            self.saved_to = p_dir

    manifest = _Manifest()
    monkeypatch.setattr(commands.NoviumManifest, "load", lambda p_dir: manifest)
    monkeypatch.setattr(commands, "PackageCache", lambda: mock.Mock())

    class _Lock:
        def __init__(self):
            self.packages = {}
            self.saved_to = None

        def save(self, p_dir):
            self.saved_to = p_dir

    lock = _Lock() if existing_lock else None
    lock_cls = mock.Mock(return_value=_Lock())
    lock_cls.load = lambda p_dir: lock
    monkeypatch.setattr(commands, "Lockfile", lock_cls)
    monkeypatch.setattr("nupm.locking.FileLock", lambda *a, **k: mock.MagicMock())
    handler = mock.Mock()
    monkeypatch.setattr(commands, "get_handler", lambda kind: handler)
    return manifest, project, handler


def test_install_ecosystem_spec_skill_and_dataset(tmp_path, monkeypatch, capsys):
    manifest, project, handler = _patch_ecosystem_install(
        monkeypatch, tmp_path, existing_lock=True)
    assert commands._install_novium_ecosystem_spec(
        "agent-skill", _install_args("agent-skill"), False) == 0
    out = capsys.readouterr().out
    assert "[ok] Installed [skill] agent-skill" in out
    assert len(manifest.skill_dependencies) == 1
    assert manifest.skill_dependencies[0]["version"] == "^1.2.3"
    handler.install.assert_called_once()
    handler.post_install.assert_called_once()

    assert commands._install_novium_ecosystem_spec(
        "dataset-compiler", _install_args("dataset-compiler"), True) == 0
    assert capsys.readouterr().out == ""
    assert len(manifest.dataset_dependencies) == 1
    assert manifest.dataset_dependencies[0]["version"] == "^1.2.3"


def test_install_ecosystem_spec_no_existing_lock(tmp_path, monkeypatch):
    _patch_ecosystem_install(monkeypatch, tmp_path, existing_lock=False)
    assert commands._install_novium_ecosystem_spec(
        "agent-skill", _install_args("agent-skill"), True) == 0


def test_install_ecosystem_spec_agent_improve(tmp_path, monkeypatch, capsys):
    _patch_ecosystem_install(monkeypatch, tmp_path)
    assert commands._install_novium_ecosystem_spec(
        "agent-improve", _install_args("agent-improve"), False) == 0
    assert "agent-improve: agent-skill rc=0" in capsys.readouterr().out

    assert commands._install_novium_ecosystem_spec(
        "agent-improve", _install_args("agent-improve"), True) == 0
    assert capsys.readouterr().out == ""

    # One sub-install failing makes agent-improve fail.
    monkeypatch.setattr(commands, "_novium_ecosystem_project", lambda spec: None)
    assert commands._install_novium_ecosystem_spec(
        "agent-improve", _install_args("agent-improve"), False) == 1


# ---------------------------------------------------------------------------
# _find_ecosystem_entrypoint / _x_novium_ecosystem_spec
# ---------------------------------------------------------------------------


def test_find_ecosystem_entrypoint(tmp_path):
    assert commands._find_ecosystem_entrypoint(tmp_path) is None

    root_py = tmp_path / "app.py"
    root_py.write_text("print(1)\n", encoding="utf-8")
    assert commands._find_ecosystem_entrypoint(tmp_path) == root_py

    # bin/ absent -> continue; no root files with .py/.mjs/.js -> None
    empty = tmp_path / "empty"
    empty.mkdir()
    (empty / "README.md").write_text("docs\n", encoding="utf-8")
    assert commands._find_ecosystem_entrypoint(empty) is None

    # bin/ present with a .mjs file
    (empty / "bin").mkdir()
    (empty / "bin" / "notes.txt").write_text("x\n", encoding="utf-8")
    (empty / "bin" / "cli.mjs").write_text("console.log(1)\n", encoding="utf-8")
    assert commands._find_ecosystem_entrypoint(empty) == empty / "bin" / "cli.mjs"

    # Preferred candidate name wins over fallback scan
    cli = tmp_path / "cli.py"
    cli.write_text("print(2)\n", encoding="utf-8")
    assert commands._find_ecosystem_entrypoint(tmp_path) == cli


def test_x_novium_ecosystem_spec_errors(tmp_path, monkeypatch, capsys):
    monkeypatch.setattr(commands, "_novium_ecosystem_project", lambda spec: None)
    assert commands._x_novium_ecosystem_spec("agent-skill", _install_args("agent-skill"), []) == 1
    assert "project not found" in capsys.readouterr().err

    monkeypatch.setattr(commands, "_novium_ecosystem_project", lambda spec: tmp_path)
    assert commands._x_novium_ecosystem_spec("agent-skill", _install_args("agent-skill"), []) == 1
    assert "no executable entrypoint" in capsys.readouterr().err


def test_x_novium_ecosystem_spec_entrypoint_kinds(tmp_path, monkeypatch, capsys):
    monkeypatch.setattr(commands, "_novium_ecosystem_project", lambda spec: tmp_path)
    args = _install_args("agent-skill")

    for filename, expected_exe in (("run.py", "python"),
                                   ("cli.mjs", "node"),
                                   ("run", None)):
        entry = tmp_path / filename
        entry.write_text("#!/bin/sh\n", encoding="utf-8")
        with mock.patch.object(subprocess, "run", return_value=_Result(0)) as run:
            rc = commands._x_novium_ecosystem_spec("agent-skill", args, ["--flag"])
        assert rc == 0
        cmd = run.call_args.args[0]
        assert cmd[-1] == "--flag"
        if expected_exe:
            assert cmd[0] == expected_exe
        else:
            assert cmd[0] == str(entry)
        assert "nupm x: running agent-skill" in capsys.readouterr().out
        entry.unlink()

    entry = tmp_path / "run.py"
    entry.write_text("print(1)\n", encoding="utf-8")
    with mock.patch.object(subprocess, "run", side_effect=FileNotFoundError("no python")):
        assert commands._x_novium_ecosystem_spec("agent-skill", args, []) == 1
    assert "could not run" in capsys.readouterr().err


# ---------------------------------------------------------------------------
# cmd_install / cmd_x dispatch
# ---------------------------------------------------------------------------


def test_cmd_install_ecosystem_dispatch(monkeypatch):
    with mock.patch.object(commands, "_install_novium_ecosystem_spec",
                           return_value=0) as install:
        assert commands.cmd_install(_install_args("agent-skill")) == 0
    install.assert_called_once_with("agent-skill", mock.ANY, False)


def test_cmd_x_ecosystem_dispatch(capsys):
    args = argparse.Namespace(package="agent-skill", extra=["--foo"], registry="")
    with mock.patch.object(commands, "_x_novium_ecosystem_spec", return_value=0) as run:
        assert commands.cmd_x(args) == 0
    assert run.call_args.args[0] == "agent-skill"
    assert run.call_args.args[2] == ["--foo"]

    improve = argparse.Namespace(package="agent-improve", extra=[], registry="")
    with mock.patch.object(commands, "_x_novium_ecosystem_spec", return_value=0) as run:
        assert commands.cmd_x(improve) == 0
    assert [c.args[0] for c in run.call_args_list] == ["agent-skill", "dataset-compiler"]

    with mock.patch.object(commands, "_x_novium_ecosystem_spec", side_effect=[0, 1]):
        assert commands.cmd_x(improve) == 1


def test_cmd_x_fallback_scan_runs_mjs_entrypoint(tmp_path, monkeypatch):
    src = tmp_path / "srcpkg"
    src.mkdir()
    (src / ".novium-package.json").write_text(
        json.dumps({"name": "pkg", "version": "1.2.3"}), encoding="utf-8")
    (src / "index.mjs").write_text("console.log(1)\n", encoding="utf-8")

    cache = mock.Mock()
    cache.package_path.return_value = src
    monkeypatch.setattr("os.access", lambda path, mode: str(path).endswith(".mjs"))
    with mock.patch.object(commands, "PackageCache", return_value=cache), \
            mock.patch("nupm.install.parse_package_spec",
                       return_value=("pkg", str(src), "lang")), \
            mock.patch.object(subprocess, "run", return_value=_Result(0)) as run:
        rc = commands.cmd_x(argparse.Namespace(package="pkg", extra=[], registry=""))
    assert rc == 0
    cmds = [c.args[0] for c in run.call_args_list if c.args]
    assert any(cmd[0] == "node" and "index.mjs" in str(cmd[1]) for cmd in cmds)
