"""Optional native fast-path helper and install-progress plumbing."""
from __future__ import annotations

from scripts import build_accelerator as accel


def test_accelerator_skips_without_compiler(monkeypatch):
    monkeypatch.setattr(accel, "compiler", lambda: None)
    assert accel.main([]) == 0


def test_accelerator_reads_version():
    assert accel.project_version().startswith("1.4.")


def test_accelerator_source_is_pure_cpp():
    text = (accel.ROOT / "cpp" / "fastcli.cpp").read_text(encoding="utf-8")
    assert "NUPM_VERSION" in text
    assert "unknown command" in text
    assert "return 3;" in text  # fall through to Python


def test_launcher_wires_fast_helper():
    text = (accel.ROOT / "bin" / "nupm.cmd").read_text(encoding="utf-8")
    assert "nupm-fast.exe" in text
    assert "if errorlevel 3 goto python" in text


def test_release_workflow_builds_accelerator():
    text = (accel.ROOT / ".github" / "workflows" / "release.yml").read_text(
        encoding="utf-8")
    assert "python scripts/build_accelerator.py" not in text  # built by main builder


def test_fast_client_is_bundled_in_installer():
    builder = (accel.ROOT / "scripts" / "build_windows_installer.py").read_text(
        encoding="utf-8")
    assert "build_accelerator.main" in builder
    assert "fast_exe};bin" in builder
    installer = (accel.ROOT / "scripts" / "windows_installer.py").read_text(
        encoding="utf-8")
    assert "bundled_fast" in installer
    ps1 = (accel.ROOT / "scripts" / "install.ps1").read_text(encoding="utf-8")
    assert "nupm-fast.exe" in ps1
    assert "if errorlevel 3 goto python" in ps1
