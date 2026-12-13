"""Coverage-focused tests for ``nupm.selfupdate`` and ``nupm.smart``.

Hermetic, mock-driven tests that never contact the network, spawn real
commands, or touch the real home directory. They are meant to drive
statement+branch coverage of both modules toward 100%.
"""
from __future__ import annotations

import hashlib
import io
import itertools
import json
import os
import subprocess
import sys
import tarfile
import tempfile
import time
import unittest
import zipfile
from pathlib import Path
from types import SimpleNamespace

import pytest

from nupm import selfupdate, smart
from nupm.guard import SecurityPolicy
from nupm.tasktrust import TaskDenied


def _boom(*args, **kwargs):
    raise OSError("boom")


def _stat_with(mode):
    return lambda self, *a, **k: SimpleNamespace(st_mode=mode)


def _write_registry(path, packages):
    path.write_text(json.dumps({"packages": packages}), encoding="utf-8")
    return path


def _write_json(path, data):
    path.write_text(json.dumps(data), encoding="utf-8")
    return path


def _make_zip(path, files):
    with zipfile.ZipFile(path, "w") as archive:
        for name, data in files.items():
            archive.writestr(name, data)


def _make_targz(path, members):
    with tarfile.open(path, "w:gz") as archive:
        for name, data in members.items():
            payload = data.encode("utf-8") if isinstance(data, str) else data
            info = tarfile.TarInfo(name)
            info.size = len(payload)
            archive.addfile(info, io.BytesIO(payload))


@pytest.fixture(autouse=True)
def _hermetic(monkeypatch, tmp_path):
    """Clear all NOVIUM_* env vars and redirect Path.home to tmp_path."""
    for key in list(os.environ):
        if key.startswith("NOVIUM_"):
            monkeypatch.delenv(key, raising=False)
    monkeypatch.setattr(Path, "home", lambda: tmp_path)
    return tmp_path


@pytest.fixture(autouse=True)
def _no_software_scan(monkeypatch):
    """detect_run_plan must not run the real software scanner."""
    monkeypatch.setattr("nupm.software.scan", lambda *a, **k: None)


# ---------------------------------------------------------------------------
# selfupdate.usable_release / _parse_ver
# ---------------------------------------------------------------------------

def test_usable_release_edge_cases():
    assert selfupdate.usable_release("v1.2.3-rc1", {"sha256": " x "})
    assert selfupdate.usable_release("1.2.3+build.5", {"sha256": "x"})
    # Prerelease + build metadata is valid SemVer.
    assert selfupdate.usable_release("1.2.3-rc1+build.5", {"sha256": "x"})
    assert selfupdate.usable_release("1.2.3.4", {"sha256": "x"})
    assert selfupdate.usable_release(" 1.2.3 ", {"sha256": "x"})
    assert not selfupdate.usable_release("1.2.3.4.5", {"sha256": "x"})
    assert not selfupdate.usable_release("v", {"sha256": "x"})
    assert not selfupdate.usable_release("1.2.3", None)
    assert not selfupdate.usable_release("1.2.3", {"sha256": "   "})
    # Non-string checksums are rejected by the hardened gate.
    assert not selfupdate.usable_release("1.2.3", {"sha256": 123})


def test_parse_ver_edge_cases():
    assert selfupdate._parse_ver("garbage") == (0,)
    assert selfupdate._parse_ver("1.2.3.4.5") == (1, 2, 3)
    # Prerelease digits must not inflate the numeric comparison tuple.
    assert selfupdate._parse_ver("v2.0-rc1") == (2, 0)


# ---------------------------------------------------------------------------
# selfupdate.check_self_update
# ---------------------------------------------------------------------------

def test_check_self_update_offline(monkeypatch):
    monkeypatch.setenv("NOVIUM_OFFLINE", "1")
    cur = selfupdate._current_version()
    assert selfupdate.check_self_update("https://ignored.invalid") == (False, cur, cur)


def test_check_self_update_no_registry():
    cur = selfupdate._current_version()
    assert selfupdate.check_self_update() == (False, cur, cur)


def test_check_self_update_home_registry(tmp_path):
    reg = tmp_path / ".novium" / "local-registry" / "registry.json"
    reg.parent.mkdir(parents=True)
    _write_registry(reg, {"novium_upm": {"9999.0.0": {"sha256": "x"}}})
    avail, _cur, newest = selfupdate.check_self_update()
    assert avail is True
    assert newest == "9999.0.0"


def test_check_self_update_env_registry(tmp_path, monkeypatch):
    reg = _write_registry(tmp_path / "r.json", {"nupm": {"9999.0.0": {"sha256": "x"}}})
    monkeypatch.setenv("NOVIUM_REGISTRY", reg.as_uri())
    assert selfupdate.check_self_update()[0] is True


def test_check_self_update_malformed_entries_and_aliases(tmp_path):
    reg = _write_registry(tmp_path / "r.json", {
        "novium_upm": {"bad-version": {"sha256": "x"}, "9999.0.1": {}},
        "novium-upm": {"9998.0.0": {"sha256": "y"}},
        "nupm": {"9999.0.0": {"sha256": "z"}, "9998.5.0": {"sha256": "w"}},
    })
    avail, _cur, newest = selfupdate.check_self_update(reg.as_uri())
    assert avail is True
    assert newest == "9999.0.0"


def test_check_self_update_newest_not_greater_than_current(tmp_path):
    reg = _write_registry(tmp_path / "r.json", {"nupm": {"0.0.1": {"sha256": "x"}}})
    avail, _cur, newest = selfupdate.check_self_update(reg.as_uri())
    assert avail is False
    assert newest == "0.0.1"


def test_check_self_update_corrupt_registry(tmp_path):
    bad = tmp_path / "r.json"
    bad.write_text("{nope", encoding="utf-8")
    cur = selfupdate._current_version()
    assert selfupdate.check_self_update(bad.as_uri()) == (False, cur, cur)


# ---------------------------------------------------------------------------
# selfupdate notice cache / maybe_self_update
# ---------------------------------------------------------------------------

def test_notice_cache_path_env_and_home(tmp_path, monkeypatch):
    assert selfupdate._notice_cache_path() == tmp_path / ".novium" / "self-update-check.json"
    monkeypatch.setenv("NOVIUM_CACHE_DIR", str(tmp_path / "custom"))
    assert selfupdate._notice_cache_path() == tmp_path / "custom" / "self-update-check.json"


def test_cached_notice_hit_expiry_short_and_corrupt():
    path = selfupdate._notice_cache_path()
    path.parent.mkdir(parents=True, exist_ok=True)
    fresh = (True, "1.0.0", "2.0.0")

    path.write_text(json.dumps({
        "k": {"checked_at": selfupdate.time.time(), "result": list(fresh)}}),
        encoding="utf-8")
    assert selfupdate._cached_notice("k") == fresh
    assert selfupdate._cached_notice("missing") is None

    path.write_text(json.dumps({"k": {"checked_at": 0, "result": list(fresh)}}),
                    encoding="utf-8")
    assert selfupdate._cached_notice("k") is None

    path.write_text(json.dumps({
        "k": {"checked_at": selfupdate.time.time(), "result": [True, "1"]}}),
        encoding="utf-8")
    assert selfupdate._cached_notice("k") is None

    path.write_text("not json", encoding="utf-8")
    assert selfupdate._cached_notice("k") is None


def test_cache_notice_writes_and_repairs_corrupt():
    path = selfupdate._notice_cache_path()
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text("corrupt", encoding="utf-8")
    selfupdate._cache_notice("k", (True, "1", "2"))
    assert selfupdate._cached_notice("k") == (True, "1", "2")
    selfupdate._cache_notice("k2", (False, "1", "1"))
    data = json.loads(path.read_text(encoding="utf-8"))
    assert set(data) == {"k", "k2"}


def test_cache_notice_swallows_oserror(monkeypatch):
    monkeypatch.setattr(Path, "write_text", _boom)
    selfupdate._cache_notice("k", (True, "1", "2"))


def test_maybe_self_update_respects_flags(monkeypatch, capsys):
    selfupdate.maybe_self_update()
    assert capsys.readouterr().out == ""
    monkeypatch.setenv("NOVIUM_NO_SELF_UPDATE", "1")
    monkeypatch.setenv("NOVIUM_SELF_UPDATE_NOTICE", "1")
    selfupdate.maybe_self_update()
    assert capsys.readouterr().out == ""


def test_maybe_self_update_cache_hit_and_miss(monkeypatch, capsys):
    monkeypatch.setenv("NOVIUM_SELF_UPDATE_NOTICE", "1")
    calls = []

    def fake_check(url=""):
        calls.append(url)
        return (True, "1.0.0", "2.0.0")

    monkeypatch.setattr(selfupdate, "check_self_update", fake_check)
    selfupdate.maybe_self_update("reg")
    selfupdate.maybe_self_update("reg")
    assert len(calls) == 1
    assert "self-update 1.0.0 -> 2.0.0" in capsys.readouterr().out


def test_maybe_self_update_no_available_notice(monkeypatch, capsys):
    monkeypatch.setenv("NOVIUM_SELF_UPDATE_NOTICE", "1")
    monkeypatch.setattr(selfupdate, "_cached_notice", lambda k: (False, "1.0.0", "1.0.0"))
    selfupdate.maybe_self_update()
    assert capsys.readouterr().out == ""


def test_maybe_self_update_uses_registry_env_key(monkeypatch):
    monkeypatch.setenv("NOVIUM_SELF_UPDATE_NOTICE", "1")
    monkeypatch.setenv("NOVIUM_REGISTRY", "reg-from-env")
    monkeypatch.setattr(selfupdate, "_cached_notice", lambda k: None)
    seen = []
    monkeypatch.setattr(selfupdate, "_cache_notice", lambda k, r: seen.append(k))
    monkeypatch.setattr(selfupdate, "check_self_update", lambda url="": (False, "1", "1"))
    selfupdate.maybe_self_update()
    assert seen == ["reg-from-env"]


def test_maybe_self_update_swallows_exceptions(monkeypatch, capsys):
    monkeypatch.setenv("NOVIUM_SELF_UPDATE_NOTICE", "1")
    monkeypatch.setattr(selfupdate, "_cached_notice", _boom)
    selfupdate.maybe_self_update()
    assert capsys.readouterr().out == ""


# ---------------------------------------------------------------------------
# selfupdate._trusted_checkout / _release_entry
# ---------------------------------------------------------------------------

def test_trusted_checkout_windows(monkeypatch, tmp_path):
    monkeypatch.setattr(os, "name", "nt")
    assert selfupdate._trusted_checkout(tmp_path) is True


def test_trusted_checkout_posix_modes(monkeypatch, tmp_path):
    monkeypatch.setattr(os, "name", "posix")
    monkeypatch.setattr(Path, "stat", _stat_with(0o755))
    assert selfupdate._trusted_checkout(tmp_path) is True
    monkeypatch.setattr(Path, "stat", _stat_with(0o777))
    assert selfupdate._trusted_checkout(tmp_path) is False
    monkeypatch.setattr(Path, "stat", _boom)
    assert selfupdate._trusted_checkout(tmp_path) is False


def test_release_entry_multiple_keys_and_missing(tmp_path):
    reg = _write_registry(tmp_path / "r.json", {
        "novium_upm": {"1.0.0": {"url": "a"}},
        "nupm": {"2.0.0": {"url": "b"}},
    })
    entry = selfupdate._release_entry(reg.as_uri(), "2.0.0")
    assert entry["url"].endswith("/b")
    assert selfupdate._release_entry(reg.as_uri(), "3.0.0") == {}

    reg2 = _write_registry(tmp_path / "r2.json", {"novium_upm": "not-a-dict"})
    assert selfupdate._release_entry(reg2.as_uri(), "1.0.0") == {}

    reg3 = _write_registry(tmp_path / "r3.json", {"nupm": {"1.0.0": "not-a-dict"}})
    assert selfupdate._release_entry(reg3.as_uri(), "1.0.0") == {}

    bad = tmp_path / "bad.json"
    bad.write_text("{bad", encoding="utf-8")
    assert selfupdate._release_entry(bad.as_uri(), "1.0.0") == {}


# ---------------------------------------------------------------------------
# selfupdate._download_verified
# ---------------------------------------------------------------------------

@pytest.fixture
def dl_mocks(monkeypatch, tmp_path):
    artifact = tmp_path / "pkg.whl"
    artifact.write_bytes(b"payload")
    monkeypatch.setattr("nupm.downloader.guess_filename", lambda url: "pkg.whl")

    def fake_download(url, destination, *, expected_hash, timeout):
        destination.write_bytes(b"payload")
        return SimpleNamespace(path=str(destination))

    monkeypatch.setattr("nupm.downloader.download", fake_download)
    monkeypatch.setattr("nupm.signing.default_trust_store", lambda: object())
    monkeypatch.setattr("nupm.guard.load_policy", lambda: SecurityPolicy())
    return artifact


def test_download_verified_missing_url(tmp_path, dl_mocks):
    with pytest.raises(RuntimeError, match="no artifact URL"):
        selfupdate._download_verified({"sha256": "abc"}, tmp_path)


def test_download_verified_missing_sha(tmp_path, dl_mocks):
    with pytest.raises(RuntimeError, match="no sha256"):
        selfupdate._download_verified({"source": "https://x/pkg.whl"}, tmp_path)


def test_download_verified_unsigned_ok(tmp_path, dl_mocks):
    artifact = selfupdate._download_verified(
        {"source": "https://x/pkg.whl", "sha256": "abc"}, tmp_path)
    assert artifact == tmp_path / "pkg.whl"


def test_download_verified_signature_accepted(tmp_path, dl_mocks, monkeypatch):
    monkeypatch.setattr("nupm.signing.verify_package_signature", lambda *a: (True, "ok"))
    artifact = selfupdate._download_verified(
        {"url": "https://x/pkg.whl", "sha256": "abc", "signature": "sig"}, tmp_path)
    assert artifact.name == "pkg.whl"


def test_download_verified_signature_rejected(tmp_path, dl_mocks, monkeypatch):
    monkeypatch.setattr("nupm.signing.verify_package_signature", lambda *a: (False, "bad"))
    with pytest.raises(RuntimeError, match="signature rejected: bad"):
        selfupdate._download_verified(
            {"url": "https://x/pkg.whl", "sha256": "abc", "signature": "sig"}, tmp_path)


def test_download_verified_signature_required(tmp_path, dl_mocks, monkeypatch):
    monkeypatch.setattr("nupm.guard.load_policy",
                        lambda: SecurityPolicy(require_signatures=True))
    with pytest.raises(RuntimeError, match="signature required"):
        selfupdate._download_verified(
            {"url": "https://x/pkg.whl", "sha256": "abc"}, tmp_path)


# ---------------------------------------------------------------------------
# selfupdate._install_artifact
# ---------------------------------------------------------------------------

@pytest.fixture
def run_capture(monkeypatch):
    state = {"rc": 0, "raise": None, "calls": []}

    def fake_run(cmd, **kwargs):
        state["calls"].append(cmd)
        if state["raise"]:
            raise state["raise"]
        return SimpleNamespace(returncode=state["rc"])

    monkeypatch.setattr(selfupdate.subprocess, "run", fake_run)
    return state


@pytest.fixture
def stage_dirs(monkeypatch, tmp_path):
    counter = itertools.count()

    def mkdtemp(prefix=""):
        stage = tmp_path / f"stage-{next(counter)}"
        stage.mkdir()
        return str(stage)

    monkeypatch.setattr(tempfile, "mkdtemp", mkdtemp)


def test_install_whl(run_capture, tmp_path):
    art = tmp_path / "p.whl"
    art.write_bytes(b"x")
    assert selfupdate._install_artifact(art, "2.0.0") == 0
    cmd = run_capture["calls"][0]
    assert cmd[:5] == [sys.executable, "-m", "pip", "install", "-q"]
    assert "--force-reinstall" in cmd
    assert str(art) in cmd


def test_install_msi_and_exe(run_capture, tmp_path, monkeypatch):
    monkeypatch.setattr(sys, "platform", "win32")
    msi = tmp_path / "p.msi"
    msi.write_bytes(b"x")
    assert selfupdate._install_artifact(msi, "2") == 0
    assert run_capture["calls"][-1] == ["msiexec", "/i", str(msi), "/qn", "/norestart"]

    exe = tmp_path / "p.exe"
    exe.write_bytes(b"x")
    assert selfupdate._install_artifact(exe, "2") == 0
    assert run_capture["calls"][-1] == [str(exe), "/install", "/quiet", "/norestart"]


def test_install_failure_returncode(run_capture, tmp_path, capsys):
    art = tmp_path / "p.whl"
    art.write_bytes(b"x")
    run_capture["rc"] = 3
    assert selfupdate._install_artifact(art, "2") == 1
    assert "install failed (rc=3)" in capsys.readouterr().err


def test_install_unsupported(tmp_path):
    with pytest.raises(RuntimeError, match="unsupported self-update artifact type"):
        selfupdate._install_artifact(tmp_path / "p.deb", "2")
    with pytest.raises(RuntimeError, match=r"\(none\)"):
        selfupdate._install_artifact(tmp_path / "NOEXT", "2")


def test_install_zip_single_dir(run_capture, stage_dirs, tmp_path):
    art = tmp_path / "p.zip"
    _make_zip(art, {"pkg/pyproject.toml": "[project]\nname='x'\n"})
    assert selfupdate._install_artifact(art, "2") == 0
    cmd = run_capture["calls"][0]
    assert "-e" in cmd
    assert (Path(cmd[-1]) / "pyproject.toml").is_file()


def test_install_zip_root_pyproject(run_capture, stage_dirs, tmp_path):
    art = tmp_path / "p.zip"
    _make_zip(art, {"pyproject.toml": "[project]\nname='x'\n",
                    "a/f.txt": "1", "b/f.txt": "2"})
    assert selfupdate._install_artifact(art, "2") == 0
    cmd = run_capture["calls"][0]
    assert Path(cmd[-1]).name.startswith("stage-")
    assert (Path(cmd[-1]) / "pyproject.toml").is_file()


def test_install_zip_no_pyproject(run_capture, stage_dirs, tmp_path):
    art = tmp_path / "p.zip"
    _make_zip(art, {"pkg/readme.txt": "hi"})
    with pytest.raises(RuntimeError, match=r"no pyproject\.toml"):
        selfupdate._install_artifact(art, "2")
    assert not run_capture["calls"]


def test_install_tgz(run_capture, stage_dirs, tmp_path):
    art = tmp_path / "p.tgz"
    _make_targz(art, {"pkg/pyproject.toml": "[project]\nname='x'\n"})
    assert selfupdate._install_artifact(art, "2") == 0
    cmd = run_capture["calls"][0]
    assert (Path(cmd[-1]) / "pyproject.toml").is_file()


def test_install_targz_is_supported(run_capture, tmp_path):
    # .tar.gz is detected by full filename, not Path.suffix (which is .gz).
    art = tmp_path / "p.tar.gz"
    _make_targz(art, {"pkg/pyproject.toml": "[project]\nname='x'\n"})
    rc = selfupdate._install_artifact(art, "2")
    assert rc == 0
    assert run_capture["calls"]


def test_install_tgz_no_pyproject(run_capture, stage_dirs, tmp_path):
    art = tmp_path / "p.tgz"
    _make_targz(art, {"pkg/readme.txt": "hi"})
    with pytest.raises(RuntimeError, match=r"no pyproject\.toml"):
        selfupdate._install_artifact(art, "2")
    assert not run_capture["calls"]


# ---------------------------------------------------------------------------
# selfupdate.do_self_update
# ---------------------------------------------------------------------------

@pytest.fixture
def newer(monkeypatch):
    monkeypatch.setattr(selfupdate, "check_self_update",
                        lambda url="": (True, "1.0.0", "2.0.0"))


@pytest.fixture
def audit_ok(monkeypatch):
    events = []

    def fake_audit(event, **kwargs):
        events.append(event)
        return {}

    monkeypatch.setattr("nupm.guard.audit", fake_audit)
    return events


def test_do_self_update_already_latest(monkeypatch, capsys):
    monkeypatch.setattr(selfupdate, "check_self_update",
                        lambda url="": (False, "1.0.0", "1.0.0"))
    assert selfupdate.do_self_update() == 0
    assert "already latest" in capsys.readouterr().out


def test_do_self_update_artifact_success(newer, audit_ok, monkeypatch, tmp_path, capsys):
    art = tmp_path / "p.whl"
    art.write_bytes(b"x")
    monkeypatch.setattr(selfupdate, "_release_entry", lambda u, v: {"url": "x"})
    monkeypatch.setattr(selfupdate, "_download_verified", lambda e, d: art)
    monkeypatch.setattr(selfupdate, "_install_artifact", lambda a, v: 0)
    assert selfupdate.do_self_update("reg") == 0
    assert audit_ok == ["selfupdate.start", "selfupdate.ok"]
    assert "self-update ok (2.0.0)" in capsys.readouterr().out


def test_do_self_update_audit_failure_is_tolerated(newer, monkeypatch, tmp_path, capsys):
    monkeypatch.setattr("nupm.guard.audit", _boom)
    art = tmp_path / "p.whl"
    art.write_bytes(b"x")
    monkeypatch.setattr(selfupdate, "_release_entry", lambda u, v: {"url": "x"})
    monkeypatch.setattr(selfupdate, "_download_verified", lambda e, d: art)
    monkeypatch.setattr(selfupdate, "_install_artifact", lambda a, v: 0)
    assert selfupdate.do_self_update("reg") == 0
    assert "self-update ok (2.0.0)" in capsys.readouterr().out


def test_do_self_update_verification_failure(newer, audit_ok, monkeypatch, capsys):
    monkeypatch.setattr(selfupdate, "_release_entry", lambda u, v: {"url": "x"})
    monkeypatch.setattr(selfupdate, "_download_verified", _boom)
    assert selfupdate.do_self_update("reg") == 1
    assert "verification failed" in capsys.readouterr().err


def test_do_self_update_install_exception(newer, audit_ok, monkeypatch, tmp_path, capsys):
    monkeypatch.setattr(selfupdate, "_release_entry", lambda u, v: {"url": "x"})
    monkeypatch.setattr(selfupdate, "_download_verified", lambda e, d: tmp_path / "p.whl")
    monkeypatch.setattr(selfupdate, "_install_artifact", _boom)
    assert selfupdate.do_self_update("reg") == 1
    assert "install failed" in capsys.readouterr().err


def test_do_self_update_artifact_rc_nonzero(newer, audit_ok, monkeypatch, tmp_path, capsys):
    monkeypatch.setattr(selfupdate, "_release_entry", lambda u, v: {"url": "x"})
    monkeypatch.setattr(selfupdate, "_download_verified", lambda e, d: tmp_path / "p.whl")
    monkeypatch.setattr(selfupdate, "_install_artifact", lambda a, v: 1)
    assert selfupdate.do_self_update("reg") == 1
    assert "self-update ok" not in capsys.readouterr().out
    assert audit_ok == ["selfupdate.start"]


def test_do_self_update_local_refused(newer, audit_ok, monkeypatch, capsys):
    monkeypatch.setattr(selfupdate, "_release_entry", lambda u, v: {})
    monkeypatch.setattr(selfupdate, "_trusted_checkout", lambda p: False)
    assert selfupdate.do_self_update("reg") == 1
    assert "world-writable" in capsys.readouterr().err


def test_do_self_update_local_flag_required(newer, audit_ok, monkeypatch, capsys):
    monkeypatch.setattr(selfupdate, "_release_entry", lambda u, v: {})
    monkeypatch.setattr(selfupdate, "_trusted_checkout", lambda p: True)
    assert selfupdate.do_self_update("reg") == 1
    assert "NOVIUM_SELF_UPDATE_LOCAL=1" in capsys.readouterr().err


def test_do_self_update_local_success(newer, audit_ok, monkeypatch, run_capture, capsys):
    monkeypatch.setattr(selfupdate, "_release_entry", lambda u, v: {})
    monkeypatch.setattr(selfupdate, "_trusted_checkout", lambda p: True)
    monkeypatch.setenv("NOVIUM_SELF_UPDATE_LOCAL", "1")
    assert selfupdate.do_self_update("reg") == 0
    assert "self-update ok" in capsys.readouterr().out
    assert "-e" in run_capture["calls"][0]


def test_do_self_update_local_nonzero(newer, audit_ok, monkeypatch, run_capture, capsys):
    monkeypatch.setattr(selfupdate, "_release_entry", lambda u, v: {})
    monkeypatch.setattr(selfupdate, "_trusted_checkout", lambda p: True)
    monkeypatch.setenv("NOVIUM_SELF_UPDATE_LOCAL", "1")
    run_capture["rc"] = 2
    assert selfupdate.do_self_update("reg") == 1
    assert "pull manager folder" in capsys.readouterr().out


def test_do_self_update_local_exception(newer, audit_ok, monkeypatch, run_capture, capsys):
    monkeypatch.setattr(selfupdate, "_release_entry", lambda u, v: {})
    monkeypatch.setattr(selfupdate, "_trusted_checkout", lambda p: True)
    monkeypatch.setenv("NOVIUM_SELF_UPDATE_LOCAL", "1")
    run_capture["raise"] = OSError("boom")
    assert selfupdate.do_self_update("reg") == 1
    assert "reinstall failed" in capsys.readouterr().err


# ---------------------------------------------------------------------------
# smart: sync / fingerprint / stamp / manifest helpers
# ---------------------------------------------------------------------------

def test_manifest_and_lock_path_candidates(tmp_path):
    assert smart._manifest_path(tmp_path) is None
    assert smart._lock_path(tmp_path) is None
    (tmp_path / "nupm.json").write_text("{}", encoding="utf-8")
    assert smart._manifest_path(tmp_path) == tmp_path / "nupm.json"
    for name in ("novium.lock", "nupm.lock.json", "novium.lock.json"):
        p = tmp_path / name
        p.write_text("{}", encoding="utf-8")
        assert smart._lock_path(tmp_path) == p
        p.unlink()


def test_manifest_fingerprint_no_manifest_and_error(monkeypatch, tmp_path):
    assert smart.manifest_fingerprint(tmp_path) == ""

    class BadReader:
        def read_bytes(self):
            raise OSError("no")

    monkeypatch.setattr(smart, "_manifest_path", lambda p: BadReader())
    assert smart.manifest_fingerprint(tmp_path) == ""


def test_manifest_fingerprint_hash(tmp_path):
    (tmp_path / "novium.json").write_text("abc", encoding="utf-8")
    assert smart.manifest_fingerprint(tmp_path) == hashlib.sha256(b"abc").hexdigest()[:16]


def test_needs_sync_no_manifest_and_no_lock(tmp_path):
    assert smart.needs_sync(tmp_path) == (False, "no manifest")
    (tmp_path / "novium.json").write_text("{}", encoding="utf-8")
    need, reason = smart.needs_sync(tmp_path)
    assert need is True
    assert "no lockfile" in reason


def test_needs_sync_manifest_newer(tmp_path):
    manifest = tmp_path / "novium.json"
    lock = tmp_path / "novium.lock.json"
    manifest.write_text("{}", encoding="utf-8")
    lock.write_text("{}", encoding="utf-8")
    now = time.time()
    os.utime(manifest, (now + 20, now + 20))
    os.utime(lock, (now, now))
    assert smart.needs_sync(tmp_path) == (True, "novium.json newer than lockfile")


def test_needs_sync_stat_failed(monkeypatch, tmp_path):
    class BadStat:
        def stat(self):
            raise OSError("boom")

    monkeypatch.setattr(smart, "_manifest_path", lambda p: BadStat())
    monkeypatch.setattr(smart, "_lock_path", lambda p: BadStat())
    assert smart.needs_sync(tmp_path) == (True, "stat failed")


def test_needs_sync_fingerprint_mismatch_and_bad_lock(tmp_path):
    manifest = tmp_path / "novium.json"
    manifest.write_text('{"a": 1}', encoding="utf-8")
    lock = tmp_path / "novium.lock.json"
    lock.write_text(json.dumps({"manifestFingerprint": "stale"}), encoding="utf-8")
    now = time.time()
    os.utime(lock, (now + 20, now + 20))
    os.utime(manifest, (now, now))
    need, reason = smart.needs_sync(tmp_path)
    assert need is True
    assert "dependencies changed" in reason

    lock.write_text("{}", encoding="utf-8")
    os.utime(lock, (now + 60, now + 60))
    assert smart.needs_sync(tmp_path) == (False, "up to date")

    lock.write_text("{nope", encoding="utf-8")
    os.utime(lock, (now + 60, now + 60))
    assert smart.needs_sync(tmp_path) == (False, "up to date")


def test_stamp_lockfile_no_lock_and_failure(monkeypatch, tmp_path):
    assert smart.stamp_lockfile(tmp_path) is None
    (tmp_path / "novium.lock.json").write_text("{}", encoding="utf-8")
    monkeypatch.setattr(Path, "replace", _boom)
    assert smart.stamp_lockfile(tmp_path) is None
    assert not list(tmp_path.glob("tmp*"))


def test_ensure_synced_paths(monkeypatch, tmp_path, capsys):
    monkeypatch.setattr(smart, "needs_sync", lambda p: (False, "up to date"))
    assert smart.ensure_synced(tmp_path) == 0

    monkeypatch.setattr(smart, "needs_sync", lambda p: (True, "stale"))
    calls = []

    def fake_install(p, registry_url=""):
        calls.append(registry_url)
        return 0

    monkeypatch.setattr("nupm.install.execute_install", fake_install)
    stamped = []
    monkeypatch.setattr(smart, "stamp_lockfile", lambda p: stamped.append(p))
    assert smart.ensure_synced(tmp_path, "reg") == 0
    assert calls == ["reg"]
    assert stamped == [tmp_path]
    assert "auto-syncing" in capsys.readouterr().out

    monkeypatch.setattr("nupm.install.execute_install", lambda p, registry_url="": 5)
    assert smart.ensure_synced(tmp_path) == 5
    assert len(stamped) == 1


def test_load_manifest_dict_branches(tmp_path):
    assert smart._load_manifest_dict(tmp_path) == {}
    (tmp_path / "novium.json").write_text("{bad", encoding="utf-8")
    assert smart._load_manifest_dict(tmp_path) == {}
    (tmp_path / "novium.json").write_text('{"name": "x"}', encoding="utf-8")
    assert smart._load_manifest_dict(tmp_path) == {"name": "x"}
    (tmp_path / "novium.json").unlink()
    (tmp_path / "nupm.json").write_text('{"name": "y"}', encoding="utf-8")
    assert smart._load_manifest_dict(tmp_path) == {"name": "y"}


# ---------------------------------------------------------------------------
# smart: ecosystem / task detection
# ---------------------------------------------------------------------------

def test_js_runner_selection(tmp_path):
    assert smart._js_runner(tmp_path) == "npm"
    (tmp_path / "yarn.lock").write_text("", encoding="utf-8")
    assert smart._js_runner(tmp_path) == "yarn"
    (tmp_path / "pnpm-lock.yaml").write_text("", encoding="utf-8")
    assert smart._js_runner(tmp_path) == "pnpm"
    (tmp_path / "package-lock.json").write_text("", encoding="utf-8")
    assert smart._js_runner(tmp_path) == "pnpm"


def test_make_targets_parsing(tmp_path):
    assert smart._make_targets(tmp_path) == set()
    (tmp_path / "GNUmakefile").write_text(
        "# comment\nall:\n\techo hi\n  spaced:\n.phony: all\nbuild: dep # x\nx=y: bad\n",
        encoding="utf-8")
    targets = smart._make_targets(tmp_path)
    assert "all" in targets
    assert "build" in targets
    assert ".phony" in targets
    assert "  spaced" not in targets
    assert "x=y" not in targets

    (tmp_path / "Makefile").write_text("foo:\n", encoding="utf-8")
    assert smart._make_targets(tmp_path) == {"foo"}
    (tmp_path / "Makefile").unlink()
    (tmp_path / "makefile").write_text("bar:\n", encoding="utf-8")
    assert smart._make_targets(tmp_path) == {"bar"}


def test_make_targets_read_error(monkeypatch, tmp_path):
    (tmp_path / "Makefile").write_text("all:\n", encoding="utf-8")
    monkeypatch.setattr(Path, "read_text", _boom)
    assert smart._make_targets(tmp_path) == set()


def test_pyproject_text_branches(monkeypatch, tmp_path):
    assert smart._pyproject_text(tmp_path) == ""
    (tmp_path / "pyproject.toml").write_text("[x]\n", encoding="utf-8")
    assert smart._pyproject_text(tmp_path) == "[x]\n"
    monkeypatch.setattr(Path, "read_text", _boom)
    assert smart._pyproject_text(tmp_path) == ""


def test_auto_detect_package_json_variants(tmp_path):
    pkg = tmp_path / "package.json"
    pkg.write_text("{bad", encoding="utf-8")
    assert smart.auto_detect_task(tmp_path, "build") == ""

    pkg.write_text(json.dumps({"scripts": 5}), encoding="utf-8")
    assert smart.auto_detect_task(tmp_path, "build") == ""

    pkg.write_text(json.dumps({"scripts": {"build": "", "test": "jest",
                                           "lint": 42}}), encoding="utf-8")
    assert smart.auto_detect_task(tmp_path, "build") == ""
    assert smart.auto_detect_task(tmp_path, "lint") == ""
    assert smart.auto_detect_task(tmp_path, "test") == "npm run test"

    pkg.write_text(json.dumps({"scripts": {"custom": "do-it"}}), encoding="utf-8")
    assert smart.auto_detect_task(tmp_path, "custom") == "npm run custom"

    pkg.write_text(json.dumps([1, 2]), encoding="utf-8")
    assert smart.auto_detect_task(tmp_path, "test") == ""


def test_auto_detect_make_special_keys(tmp_path):
    (tmp_path / "Makefile").write_text(
        "check:\n\techo ok\nall:\n\techo all\n", encoding="utf-8")
    assert smart.auto_detect_task(tmp_path, "test") == "make check"
    assert smart.auto_detect_task(tmp_path, "lint") == "make check"
    assert smart.auto_detect_task(tmp_path, "build") == "make all"
    assert smart.auto_detect_task(tmp_path, "deploy") == ""


def test_auto_detect_ecosystems_unknown_task(tmp_path):
    (tmp_path / "Cargo.toml").write_text("", encoding="utf-8")
    assert smart.auto_detect_task(tmp_path, "weird") == ""
    assert smart.auto_detect_task(tmp_path, "build") == "cargo build --release"
    (tmp_path / "Cargo.toml").unlink()

    (tmp_path / "go.mod").write_text("", encoding="utf-8")
    assert smart.auto_detect_task(tmp_path, "weird") == ""
    assert smart.auto_detect_task(tmp_path, "build") == "go build ./..."
    assert smart.auto_detect_task(tmp_path, "run") == "go run ."
    assert smart.auto_detect_task(tmp_path, "lint") == "go vet ./..."
    (tmp_path / "go.mod").unlink()

    (tmp_path / "CMakeLists.txt").write_text("", encoding="utf-8")
    assert smart.auto_detect_task(tmp_path, "lint") == ""
    assert smart.auto_detect_task(tmp_path, "build").startswith("cmake -S .")
    assert smart.auto_detect_task(tmp_path, "test").startswith("ctest ")


def test_auto_detect_python_variants(tmp_path):
    pyproject = tmp_path / "pyproject.toml"
    pyproject.write_text("[build-system]\nrequires=[]\n", encoding="utf-8")
    assert smart.auto_detect_task(tmp_path, "build") == "python -m build"
    assert smart.auto_detect_task(tmp_path, "test") == ""

    (tmp_path / "test_thing.py").write_text("", encoding="utf-8")
    assert smart.auto_detect_task(tmp_path, "test") == "python -m pytest -q"
    (tmp_path / "test_thing.py").unlink()

    (tmp_path / "tests").mkdir()
    assert smart.auto_detect_task(tmp_path, "test") == "python -m pytest -q"
    (tmp_path / "tests").rmdir()

    pyproject.write_text("[tool.pytest.ini_options]\n", encoding="utf-8")
    assert smart.auto_detect_task(tmp_path, "test") == "python -m pytest -q"

    pyproject.write_text("[tool.ruff]\n", encoding="utf-8")
    assert smart.auto_detect_task(tmp_path, "lint") == "ruff check ."
    pyproject.unlink()

    (tmp_path / "setup.py").write_text("", encoding="utf-8")
    assert smart.auto_detect_task(tmp_path, "build") == "python setup.py build"
    (tmp_path / ".ruff.toml").write_text("", encoding="utf-8")
    assert smart.auto_detect_task(tmp_path, "lint") == "ruff check ."
    (tmp_path / ".ruff.toml").unlink()
    (tmp_path / "ruff.toml").write_text("", encoding="utf-8")
    assert smart.auto_detect_task(tmp_path, "lint") == "ruff check ."


def test_auto_detect_nothing(tmp_path):
    assert smart.auto_detect_task(tmp_path, "build") == ""


def test_auto_detect_setup_py_vanishes_between_checks(monkeypatch, tmp_path):
    # Covers the (in practice unreachable) False arm of the setup.py elif:
    # setup.py is present for the outer gate but gone by the inner check.
    (tmp_path / "setup.py").write_text("", encoding="utf-8")
    original = Path.is_file
    seen = []

    def fake_is_file(self, *a, **k):
        if self.name == "setup.py":
            seen.append(self)
            return len(seen) == 1
        return original(self, *a, **k)

    monkeypatch.setattr(smart, "_pyproject_text", lambda p: "")
    monkeypatch.setattr(Path, "is_file", fake_is_file)
    assert smart.auto_detect_task(tmp_path, "build") == ""
    assert len(seen) == 2


def test_declared_task_aliases_and_gate(tmp_path):
    _write_json(tmp_path / "novium.json", {
        "ecosystem": {"nupm": {"start": "echo started", "stress": "echo stress",
                               "test": 42, "clean": "  "}},
    })
    assert smart.declared_task(tmp_path, "run") == "echo started"
    assert smart.declared_task(tmp_path, "test") == "echo stress"
    assert smart.declared_task(tmp_path, "lint") == ""

    _write_json(tmp_path / "novium.json", {"ecosystem": {"nupm": "bad"}})
    assert smart.declared_task(tmp_path, "run") == ""
    _write_json(tmp_path / "novium.json", {"ecosystem": None})
    assert smart.declared_task(tmp_path, "run") == ""


def test_detect_run_plan_scan_failure(tmp_path, monkeypatch):
    def bad_scan(*a, **k):
        raise RuntimeError("no scan")

    monkeypatch.setattr("nupm.software.scan", bad_scan)
    plan = smart.detect_run_plan(tmp_path)
    assert plan["manifest_name"] == tmp_path.name
    assert plan["build_cmd"] == ""
    assert plan["run_cmd"] == ""


def test_detect_run_plan_manifest_fields(tmp_path):
    _write_json(tmp_path / "novium.json", {
        "name": "named",
        "ecosystem": {"nupm": {"run": "python app.py", "start": "echo start"}},
        "build": {"command": "echo build", "system": "CMake"},
    })
    plan = smart.detect_run_plan(tmp_path)
    assert plan["manifest_name"] == "named"
    assert plan["build_cmd"] == "echo build"
    assert plan["run_cmd"] == "python app.py"
    assert plan["system"] == "cmake"


def test_detect_run_plan_start_alias_and_skips(tmp_path):
    _write_json(tmp_path / "novium.json", {"ecosystem": {"nupm": {"start": "echo start"}}})
    plan = smart.detect_run_plan(tmp_path)
    assert plan["run_cmd"] == "echo start"

    _write_json(tmp_path / "novium.json", {"ecosystem": {"nupm": {"build": "echo b"}}})
    plan = smart.detect_run_plan(tmp_path)
    assert plan["build_cmd"] == "echo b"
    assert plan["system"] == ""


def test_detect_run_plan_system_detection(tmp_path):
    cases = [
        ("CMakeLists.txt", "cmake"),
        ("Cargo.toml", "cargo"),
        ("go.mod", "go"),
        ("pyproject.toml", "python"),
        ("setup.py", "python"),
        ("app.nom", "novium-lang"),
        ("app.nom", "novium-lang"),
    ]
    for filename, expected in cases:
        marker = tmp_path / filename
        marker.write_text("", encoding="utf-8")
        plan = smart.detect_run_plan(tmp_path)
        assert plan["system"] == expected, filename
        marker.unlink()


# ---------------------------------------------------------------------------
# smart: launcher / shell / quoting
# ---------------------------------------------------------------------------

def test_launcher_argv(monkeypatch):
    monkeypatch.setattr(smart.shutil, "which", lambda name: "/usr/bin/nupm")
    assert smart._nupm_launcher_argv() == ["/usr/bin/nupm"]

    monkeypatch.setattr(smart.shutil, "which", lambda name: None)
    argv = smart._nupm_launcher_argv()
    assert argv is not None
    assert argv[0] == sys.executable
    assert argv[1].endswith(".py")

    monkeypatch.setattr(Path, "is_file", lambda self, *a, **k: False)
    assert smart._nupm_launcher_argv() is None


def test_ensure_launcher_short_circuits(monkeypatch):
    monkeypatch.setattr(smart.shutil, "which", lambda name: "/usr/bin/nupm")
    assert smart.ensure_nupm_launcher() == ""
    monkeypatch.setattr(smart.shutil, "which", lambda name: None)
    monkeypatch.setattr(smart, "_nupm_launcher_argv", lambda: None)
    assert smart.ensure_nupm_launcher() == ""


def test_ensure_launcher_first_try_oserror(monkeypatch, tmp_path):
    monkeypatch.setattr(smart.shutil, "which", lambda name: None)
    monkeypatch.setattr(smart, "_nupm_launcher_argv", lambda: [sys.executable, "x.py"])

    class FakeCache:
        @staticmethod
        def default_cache_root():
            raise OSError("no cache")

    monkeypatch.setattr("nupm.cache.PackageCache", FakeCache)
    assert smart.ensure_nupm_launcher() == ""


def test_ensure_launcher_world_writable(monkeypatch, tmp_path):
    import stat as statmod

    monkeypatch.setattr(smart.shutil, "which", lambda name: None)
    monkeypatch.setattr(smart, "_nupm_launcher_argv", lambda: [sys.executable, "x.py"])

    class FakeCache:
        @staticmethod
        def default_cache_root():
            return tmp_path / "cache" / "pkg"

    monkeypatch.setattr("nupm.cache.PackageCache", FakeCache)
    monkeypatch.setattr("nupm.guard.harden_permissions", lambda p: None)
    monkeypatch.setattr(os, "name", "posix")
    monkeypatch.setattr(Path, "stat", _stat_with(statmod.S_IWOTH | 0o755))
    assert smart.ensure_nupm_launcher() == ""


def test_ensure_launcher_second_try_oserror(monkeypatch, tmp_path):
    monkeypatch.setattr(smart.shutil, "which", lambda name: None)
    monkeypatch.setattr(smart, "_nupm_launcher_argv", lambda: [sys.executable, "x.py"])

    class FakeCache:
        @staticmethod
        def default_cache_root():
            return tmp_path / "cache" / "pkg"

    monkeypatch.setattr("nupm.cache.PackageCache", FakeCache)
    monkeypatch.setattr("nupm.guard.harden_permissions", lambda p: None)
    monkeypatch.setattr(os, "name", "posix")
    monkeypatch.setattr(Path, "stat", _stat_with(0o755))
    monkeypatch.setattr(Path, "write_text", _boom)
    assert smart.ensure_nupm_launcher() == ""


def test_ensure_launcher_creates_windows_shims(monkeypatch, tmp_path):
    monkeypatch.setattr(smart.shutil, "which", lambda name: None)
    argv = [sys.executable, "C:\\tools\\novium-upm.py"]
    monkeypatch.setattr(smart, "_nupm_launcher_argv", lambda: argv)

    class FakeCache:
        @staticmethod
        def default_cache_root():
            return tmp_path / "cache" / "pkg"

    monkeypatch.setattr("nupm.cache.PackageCache", FakeCache)
    hardened = []
    monkeypatch.setattr("nupm.guard.harden_permissions", lambda p: hardened.append(p))
    monkeypatch.setattr(os, "name", "nt")
    bindir = smart.ensure_nupm_launcher()
    assert bindir == str(tmp_path / "cache" / "bin")
    shim = tmp_path / "cache" / "bin" / "nupm.cmd"
    assert shim.is_file()
    assert '"' in shim.read_text(encoding="utf-8")
    assert (tmp_path / "cache" / "bin" / "nupm.bat").is_file()
    assert len(hardened) == 3  # bindir + both shims


def test_ensure_launcher_creates_posix_shim(monkeypatch, tmp_path):
    monkeypatch.setattr(smart.shutil, "which", lambda name: None)
    monkeypatch.setattr(smart, "_nupm_launcher_argv",
                        lambda: [sys.executable, "/opt/novium-upm.py"])

    class FakeCache:
        @staticmethod
        def default_cache_root():
            return tmp_path / "cache" / "pkg"

    monkeypatch.setattr("nupm.cache.PackageCache", FakeCache)
    monkeypatch.setattr("nupm.guard.harden_permissions", lambda p: None)
    monkeypatch.setattr(os, "name", "posix")
    monkeypatch.setattr(Path, "stat", _stat_with(0o755))
    smart.ensure_nupm_launcher()
    shim = tmp_path / "cache" / "bin" / "nupm"
    # Path.stat is patched above, so use read_text/os.stat to verify creation.
    assert os.path.isfile(shim)
    assert shim.read_text(encoding="utf-8").startswith("#!/bin/sh")


def test_ensure_launcher_skips_existing_posix_shim(monkeypatch, tmp_path):
    import stat as statmod

    monkeypatch.setattr(smart.shutil, "which", lambda name: None)
    monkeypatch.setattr(smart, "_nupm_launcher_argv", lambda: [sys.executable, "x.py"])

    class FakeCache:
        @staticmethod
        def default_cache_root():
            return tmp_path / "cache" / "pkg"

    monkeypatch.setattr("nupm.cache.PackageCache", FakeCache)
    monkeypatch.setattr("nupm.guard.harden_permissions", lambda p: None)
    monkeypatch.setattr(os, "name", "posix")
    # Create the real files before patching Path.stat (mkdir uses is_dir).
    bindir = tmp_path / "cache" / "bin"
    bindir.mkdir(parents=True)
    shim = bindir / "nupm"
    shim.write_text("EXISTING", encoding="utf-8")
    def fake_stat(self, *a, **k):
        kind = statmod.S_IFDIR if self.name == "bin" else statmod.S_IFREG
        return SimpleNamespace(st_mode=kind | 0o755)

    monkeypatch.setattr(Path, "stat", fake_stat)

    original = Path.write_text
    writes = []
    monkeypatch.setattr(Path, "write_text",
                        lambda self, *a, **k: writes.append(self) or original(self, *a, **k))
    assert smart.ensure_nupm_launcher() == str(bindir)
    assert writes == []
    assert shim.read_text(encoding="utf-8") == "EXISTING"


def test_ensure_launcher_skips_existing_shims(monkeypatch, tmp_path):
    monkeypatch.setattr(smart.shutil, "which", lambda name: None)
    monkeypatch.setattr(smart, "_nupm_launcher_argv", lambda: [sys.executable, "x.py"])

    class FakeCache:
        @staticmethod
        def default_cache_root():
            return tmp_path / "cache" / "pkg"

    monkeypatch.setattr("nupm.cache.PackageCache", FakeCache)
    monkeypatch.setattr("nupm.guard.harden_permissions", lambda p: None)
    monkeypatch.setattr(os, "name", "nt")
    bindir = tmp_path / "cache" / "bin"
    bindir.mkdir(parents=True)
    for name in ("nupm.cmd", "nupm.bat"):
        (bindir / name).write_text("ORIGINAL", encoding="utf-8")

    original = Path.write_text
    writes = []
    monkeypatch.setattr(Path, "write_text",
                        lambda self, *a, **k: writes.append(self) or original(self, *a, **k))
    assert smart.ensure_nupm_launcher() == str(bindir)
    assert writes == []
    assert (bindir / "nupm.cmd").read_text(encoding="utf-8") == "ORIGINAL"


@pytest.fixture
def shell_run(monkeypatch):
    state = {"rc": 0, "raise": None, "calls": []}

    def fake_run(cmd, **kwargs):
        state["calls"].append((cmd, kwargs))
        if state["raise"]:
            raise state["raise"]
        return SimpleNamespace(returncode=state["rc"])

    monkeypatch.setattr(smart.subprocess, "run", fake_run)
    return state


@pytest.fixture
def hermetic_shell(monkeypatch, shell_run):
    monkeypatch.setattr("nupm.ux.in_session", lambda: False)
    monkeypatch.setattr("nupm.tasktrust.check_task", lambda *a, **k: True)
    monkeypatch.setattr(smart, "ensure_nupm_launcher", lambda: "")
    return shell_run


def test_run_shell_rejections(hermetic_shell, capsys, tmp_path):
    assert smart._run_shell("", tmp_path) == 2
    assert smart._run_shell("   ", tmp_path) == 2
    assert smart._run_shell(123, tmp_path) == 2
    assert smart._run_shell("a\x00b", tmp_path) == 2
    assert smart._run_shell("a\nb", tmp_path) == 2
    assert smart._run_shell("a\rb", tmp_path) == 2
    assert smart._run_shell("x" * 4097, tmp_path) == 2
    assert hermetic_shell["calls"] == []
    err = capsys.readouterr().err
    assert "empty command" in err
    assert "NUL" in err
    assert "multi-line" in err
    assert "too long" in err


def test_run_shell_trust_skipped_outside_session(hermetic_shell, monkeypatch, tmp_path):
    called = []
    monkeypatch.setattr("nupm.tasktrust.check_task", lambda *a, **k: called.append(a))
    assert smart._run_shell("echo ok", tmp_path) == 0
    assert called == []


def test_run_shell_trust_check_invoked(hermetic_shell, monkeypatch, tmp_path):
    monkeypatch.setattr("nupm.ux.in_session", lambda: True)
    monkeypatch.setattr("nupm.ux.flag",
                        lambda name: {"yes": True, "non_interactive": False}.get(name, False))
    called = []
    monkeypatch.setattr("nupm.tasktrust.check_task", lambda *a, **k: called.append((a, k)))
    assert smart._run_shell("echo ok", tmp_path) == 0
    assert called[0][1] == {"assume_yes": True, "non_interactive": False}


def test_run_shell_task_denied(hermetic_shell, monkeypatch, tmp_path, capsys):
    monkeypatch.setattr("nupm.ux.in_session", lambda: True)

    def deny(*a, **k):
        raise TaskDenied("nope")

    monkeypatch.setattr("nupm.tasktrust.check_task", deny)
    assert smart._run_shell("echo ok", tmp_path) == 2
    assert "task not trusted" in capsys.readouterr().err


def test_run_shell_trust_check_failure(hermetic_shell, monkeypatch, tmp_path, capsys):
    monkeypatch.setattr("nupm.ux.in_session", lambda: True)
    monkeypatch.setattr("nupm.tasktrust.check_task", _boom)
    assert smart._run_shell("echo ok", tmp_path) == 2
    assert "task trust check failed" in capsys.readouterr().err


def test_run_shell_timeout_values(hermetic_shell, monkeypatch, tmp_path):
    monkeypatch.setenv("NOVIUM_CMD_TIMEOUT", "not-an-int")
    assert smart._run_shell("echo ok", tmp_path) == 0
    assert hermetic_shell["calls"][-1][1]["timeout"] == 600

    monkeypatch.setenv("NOVIUM_CMD_TIMEOUT", "1")
    smart._run_shell("echo ok", tmp_path)
    assert hermetic_shell["calls"][-1][1]["timeout"] == 10

    monkeypatch.setenv("NOVIUM_CMD_TIMEOUT", "999999")
    smart._run_shell("echo ok", tmp_path)
    assert hermetic_shell["calls"][-1][1]["timeout"] == 86400


def test_run_shell_env_path(hermetic_shell, monkeypatch, tmp_path):
    shim = "C:\\shim"
    monkeypatch.setattr(smart, "ensure_nupm_launcher", lambda: shim)
    passed_env = {"A": "1", "PATH": "orig"}
    assert smart._run_shell("echo ok", tmp_path, env=passed_env) == 0
    used = hermetic_shell["calls"][0][1]["env"]
    assert used["PATH"].startswith(shim + os.pathsep)
    assert used["A"] == "1"
    assert "PATH" in passed_env


def test_run_shell_timeout_expired(hermetic_shell, tmp_path, capsys):
    hermetic_shell["raise"] = subprocess.TimeoutExpired("echo ok", 10)
    assert smart._run_shell("echo ok", tmp_path) == 124
    assert "timed out" in capsys.readouterr().err


def test_run_shell_run_exception(hermetic_shell, tmp_path, capsys):
    hermetic_shell["raise"] = OSError("boom")
    assert smart._run_shell("echo ok", tmp_path) == 1
    assert "run failed" in capsys.readouterr().err


def test_run_shell_nonzero(hermetic_shell, tmp_path, capsys):
    hermetic_shell["rc"] = 7
    assert smart._run_shell("echo ok", tmp_path) == 7
    assert "$ echo ok" in capsys.readouterr().out


def test_quote_args_windows(monkeypatch):
    monkeypatch.setattr(os, "name", "nt")
    assert smart.quote_args(["a b", 'say "hi"']) == '"a b" "say ""hi"""'
    with pytest.raises(ValueError, match="expansion"):
        smart.quote_args(["%PATH%"])
    with pytest.raises(ValueError, match="expansion"):
        smart.quote_args(["!VAR!"])
    for bad in ("a\x00b", "a\nb", "a\rb"):
        with pytest.raises(ValueError, match="NUL or newline"):
            smart.quote_args([bad])


@unittest.skipIf(sys.platform == "win32", "POSIX shell quoting test")
def test_quote_args_posix(monkeypatch):
    monkeypatch.setattr(os, "name", "posix")
    # quote_args deliberately uses double-quote style on all platforms
    # (documented in smart.quote_args) for identical behavior everywhere.
    assert smart.quote_args(["a b", "plain", "$HOME"]) == '"a b" "plain" "$HOME"'
