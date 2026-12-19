"""Targeted coverage sprint tests for small uncovered branches.

Each test pins one previously-uncovered defensive/edge branch so the
suite-wide coverage floor can keep rising toward 100%.
"""
from __future__ import annotations

import json
import sys
import tarfile
from pathlib import Path
from types import SimpleNamespace

import pytest


def test_actions_declared_entry_file_wins(tmp_path):
    from nupm import actions

    (tmp_path / "novium.json").write_text(json.dumps(
        {"name": "demo", "version": "0.1.0", "entry": "custom.py"}), encoding="utf-8")
    (tmp_path / "custom.py").write_text("", encoding="utf-8")
    (tmp_path / "app.py").write_text("", encoding="utf-8")
    assert actions._python_entry(tmp_path, ["x"]) == [sys.executable, "custom.py", "x"]


def test_guard_harden_permissions_posix_paths(tmp_path, monkeypatch):
    from nupm import guard

    calls = []
    directory = tmp_path / "d"
    directory.mkdir()
    file = tmp_path / "f"
    file.write_text("x")
    fake_os = SimpleNamespace(
        name="posix",
        chmod=lambda p, mode: calls.append((Path(p), mode)))
    monkeypatch.setattr(guard, "os", fake_os)
    guard.harden_permissions(directory)
    guard.harden_permissions(file)
    guard.harden_permissions(tmp_path / "missing")  # no-op, no chmod call
    assert calls == [(directory, 0o700), (file, 0o600)]

    def boom(*a, **k):
        raise OSError("denied")

    fake_os.chmod = boom
    guard.harden_permissions(file)  # swallowed, never raises


def test_fun_quiet_flag(monkeypatch):
    from nupm import fun

    monkeypatch.setattr("nupm.ux.flag", lambda name: name == "quiet")
    assert fun._quiet() is True
    monkeypatch.setattr("nupm.ux.flag", lambda name: False)
    assert fun._quiet() is False


def test_troll_negative_count_clamped(capsys, monkeypatch):
    from nupm import troll

    monkeypatch.setattr(troll, "unique_jokes", lambda n: ["joke!"] * n)
    assert troll.joke_command(SimpleNamespace(count=-3)) == 0
    assert capsys.readouterr().out.splitlines() == ["joke!"]


def test_manifest_normalize_and_null_fields():
    from nupm.manifest import NoviumManifest, _normalize_pep440_pre

    assert _normalize_pep440_pre("rc25") == "rc.25"
    assert _normalize_pep440_pre("something-else") == "something-else"
    m = NoviumManifest.from_dict({
        "name": "demo", "version": "1.0.0",
        "dependencies": None, "authors": None, "build": None,
        "c_dependencies": None,
    })
    assert m.dependencies == {}
    assert m.authors == []
    assert m.build == {"target": "native", "profile": "debug"}


def test_jobs_missing_dir_and_idle_loop(tmp_path, monkeypatch):
    from nupm import jobs

    missing = tmp_path / "no-such-dir"
    monkeypatch.setattr(jobs, "_jobs_dir_path", lambda: missing)
    assert jobs.list_jobs() == []
    assert jobs._pop_next_job() is None

    joined = []

    class FakeWorker:
        def join(self, timeout=None):
            joined.append(timeout)

    monkeypatch.setattr(jobs, "_worker", FakeWorker())
    monkeypatch.setattr(jobs, "_worker_started", True)
    jobs._stop_worker()
    assert joined == [5]

    monkeypatch.setattr(jobs, "_worker", None)
    calls = {"n": 0}

    def fake_pop():
        calls["n"] += 1
        jobs._worker_stop.set()
        return None

    monkeypatch.setattr(jobs, "_pop_next_job", fake_pop)
    monkeypatch.setattr(jobs.time, "sleep", lambda seconds: None)
    jobs._worker_stop.clear()
    try:
        jobs._worker_loop()
    finally:
        jobs._worker_stop.clear()
    assert calls["n"] >= 1


def test_software_detection_cache_oserror_swallowed(tmp_path, monkeypatch):
    from nupm import software

    blocker = tmp_path / "blocker"
    blocker.write_text("x")
    monkeypatch.setattr(software, "_detection_cache_path",
                        lambda: blocker / "cache.json")
    software._save_detection_cache("sig", {})  # parent is a file -> swallowed


def test_ux_daemon_stderr_tty_enables_color(monkeypatch):
    from nupm import ux

    monkeypatch.delenv("NO_COLOR", raising=False)
    monkeypatch.delenv("FORCE_COLOR", raising=False)
    monkeypatch.setenv("TERM", "xterm")
    monkeypatch.setenv("NOVIUM_IN_DAEMON", "1")
    monkeypatch.setenv("NOVIUM_DAEMON_STDERR_TTY", "1")
    assert ux.color_enabled() is True


def test_workspace_non_dict_members_tolerated(tmp_path):
    from nupm.workspace import WorkspaceManager

    (tmp_path / "novium.workspace.json").write_text(
        json.dumps({"members": ["not-a-dict"]}), encoding="utf-8")
    ws = WorkspaceManager(tmp_path)
    assert ws.members == {}
    findings = ws.audit()  # also exercises the audit-side non-dict guard
    assert all(f.title != "Missing novium.workspace.json" for f in findings)


def test_registry_cached_index_shortcut(monkeypatch):
    from nupm import fastcache
    from nupm.registry import PackageRegistry

    reg = PackageRegistry("http://127.0.0.1:9/registry.json")
    cached = {"packages": {"x": {"1.0.0": {}}}}
    reg._cached_index = cached
    assert reg.load_index() is cached

    reg2 = PackageRegistry("http://127.0.0.1:9/registry.json")
    monkeypatch.setattr(fastcache, "enabled", lambda: True)
    monkeypatch.setattr(fastcache, "get", lambda key, ttl, factory: cached)
    assert reg2.load_index() is cached


def test_security_special_tar_member_rejected(tmp_path):
    from nupm.security import SecurityError, safe_extract_tar

    archive = tmp_path / "special.tar"
    with tarfile.open(archive, "w", format=tarfile.USTAR_FORMAT) as tf:
        info = tarfile.TarInfo("mystery")
        info.type = b"N"  # neither file, dir, link, device, nor fifo
        info.size = 0
        tf.addfile(info)
    with pytest.raises(SecurityError, match="special archive member"):
        safe_extract_tar(archive, tmp_path / "out")


def test_package_fallback_version_without_source_or_metadata(monkeypatch):
    import builtins
    import importlib
    import importlib.metadata

    import nupm as pkg

    real_open = builtins.open

    def no_pyproject_open(file, *a, **k):
        if str(file).endswith("pyproject.toml"):
            raise OSError("no pyproject in this simulated install")
        return real_open(file, *a, **k)

    def no_dist(name):
        raise importlib.metadata.PackageNotFoundError(name)

    try:
        monkeypatch.setattr(builtins, "open", no_pyproject_open)
        monkeypatch.setattr(importlib.metadata, "version", no_dist)
        reloaded = importlib.reload(pkg)
        assert reloaded.__version__ == reloaded._FALLBACK_VERSION
    finally:
        monkeypatch.undo()
        importlib.reload(pkg)


def _llama_response(payload_obj):
    import json as _json

    class Resp:
        def read(self):
            return _json.dumps(payload_obj).encode()

        def __enter__(self):
            return self

        def __exit__(self, *a):
            return False

    return Resp()


def test_llama_release_malformed_shapes(monkeypatch):
    from nupm import components

    monkeypatch.delenv("NOVIUM_LLAMA_URL", raising=False)
    monkeypatch.delenv("NOVIUM_OFFLINE", raising=False)
    monkeypatch.setattr(components.sys, "platform", "linux")
    monkeypatch.setattr(components.platform, "machine", lambda: "x86_64")
    # Non-dict JSON document.
    monkeypatch.setattr(components.urllib.request, "urlopen",
                        lambda *a, **k: _llama_response(["not", "a", "dict"]))
    assert components._llama_release() is None
    # Assets is not a list.
    monkeypatch.setattr(components.urllib.request, "urlopen",
                        lambda *a, **k: _llama_response(
                            {"tag_name": "b1", "assets": {"x": 1}}))
    assert components._llama_release() is None
    # Non-dict asset entries are skipped, later match still wins.
    monkeypatch.setattr(components.urllib.request, "urlopen",
                        lambda *a, **k: _llama_response(
                            {"tag_name": "b2", "assets": [
                                "junk",
                                {"name": "llama-b2-bin-linux-x64.zip",
                                 "browser_download_url": "https://x/lin.zip"},
                            ]}))
    assert components._llama_release() == ("https://x/lin.zip", "b2")


def test_cached_archive_oserror_paths(tmp_path, monkeypatch):
    from nupm import components

    dest = tmp_path / "c.zip"
    dest.write_bytes(b"payload")
    comp = components.Component("cargo", "https://x/c.zip", sha256="a" * 64)

    real_stat = Path.stat
    calls = {"n": 0}

    def flaky_stat(self, *a, **k):
        calls["n"] += 1
        if calls["n"] > 1:
            raise OSError("stat boom")
        return real_stat(self, *a, **k)

    monkeypatch.setattr(Path, "stat", flaky_stat)
    assert components._cached_archive_ok(dest, comp) is False
    monkeypatch.undo()

    def boom_open(self, *a, **k):
        raise OSError("open boom")

    monkeypatch.setattr(Path, "open", boom_open)
    assert components._cached_archive_ok(dest, comp) is False


def test_daemon_cleanup_glob_oserror(tmp_path, monkeypatch):
    from nupm import daemon

    def boom(self, *a, **k):
        raise OSError("glob boom")

    monkeypatch.setattr(Path, "glob", boom)
    assert daemon.cleanup_stale_mei_dirs(root=tmp_path) == 0


def test_share_local_ip_success_path():
    from nupm import share

    assert share._local_ip_for("127.0.0.1") == "127.0.0.1"


def test_install_components_newline_on_tty(tmp_path, monkeypatch):
    from nupm import components, downloader, engine

    monkeypatch.setattr(engine, "tools_root", lambda: tmp_path)
    monkeypatch.setattr(engine, "load_manifest", dict)
    monkeypatch.setattr(engine, "save_manifest", lambda m: None)
    monkeypatch.setattr(
        engine, "extract",
        lambda src, dst, kind="zip": (Path(dst).mkdir(parents=True, exist_ok=True),
                                      (Path(dst) / "cargo.exe").write_bytes(b"e")))
    monkeypatch.setattr(engine, "find_executables",
                        lambda target, names: [target / "cargo.exe"])
    monkeypatch.setattr(engine, "write_shims",
                        lambda name, xs, scope: [tmp_path / "cargo.cmd"])
    monkeypatch.setattr(downloader, "max_bytes_default", lambda: 10 << 30)

    def fake_download(url, dest, **kw):
        Path(dest).write_bytes(b"payload-bytes")

    monkeypatch.setattr(downloader, "download", fake_download)

    class FakeStderr:
        def __init__(self):
            self.writes = []

        def isatty(self):
            return True

        def write(self, text):
            self.writes.append(text)

        def flush(self):
            pass

    fake = FakeStderr()
    monkeypatch.setattr(components.sys, "stderr", fake)
    monkeypatch.setattr(components.progress, "bar", lambda pct, w: "[####]")
    comp = components.Component("cargo", "https://example.test/cargo.zip",
                                version="1.0")
    assert components.install_components([comp], jobs=1) == 0
    assert "\n" in fake.writes
