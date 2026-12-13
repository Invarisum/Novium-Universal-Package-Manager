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


def test_compiler_prefers_cl_on_windows(monkeypatch):
    import sys as _sys

    monkeypatch.setattr(_sys, "platform", "win32")
    monkeypatch.delenv("NOVIUM_CXX", raising=False)
    monkeypatch.setattr(
        accel.shutil, "which",
        lambda name: {"g++": "C:/mingw64/bin/g++.EXE",
                      "cl": "C:/VS/VC/bin/cl.exe"}.get(name))
    assert accel.compiler() == ["C:/VS/VC/bin/cl.exe"]


def test_gcc_build_uses_static_runtime_flags(monkeypatch):
    import sys as _sys

    captured = {}

    def fake_run(args, **kw):
        captured["args"] = args
        return None

    monkeypatch.setattr(_sys, "platform", "win32")
    monkeypatch.setattr(accel, "compiler", lambda: ["C:/mingw64/bin/g++.EXE"])
    monkeypatch.setattr(accel.subprocess, "run", fake_run)
    assert accel.main([]) == 0
    args = captured["args"]
    assert "-static-libgcc" in args
    assert "-static-libstdc++" in args
    assert "-lws2_32" in args


def _craft_pe_with_imports(names):
    import struct

    data = bytearray(0x400)
    struct.pack_into("<I", data, 0x3C, 64)
    data[64:68] = b"PE\0\0"
    struct.pack_into("<H", data, 68 + 2, 1)      # num sections
    struct.pack_into("<H", data, 68 + 16, 240)   # optional header size
    opt = 68 + 20
    struct.pack_into("<H", data, opt, 0x20B)     # PE32+
    struct.pack_into("<II", data, opt + 112 + 8, 0x1000, 40)  # import dir
    sec = opt + 240
    struct.pack_into("<IIII", data, sec + 8, 0x1000, 0x1000, 0x1000, 0x200)
    # import descriptor at RVA 0x1000 (file 0x200); name at RVA 0x1100 (0x300)
    struct.pack_into("<I", data, 0x200 + 12, 0x1100)
    blob = b"\0".join(n.encode() for n in names) + b"\0"
    data[0x300:0x300 + len(blob)] = blob
    return bytes(data)


def test_dynamic_runtime_imports_detects_mingw(tmp_path):
    exe = tmp_path / "fake-fast.exe"
    exe.write_bytes(_craft_pe_with_imports(["libstdc++-6.dll", "KERNEL32.dll"]))
    bad = accel._dynamic_runtime_imports(exe)
    assert bad == ["libstdc++-6.dll"]


def test_dynamic_runtime_imports_clean(tmp_path):
    exe = tmp_path / "fake-fast.exe"
    exe.write_bytes(_craft_pe_with_imports(["KERNEL32.dll", "WS2_32.dll"]))
    assert accel._dynamic_runtime_imports(exe) == []
