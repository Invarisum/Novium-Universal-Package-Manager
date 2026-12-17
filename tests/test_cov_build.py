"""Hermetic coverage tests for the C ABI bridge, builders, actions and handlers.

Every subprocess / compiler invocation is mocked; nothing in this module ever
actually builds, installs or runs an external tool.  All filesystem state lives
under pytest's ``tmp_path``.
"""
from __future__ import annotations

import ctypes
import importlib
import json
import os
import sys
from pathlib import Path
from types import SimpleNamespace

import pytest

import nupm.cli as cli
import nupm.lockfile as lockfile
import nupm.smart as smart
import nupm.software as software
from nupm import actions, builders, ux
from nupm.bridge import c_abi
from nupm.bridge.abi_codes import (
    ABI_FUNCTIONS,
    NOVIUM_PKG_ERR_CHECKSUM,
    NOVIUM_PKG_ERR_CONFLICT,
    NOVIUM_PKG_ERR_GENERIC,
    NOVIUM_PKG_ERR_INVALID_ARG,
    NOVIUM_PKG_ERR_NOT_FOUND,
    NOVIUM_PKG_ERR_SECURITY,
    NOVIUM_PKG_OK,
)
from nupm.builders import BuildResult, ProjectBuilder
from nupm.handlers import (
    CAbiHandler,
    CrateHandler,
    DatasetHandler,
    HardwareHandler,
    LangHandler,
    ModelHandler,
    PythonHandler,
    SkillHandler,
    get_handler,
    registered_handlers,
)


# ---------------------------------------------------------------------------
# Shared helpers / fixtures
# ---------------------------------------------------------------------------
class _Pkg:
    """Minimal stand-in for a cached package record."""

    def __init__(self, name, version, kind="python", path="pkg", checksum="cs", metadata=None):
        self.name = name
        self.version = version
        self.kind = kind
        self.path = Path(path)
        self.checksum = checksum
        self.metadata = {} if metadata is None else metadata


class _Completed:
    """Stand-in for subprocess.CompletedProcess (return code only matters)."""

    def __init__(self, rc=0, stdout="", stderr=""):
        self.returncode = rc
        self.stdout = stdout
        self.stderr = stderr


def _patch_cache(monkeypatch, pkgs):
    """Replace ``c_abi.PackageCache`` with an in-memory fake."""

    class _Cache:
        def list_packages(self):
            return list(pkgs)

        @classmethod
        def default_cache_root(cls):
            return Path("C:/fake/nupm-cache")

    monkeypatch.setattr(c_abi, "PackageCache", _Cache)
    return _Cache


@pytest.fixture(autouse=True)
def _quiet_and_hermetic(monkeypatch):
    """Silence UX notes and stub the tool-probe done by ``detect_run_plan``."""
    monkeypatch.setattr(ux, "note", lambda *a, **k: None)
    monkeypatch.setattr(software, "scan", lambda *a, **k: {})


def _write_manifest(d: Path, **extra) -> None:
    data = {
        "name": "app",
        "version": "1.0.0",
        "edition": "2026",
        "kind": "lang",
        "description": "test project",
        "license": "MIT",
    }
    data.update(extra)
    (d / "novium.json").write_text(json.dumps(data), encoding="utf-8")


def _patch_smart(monkeypatch, *, plan=None, sync_rc=0, shell_rc=0):
    """Patch the smart helpers used by the action layer; record all calls."""
    calls = {"sync": [], "shell": [], "stamp": []}

    def fake_sync(project_dir, registry_url=""):
        calls["sync"].append((project_dir, registry_url))
        return sync_rc

    def fake_shell(cmd, cwd, env=None):
        calls["shell"].append((cmd, cwd, env))
        return shell_rc

    monkeypatch.setattr(smart, "ensure_synced", fake_sync)
    monkeypatch.setattr(smart, "_run_shell", fake_shell)
    monkeypatch.setattr(smart, "stamp_lockfile", lambda p: calls["stamp"].append(p))
    if plan is not None:
        monkeypatch.setattr(smart, "detect_run_plan", lambda p: dict(plan))
    return calls


# ---------------------------------------------------------------------------
# nupm/bridge/c_abi.py
# ---------------------------------------------------------------------------
def test_abi_codes_and_exports():
    assert NOVIUM_PKG_OK == 0
    assert NOVIUM_PKG_ERR_GENERIC == -1
    assert NOVIUM_PKG_ERR_NOT_FOUND == -2
    assert NOVIUM_PKG_ERR_CONFLICT == -3
    assert NOVIUM_PKG_ERR_CHECKSUM == -4
    assert NOVIUM_PKG_ERR_SECURITY == -5
    assert NOVIUM_PKG_ERR_INVALID_ARG == -6
    assert "novium_pkg_verify" in ABI_FUNCTIONS
    assert set(c_abi.__all__) == {
        "ABI_FUNCTIONS",
        "NOVIUM_PKG_ERR_CHECKSUM",
        "NOVIUM_PKG_ERR_CONFLICT",
        "NOVIUM_PKG_ERR_GENERIC",
        "NOVIUM_PKG_ERR_INVALID_ARG",
        "NOVIUM_PKG_ERR_NOT_FOUND",
        "NOVIUM_PKG_ERR_SECURITY",
        "NOVIUM_PKG_OK",
    }


def test_pkg_list_serializes_all_fields(monkeypatch):
    pkgs = [
        _Pkg("alpha", "1.0.0", "python", "C:\\pkgs\\alpha", "sum1", {"description": "first"}),
        _Pkg("beta", "2.0.0", "model", "/pkgs/beta", "sum2"),
    ]
    _patch_cache(monkeypatch, pkgs)
    data = json.loads(c_abi.pkg_list())
    assert data == [
        {
            "name": "alpha",
            "version": "1.0.0",
            "kind": "python",
            "path": "C:/pkgs/alpha",
            "checksum": "sum1",
        },
        {
            "name": "beta",
            "version": "2.0.0",
            "kind": "model",
            "path": "/pkgs/beta",
            "checksum": "sum2",
        },
    ]


def test_pkg_search_matches_name_and_description(monkeypatch):
    pkgs = [
        _Pkg("CoreEngine", "1.0.0", metadata={"description": "fast runtime"}),
        _Pkg("helper", "1.0.0", metadata={"description": "A CORE utility"}),
        _Pkg("other", "1.0.0"),
    ]
    _patch_cache(monkeypatch, pkgs)
    hits = json.loads(c_abi.pkg_search("CORE"))
    assert [h["name"] for h in hits] == ["CoreEngine", "helper"]
    assert hits[0]["description"] == "fast runtime"
    assert hits[1]["description"] == "A CORE utility"
    assert json.loads(c_abi.pkg_search("missing")) == []


def test_pkg_info_returns_latest_metadata(monkeypatch):
    pkgs = [
        _Pkg("dup", "1.0.0", metadata={"version_meta": "old"}),
        _Pkg("dup", "3.0.0", metadata={"version_meta": "new"}),
        _Pkg("dup", "2.0.0", metadata={"version_meta": "mid"}),
        _Pkg("other", "1.0.0", metadata={"x": 1}),
    ]
    _patch_cache(monkeypatch, pkgs)
    assert json.loads(c_abi.pkg_info("dup")) == {"version_meta": "new"}
    assert c_abi.pkg_info("absent") == ""


def test_pkg_install_specs_and_errors(monkeypatch, tmp_path):
    seen = []

    def fake_execute(project_dir, package_spec=None):
        seen.append((project_dir, package_spec))
        return 0

    monkeypatch.setattr(cli, "execute_install", fake_execute)
    assert c_abi.pkg_install("foo", "1.2.0", tmp_path) == NOVIUM_PKG_OK
    assert c_abi.pkg_install("foo", "*", tmp_path) == NOVIUM_PKG_OK
    assert c_abi.pkg_install("foo", None, tmp_path) == NOVIUM_PKG_OK
    assert [s[1] for s in seen] == ["foo@1.2.0", "foo", "foo"]
    assert seen[0][0] == tmp_path.resolve()

    monkeypatch.setattr(cli, "execute_install", lambda *a, **k: 5)
    assert c_abi.pkg_install("foo", None, tmp_path) == NOVIUM_PKG_ERR_GENERIC

    def boom(*a, **k):
        raise RuntimeError("install exploded")

    monkeypatch.setattr(cli, "execute_install", boom)
    assert c_abi.pkg_install("foo", None, tmp_path) == NOVIUM_PKG_ERR_GENERIC


def test_pkg_publish_success_default_registry_and_error(monkeypatch, tmp_path):
    calls = []

    class _Registry:
        @staticmethod
        def publish_local(p_dir, reg_path, version_override=None):
            calls.append((p_dir, reg_path, version_override))

    monkeypatch.setattr(c_abi, "PackageRegistry", _Registry)
    assert c_abi.pkg_publish(tmp_path, "2.0.0", tmp_path / "reg") == NOVIUM_PKG_OK
    assert calls[-1] == (tmp_path.resolve(), (tmp_path / "reg").resolve(), "2.0.0")

    _patch_cache(monkeypatch, [])
    assert c_abi.pkg_publish(tmp_path) == NOVIUM_PKG_OK
    assert calls[-1][1] == Path("C:/fake/nupm-cache/local-registry")
    assert calls[-1][2] is None

    class _BadRegistry:
        @staticmethod
        def publish_local(*a, **k):
            raise RuntimeError("publish failed")

    monkeypatch.setattr(c_abi, "PackageRegistry", _BadRegistry)
    assert c_abi.pkg_publish(tmp_path) == NOVIUM_PKG_ERR_GENERIC


def test_copy_to_c_buffer_all_destination_kinds():
    text = "hello"

    assert c_abi._copy_to_c_buffer(text, None, 64) == NOVIUM_PKG_ERR_INVALID_ARG
    assert c_abi._copy_to_c_buffer(text, ctypes.create_string_buffer(64), 0) == (
        NOVIUM_PKG_ERR_INVALID_ARG
    )
    assert c_abi._copy_to_c_buffer(text, ctypes.create_string_buffer(64), -1) == (
        NOVIUM_PKG_ERR_INVALID_ARG
    )
    assert c_abi._copy_to_c_buffer(text, ctypes.create_string_buffer(4), 4) == (
        NOVIUM_PKG_ERR_INVALID_ARG
    )

    buf = ctypes.create_string_buffer(64)
    assert c_abi._copy_to_c_buffer(text, buf, 64) == NOVIUM_PKG_OK
    assert buf.value == b"hello"

    addr_buf = ctypes.create_string_buffer(64)
    address = ctypes.addressof(addr_buf)
    assert c_abi._copy_to_c_buffer(text, address, 64) == NOVIUM_PKG_OK
    assert addr_buf.value == b"hello"

    plain = (ctypes.c_ubyte * 64)()
    assert c_abi._copy_to_c_buffer(text, plain, 64) == NOVIUM_PKG_OK
    assert bytes(plain[:5]) == b"hello"

    class _RawBuf(ctypes.c_ubyte * 64):
        pass

    with_raw = _RawBuf()
    with_raw.raw = bytearray(64)
    assert c_abi._copy_to_c_buffer(text, with_raw, 64) == NOVIUM_PKG_OK
    assert bytes(with_raw[:5]) == b"hello"
    assert with_raw.raw[5] == 0


def test_decode_c_string_variants():
    assert c_abi._decode_c_string(None) == ""
    assert c_abi._decode_c_string(b"bytes") == "bytes"
    assert c_abi._decode_c_string("text") == "text"
    assert c_abi._decode_c_string(ctypes.c_char_p(b"cstr")) == "cstr"
    assert c_abi._decode_c_string(SimpleNamespace(value="obj")) == "obj"
    assert c_abi._decode_c_string(123) == "123"


def test_novium_pkg_install_decodes_and_validates(monkeypatch):
    seen = []

    def fake_pkg_install(name, version_req, project_dir):
        seen.append((name, version_req, project_dir))
        return NOVIUM_PKG_OK

    monkeypatch.setattr(c_abi, "pkg_install", fake_pkg_install)
    assert c_abi.novium_pkg_install(b"pkg", b"1.0", b"/proj") == NOVIUM_PKG_OK
    assert seen[-1] == ("pkg", "1.0", "/proj")
    assert c_abi.novium_pkg_install(b"pkg", None, None) == NOVIUM_PKG_OK
    assert seen[-1] == ("pkg", "*", ".")
    assert c_abi.novium_pkg_install(b"", None, None) == NOVIUM_PKG_ERR_INVALID_ARG
    assert c_abi.novium_pkg_install(None, None, None) == NOVIUM_PKG_ERR_INVALID_ARG


def test_novium_pkg_list_search_info_buffers(monkeypatch):
    monkeypatch.setattr(c_abi, "pkg_list", lambda: '["list"]')
    monkeypatch.setattr(c_abi, "pkg_search", lambda q: json.dumps([q]))
    monkeypatch.setattr(c_abi, "pkg_info", lambda n: '{"name": "x"}' if n == "x" else "")

    out = ctypes.create_string_buffer(256)
    assert c_abi.novium_pkg_list(out, len(out)) == NOVIUM_PKG_OK
    assert json.loads(out.value) == ["list"]

    assert c_abi.novium_pkg_search(b"query", out, len(out)) == NOVIUM_PKG_OK
    assert json.loads(out.value) == ["query"]

    assert c_abi.novium_pkg_info(b"x", out, len(out)) == NOVIUM_PKG_OK
    assert json.loads(out.value) == {"name": "x"}
    assert c_abi.novium_pkg_info(b"missing", out, len(out)) == NOVIUM_PKG_ERR_NOT_FOUND
    assert c_abi.novium_pkg_info(None, out, len(out)) == NOVIUM_PKG_ERR_INVALID_ARG


def test_novium_pkg_publish_decodes_pointers(monkeypatch):
    seen = []
    monkeypatch.setattr(
        c_abi,
        "pkg_publish",
        lambda proj, ver: seen.append((proj, ver)) or NOVIUM_PKG_OK,
    )
    assert c_abi.novium_pkg_publish(b"/proj", b"3.0") == NOVIUM_PKG_OK
    assert seen[-1] == ("/proj", "3.0")
    assert c_abi.novium_pkg_publish(None, None) == NOVIUM_PKG_OK
    assert seen[-1] == (".", None)


def test_pkg_verify_all_outcomes(monkeypatch, tmp_path):
    monkeypatch.setattr(lockfile.Lockfile, "load", staticmethod(lambda p: None))
    assert c_abi.pkg_verify(tmp_path) == NOVIUM_PKG_ERR_NOT_FOUND

    monkeypatch.setattr(
        lockfile.Lockfile,
        "load",
        staticmethod(lambda p: SimpleNamespace(verify_checksums=lambda: ["problem"])),
    )
    assert c_abi.pkg_verify(tmp_path) == NOVIUM_PKG_ERR_CHECKSUM

    monkeypatch.setattr(
        lockfile.Lockfile,
        "load",
        staticmethod(lambda p: SimpleNamespace(verify_checksums=lambda: [])),
    )
    assert c_abi.pkg_verify(tmp_path) == NOVIUM_PKG_OK


def test_novium_pkg_verify_decodes_project(monkeypatch):
    seen = []
    monkeypatch.setattr(
        c_abi, "pkg_verify", lambda proj: seen.append(proj) or NOVIUM_PKG_OK
    )
    assert c_abi.novium_pkg_verify(b"/proj") == NOVIUM_PKG_OK
    assert seen[-1] == "/proj"
    assert c_abi.novium_pkg_verify(None) == NOVIUM_PKG_OK
    assert seen[-1] == "."


# ---------------------------------------------------------------------------
# nupm/builders.py
# ---------------------------------------------------------------------------
def test_detect_build_system_priority(tmp_path):
    assert ProjectBuilder.detect_build_system(tmp_path) == "generic"
    for marker in (
        "CMakeLists.txt",
        "Cargo.toml",
        "go.mod",
        "pyproject.toml",
        "setup.py",
    ):
        (tmp_path / marker).write_text("", encoding="utf-8")
    # CMake wins when several markers coexist.
    assert ProjectBuilder.detect_build_system(tmp_path) == "cmake"
    (tmp_path / "CMakeLists.txt").unlink()
    assert ProjectBuilder.detect_build_system(tmp_path) == "cargo"
    (tmp_path / "Cargo.toml").unlink()
    assert ProjectBuilder.detect_build_system(tmp_path) == "go"
    (tmp_path / "go.mod").unlink()
    assert ProjectBuilder.detect_build_system(tmp_path) == "python"


def test_build_dispatches_to_every_system(monkeypatch, tmp_path):
    sentinels = {
        "cmake": BuildResult(True, 0, "cmake", "", []),
        "cargo": BuildResult(True, 0, "cargo", "", []),
        "go": BuildResult(True, 0, "go", "", []),
        "python": BuildResult(True, 0, "python", "", []),
    }
    called = []

    for system in sentinels:
        monkeypatch.setattr(
            ProjectBuilder,
            f"_build_{system}",
            classmethod(lambda cls, *a, _s=system, **k: called.append(_s) or sentinels[_s]),
        )
    for system in sentinels:
        assert ProjectBuilder.build(tmp_path, system=system) is sentinels[system]
    assert called == ["cmake", "cargo", "go", "python"]

    (tmp_path / "Cargo.toml").write_text("", encoding="utf-8")
    assert ProjectBuilder.build(tmp_path) is sentinels["cargo"]
    assert called[-1] == "cargo"

    assert ProjectBuilder.build(tmp_path, system="generic").system == "none"
    assert ProjectBuilder.build(tmp_path, system="generic").output == (
        "No specific build system needed."
    )


def test_run_cmd_captures_output_and_handles_exception(monkeypatch, tmp_path):
    monkeypatch.setattr(
        builders.subprocess,
        "run",
        lambda *a, **k: _Completed(0, "stdout", "stderr"),
    )
    assert ProjectBuilder._run_cmd(["tool"], tmp_path) == (0, "stdout\nstderr")

    def boom(*a, **k):
        raise OSError("missing tool")

    monkeypatch.setattr(builders.subprocess, "run", boom)
    rc, out = ProjectBuilder._run_cmd(["tool"], tmp_path)
    assert rc == -1
    assert "missing tool" in out


def test_build_cmake_configure_failure(monkeypatch, tmp_path):
    monkeypatch.setattr(ProjectBuilder, "_run_cmd", classmethod(
        lambda cls, args, cwd: (9, "configure broke") if "--build" not in args else (0, "")
    ))
    res = ProjectBuilder._build_cmake(tmp_path, "debug", "Ninja")
    assert res.success is False
    assert res.returncode == 9
    assert res.system == "cmake"
    assert "CMake configure failed" in res.output
    assert res.artifacts == []
    assert (tmp_path / "build").is_dir()


def test_build_cmake_success_discovers_artifacts(monkeypatch, tmp_path):
    build = tmp_path / "build"
    build.mkdir()
    names = ["app.exe", "liba.a", "libb.so", "libc.dll", "libd.lib", "notes.txt"]
    for name in names:
        (build / name).write_text("", encoding="utf-8")

    seen = []

    def fake_run(cls, args, cwd):
        seen.append(args)
        if "--build" in args:
            return 0, "build output"
        return 0, "configure output"

    monkeypatch.setattr(ProjectBuilder, "_run_cmd", classmethod(fake_run))
    res = ProjectBuilder._build_cmake(tmp_path, "release", "Unix Makefiles")
    assert res.success is True
    assert res.returncode == 0
    assert "configure output" in res.output and "build output" in res.output
    assert {p.name for p in res.artifacts} == set(names) - {"notes.txt"}
    assert seen[0][-1] == "-DCMAKE_BUILD_TYPE=Release"
    assert "Unix Makefiles" in seen[0]
    assert seen[1][:2] == ["cmake", "--build"]


def test_build_cmake_build_failure_has_no_artifacts(monkeypatch, tmp_path):
    build = tmp_path / "build"
    build.mkdir()
    (build / "app.exe").write_text("", encoding="utf-8")

    def fake_run(cls, args, cwd):
        return (0, "cfg") if "--build" not in args else (4, "build failed")

    monkeypatch.setattr(ProjectBuilder, "_run_cmd", classmethod(fake_run))
    res = ProjectBuilder._build_cmake(tmp_path, "release", "Ninja")
    assert res.success is False
    assert res.returncode == 4
    assert res.artifacts == []
    assert "cfg\nbuild failed" in res.output


def test_build_cargo_release_and_debug(monkeypatch, tmp_path):
    seen = []

    def fake_run(cls, args, cwd):
        seen.append(args)
        return 0, "cargo ok"

    monkeypatch.setattr(ProjectBuilder, "_run_cmd", classmethod(fake_run))
    release = tmp_path / "target" / "release"
    release.mkdir(parents=True)
    for name in ("app.exe", "liba.rlib", "libb.so", "libc.dll", "readme.txt"):
        (release / name).write_text("", encoding="utf-8")

    res = ProjectBuilder._build_cargo(tmp_path, "release")
    assert seen[-1] == ["cargo", "build", "--release"]
    assert res.success is True
    assert res.system == "cargo"
    assert {p.name for p in res.artifacts} == {"app.exe", "liba.rlib", "libb.so", "libc.dll"}

    res = ProjectBuilder._build_cargo(tmp_path, "debug")
    assert seen[-1] == ["cargo", "build"]
    assert res.success is True
    assert res.artifacts == []  # no target/debug directory


def test_build_cargo_failure_returns_failure(monkeypatch, tmp_path):
    monkeypatch.setattr(
        ProjectBuilder, "_run_cmd", classmethod(lambda cls, args, cwd: (12, "cargo err"))
    )
    res = ProjectBuilder._build_cargo(tmp_path, "release")
    assert res.success is False
    assert res.returncode == 12
    assert res.output == "cargo err"
    assert res.artifacts == []


def test_build_go_and_python(monkeypatch, tmp_path):
    seen = []

    def fake_run(cls, args, cwd):
        seen.append(args)
        return (0, "go ok") if args[0] == "go" else (3, "pip failed")

    monkeypatch.setattr(ProjectBuilder, "_run_cmd", classmethod(fake_run))
    go_res = ProjectBuilder._build_go(tmp_path)
    assert go_res.system == "go" and go_res.success is True
    assert seen[-1] == ["go", "build", "./..."]

    py_res = ProjectBuilder._build_python(tmp_path)
    assert py_res.system == "python" and py_res.success is False
    assert py_res.returncode == 3
    assert seen[-1] == [sys.executable, "-m", "pip", "install", "-e", "."]


# ---------------------------------------------------------------------------
# nupm/actions.py
# ---------------------------------------------------------------------------
def test_do_build_invalid_profile(tmp_path, capsys):
    _write_manifest(tmp_path)
    assert actions.do_build(tmp_path, profile="fast", no_sync=True) == 2
    assert "invalid profile" in capsys.readouterr().err


def test_do_build_sync_failure(tmp_path, capsys, monkeypatch):
    _write_manifest(tmp_path)
    calls = _patch_smart(monkeypatch, sync_rc=5)
    assert actions.do_build(tmp_path, no_sync=False) == 5
    assert len(calls["sync"]) == 1
    assert calls["shell"] == []
    assert calls["stamp"] == []


def test_do_build_declared_command_success_and_failure(tmp_path, monkeypatch):
    _write_manifest(tmp_path, ecosystem={"nupm": {"build": "declare build"}})
    calls = _patch_smart(monkeypatch, shell_rc=0)
    assert actions.do_build(tmp_path, no_sync=True) == 0
    assert calls["shell"][0][0] == "declare build"
    assert len(calls["stamp"]) == 1

    calls = _patch_smart(monkeypatch, shell_rc=7)
    assert actions.do_build(tmp_path, no_sync=True) == 7
    assert calls["stamp"] == []


def test_do_build_generic_builder_outcomes(tmp_path, capsys, monkeypatch):
    _write_manifest(tmp_path)
    calls = _patch_smart(monkeypatch)

    monkeypatch.setattr(
        ProjectBuilder,
        "build",
        classmethod(lambda cls, *a, **k: BuildResult(True, 0, "none", "built output", [])),
    )
    assert actions.do_build(tmp_path, no_sync=False) == 0
    assert len(calls["stamp"]) == 1
    assert len(calls["sync"]) == 1
    assert "build ok" in capsys.readouterr().out

    monkeypatch.setattr(
        ProjectBuilder,
        "build",
        classmethod(lambda cls, *a, **k: BuildResult(False, 6, "cmake", "boom", [])),
    )
    assert actions.do_build(tmp_path, no_sync=True) == 6
    assert "FAILED" in capsys.readouterr().err

    monkeypatch.setattr(
        ProjectBuilder,
        "build",
        classmethod(lambda cls, *a, **k: BuildResult(False, 0, "x", "boom", [])),
    )
    assert actions.do_build(tmp_path, no_sync=True) == 1


def test_do_build_long_output_is_truncated(tmp_path, capsys, monkeypatch):
    _write_manifest(tmp_path)
    _patch_smart(monkeypatch)
    monkeypatch.setattr(
        ProjectBuilder,
        "build",
        classmethod(lambda cls, *a, **k: BuildResult(True, 0, "x", "a" * 5000, [])),
    )
    assert actions.do_build(tmp_path, no_sync=True) == 0
    assert len([ln for ln in capsys.readouterr().out.splitlines() if ln == "a" * 3000]) == 1


def test_do_build_summary_exception_is_swallowed(tmp_path, monkeypatch):
    _write_manifest(tmp_path)
    _patch_smart(monkeypatch)

    def bad_note(*a, **k):
        raise RuntimeError("ux unavailable")

    monkeypatch.setattr(ux, "note", bad_note)
    monkeypatch.setattr(
        ProjectBuilder,
        "build",
        classmethod(lambda cls, *a, **k: BuildResult(True, 0, "none", "", [])),
    )
    assert actions.do_build(tmp_path, no_sync=True) == 0


def test_python_entry_variants(tmp_path):
    _write_manifest(tmp_path, name="declared_name")
    # No runnable file/package exists: must not invent `python -m declared_name`.
    assert actions._python_entry(tmp_path, []) is None

    pkg = tmp_path / "declared_name"
    pkg.mkdir()
    (pkg / "__main__.py").write_text("", encoding="utf-8")
    assert actions._python_entry(tmp_path, []) == [sys.executable, "-m", "declared_name"]

    (tmp_path / "app.py").write_text("", encoding="utf-8")
    assert actions._python_entry(tmp_path, ["x"]) == [sys.executable, "app.py", "x"]
    (tmp_path / "app.py").unlink()

    (tmp_path / "cli.py").write_text("", encoding="utf-8")
    assert actions._python_entry(tmp_path, []) == [sys.executable, "cli.py"]
    (tmp_path / "cli.py").unlink()

    # Manifest name with '_' resolves the hyphenated entry script on disk
    # (the repo's own novium_upm -> novium-upm.py case).
    (tmp_path / "declared-name.py").write_text("", encoding="utf-8")
    assert actions._python_entry(tmp_path, []) == [sys.executable, "declared-name.py", ]


def test_do_run_sync_failure(tmp_path, capsys, monkeypatch):
    _write_manifest(tmp_path)
    calls = _patch_smart(monkeypatch, sync_rc=4)
    assert actions.do_run(tmp_path, no_sync=False) == 4
    assert calls["shell"] == []
    assert len(calls["sync"]) == 1


def test_do_run_sync_success_continues(tmp_path, monkeypatch):
    _write_manifest(tmp_path, ecosystem={"nupm": {"run": "declare run"}})
    calls = _patch_smart(monkeypatch, sync_rc=0)
    assert actions.do_run(tmp_path, no_sync=False) == 0
    assert len(calls["sync"]) == 1
    assert len(calls["shell"]) == 1


def test_do_run_declared_command_with_and_without_args(tmp_path, monkeypatch):
    _write_manifest(tmp_path, ecosystem={"nupm": {"run": "declare run"}})
    calls = _patch_smart(monkeypatch)
    assert actions.do_run(tmp_path, no_sync=True) == 0
    assert calls["shell"][-1][0] == "declare run"

    assert actions.do_run(tmp_path, extra_args=["one", "two"], no_sync=True) == 0
    assert calls["shell"][-1][0] == 'declare run "one" "two"'


def test_do_run_rejects_dangerous_extra_arg(tmp_path, capsys, monkeypatch):
    _write_manifest(tmp_path, ecosystem={"nupm": {"run": "declare run"}})
    calls = _patch_smart(monkeypatch)
    assert actions.do_run(tmp_path, extra_args=["bad\narg"], no_sync=True) == 2
    assert "rejected argument" in capsys.readouterr().err
    assert calls["shell"] == []  # rejected before the shell is invoked


def test_do_run_isolated_environment(tmp_path, capsys, monkeypatch):
    _write_manifest(tmp_path, ecosystem={"nupm": {"run": "declare run"}})
    env_dir = tmp_path / ".novium" / "env"
    env_dir.mkdir(parents=True)
    (env_dir / "env.json").write_text(
        json.dumps({"set": {"NOVIUM_ENV_ACTIVE": "1"}}), encoding="utf-8"
    )
    calls = _patch_smart(monkeypatch)
    assert actions.do_run(tmp_path, no_sync=True) == 0
    assert "using isolated environment" in capsys.readouterr().out
    assert calls["shell"][-1][2]["NOVIUM_ENV_ACTIVE"] == "1"

    # use_env=False bypasses the descriptor entirely.
    assert actions.do_run(tmp_path, no_sync=True, use_env=False) == 0
    assert calls["shell"][-1][2] is None


def test_isolated_env_bad_descriptor_and_apply_failure(tmp_path, monkeypatch):
    assert actions._isolated_env(tmp_path, False) is None
    assert actions._isolated_env(tmp_path, True) is None  # no descriptor

    env_dir = tmp_path / ".novium" / "env"
    env_dir.mkdir(parents=True)
    desc = env_dir / "env.json"
    desc.write_text("not json", encoding="utf-8")
    assert actions._isolated_env(tmp_path, True) is None  # json.loads raises

    desc.write_text("{}", encoding="utf-8")

    def boom(*a, **k):
        raise RuntimeError("apply failed")

    monkeypatch.setattr("nupm.env.apply_to_environ", boom)
    assert actions._isolated_env(tmp_path, True) is None  # apply_to_environ raises


def test_do_run_system_dispatch(tmp_path, monkeypatch):
    runs = []

    def fake_run(cmd, cwd=None, env=None):
        runs.append((cmd, cwd, env))
        return _Completed(0 if cmd[-1] != "fail" else 9)

    monkeypatch.setattr(actions.subprocess, "run", fake_run)

    _write_manifest(tmp_path, build={"system": "python"})
    (tmp_path / "app.py").write_text("", encoding="utf-8")
    assert actions.do_run(tmp_path, extra_args=["x"], no_sync=True) == 0
    assert runs[-1][0][0] == sys.executable
    assert runs[-1][0][-1] == "x"

    _write_manifest(tmp_path, build={"system": "go"})
    assert actions.do_run(tmp_path, extra_args=["x"], no_sync=True) == 0
    assert runs[-1][0] == ["go", "run", ".", "x"]

    _write_manifest(tmp_path, build={"system": "cargo"})
    assert actions.do_run(tmp_path, extra_args=["x"], no_sync=True) == 0
    assert runs[-1][0] == ["cargo", "run", "--release", "x"]

    _write_manifest(tmp_path, build={"system": "python"})
    assert actions.do_run(tmp_path, extra_args=["fail"], no_sync=True) == 9


def test_do_run_subprocess_exception(tmp_path, capsys, monkeypatch):
    _write_manifest(tmp_path, build={"system": "python"})
    (tmp_path / "app.py").write_text("", encoding="utf-8")

    def boom(*a, **k):
        raise OSError("cannot start")

    monkeypatch.setattr(actions.subprocess, "run", boom)
    assert actions.do_run(tmp_path, no_sync=True) == 1
    assert "failed" in capsys.readouterr().err


def test_do_run_nothing_runnable(tmp_path, capsys, monkeypatch):
    _write_manifest(tmp_path)
    _patch_smart(monkeypatch)
    assert actions.do_run(tmp_path, no_sync=True) == 1
    assert "nothing runnable" in capsys.readouterr().out


def test_do_run_cmake_build_failure(tmp_path, capsys, monkeypatch):
    _write_manifest(tmp_path, build={"system": "cmake"})
    monkeypatch.setattr(
        ProjectBuilder,
        "build",
        classmethod(lambda cls, *a, **k: BuildResult(False, 3, "cmake", "cmake exploded", [])),
    )
    assert actions.do_run(tmp_path, no_sync=True) == 3
    assert "cmake exploded" in capsys.readouterr().err


def test_do_run_cmake_no_executable(tmp_path, capsys, monkeypatch):
    _write_manifest(tmp_path, build={"system": "cmake"})
    monkeypatch.setattr(
        ProjectBuilder,
        "build",
        classmethod(lambda cls, *a, **k: BuildResult(True, 0, "cmake", "", [])),
    )
    assert actions.do_run(tmp_path, no_sync=True) == 0
    assert "no .exe under build" in capsys.readouterr().out


def test_do_run_cmake_runs_newest_safe_executable(tmp_path, monkeypatch):
    _write_manifest(tmp_path, build={"system": "cmake"})
    monkeypatch.setattr(
        ProjectBuilder,
        "build",
        classmethod(lambda cls, *a, **k: BuildResult(True, 0, "cmake", "", [])),
    )
    build = tmp_path / "build"
    build.mkdir()
    older = build / "old.exe"
    newer = build / "new.exe"
    older.write_text("", encoding="utf-8")
    newer.write_text("", encoding="utf-8")
    os.utime(older, (1000000000, 1000000000))
    os.utime(newer, (2000000000, 2000000000))

    runs = []
    monkeypatch.setattr(
        actions.subprocess,
        "run",
        lambda cmd, cwd=None, env=None: runs.append(cmd) or _Completed(0),
    )
    assert actions.do_run(tmp_path, extra_args=["--flag"], no_sync=True) == 0
    assert runs[-1] == [str(newer), "--flag"]


def test_do_run_cmake_confinement(tmp_path, capsys, monkeypatch):
    _write_manifest(tmp_path, build={"system": "cmake"})
    monkeypatch.setattr(
        ProjectBuilder,
        "build",
        classmethod(lambda cls, *a, **k: BuildResult(True, 0, "cmake", "", [])),
    )
    build = tmp_path / "build"
    build.mkdir()
    (build / "evil.exe").write_text("", encoding="utf-8")

    real_resolve = Path.resolve

    def fake_resolve(self, *a, **k):
        if self.name == "evil.exe":
            return tmp_path / "evil.exe"  # resolves outside build/
        return real_resolve(self, *a, **k)

    monkeypatch.setattr(Path, "resolve", fake_resolve)
    runs = []
    monkeypatch.setattr(
        actions.subprocess,
        "run",
        lambda cmd, cwd=None, env=None: runs.append(cmd) or _Completed(0),
    )
    assert actions.do_run(tmp_path, no_sync=True) == 0
    out = capsys.readouterr()
    assert "skipping exe outside build" in out.err
    assert "no .exe under build" in out.out
    assert runs == []

    # A second, safe executable still gets launched after the bad one is skipped.
    (build / "good.exe").write_text("", encoding="utf-8")
    assert actions.do_run(tmp_path, no_sync=True) == 0
    assert runs[-1] == [str(build / "good.exe")]


# ---------------------------------------------------------------------------
# nupm/handlers/* — source exists but is neither a directory nor a regular file
# ---------------------------------------------------------------------------
class _NeitherPath:
    """Fake path that exists but reports as neither a file nor a directory."""

    def __init__(self, value):
        self._real = Path(value)

    def resolve(self):
        return self

    def exists(self):
        return True

    def is_dir(self):
        return False

    def is_file(self):
        return False

    @property
    def name(self):
        return self._real.name

    def __truediv__(self, other):
        return self._real / other


@pytest.mark.parametrize(
    "module_name,handler_cls",
    [
        ("lang_handler", LangHandler),
        ("crate_handler", CrateHandler),
        ("dataset_handler", DatasetHandler),
        ("hardware_handler", HardwareHandler),
        ("model_handler", ModelHandler),
        ("python_handler", PythonHandler),
        ("cabi_handler", CAbiHandler),
        ("skill_handler", SkillHandler),
    ],
)
def test_handler_install_neither_file_nor_dir(monkeypatch, tmp_path, module_name, handler_cls):
    module = importlib.import_module(f"nupm.handlers.{module_name}")
    monkeypatch.setattr(module, "Path", _NeitherPath)
    handler = handler_cls()
    node = SimpleNamespace(
        name="pkg",
        version="1.0.0",
        kind=handler.kind,
        checksum="cs",
        options={},
        source="some-special-source",
    )
    cache = SimpleNamespace(get=lambda *a, **k: None)
    store = handler.install(node, tmp_path, cache)
    assert (store / ".novium-package.json").is_file()


@pytest.mark.parametrize(
    "module_name,handler_cls",
    [
        ("lang_handler", LangHandler),
        ("cabi_handler", CAbiHandler),
        ("crate_handler", CrateHandler),
        ("dataset_handler", DatasetHandler),
        ("hardware_handler", HardwareHandler),
        ("model_handler", ModelHandler),
        ("python_handler", PythonHandler),
        ("skill_handler", SkillHandler),
    ],
)
def test_handler_install_all_source_paths_and_post_install(tmp_path, module_name, handler_cls):
    module = importlib.import_module(f"nupm.handlers.{module_name}")
    assert module is not None
    handler = handler_cls()
    node = SimpleNamespace(
        name="pkg",
        version="1.0.0",
        kind=handler.kind,
        checksum="cs",
        options={},
        dependencies={},
        source=None,
    )

    cached_dir = tmp_path / "cached"
    cached_dir.mkdir()
    (cached_dir / "cached.txt").write_text("c", encoding="utf-8")
    store = handler.install(node, tmp_path, SimpleNamespace(get=lambda *a: SimpleNamespace(
        path=cached_dir)))
    assert (store / "cached.txt").is_file()

    src_dir = tmp_path / "src"
    src_dir.mkdir()
    (src_dir / "payload.txt").write_text("p", encoding="utf-8")
    no_cache = SimpleNamespace(get=lambda *a: None)

    node.source = str(src_dir)
    store = handler.install(node, tmp_path, no_cache)
    assert (store / "payload.txt").is_file()

    src_file = tmp_path / "single.dat"
    src_file.write_text("s", encoding="utf-8")
    node.source = str(src_file)
    store = handler.install(node, tmp_path, no_cache)
    assert (store / "single.dat").is_file()

    node.source = str(tmp_path / "does-not-exist")
    handler.install(node, tmp_path, no_cache)  # missing source is silently ignored

    # No cache and no source at all: install still writes its metadata file.
    node.source = None
    handler.install(node, tmp_path, no_cache)

    if handler.kind == "lang":
        pkg = tmp_path / ".novium" / "packages" / node.name / node.version
        (pkg / "mod.nom").write_text("", encoding="utf-8")
    if handler.kind == "model":
        pkg = tmp_path / ".novium" / "models" / node.name / node.version
        (pkg / "weights.gguf").write_text("", encoding="utf-8")
    if handler.kind == "crate":
        (tmp_path / "Cargo.toml").write_text("", encoding="utf-8")

    # A foreign node exercises the `continue` guards in each post_install hook.
    foreign = SimpleNamespace(**{**vars(node), "kind": "foreign"})
    handler.post_install(tmp_path, [node, foreign])

    if handler.kind == "model":
        # No weight file for any extension: the discovery loop runs to exhaustion.
        empty_node = SimpleNamespace(**{**vars(node), "name": "empty"})
        handler.post_install(tmp_path, [empty_node])

    if handler.kind == "crate":
        handler.post_install(tmp_path, [foreign])  # only the [patch.crates-io] header
        (tmp_path / "Cargo.toml").unlink(missing_ok=True)
        handler.post_install(tmp_path, [foreign])  # no Cargo.toml -> early return


def test_cabi_handler_post_install_without_pkgconfig(monkeypatch, tmp_path):
    import nupm.cpp as cpp

    monkeypatch.setattr(cpp, "write_pkgconfig", lambda *a, **k: None)
    node = SimpleNamespace(
        name="pkg", version="1.0.0", kind="cabi", checksum="cs",
        options={}, dependencies={}, source=None,
    )
    CAbiHandler().post_install(tmp_path, [node])
    data = json.loads((tmp_path / ".novium-cdeps.json").read_text(encoding="utf-8"))
    assert data["pkgconfig_dirs"] == []


def test_handler_base_helpers():
    from nupm.handlers.base import PackageHandler, ignore_filter

    assert ignore_filter(["*.txt"])("dir", ["a.txt", "b.py"]) == ["a.txt"]
    obj = PythonHandler()
    # Directly invoke the abstract stubs so their `pass` bodies are covered.
    assert PackageHandler.kind.fget(obj) is None
    assert PackageHandler.install(obj, None, None, None) is None
    assert PackageHandler.post_install(obj, None, []) is None


def test_handler_registry_dispatch():
    assert isinstance(get_handler("python"), PythonHandler)
    assert isinstance(get_handler("UNKNOWN-KIND"), LangHandler)
    assert set(registered_handlers()) == {
        "lang", "cabi", "model", "dataset", "crate",
        "python", "skill", "hardware", "winget"
    }
