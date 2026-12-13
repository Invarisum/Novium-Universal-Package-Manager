"""End-to-end checks for a PC with nothing installed."""
from __future__ import annotations

import json
import os
import subprocess
import sys
import unittest
from pathlib import Path

from nupm import onboard

REPO = Path(__file__).resolve().parent.parent


def test_installers_point_at_the_real_release_repo():
    for name in ("scripts/install.ps1", "scripts/install.sh"):
        text = (REPO / name).read_text(encoding="utf-8")
        assert "Invarisum/Novium-Universal-Package-Manager" in text
        assert "github.com/novium/nupm" not in text


def test_install_ps1_fresh_pc_guards():
    text = (REPO / "scripts/install.ps1").read_text(encoding="utf-8")
    assert "Fetch-Frozen" in text and "no Python found" in text
    assert "Complete-Setup" in text and "[switch]$Global" in text and "[switch]$Yes" in text
    assert "(Get-Command $py).Source" in text  # absolute interpreter in shims
    assert "Set-ExecutionPolicy" in text
    assert "Enable-ProfileScripts" in text
    assert "Install-Python" in text and "winget install --id Python.Python.3.13" in text
    assert "--scope user" in text
    assert "[switch]$NoPause" in text
    assert text.index("Enable-ProfileScripts\n[void](Find-Python)") > 0


def test_install_sh_fresh_pc_guards():
    text = (REPO / "scripts/install.sh").read_text(encoding="utf-8")
    assert "PY_PATH" in text and "exec \"${PY_PATH}\"" in text
    assert "finish_setup" in text and "--no-setup" in text and "--global" in text


def test_simulate_fresh_scan_marks_everything_missing():
    found = onboard.scan(simulate_fresh=True)
    assert set(found) == set(onboard.CORE) | set(onboard.OPTIONAL)
    assert all(not info["installed"] for info in found.values())


def test_simulate_fresh_plan_is_json_serializable(monkeypatch):
    monkeypatch.setattr(sys, "platform", "win32")
    result = onboard.run_setup(simulate_fresh=True, dry_run=True, no_register=True)
    encoded = json.dumps(result)
    assert "winget install" in encoded
    assert result["plan"][0]["kind"] == "install"


def test_refresh_path_adds_local_bin(monkeypatch, tmp_path):
    monkeypatch.setattr(sys, "platform", "linux")
    monkeypatch.setattr(Path, "home", classmethod(lambda cls: tmp_path))
    (tmp_path / ".local" / "bin").mkdir(parents=True)
    monkeypatch.setenv("PATH", "/usr/bin")
    onboard.refresh_path()
    assert str(tmp_path / ".local" / "bin") in os.environ["PATH"]


def test_windows_launcher_uses_exe_not_python(tmp_path, monkeypatch):
    monkeypatch.setattr(sys, "platform", "win32")
    exe = tmp_path / "nupm.exe"
    exe.write_bytes(b"MZ")
    (tmp_path / "novium.exe").write_bytes(b"MZ")
    monkeypatch.setattr(onboard, "is_frozen", lambda: True)
    monkeypatch.setattr(onboard.sys, "executable", str(exe))
    monkeypatch.setattr(onboard, "_entrypoints",
                        lambda: (exe, tmp_path / "novium.exe"))
    written = onboard.write_launchers(tmp_path / "bin")
    cmd = (tmp_path / "bin" / "nupm.cmd").read_text(encoding="utf-8")
    assert "nupm.exe" in cmd
    assert "novium-upm.py" not in cmd
    assert written


def test_setup_exe_fallback_calls_bundled_exe(tmp_path, monkeypatch):
    from scripts import windows_installer as wi

    bundle = tmp_path / "bundle"
    (bundle / "payload").mkdir(parents=True)
    (bundle / "bin").mkdir()
    (bundle / "bin" / "nupm.exe").write_bytes(b"MZ")
    (bundle / "bin" / "novium.exe").write_bytes(b"MZ")
    bin_dir = tmp_path / "bin"
    monkeypatch.setattr(wi, "bundle_root", lambda: bundle)
    monkeypatch.setattr(wi, "add_to_path", lambda _d: False)
    # Never let the installer write launcher copies into the real HOME; the
    # fallback dir must live under tmp_path.
    monkeypatch.setattr(wi, "fallback_path_dirs", lambda: [tmp_path / "fallback"])
    monkeypatch.setattr(wi, "register_uninstall_entry", lambda *a, **k: True)
    monkeypatch.setattr(wi, "enable_profile_scripts", lambda: False)
    monkeypatch.setattr(wi.subprocess, "run",
                        lambda *a, **kw: type("P", (), {"returncode": 0, "stdout": "nupm"})())
    rc = wi.install(tmp_path / "install", bin_dir, False, True)
    assert rc == 0
    cmd = (bin_dir / "nupm.cmd").read_text(encoding="utf-8")
    assert "nupm.exe" in cmd
    assert ".py" not in cmd
    assert (bin_dir / "nupm.ps1").is_file()


def test_build_clean_keeps_workdirs_when_caching(tmp_path, monkeypatch):
    from scripts import build_windows_installer as builder

    dist = tmp_path / "dist"
    work = tmp_path / "work"
    specs = tmp_path / "specs"
    for directory in (dist, work, specs):
        directory.mkdir()
        (directory / "marker").write_text("x", encoding="utf-8")
    monkeypatch.setattr(builder, "DIST", dist)
    monkeypatch.setattr(builder, "WORK", work)
    monkeypatch.setattr(builder, "SPECS", specs)
    monkeypatch.setattr(builder, "_USE_CACHE", True)
    builder._clean()
    assert work.is_dir() and specs.is_dir()
    assert dist.is_dir() and not (dist / "marker").exists()
    monkeypatch.setattr(builder, "_USE_CACHE", False)
    builder._clean()
    assert not work.exists() and not specs.exists()


def test_build_supports_pyinstaller_cache():
    text = (REPO / "scripts" / "build_windows_installer.py").read_text(encoding="utf-8")
    assert "NOVIUM_BUILD_CACHE" in text
    assert "--cache" in text
    assert "_USE_CACHE" in text


def test_installers_support_force_overwrite():
    ps1 = (REPO / "scripts" / "install.ps1").read_text(encoding="utf-8")
    sh = (REPO / "scripts" / "install.sh").read_text(encoding="utf-8")
    exe = (REPO / "scripts" / "windows_installer.py").read_text(encoding="utf-8")
    assert "[switch]$Force" in ps1 and "Remove-Item -LiteralPath $target -Recurse -Force" in ps1
    assert "NOVIUM_FORCE" in ps1 and "--force|--reinstall" in sh
    assert "rm -rf \"${INSTALL_DIR}\" \"${BIN_DIR}\"" in sh
    assert '"--force"' in exe and "shutil.rmtree(directory, ignore_errors=True)" in exe


def test_build_can_embed_python_runtime():
    text = (REPO / "scripts" / "build_windows_installer.py").read_text(encoding="utf-8")
    assert "NOVIUM_PYTHON_DIR" in text
    assert "payload/python" in text


def test_provision_python_from_bundled_payload(tmp_path, monkeypatch):
    from scripts import windows_installer as wi

    bundle = tmp_path / "bundle"
    bundled_py = bundle / "payload" / "python"
    bundled_py.mkdir(parents=True)
    (bundled_py / "python.exe").write_bytes(b"PY")
    (bundled_py / "python312.zip").write_bytes(b"ZIP")
    monkeypatch.setattr(wi, "bundle_root", lambda: bundle)
    result = wi.provision_python(tmp_path / "install", quiet=True)
    assert result == str(tmp_path / "install" / "Python" / "python.exe")
    assert (tmp_path / "install" / "Python" / "python312.zip").is_file()


def test_provision_python_no_interpreter_no_prompt(tmp_path, monkeypatch):
    from scripts import windows_installer as wi

    bundle = tmp_path / "bundle"
    bundle.mkdir()
    monkeypatch.setattr(wi, "bundle_root", lambda: bundle)
    monkeypatch.setattr(wi.shutil, "which", lambda name: None)
    monkeypatch.setattr(wi.sys.stdin, "isatty", lambda: False)

    def fail(*_a, **_kw):
        raise OSError("offline")

    monkeypatch.setattr(wi.urllib.request, "urlopen", fail)
    assert wi.provision_python(tmp_path / "install", quiet=False) == ""


@unittest.skipUnless(sys.platform == "win32", "Windows-only test")
def test_fallback_shim_dir_and_copy(tmp_path, monkeypatch):
    from scripts import windows_installer as wi

    windows_apps = tmp_path / "Microsoft" / "WindowsApps"
    monkeypatch.setenv("LOCALAPPDATA", str(tmp_path))
    monkeypatch.setenv("PATH", str(windows_apps) + ";" + str(tmp_path / "other"))
    assert wi.fallback_path_dir() == windows_apps

    bin_dir = tmp_path / "bin"
    bin_dir.mkdir()
    (bin_dir / "nupm.cmd").write_text("echo nupm", encoding="utf-8")
    monkeypatch.setenv("PATH", str(tmp_path / "other") + ";" + str(windows_apps))
    assert wi.ensure_command_visible(bin_dir, quiet=True) is True
    assert (windows_apps / "nupm.cmd").is_file()


def test_fallback_shim_dir_missing(monkeypatch):
    from scripts import windows_installer as wi

    monkeypatch.setenv("LOCALAPPDATA", "")
    monkeypatch.setenv("PATH", "/usr/bin")
    monkeypatch.setattr(Path, "home", classmethod(lambda cls: Path("/nonexistent")))
    assert wi.fallback_path_dir() is None


@unittest.skipUnless(sys.platform == "win32", "Windows-only test")
def test_force_disables_stale_pip_launcher(tmp_path, monkeypatch):
    from scripts import windows_installer as wi

    scripts = tmp_path / "Python313" / "Scripts"
    scripts.mkdir(parents=True)
    # No python.exe: the pip launcher points at a missing interpreter.
    launcher = scripts / "nupm.exe"
    launcher.write_bytes(b"stub")
    monkeypatch.setenv("PATH", str(scripts) + ";" + str(tmp_path))
    assert wi.disable_stale_pip_launcher() == scripts / "nupm.exe.bak"
    assert not launcher.exists()


@unittest.skipUnless(sys.platform == "win32", "Windows-only test")
def test_stale_pip_launcher_detection(tmp_path, monkeypatch):
    from scripts import windows_installer as wi

    scripts = tmp_path / "Python313" / "Scripts"
    scripts.mkdir(parents=True)
    (scripts / "nupm.exe").write_bytes(b"stub")
    monkeypatch.setenv("PATH", str(scripts) + ";" + str(tmp_path))
    # A tiny stub nupm.exe is always stale, even with python.exe next to it.
    assert wi.stale_pip_launcher() == scripts / "nupm.exe"
    (scripts.parent / "python.exe").write_bytes(b"PY")
    assert wi.stale_pip_launcher() == scripts / "nupm.exe"

    # A large nupm.exe (real PyInstaller bundle) is not stale.
    big = tmp_path / "Python314" / "Scripts"
    big.mkdir(parents=True)
    (big / "nupm.exe").write_bytes(b"\x00" * 2_000_000)
    monkeypatch.setenv("PATH", str(big) + ";" + str(tmp_path))
    assert wi.stale_pip_launcher() is None


def test_install_ps1_makes_nupm_resolvable():
    text = (REPO / "scripts/install.ps1").read_text(encoding="utf-8")
    assert "Ensure-CommandVisible" in text
    assert "Microsoft\\WindowsApps" in text


@unittest.skipUnless(sys.platform == "win32", "Windows-only test")
def test_cli_simulate_fresh_with_empty_path():
    env = dict(os.environ)
    env["PATH"] = ""
    env["NO_COLOR"] = "1"
    result = subprocess.run(
        [sys.executable, str(REPO / "nupm.py"), "setup", "--simulate-fresh", "--json"],
        capture_output=True, text=True, env=env, cwd=REPO, timeout=60,
    )
    assert result.returncode == 0, result.stderr
    payload = json.loads(result.stdout)
    assert payload["scan"]["python"]["installed"] is False
    assert payload["scan"]["git"]["installed"] is False
    assert any("winget install --id Python.Python.3.13" in step for step in payload["plan"][0]["steps"])
