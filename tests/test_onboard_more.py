"""v1.4 onboarding: the remaining platform and approval branches."""
from __future__ import annotations

import sys
import unittest
from pathlib import Path

from nupm import onboard


def test_detect_py_launcher_and_frozen_note(monkeypatch):
    req = onboard.requirements()["python"]
    monkeypatch.setattr(onboard, "_which", lambda c: ("py", ("-3",)) if c[0] == "py" else None)
    monkeypatch.setattr(onboard, "_run", lambda argv: "Python 3.11.9")
    info = onboard.detect(req)
    assert info["prefix"] == ["-3"]
    assert info["version"] == "3.11.9"
    monkeypatch.setattr(onboard, "_which", lambda c: None)
    monkeypatch.setattr(onboard, "is_frozen", lambda: True)
    assert "bundled" in onboard.detect(req)["note"]


def test_scan_optional_and_unknown_keys(monkeypatch):
    monkeypatch.setattr(onboard, "_which", lambda c: ("cmake", ()))
    monkeypatch.setattr(onboard, "_run", lambda argv: "cmake version 3.30")
    found = onboard.scan(only=["cmake", "not-a-tool"], include_optional=True)
    assert list(found) == ["cmake"]


def test_build_plan_upgrade_detail():
    found = {"git": {"installed": True, "ok": False, "version": "2.1", "label": "git",
                     "why": "vcs", "required": False, "path": "/usr/bin/git"}}
    plan = onboard.build_plan(found)
    assert plan[0].kind == "upgrade"
    assert plan[0].current == "2.1"


def test_apply_plan_upgrade_and_elevation(monkeypatch):
    step = onboard.InstallStep(("apt-get", "install", "-y", "git"),
                               requires_admin=True)
    action = onboard.Action("git", "git", "upgrade", "2.1", "current", "why", (step,))
    monkeypatch.setattr(onboard, "is_admin", lambda: False)
    monkeypatch.setattr(onboard.shutil, "which", lambda exe: None)
    # Elevation is attempted (UAC/sudo); a declined/failed elevation is a
    # failure, not a silent skip.
    monkeypatch.setattr(onboard, "elevate_and_run", lambda argv, label="": 1)
    result = onboard.apply_plan([action], yes=True, scope="global")
    assert result["failed"] == [{"key": "git", "code": 1}]
    assert result["applied"] == []
    assert result["skipped"] == []


def test_apply_plan_subprocess_error(monkeypatch):
    step = onboard.InstallStep(("winget", "install", "Git.Git"))
    action = onboard.Action("git", "git", "install", "missing", "present", "why", (step,))

    def boom(*_a, **_kw):
        raise OSError("denied")

    monkeypatch.setattr(onboard.subprocess, "run", boom)
    result = onboard.apply_plan([action], yes=True)
    assert result["failed"][0]["error"] == "denied"


@unittest.skipUnless(sys.platform == "win32", "Windows-only test")
def test_bin_and_install_dirs_windows(monkeypatch):
    monkeypatch.setattr(sys, "platform", "win32")
    monkeypatch.setenv("PROGRAMDATA", r"C:\ProgramData")
    monkeypatch.setenv("LOCALAPPDATA", r"C:\Users\me\AppData\Local")
    assert onboard.bin_dir("user") == Path(r"C:\Users\me\AppData\Local\Novium\bin")
    assert onboard.bin_dir("global") == Path(r"C:\ProgramData\Novium\bin")
    assert onboard.install_dir("global") == Path(r"C:\ProgramData\Novium\NUPM")


@unittest.skipUnless(sys.platform == "win32", "Windows-only test")
def test_path_entries_and_is_on_path(monkeypatch):
    monkeypatch.setenv("PATH", r"C:\bin;C:\other")
    monkeypatch.setattr(sys, "platform", "win32")
    assert onboard.is_on_path(Path(r"C:\bin")) is True
    assert onboard.is_on_path(Path(r"C:\missing")) is False


def test_windows_add_path_failure(monkeypatch):
    monkeypatch.setattr(sys, "platform", "win32")
    monkeypatch.setitem(sys.modules, "winreg", None)
    assert onboard._windows_add_path(Path(r"C:\Novium\bin"), "user") is False


def test_broadcast_setting_change_exception(monkeypatch):
    monkeypatch.setattr(sys, "platform", "win32")
    monkeypatch.setattr("ctypes.windll", None, raising=False)
    onboard._broadcast_setting_change()


def test_posix_add_path_existing(monkeypatch, tmp_path):
    monkeypatch.setattr(sys, "platform", "linux")
    monkeypatch.setattr(Path, "home", classmethod(lambda cls: tmp_path))
    (tmp_path / ".profile").write_text("export PATH=\"/x/bin:$PATH\"\n", encoding="utf-8")
    assert onboard._posix_add_path(Path("/x/bin"), "user") is True
    assert (tmp_path / ".profile").read_text(encoding="utf-8").count("/x/bin") == 1


def test_posix_add_path_global_with_sudo(monkeypatch, tmp_path):
    monkeypatch.setattr(sys, "platform", "linux")
    monkeypatch.setattr(onboard, "is_admin", lambda: False)
    monkeypatch.setattr(onboard.shutil, "which", lambda exe: "/usr/bin/sudo" if exe == "sudo" else None)
    calls = []
    monkeypatch.setattr(onboard.subprocess, "run", lambda argv, **kw: calls.append(argv))
    assert onboard._posix_add_path(Path("/usr/local/bin"), "global") is True
    assert calls and calls[0][0] == "sudo"


def test_add_to_path_windows_dispatch(monkeypatch):
    monkeypatch.setattr(sys, "platform", "win32")
    monkeypatch.setattr(onboard, "_windows_add_path", lambda d, s: True)
    assert onboard.add_to_path(Path(r"C:\bin")) is True


def test_set_powershell_policy_failure(monkeypatch):
    monkeypatch.setattr(sys, "platform", "win32")
    monkeypatch.setattr(onboard.subprocess, "run",
                        lambda *a, **kw: (_ for _ in ()).throw(OSError("no ps")))
    assert onboard._set_powershell_policy() is False


@unittest.skipUnless(sys.platform == "win32", "Windows-only test")
def test_python_command_variants(monkeypatch):
    monkeypatch.setattr(onboard, "_which", lambda c: (c[0], c[1]) if c[0] == "py" else None)
    assert onboard._python_command() == ("py", ("-3",))
    monkeypatch.setattr(onboard, "_which", lambda c: None)
    assert onboard._python_command() == (onboard.sys.executable, ())


@unittest.skipUnless(sys.platform == "win32", "Windows-only test")
def test_entrypoints_frozen(monkeypatch, tmp_path):
    exe = tmp_path / "nupm.exe"
    exe.write_bytes(b"MZ")
    (tmp_path / "novium.exe").write_bytes(b"MZ")
    monkeypatch.setattr(onboard, "is_frozen", lambda: True)
    monkeypatch.setattr(onboard.sys, "executable", str(exe))
    nupm, novium = onboard._entrypoints()
    assert nupm == exe
    assert novium == tmp_path / "novium.exe"


def test_install_shell_profiles(monkeypatch, tmp_path):
    monkeypatch.setattr(Path, "home", classmethod(lambda cls: tmp_path))
    profiles = onboard.install_shell_profiles(["bash", "bogus"])
    assert len(profiles) == 1
    assert profiles[0].is_file()


def test_register_decline_and_dry_run(monkeypatch, tmp_path):
    monkeypatch.setattr(sys, "platform", "linux")
    info = onboard.register(scope="user", dry_run=True)
    assert info["verified"] is False
    monkeypatch.setattr(onboard.shutil, "which", lambda c: None)
    info = onboard.register(scope="user", yes=False, confirm=lambda _p: False)
    assert info["launchers"] == []


def test_register_policy_change(monkeypatch, tmp_path):
    monkeypatch.setattr(sys, "platform", "win32")
    monkeypatch.setattr(Path, "home", classmethod(lambda cls: tmp_path))
    monkeypatch.setattr(onboard, "bin_dir", lambda scope="user": tmp_path / "bin")
    monkeypatch.setattr(onboard, "install_shell_profiles", lambda *a, **k: [])
    source = tmp_path / "novium-upm.py"
    source.write_text("# entry\n", encoding="utf-8")
    monkeypatch.setattr(onboard, "_entrypoints", lambda: (source, source))
    monkeypatch.setattr(onboard, "powershell_execution_policy", lambda: "Restricted")
    monkeypatch.setattr(onboard, "_set_powershell_policy", lambda: True)
    monkeypatch.setattr(onboard, "add_to_path", lambda *a: True)
    # Pin the interpreter: on CI `python` is on PATH, so register() would probe
    # it through the stubbed subprocess.run below (which has no stdout).
    monkeypatch.setattr(onboard, "_python_command", lambda: (sys.executable, ()))
    monkeypatch.setattr(onboard.subprocess, "run", lambda *a, **kw: type(
        "P", (), {"returncode": 0, "stdout": "", "stderr": ""})())
    info = onboard.register(scope="user", shells=["powershell"], yes=True)
    assert info["policy"] == "remotesigned"
    assert (tmp_path / "bin" / "nupm.cmd").is_file()


def test_run_setup_real_scan_with_mocks(monkeypatch):
    monkeypatch.setattr(onboard, "_which", lambda c: None)
    monkeypatch.setattr(onboard.subprocess, "run", lambda *a, **kw: type(
        "P", (), {"returncode": 0})())
    result = onboard.run_setup(scope="user", only=["git"], include_optional=False,
                               yes=True, dry_run=True, no_register=True)
    assert result["plan"][0]["key"] == "git"
    assert result["registered"] == {}
