"""Tests for fresh-PC onboarding (v1.4)."""
from __future__ import annotations

import sys
from pathlib import Path
from unittest import mock

from nupm import onboard, ux


class _Proc:
    def __init__(self, returncode: int = 0, stdout: str = "", stderr: str = ""):
        self.returncode = returncode
        self.stdout = stdout
        self.stderr = stderr


def test_parse_version():
    assert onboard.parse_version("Python 3.12.1") == (3, 12, 1)
    assert onboard.parse_version("git version 2.43.0.windows.1") == (2, 43, 0)
    assert onboard.parse_version("garbage") == ()


def test_requirements_catalogue():
    reqs = onboard.requirements()
    assert set(onboard.CORE) <= set(reqs)
    assert set(onboard.OPTIONAL) <= set(reqs)
    assert reqs["python"].required
    assert reqs["python"].min_version == (3, 10)
    assert reqs["python"].steps_for("windows", "user")
    assert reqs["python"].steps_for("linux", "global")


def test_uv_is_an_onboarding_target():
    reqs = onboard.requirements()
    assert "uv" in reqs
    assert "uv" in onboard.OPTIONAL
    assert reqs["uv"].steps_for("windows", "user")
    assert reqs["uv"].steps_for("linux", "user")


def test_scan_respects_only(monkeypatch):
    monkeypatch.setattr(onboard, "_which",
                        lambda candidate: ("python3", ()) if candidate[0] == "python3" else None)
    monkeypatch.setattr(onboard, "_run", lambda argv: "Python 3.12.4")
    found = onboard.scan(only=["python"])
    assert list(found) == ["python"]
    assert found["python"]["installed"] is True
    assert found["python"]["ok"] is True
    assert found["python"]["version"] == "3.12.4"


def test_scan_missing_and_outdated(monkeypatch):
    monkeypatch.setattr(onboard, "_which", lambda candidate: None)
    found = onboard.scan(only=["python", "git"])
    assert found["python"]["installed"] is False
    plan = onboard.build_plan(found)
    assert [a.key for a in plan] == ["python", "git"]
    assert all(a.kind == "install" for a in plan)

    monkeypatch.setattr(onboard, "_which", lambda candidate: ("python", ()) if candidate[0] == "python" else None)
    monkeypatch.setattr(onboard, "_run", lambda argv: "Python 3.8.10")
    found = onboard.scan(only=["python"])
    plan = onboard.build_plan(found)
    assert plan[0].kind == "upgrade"
    assert plan[0].current == "3.8.10"


def test_apply_plan_dry_run_never_executes(monkeypatch):
    calls = []

    def fake_run(argv, **kwargs):
        calls.append(argv)
        return _Proc()

    monkeypatch.setattr(onboard, "_which", lambda candidate: None)
    monkeypatch.setattr(onboard.subprocess, "run", fake_run)
    plan = onboard.build_plan(onboard.scan(only=["git"]))
    result = onboard.apply_plan(plan, yes=True, dry_run=True)
    assert result["applied"]
    assert calls == []


def test_apply_plan_respects_decline(monkeypatch):
    monkeypatch.setattr(onboard, "is_admin", lambda: True)
    monkeypatch.setattr(onboard, "_which", lambda candidate: None)
    calls = []
    monkeypatch.setattr(onboard.subprocess, "run",
                        lambda argv, **kw: calls.append(argv) or _Proc())
    plan = onboard.build_plan(onboard.scan(only=["git"]), scope="user")
    result = onboard.apply_plan(plan, yes=False, confirm=lambda prompt: False)
    assert result["skipped"] == ["git"]
    assert calls == []


def test_bin_dir_scopes(monkeypatch):
    monkeypatch.setattr(sys, "platform", "linux")
    assert onboard.bin_dir("user") == Path.home() / ".local" / "bin"
    assert onboard.bin_dir("global") == Path("/usr/local/bin")
    assert onboard.install_dir("global") == Path("/usr/local/lib/novium")


def test_write_launchers_for_source_checkout(tmp_path, monkeypatch):
    monkeypatch.setattr(sys, "platform", "linux")
    source = tmp_path / "novium-upm.py"
    source.write_text("# entry\n", encoding="utf-8")
    monkeypatch.setattr(onboard, "_entrypoints", lambda: (source, source))
    monkeypatch.setattr(onboard, "_python_command", lambda: ("python3", ()))
    written = onboard.write_launchers(tmp_path / "bin")
    names = {p.name for p in written}
    assert {"nupm", "novium", "novium-upm"} <= names
    body = (tmp_path / "bin" / "nupm").read_text(encoding="utf-8")
    assert "python3" in body and str(source) in body


def test_register_dry_run_reports_paths(monkeypatch):
    monkeypatch.setattr(sys, "platform", "linux")
    info = onboard.register(scope="user", dry_run=True, shells=["bash"])
    assert info["verified"] is False
    assert info["bin_dir"] == str(Path.home() / ".local" / "bin")
    assert info["launchers"] == []


def test_run_setup_orchestrates(monkeypatch):
    monkeypatch.setattr(onboard, "scan", lambda **kw: {})
    seen = {}
    monkeypatch.setattr(onboard, "build_plan", lambda *a, **kw: [])
    monkeypatch.setattr(onboard, "apply_plan", lambda *a, **kw: {"applied": []})
    monkeypatch.setattr(onboard, "register", lambda **kw: seen.update(kw) or {"verified": True})
    result = onboard.run_setup(scope="global", no_register=False, yes=True)
    assert result["registered"]["verified"] is True
    assert seen["scope"] == "global"


def test_color_helpers_respect_no_color(monkeypatch):
    monkeypatch.delenv("FORCE_COLOR", raising=False)
    monkeypatch.setenv("NO_COLOR", "1")
    assert ux.color_enabled() is False
    assert ux.red("boom") == "boom"
    assert ux.mark("nupm: error: boom", "boom", "red") == "nupm: error: boom"


def test_color_helpers_with_force_color(monkeypatch):
    monkeypatch.delenv("NO_COLOR", raising=False)
    monkeypatch.setenv("FORCE_COLOR", "1")
    assert ux.color_enabled() is True
    assert "\033[31m" in ux.red("boom")
    marked = ux.mark("unknown command 'instl'", "instl", "bold", "red")
    assert "\033[1m" in marked and "instl" in marked


def test_error_keeps_contiguous_substring(monkeypatch, capsys):
    monkeypatch.setenv("FORCE_COLOR", "1")
    monkeypatch.delenv("NO_COLOR", raising=False)
    ux.error("boom", hint="nupm doctor")
    err = capsys.readouterr().err
    assert "nupm: error: boom" in err
    assert "Try:" in err


# ---------------------------------------------------------------------------
# v1.4 coordination branches (kept intentionally mock-heavy: no installs run)
# ---------------------------------------------------------------------------

def test_probe_cache_and_failure(monkeypatch):
    onboard._PROBE_CACHE.clear()
    calls = []

    def fake(argv, **kwargs):
        calls.append(argv)
        return _Proc(stdout="Python 3.12.0")

    monkeypatch.setattr(onboard.subprocess, "run", fake)
    assert onboard._run(("python", "-V")) == "Python 3.12.0\n"
    assert onboard._run(("python", "-V")) == "Python 3.12.0\n"
    assert len(calls) == 1
    monkeypatch.setattr(onboard.subprocess, "run",
                        lambda *a, **kw: (_ for _ in ()).throw(OSError("boom")))
    assert onboard._run(("missing", "-V")) == ""


def test_detect_missing_python_has_note(monkeypatch):
    monkeypatch.setattr(onboard, "is_frozen", lambda: True)
    monkeypatch.setattr(onboard, "_which", lambda candidate: None)
    info = onboard.detect(onboard.requirements()["python"])
    assert info["installed"] is False
    assert "bundle" in info["note"]


def test_build_plan_optional_rows(monkeypatch):
    monkeypatch.setattr(onboard, "_which", lambda candidate: ("cmake", ()))
    monkeypatch.setattr(onboard, "_run", lambda argv: "cmake version 3.28.0")
    found = onboard.scan(only=["cmake"])
    assert onboard.build_plan(found) == []
    assert onboard.build_plan(found, include_optional=True)[0].kind == "optional"


def test_prepare_elevation(monkeypatch):
    step = onboard.InstallStep(("apt-get", "install", "-y", "git"), requires_admin=True)
    monkeypatch.setattr(onboard, "is_admin", lambda: False)
    monkeypatch.setattr(onboard.shutil, "which", lambda exe: "/usr/bin/sudo" if exe == "sudo" else None)
    argv, needed = onboard._prepare(step, "global")
    assert argv[0] == "sudo" and needed is False
    monkeypatch.setattr(onboard.shutil, "which", lambda exe: None)
    _argv, needed = onboard._prepare(step, "global")
    assert needed is True
    monkeypatch.setattr(onboard, "is_admin", lambda: True)
    assert onboard._prepare(step, "global") == (step.command, False)


def test_apply_plan_reports_progress(monkeypatch):
    step = onboard.InstallStep(("winget", "install", "Git.Git"))
    action = onboard.Action("git", "git", "install", "missing", "present", "why", (step,))
    monkeypatch.setattr(onboard.subprocess, "run",
                        lambda *a, **kw: _Proc())
    seen = []
    onboard.apply_plan([action], yes=True, progress=lambda d, t: seen.append((d, t)))
    assert (0, 1) in seen and (1, 1) in seen


def test_apply_plan_runs_approved_step_and_reports_failure(monkeypatch):
    step = onboard.InstallStep(("winget", "install", "Git.Git"))
    action = onboard.Action("git", "git", "install", "missing", "present", "why", (step,))
    calls = []
    monkeypatch.setattr(onboard.subprocess, "run",
                        lambda argv, **kw: calls.append(argv) or _Proc())
    result = onboard.apply_plan([action], yes=True)
    assert result["applied"] == ["git"] and calls

    monkeypatch.setattr(onboard.subprocess, "run", lambda argv, **kw: _Proc(returncode=3))
    result = onboard.apply_plan([action], yes=True)
    assert result["failed"][0]["code"] == 3


def test_apply_plan_manual_step(monkeypatch):
    action = onboard.Action("git", "git", "install", "missing", "present", "why",
                            (onboard._manual("install git manually"),))
    result = onboard.apply_plan([action], yes=True)
    assert result["skipped"] == ["git"]


def test_windows_launchers_prefer_frozen_exe(tmp_path, monkeypatch):
    monkeypatch.setattr(sys, "platform", "win32")
    exe = tmp_path / "nupm.exe"
    exe.write_bytes(b"MZ")
    monkeypatch.setattr(onboard, "_entrypoints", lambda: (exe, exe))
    written = onboard.write_launchers(tmp_path / "bin")
    names = {p.name for p in written if p.suffix in (".cmd", ".ps1")}
    assert {"nupm.cmd", "nupm.ps1", "novium.cmd", "novium.ps1"} <= names
    cmd = (tmp_path / "bin" / "nupm.cmd").read_text(encoding="utf-8")
    assert str(tmp_path / "bin" / "nupm.exe") in cmd


def test_windows_add_to_path_registry(monkeypatch):
    monkeypatch.setattr(sys, "platform", "win32")
    fake_reg = mock.MagicMock()
    fake_reg.QueryValueEx.return_value = ("C:\\existing", 2)
    monkeypatch.setitem(sys.modules, "winreg", fake_reg)
    assert onboard._windows_add_path(Path("C:\\Novium\\bin"), "user") is True
    fake_reg.SetValueEx.assert_called_once()
    # Already present -> no write.
    fake_reg.reset_mock()
    fake_reg.QueryValueEx.return_value = ("C:\\Novium\\bin", 2)
    assert onboard._windows_add_path(Path("C:\\Novium\\bin"), "user") is True
    fake_reg.SetValueEx.assert_not_called()


def test_posix_add_path_and_profiles(tmp_path, monkeypatch):
    monkeypatch.setattr(sys, "platform", "linux")
    monkeypatch.setattr(Path, "home", classmethod(lambda cls: tmp_path))
    assert onboard._posix_add_path(Path("/usr/local/novium/bin"), "user") is True
    assert "novium" in (tmp_path / ".profile").read_text(encoding="utf-8")
    monkeypatch.setattr(onboard, "is_admin", lambda: False)
    monkeypatch.setattr(onboard.shutil, "which", lambda exe: None)
    assert onboard._posix_add_path(Path("/usr/local/bin"), "global") is False
    assert onboard.add_to_path(Path("/usr/local/bin"), "user") is True


def test_powershell_policy_helpers(monkeypatch):
    monkeypatch.setattr(sys, "platform", "win32")
    monkeypatch.setattr(onboard, "_run", lambda argv: "Restricted\n")
    assert onboard.powershell_execution_policy() == "Restricted"
    monkeypatch.setattr(onboard, "_run", lambda argv: "")
    assert onboard.powershell_execution_policy() == "unknown"
    monkeypatch.setattr(sys, "platform", "linux")
    assert onboard.powershell_execution_policy() == "n/a"
    monkeypatch.setattr(sys, "platform", "win32")
    monkeypatch.setattr(onboard.subprocess, "run", lambda *a, **kw: _Proc())
    assert onboard._set_powershell_policy() is True


def test_register_full_flow(tmp_path, monkeypatch):
    monkeypatch.setattr(sys, "platform", "linux")
    monkeypatch.setattr(Path, "home", classmethod(lambda cls: tmp_path))
    source = tmp_path / "novium-upm.py"
    source.write_text("# entry\n", encoding="utf-8")
    monkeypatch.setattr(onboard, "_entrypoints", lambda: (source, source))
    monkeypatch.setattr(onboard, "_python_command", lambda: ("python3", ()))
    monkeypatch.setattr(onboard, "powershell_execution_policy", lambda: "n/a")
    monkeypatch.setattr(onboard.subprocess, "run", lambda *a, **kw: _Proc())
    info = onboard.register(scope="user", shells=["bash"], yes=True)
    assert info["path"] is True
    assert info["verified"] is True
    assert info["profiles"]


def test_default_shells(monkeypatch):
    monkeypatch.setattr(sys, "platform", "win32")
    assert onboard.default_shells() == ("powershell", "pwsh")
    monkeypatch.setattr(sys, "platform", "linux")
    assert onboard.default_shells() == ("bash", "zsh")


def test_run_setup_without_registration(monkeypatch):
    monkeypatch.setattr(onboard, "scan", lambda **kw: {})
    monkeypatch.setattr(onboard, "build_plan", lambda *a, **kw: [])
    monkeypatch.setattr(onboard, "apply_plan", lambda *a, **kw: {"applied": []})
    monkeypatch.setattr(onboard, "register",
                        lambda **kw: (_ for _ in ()).throw(AssertionError("must not register")))
    result = onboard.run_setup(no_register=True)
    assert result["registered"] == {}
