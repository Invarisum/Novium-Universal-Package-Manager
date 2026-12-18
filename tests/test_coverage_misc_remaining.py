"""Coverage tests for remaining cross-platform branches in daemon.py and jobs.py."""

from __future__ import annotations

import json
import socket
from pathlib import Path

import pytest


def _daemon_payload() -> bytes:
    from nupm import daemon

    payload = daemon.MAGIC + (6).to_bytes(4, "little") + b"secret"
    payload += (0).to_bytes(4, "little")  # capability flags (protocol v2)
    payload += (1).to_bytes(4, "little")
    payload += (1).to_bytes(4, "little") + b"x"
    payload += (0).to_bytes(4, "little")  # cwd (empty)
    return payload


def test_daemon_handle_non_windows_path(monkeypatch):
    """Exercise the POSIX branch of daemon.handle's fd capture.

    On Windows the win32 std-handle duplication block is skipped and the
    empty ``saved_std_handles`` cleanup path is taken, matching a POSIX run.
    """
    import nupm.cli
    from nupm import daemon

    monkeypatch.setattr(nupm.cli, "main", lambda _argv: 0)
    monkeypatch.setattr(daemon.sys, "platform", "linux")
    left, right = socket.socketpair()
    try:
        left.sendall(_daemon_payload())
        daemon.handle(right, "secret")
        assert left.recv(1) == b"K"
        assert int.from_bytes(left.recv(4), "little", signed=True) == 0
    finally:
        left.close()


def test_software_disk_cache_hit_is_deterministic(tmp_path, monkeypatch):
    """A valid on-disk detection cache is used when memory cache is cold."""
    from nupm import software

    cache_file = tmp_path / "tool-detection.json"
    monkeypatch.setattr(software, "_detection_cache_path", lambda: cache_file)
    monkeypatch.setattr(software, "detect_tool",
                        lambda *_a, **_k: pytest.fail("disk cache hit should avoid probing"))
    ordered = ["cmake"]
    cached = {"cmake": {"name": "cmake", "version": "9.9", "path": "C:/cmake.exe"}}
    software._save_detection_cache(software._detection_signature(ordered), cached)
    key = ",".join(ordered)
    software._DETECT_CACHE.pop(key, None)
    try:
        result = software.detect_tools(ordered)
    finally:
        software._DETECT_CACHE.pop(key, None)
    assert result == cached
    assert result is not cached  # deep-copied out of the cache


def test_software_disk_cache_invalid_tools_returns_none(tmp_path, monkeypatch):
    from nupm import software

    cache_file = tmp_path / "tool-detection.json"
    monkeypatch.setattr(software, "_detection_cache_path", lambda: cache_file)
    ordered = ["cmake"]
    sig = software._detection_signature(ordered)
    software._save_detection_cache(sig, {"cmake": {"name": "cmake"}})
    data = json.loads(cache_file.read_text(encoding="utf-8"))
    data["tools"] = []  # corrupted payload -> treated as no cache
    cache_file.write_text(json.dumps(data), encoding="utf-8")
    assert software._load_detection_cache(sig) is None


def test_spawn_detached_anchors_cwd_even_when_home_unwritable(
        tmp_path, monkeypatch):
    """The `except OSError -> Path.home()` fallback for the daemon anchor."""
    from nupm import daemon

    monkeypatch.setenv("NOVIUM_HOME", str(tmp_path / "unwritable" / "novium"))
    # Make mkdir fail: put a FILE where the directory would go.
    blocker = tmp_path / "unwritable" / "novium"
    blocker.parent.mkdir(parents=True, exist_ok=True)
    blocker.write_text("not a dir", encoding="utf-8")

    spawned = []

    class FakePopen:
        def __init__(self, argv, **kwargs):
            spawned.append(kwargs.get("cwd"))

    import subprocess as _subprocess

    monkeypatch.setattr(_subprocess, "Popen", FakePopen)
    monkeypatch.setattr(Path, "home", lambda: tmp_path / "realhome")
    daemon.spawn_detached(["python", "-c", "pass"])
    assert spawned == [str(tmp_path / "realhome")]


def test_jobs_dir_absolute_cache_dir(tmp_path, monkeypatch):
    """When an absolute cache dir is configured it is used directly."""
    from nupm import jobs

    monkeypatch.setattr(jobs, "_jobs_dir", None)
    monkeypatch.setenv("NOVIUM_CACHE_DIR", str(tmp_path))
    cfg = jobs.load_config()
    if cfg.get("cache_dir"):
        monkeypatch.setattr(jobs, "load_config", lambda: {**cfg, "cache_dir": ""})
    try:
        path = jobs._jobs_dir_path()
        assert path == tmp_path / "jobs"
        assert path.is_dir()
    finally:
        monkeypatch.setattr(jobs, "_jobs_dir", None)
