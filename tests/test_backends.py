"""Hermetic tests for the external package-manager facade (``nupm.backends``).

Everything is mocked or confined to ``tmp_path``: PATH detection patches
``shutil.which``, execution patches ``subprocess.run``, and ledger writes go to
a temporary ``NOVIUM_HOME``.  No real package manager is ever invoked.
"""
from __future__ import annotations

import subprocess

import pytest

from nupm import backends, software
from nupm.backends import (
    BACKENDS,
    MAX_OUTPUT_BYTES,
    TIMEOUT_RETURNCODE,
    BackendError,
    BackendResult,
    build_command,
    detect_backends,
    format_result,
    record_backend_usage,
    run_backend,
)


class _Proc:
    """Minimal stand-in for ``subprocess.CompletedProcess``."""

    def __init__(self, stdout: str = "", stderr: str = "", returncode: int = 0):
        self.stdout = stdout
        self.stderr = stderr
        self.returncode = returncode


@pytest.fixture(autouse=True)
def _hermetic_env(monkeypatch, tmp_path):
    """Redirect the software ledger into a temporary home."""
    monkeypatch.setenv("NOVIUM_HOME", str(tmp_path / "novium_home"))


# ---------------------------------------------------------------------------
# Registry shape
# ---------------------------------------------------------------------------
def test_backend_registry_keys_and_fields():
    assert set(BACKENDS) == {"pip", "uv", "cargo", "go", "apt"}
    for key, spec in BACKENDS.items():
        assert spec.name == key
        assert spec.exe
        assert isinstance(spec.install_args_template, tuple)
        assert isinstance(spec.remove_args_template, tuple)
        assert isinstance(spec.list_args, tuple)
        assert isinstance(spec.search_args, tuple)
        assert isinstance(spec.needs_sudo, bool)
        assert spec.description
    assert BACKENDS["apt"].needs_sudo is True
    assert all(not BACKENDS[k].needs_sudo for k in ("pip", "uv", "cargo", "go"))


# ---------------------------------------------------------------------------
# build_command: install
# ---------------------------------------------------------------------------
@pytest.mark.parametrize(
    ("backend", "expected"),
    [
        ("pip", ["pip", "install", "requests", "flask"]),
        ("uv", ["uv", "pip", "install", "requests", "flask"]),
        ("cargo", ["cargo", "install", "requests", "flask"]),
        ("go", ["go", "install", "requests", "flask"]),
    ],
)
def test_build_install_argv(backend, expected):
    assert build_command(backend, "install", ["requests", "flask"]) == expected


def test_build_install_apt_requires_yes():
    with pytest.raises(BackendError, match="confirmation required"):
        build_command("apt", "install", ["curl"])
    assert build_command("apt", "install", ["curl"], yes=True) == [
        "apt-get", "install", "-y", "curl",
    ]


def test_build_install_single_string():
    assert build_command("pip", "install", "requests") == ["pip", "install", "requests"]


def test_shell_metacharacters_are_literal():
    """Package strings are opaque argv items, never interpreted by a shell."""
    hostile = "foo; rm -rf / && echo pwned"
    assert build_command("pip", "install", hostile) == ["pip", "install", hostile]


# ---------------------------------------------------------------------------
# build_command: remove
# ---------------------------------------------------------------------------
@pytest.mark.parametrize(
    ("backend", "expected"),
    [
        ("pip", ["pip", "uninstall", "-y", "requests"]),
        ("uv", ["uv", "pip", "uninstall", "requests"]),
        ("cargo", ["cargo", "uninstall", "requests"]),
    ],
)
def test_build_remove_argv(backend, expected):
    assert build_command(backend, "remove", ["requests"]) == expected


def test_build_remove_apt_requires_yes():
    with pytest.raises(BackendError, match="confirmation required"):
        build_command("apt", "remove", ["curl"])
    assert build_command("apt", "remove", ["curl"], yes=True) == [
        "apt-get", "remove", "-y", "curl",
    ]


def test_go_remove_unsupported():
    with pytest.raises(BackendError, match="does not support"):
        build_command("go", "remove", ["some/module"])


# ---------------------------------------------------------------------------
# build_command: list / search
# ---------------------------------------------------------------------------
@pytest.mark.parametrize(
    ("backend", "expected"),
    [
        ("pip", ["pip", "list"]),
        ("uv", ["uv", "pip", "list"]),
        ("cargo", ["cargo", "install", "--list"]),
        ("go", ["go", "list", "-m", "all"]),
        ("apt", ["apt-get", "list", "--installed"]),
    ],
)
def test_build_list_argv(backend, expected):
    assert build_command(backend, "list", None) == expected


@pytest.mark.parametrize(
    ("backend", "query", "expected"),
    [
        ("pip", "requests", ["pip", "index", "requests"]),
        ("uv", "requests", ["uv", "pip", "index", "requests"]),
        ("cargo", "serde", ["cargo", "search", "serde"]),
        ("apt", "curl", ["apt-get", "search", "curl"]),
    ],
)
def test_build_search_argv(backend, query, expected):
    assert build_command(backend, "search", query) == expected


def test_go_search_unsupported():
    with pytest.raises(BackendError, match="does not support"):
        build_command("go", "search", "some/module")


def test_empty_search_query_appends_nothing():
    assert build_command("pip", "search", "") == ["pip", "index"]


# ---------------------------------------------------------------------------
# build_command: error paths
# ---------------------------------------------------------------------------
def test_unknown_backend():
    with pytest.raises(BackendError, match="unknown backend"):
        build_command("nonexistent", "install", ["x"])


def test_unknown_action():
    with pytest.raises(BackendError, match="unsupported action"):
        build_command("pip", "frobnicate", ["x"])


def test_case_insensitive_backend_and_action():
    assert build_command("PIP", "Install", ["x"]) == ["pip", "install", "x"]


# ---------------------------------------------------------------------------
# detect_backends
# ---------------------------------------------------------------------------
def test_detect_backends_reports_found(monkeypatch):
    paths = {"pip": "/usr/bin/pip", "uv": "/usr/bin/uv", "apt-get": "/usr/bin/apt-get"}
    monkeypatch.setattr(backends.shutil, "which", lambda exe: paths.get(exe))
    assert detect_backends() == {
        "pip": "/usr/bin/pip",
        "uv": "/usr/bin/uv",
        "apt": "/usr/bin/apt-get",
    }


def test_detect_backends_none_found(monkeypatch):
    monkeypatch.setattr(backends.shutil, "which", lambda exe: None)
    assert detect_backends() == {}


# ---------------------------------------------------------------------------
# run_backend
# ---------------------------------------------------------------------------
def test_dry_run_does_not_execute(monkeypatch):
    def boom(*args, **kwargs):
        raise AssertionError("subprocess.run must not be called on a dry run")

    monkeypatch.setattr(backends.subprocess, "run", boom)
    result = run_backend("pip", "install", ["requests"], dry_run=True)
    assert result == BackendResult(
        "pip", "install", ["pip", "install", "requests"], 0, "", "", True,
    )
    assert result.ok and result.returncode == 0


def test_run_success(monkeypatch, tmp_path):
    calls = []

    def fake_run(argv, **kwargs):
        calls.append((argv, kwargs))
        return _Proc(stdout="installed ok\n", stderr="", returncode=0)

    monkeypatch.setattr(backends.subprocess, "run", fake_run)
    env = {"PATH": "/usr/bin"}
    result = run_backend("pip", "install", ["requests"],
                         project_dir=tmp_path, env=env, timeout=42)
    assert result.ok and result.returncode == 0
    assert result.stdout == "installed ok\n"
    assert result.argv == ["pip", "install", "requests"]
    argv, kwargs = calls[0]
    assert argv == result.argv
    assert kwargs["cwd"] == tmp_path
    assert kwargs["env"] == env
    assert kwargs["timeout"] == 42
    assert kwargs["capture_output"] is True
    assert kwargs["text"] is True
    assert "shell" not in kwargs


def test_run_nonzero_returncode(monkeypatch):
    monkeypatch.setattr(
        backends.subprocess, "run",
        lambda argv, **kwargs: _Proc(stdout="", stderr="error: none", returncode=2),
    )
    result = run_backend("cargo", "install", ["nope"])
    assert result.ok is False
    assert result.returncode == 2
    assert result.stderr == "error: none"


def test_run_timeout(monkeypatch):
    def fake_run(argv, **kwargs):
        raise subprocess.TimeoutExpired(argv, 7, output=b"partial", stderr=b"slow")

    monkeypatch.setattr(backends.subprocess, "run", fake_run)
    result = run_backend("pip", "list", None, timeout=7)
    assert result.ok is False
    assert result.returncode == TIMEOUT_RETURNCODE
    assert result.stdout == "partial"
    assert "timed out" in result.stderr
    assert "slow" in result.stderr


def test_run_missing_executable(monkeypatch):
    def fake_run(argv, **kwargs):
        raise FileNotFoundError("pip not found")

    monkeypatch.setattr(backends.subprocess, "run", fake_run)
    result = run_backend("pip", "install", ["x"])
    assert result.ok is False
    assert result.returncode == 1
    assert "pip not found" in result.stderr


def test_run_output_is_capped(monkeypatch):
    monkeypatch.setattr(
        backends.subprocess, "run",
        lambda argv, **kwargs: _Proc(stdout="x" * (MAX_OUTPUT_BYTES + 500), returncode=0),
    )
    result = run_backend("apt", "list", None, yes=True)
    assert len(result.stdout) == MAX_OUTPUT_BYTES + len("\n... [output truncated]")
    assert result.ok


def test_apt_yes_propagates_to_run(monkeypatch):
    calls = []
    monkeypatch.setattr(
        backends.subprocess, "run",
        lambda argv, **kwargs: calls.append(argv) or _Proc(returncode=0),
    )
    result = run_backend("apt", "install", ["curl"], yes=True)
    assert result.argv == ["apt-get", "install", "-y", "curl"]
    assert calls == [["apt-get", "install", "-y", "curl"]]


# ---------------------------------------------------------------------------
# format_result + redaction
# ---------------------------------------------------------------------------
def test_format_result_success_is_one_line():
    result = BackendResult("pip", "install", ["pip", "install", "requests"], 0,
                           "line one\nline two", "", True)
    line = format_result(result)
    assert "\n" not in line
    assert "pip install: ok" in line
    assert "rc=0" in line
    assert "line one line two" in line


def test_format_result_failure():
    result = BackendResult("cargo", "install", ["cargo", "install", "x"], 3,
                           "", "build failed", False)
    line = format_result(result)
    assert "cargo install: failed" in line
    assert "rc=3" in line
    assert "build failed" in line


def test_format_result_redacts_secrets():
    secret = "SUPERSECRET_VALUE_123"
    result = BackendResult("pip", "install", ["pip", "install", "x"], 0,
                           f"authenticated token={secret}\n", "", True)
    line = format_result(result)
    assert secret not in line
    assert "<redacted>" in line


def test_format_result_redacts_bearer_token():
    secret = "abc123XYZxyz789"
    result = BackendResult("pip", "list", ["pip", "list"], 0,
                           f"Authorization: Bearer {secret}", "", True)
    assert secret not in format_result(result)


# ---------------------------------------------------------------------------
# record_backend_usage
# ---------------------------------------------------------------------------
def _load_backends() -> dict:
    return software.load_ledger(software.global_ledger_path()).get("backends", {})


def test_record_backend_usage_counts_and_timestamps(tmp_path):
    record_backend_usage("pip", "install", ["requests"], tmp_path / "proj")
    record_backend_usage("pip", "install", ["flask"], tmp_path / "proj")
    record_backend_usage("pip", "remove", ["requests"], tmp_path / "other")

    entry = _load_backends()["pip"]
    assert entry["count"] == 3
    assert entry["actions"] == {"install": 2, "remove": 1}
    assert set(entry["packages"]) == {"requests", "flask"}
    assert set(entry["projects"]) == {str(tmp_path / "proj"), str(tmp_path / "other")}
    assert entry["first_used"] and entry["last_used"]


def test_record_backend_usage_separate_backends(tmp_path):
    record_backend_usage("uv", "install", ["x"], None)
    backends_ledger = _load_backends()
    assert set(backends_ledger) == {"uv"}
    assert backends_ledger["uv"]["count"] == 1
    assert "projects" not in backends_ledger["uv"]


def test_record_backend_usage_preserves_other_ledger_data(tmp_path):
    path = software.global_ledger_path()
    ledger = software.load_ledger(path)
    ledger["packages"] = {"nupm-owned": "1.0.0"}
    software.save_ledger(path, ledger)

    record_backend_usage("cargo", "install", ["serde"], None)

    after = software.load_ledger(path)
    assert after["packages"] == {"nupm-owned": "1.0.0"}
    assert "cargo" in after["backends"]


def test_record_backend_usage_is_best_effort(monkeypatch, tmp_path):
    def boom(*args, **kwargs):
        raise OSError("disk on fire")

    monkeypatch.setattr(software, "save_ledger", boom)
    # Must not propagate.
    record_backend_usage("pip", "install", ["x"], tmp_path)
