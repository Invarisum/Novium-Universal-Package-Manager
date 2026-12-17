"""Coverage tests for the last uncovered branches in ``nupm/commands.py``.

Targets:
  * ``_install_via_winget_cli`` (non-Windows, missing winget, success,
    reboot-required 3010, failure, exception, ``pkg@ver`` parsing).
  * the winget fallback inside ``cmd_install`` (both the ``return winget_rc``
    branch and the pass-through branch).
  * the ``cmd_x`` fallback entrypoint scan (loop skips a non-executable,
    non-``.py`` file before finding an executable one).
"""

from __future__ import annotations

import argparse
import json
import subprocess
import sys
from unittest import mock

from nupm import commands


class _Result:
    def __init__(self, returncode=0, stdout="", stderr=""):
        self.returncode = returncode
        self.stdout = stdout
        self.stderr = stderr


# ---------------------------------------------------------------------------
# _install_via_winget_cli
# ---------------------------------------------------------------------------


def test_winget_non_windows_returns_none(monkeypatch):
    monkeypatch.setattr(sys, "platform", "linux")
    assert commands._install_via_winget_cli("somepkg", "") is None


def test_winget_missing_returns_none(monkeypatch):
    monkeypatch.setattr(sys, "platform", "win32")
    monkeypatch.setattr("shutil.which", lambda cmd: None)
    assert commands._install_via_winget_cli("somepkg", "") is None


def test_winget_success_with_at_spec(monkeypatch, capsys):
    """``pkg@ver`` with no explicit version strips the suffix from the id."""
    monkeypatch.setattr(sys, "platform", "win32")
    monkeypatch.setattr("shutil.which", lambda cmd: "C:/winget.exe")
    calls = []

    def fake_run(cmd, **kwargs):
        calls.append(cmd)
        return _Result(returncode=0, stdout="ok")

    with mock.patch.object(subprocess, "run", side_effect=fake_run):
        rc = commands._install_via_winget_cli("Git.Git@2.40.0", "")
    assert rc == 0
    assert calls[0][:4] == ["winget", "install", "--id", "Git.Git"]
    assert "--version" not in calls[0]
    assert "installed Git.Git via winget" in capsys.readouterr().out


def test_winget_reboot_required_returns_zero(monkeypatch):
    monkeypatch.setattr(sys, "platform", "win32")
    monkeypatch.setattr("shutil.which", lambda cmd: "C:/winget.exe")
    with mock.patch.object(subprocess, "run", return_value=_Result(3010)):
        assert commands._install_via_winget_cli("Git.Git", "") == 0


def test_winget_explicit_version_passed(monkeypatch):
    monkeypatch.setattr(sys, "platform", "win32")
    monkeypatch.setattr("shutil.which", lambda cmd: "C:/winget.exe")
    calls = []

    def fake_run(cmd, **kwargs):
        calls.append(cmd)
        return _Result(0)

    with mock.patch.object(subprocess, "run", side_effect=fake_run):
        rc = commands._install_via_winget_cli("Git.Git@9.9", "2.40.0")
    assert rc == 0
    # An explicit version wins over the "@" suffix.
    assert calls[0][calls[0].index("--id") + 1] == "Git.Git@9.9"
    assert calls[0][-2:] == ["--version", "2.40.0"]


def test_winget_failure_with_stderr(monkeypatch, capsys):
    monkeypatch.setattr(sys, "platform", "win32")
    monkeypatch.setattr("shutil.which", lambda cmd: "C:/winget.exe")
    with mock.patch.object(subprocess, "run",
                           return_value=_Result(1, stderr="boom")):
        rc = commands._install_via_winget_cli("Bad.Pkg", "")
    assert rc == 1
    err = capsys.readouterr().err
    assert "winget install failed for Bad.Pkg" in err
    assert "boom" in err


def test_winget_failure_falls_back_to_stdout(monkeypatch, capsys):
    monkeypatch.setattr(sys, "platform", "win32")
    monkeypatch.setattr("shutil.which", lambda cmd: "C:/winget.exe")
    with mock.patch.object(subprocess, "run",
                           return_value=_Result(2, stdout="stdout detail")):
        rc = commands._install_via_winget_cli("Bad.Pkg", "")
    assert rc == 2
    assert "stdout detail" in capsys.readouterr().err


def test_winget_subprocess_error_returns_one(monkeypatch, capsys):
    monkeypatch.setattr(sys, "platform", "win32")
    monkeypatch.setattr("shutil.which", lambda cmd: "C:/winget.exe")

    def fake_run(*args, **kwargs):
        raise OSError("boom")

    with mock.patch.object(subprocess, "run", side_effect=fake_run):
        rc = commands._install_via_winget_cli("pkg", "")
    assert rc == 1
    assert "winget CLI error" in capsys.readouterr().err


# ---------------------------------------------------------------------------
# cmd_install winget fallback
# ---------------------------------------------------------------------------


def _install_args(package: str) -> argparse.Namespace:
    return argparse.Namespace(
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


def test_cmd_install_fallback_returns_winget_rc(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    monkeypatch.setattr(sys, "platform", "win32")
    with mock.patch.object(commands, "_install_external_tool", return_value=None), \
            mock.patch("nupm.family.toolchain_install_spec", return_value=None), \
            mock.patch.object(commands, "cmd_add", return_value=5), \
            mock.patch.object(commands, "_install_via_winget_cli",
                              return_value=0) as winget:
        rc = commands.cmd_install(_install_args("github.cli"))
    assert rc == 0
    winget.assert_called_once()
    assert winget.call_args.args[0] == "github.cli"


def test_cmd_install_fallback_skipped_off_windows(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    monkeypatch.setattr(sys, "platform", "linux")
    with mock.patch.object(commands, "_install_external_tool", return_value=None), \
            mock.patch("nupm.family.toolchain_install_spec", return_value=None), \
            mock.patch.object(commands, "cmd_add", return_value=5), \
            mock.patch.object(commands, "_install_via_winget_cli") as winget:
        rc = commands.cmd_install(_install_args("github.cli"))
    assert rc == 5
    winget.assert_not_called()


# ---------------------------------------------------------------------------
# cmd_x fallback entrypoint scan
# ---------------------------------------------------------------------------


def test_cmd_why_lock_entry_without_target(tmp_path, monkeypatch, capsys):
    """``cmd_why`` scans lock entries that do NOT depend on the target."""
    monkeypatch.chdir(tmp_path)
    (tmp_path / "novium.json").write_text(json.dumps(
        {"name": "app", "version": "1.0.0", "edition": "2024", "kind": "lang"}),
        encoding="utf-8")
    (tmp_path / "novium.lock.json").write_text(json.dumps({
        "lockfileVersion": 2,
        "contentHash": "0" * 64,
        "packages": {
            "lang:app": {
                "name": "app", "version": "1.0.0", "kind": "lang",
                "checksum": "x", "dependencies": {"other": "*"},
            },
        },
    }), encoding="utf-8")
    rc = commands.cmd_why(argparse.Namespace(package="ghost"))
    assert rc == 1
    assert "not required by any" in capsys.readouterr().out


def test_cmd_clean_ignores_unrelated_novium_entries(tmp_path, monkeypatch, capsys):
    """``cmd_clean`` iterates past a non-target subdirectory of ``.novium``."""
    monkeypatch.chdir(tmp_path)
    novium = tmp_path / ".novium"
    (novium / "packages" / "curl").mkdir(parents=True)
    (novium / "unrelated").mkdir()
    rc = commands.cmd_clean(argparse.Namespace(
        software=None, dry_run=False, all=False))
    assert rc == 0
    assert "Cleaned 1 directory/file path(s)" in capsys.readouterr().out
    assert not (novium / "packages").exists()


def test_cmd_x_fallback_scan_skips_non_executable(tmp_path, monkeypatch):
    src = tmp_path / "srcpkg"
    src.mkdir()
    (src / ".novium-package.json").write_text(
        json.dumps({"name": "pkg", "version": "1.2.3"}), encoding="utf-8")
    (src / "aaa.txt").write_text("not executable\n", encoding="utf-8")
    (src / "zzz.py").write_text("print(1)\n", encoding="utf-8")

    cache = mock.Mock()
    cache.package_path.return_value = src

    monkeypatch.setattr("os.access",
                        lambda path, mode: str(path).endswith(".py"))
    with mock.patch.object(commands, "PackageCache", return_value=cache), \
            mock.patch("nupm.install.parse_package_spec",
                       return_value=("pkg", str(src), "lang")), \
            mock.patch.object(subprocess, "run",
                              return_value=_Result(0)) as run:
        rc = commands.cmd_x(argparse.Namespace(
            package="pkg", extra=[], registry=""))
    assert rc == 0
    cmds = [c.args[0] for c in run.call_args_list if c.args]
    assert any("zzz.py" in str(part) for cmd in cmds for part in cmd)
