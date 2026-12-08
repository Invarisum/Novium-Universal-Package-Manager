"""Adversarial, hermetic security tests for NUPM's hardening pass.

Everything here stays offline and inside pytest's ``tmp_path``: the only
network-facing calls are mocked, and all user-home paths are redirected through
``NOVIUM_HOME`` / ``NOVIUM_CACHE_DIR`` by the autouse fixture below.

Covered surfaces: ``nupm.guard`` (redaction, path confinement, checksum policy,
hash-chained audit), the locked ``TrustStore``, registry credential scoping and
signature gating, constant-time checksum rejection, cache/CAS symlink and
content-integrity defenses, install URL checksums and hashed fetch filenames,
script escaping in ``env``/``shell``, and the self-update local-reinstall gate.
"""
from __future__ import annotations

import base64
import hashlib
import hmac
import io
import json
import os
import re
import tarfile
import tempfile
import urllib.request
import zipfile
from pathlib import Path
from unittest.mock import Mock

import pytest
from hypothesis import given, settings
from hypothesis import strategies as st

from nupm import downloader, guard, install, selfupdate, shell, signing
from nupm import env as env_mod
from nupm import registry as registry_mod
from nupm.cache import PackageCache
from nupm.lockfile import LockEntry, Lockfile
from nupm.manifest import NoviumManifest, SemVer
from nupm.registry import PackageRegistry, RegistrySignatureError
from nupm.security import SecurityError as DigestError
from nupm.security import verify_checksum

FAST = settings(max_examples=50, deadline=None)


@pytest.fixture(autouse=True)
def _hermetic_env(monkeypatch, tmp_path):
    """Clear inherited knobs and point every home/cache lookup at tmp_path."""
    for key in [key for key in os.environ if key.startswith("NOVIUM_")]:
        monkeypatch.delenv(key, raising=False)
    monkeypatch.setenv("NOVIUM_HOME", str(tmp_path / "novium_home"))
    monkeypatch.setenv("NOVIUM_CACHE_DIR", str(tmp_path / "novium_cache"))


def _pub(seed: str) -> str:
    """A syntactically valid raw Ed25519-style public key (no crypto needed)."""
    return base64.b64encode(hashlib.sha256(seed.encode("utf-8")).digest()).decode("ascii")


def _audit_records(path: Path) -> list[dict]:
    return [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines() if line.strip()]


def _zip_bytes(files: dict[str, str]) -> bytes:
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as zf:
        for name, content in files.items():
            zf.writestr(name, content)
    return buf.getvalue()


def _fake_downloader(archive: bytes):
    def download(url, dest, **kwargs):
        path = Path(dest)
        path.write_bytes(archive)
        return path
    return download


# --------------------------------------------------------------------------- #
# guard.redact                                                                 #
# --------------------------------------------------------------------------- #


def test_redact_masks_bearer_and_assignment_tokens():
    text = "Bearer abcdef123456 and TOKEN=hunter2supersecret"
    out = guard.redact(text)
    assert "abcdef123456" not in out
    assert "hunter2supersecret" not in out
    assert out.count("<redacted>") >= 2


def test_redact_authorization_bearer_on_one_line():
    out = guard.redact("Authorization: Bearer abcdef123456")
    assert "abcdef123456" not in out


def test_redact_masks_url_credentials_but_keeps_host_and_path():
    out = guard.redact("GET https://alice:s3cr3t@registry.example.com/pkg.nupkg failed")
    assert "alice:s3cr3t" not in out
    assert "s3cr3t" not in out
    assert "registry.example.com/pkg.nupkg" in out


def test_redact_does_not_produce_false_positives_on_normal_paths():
    samples = (
        r"C:\dev\proj\src\main.py",
        "/home/dev/proj/src/main.py",
        "https://registry.example.com/index.json",
        "NOVIUM_JOBS=8",
        "tokenizer/config.json",
    )
    for sample in samples:
        assert guard.redact(sample) == sample


# --------------------------------------------------------------------------- #
# guard.safe_resolve / harden_permissions                                      #
# --------------------------------------------------------------------------- #


def test_safe_resolve_rejects_traversal_absolute_and_drive_paths(tmp_path):
    base = tmp_path / "base"
    base.mkdir()
    hostile = (
        "../escape.txt",
        "a/../../escape.txt",
        "/etc/passwd",
        "\\Windows\\System32\\drivers\\etc\\hosts",
        "C:\\evil\\payload.exe",
        "c:/evil/payload.exe",
        "",
    )
    for candidate in hostile:
        with pytest.raises(guard.SecurityError):
            guard.safe_resolve(base, candidate)


def test_safe_resolve_allows_nested_path_and_rejects_symlink_component(tmp_path):
    base = tmp_path / "base"
    base.mkdir()
    assert guard.safe_resolve(base, "a/b/c.txt") == base / "a" / "b" / "c.txt"

    outside = tmp_path / "outside"
    outside.mkdir()
    link = base / "escape"
    try:
        link.symlink_to(outside, target_is_directory=True)
    except OSError as exc:
        pytest.skip(f"symlink creation not permitted: {exc}")
    with pytest.raises(guard.SecurityError):
        guard.safe_resolve(base, "escape/inside.txt")


def test_harden_permissions_is_safe_on_all_platforms(tmp_path):
    directory = tmp_path / "dir"
    directory.mkdir()
    target = directory / "file.txt"
    target.write_text("data", encoding="utf-8")
    guard.harden_permissions(directory)
    guard.harden_permissions(target)
    guard.harden_permissions(tmp_path / "does-not-exist")  # best-effort no-op
    if os.name != "nt":  # pragma: no cover - POSIX only
        import stat

        assert stat.S_IMODE(directory.stat().st_mode) == 0o700
        assert stat.S_IMODE(target.stat().st_mode) == 0o600


# --------------------------------------------------------------------------- #
# guard.enforce_checksum                                                       #
# --------------------------------------------------------------------------- #


def test_enforce_checksum_accepts_correct_and_rejects_wrong():
    data = b"payload"
    good = hashlib.sha256(data).hexdigest()
    guard.enforce_checksum(data, good)
    guard.enforce_checksum(data, good.upper())
    with pytest.raises(guard.SecurityError):
        guard.enforce_checksum(data, "0" * 64)


def test_enforce_checksum_missing_depends_on_policy(monkeypatch):
    guard.enforce_checksum(b"x", "")  # no policy: allowed
    with pytest.raises(guard.SecurityError):
        guard.enforce_checksum(b"x", "", required=True)
    monkeypatch.setenv("NOVIUM_SEC_REQUIRE_CHECKSUMS", "1")
    with pytest.raises(guard.SecurityError):
        guard.enforce_checksum(b"x", "")


# --------------------------------------------------------------------------- #
# guard.audit / verify_audit                                                   #
# --------------------------------------------------------------------------- #


def test_audit_builds_hash_chain_and_redacts_secrets(monkeypatch, tmp_path):
    monkeypatch.setenv("NOVIUM_HOME", str(tmp_path / "audit_home"))
    guard.audit("install.start", token="Bearer abcdef123456", path="/home/dev/pkg")
    guard.audit("install.ok", password="password=hunter2supersecret")
    path = guard.audit_path()
    assert path.is_file()
    raw = path.read_text(encoding="utf-8")
    assert "abcdef123456" not in raw
    assert "hunter2supersecret" not in raw

    records = _audit_records(path)
    assert len(records) == 2
    assert records[0]["prev"] == guard.GENESIS
    assert records[1]["prev"] == records[0]["hash"]
    assert guard.verify_audit(path) == (True, "ok")


@pytest.mark.parametrize("mutation", ["data", "prev", "hash"])
def test_audit_tampering_any_record_fails_verification(monkeypatch, tmp_path, mutation):
    monkeypatch.setenv("NOVIUM_HOME", str(tmp_path / "audit_home"))
    guard.audit("one")
    guard.audit("two", note="clean")
    path = guard.audit_path()
    records = _audit_records(path)

    record = records[0]
    if mutation == "data":
        record["event"] = "tampered"
    elif mutation == "prev":
        record["prev"] = "f" * 64
    else:
        record["hash"] = "f" * 64

    path.write_text(
        "\n".join(json.dumps(item, sort_keys=True, separators=(",", ":")) for item in records) + "\n",
        encoding="utf-8",
    )
    ok, detail = guard.verify_audit(path)
    assert not ok
    assert detail


def test_audit_disabled_by_no_audit_flag(monkeypatch, tmp_path):
    monkeypatch.setenv("NOVIUM_HOME", str(tmp_path / "audit_home"))
    monkeypatch.setenv("NOVIUM_SEC_NO_AUDIT", "1")
    assert guard.audit("ignored", token="Bearer abcdef123456") == {}
    assert not guard.audit_path().exists()
    assert guard.verify_audit() == (True, "no audit log")


def test_verify_audit_missing_log_is_ok(tmp_path):
    assert guard.verify_audit(tmp_path / "missing.log") == (True, "no audit log")


# --------------------------------------------------------------------------- #
# TrustStore locked mode                                                       #
# --------------------------------------------------------------------------- #


def test_truststore_tofu_works_before_explicit_pinning(tmp_path):
    store = signing.TrustStore(tmp_path / "keys.json")
    pub = _pub("alice")
    kid = signing.key_id(pub)
    store.check("alice", kid, pub)
    assert store.pinned_key("alice") == kid
    assert store.key_for_id(kid) == pub
    store.check("alice", kid, pub)  # idempotent re-check is fine


def test_truststore_locked_refuses_invented_publisher_and_foreign_keys(tmp_path):
    store = signing.TrustStore(tmp_path / "keys.json")
    pinned_pub, other_pub = _pub("pinned"), _pub("attacker")
    pinned_kid, other_kid = signing.key_id(pinned_pub), signing.key_id(other_pub)
    store.pin_key(pinned_pub)
    assert store._locked is True

    # An attacker cannot bootstrap trust by inventing a publisher name.
    with pytest.raises(signing.TrustError):
        store.check("invented-publisher", pinned_kid, pinned_pub)
    # Nor by presenting a different key under an existing publisher.
    with pytest.raises(signing.TrustError):
        store.check("alice", other_kid, other_pub)
    # Nor by claiming a mismatched key id.
    with pytest.raises(signing.TrustError):
        store.check("alice", other_kid, pinned_pub)


def test_truststore_locked_flag_persists_across_reload(tmp_path):
    path = tmp_path / "keys.json"
    store = signing.TrustStore(path)
    store.pin_key(_pub("pinned"))
    assert json.loads(path.read_text(encoding="utf-8"))["locked"] is True

    reloaded = signing.TrustStore(path)
    assert reloaded._locked is True
    rogue = _pub("rogue")
    with pytest.raises(signing.TrustError):
        reloaded.check("rogue", signing.key_id(rogue), rogue)


def test_truststore_rotation_cannot_bootstrap_an_unknown_publisher(tmp_path):
    store = signing.TrustStore(tmp_path / "keys.json")
    with pytest.raises(signing.TrustError):
        store.rotate_publisher("unknown", _pub("new-key"))


def test_signature_block_is_rejected_for_invented_publisher(monkeypatch, tmp_path):
    monkeypatch.setattr(signing, "crypto_available", lambda: True)
    monkeypatch.setattr(signing, "verify_bytes", lambda *args, **kwargs: True)
    store = signing.TrustStore(tmp_path / "keys.json")
    pub = _pub("pinned")
    store.pin_key(pub)
    block = {
        "algo": "ed25519",
        "key_id": signing.key_id(pub),
        "publisher": "invented-publisher",
        "public_key": pub,
        "value": "c2lnbmF0dXJl",
    }
    ok, reason = signing._check_block(block, b"payload", store)
    assert not ok
    assert "not pinned" in reason


# --------------------------------------------------------------------------- #
# registry credential scoping / signature gate                                 #
# --------------------------------------------------------------------------- #


def test_headers_for_only_sends_auth_to_the_registry_host():
    reg = PackageRegistry(
        "https://registry.example.com/index.json",
        headers={
            "Authorization": "Bearer s3cr3t",
            "Proxy-Authorization": "Basic c3VwZXI=",
            "X-Trace": "1",
        },
    )
    same = reg._headers_for("https://registry.example.com/pkg.nupkg")
    assert same["Authorization"] == "Bearer s3cr3t"
    assert same["Proxy-Authorization"] == "Basic c3VwZXI="
    # Host comparison is case-insensitive (netloc is lowercased).
    assert reg._headers_for("https://REGISTRY.EXAMPLE.COM/x")["Authorization"] == "Bearer s3cr3t"

    for hostile in ("https://cdn.attacker.test/pkg.nupkg", "file:///tmp/pkg.nupkg", "not a url"):
        stripped = reg._headers_for(hostile)
        assert "Authorization" not in stripped
        assert "Proxy-Authorization" not in stripped
        assert stripped["X-Trace"] == "1"


def test_download_package_passes_scoped_headers(monkeypatch):
    captured: dict = {}

    def fake_read(url, **kwargs):
        captured.update(kwargs)
        return b"archive"

    monkeypatch.setattr(registry_mod, "_read_bytes", fake_read)
    reg = PackageRegistry(
        "https://registry.example.com/index.json",
        headers={"Authorization": "Bearer s3cr3t"},
    )
    reg.download_package("https://cdn.attacker.test/pkg.nupkg")
    assert "Authorization" not in captured["headers"]
    reg.download_package("https://registry.example.com/pkg.nupkg")
    assert captured["headers"]["Authorization"] == "Bearer s3cr3t"


def test_registry_signature_gate_fails_closed(tmp_path):
    signed = tmp_path / "signed"
    signed.mkdir()
    (signed / "registry.json").write_text(
        json.dumps({"packages": {}, "signature": {"algo": "ed25519"}}), encoding="utf-8"
    )
    with pytest.raises(RegistrySignatureError, match="trust store"):
        PackageRegistry(str(signed), require_signature=True).load_index()

    unsigned = tmp_path / "unsigned"
    unsigned.mkdir()
    (unsigned / "registry.json").write_text(json.dumps({"packages": {}}), encoding="utf-8")
    with pytest.raises(RegistrySignatureError, match="unsigned"):
        PackageRegistry(str(unsigned), require_signature=True).load_index()
    assert PackageRegistry(str(unsigned)).load_index()["packages"] == {}


# --------------------------------------------------------------------------- #
# security.verify_checksum constant-time gate                                  #
# --------------------------------------------------------------------------- #


def test_verify_checksum_uses_constant_time_compare_and_rejects_wrong(monkeypatch):
    calls = []
    real_compare = hmac.compare_digest

    def spy(a, b):
        calls.append((a, b))
        return real_compare(a, b)

    monkeypatch.setattr(hmac, "compare_digest", spy)
    data = b"payload"
    assert verify_checksum(data, hashlib.sha256(data).hexdigest()) is True
    assert calls
    with pytest.raises(DigestError):
        verify_checksum(data, "0" * 64)
    assert len(calls) >= 2


# --------------------------------------------------------------------------- #
# cache / CAS defenses                                                         #
# --------------------------------------------------------------------------- #


def _cache(tmp_path: Path) -> PackageCache:
    return PackageCache(custom_root=tmp_path / "cache")


def test_cache_clears_dangling_symlink_destination(tmp_path):
    """``_clear_dest`` must unlink a symlink that ``exists()`` reports as False."""
    cache = _cache(tmp_path)
    dest = cache.package_path("pkg", "1.0.0", "lang")
    dest.parent.mkdir(parents=True, exist_ok=True)
    try:
        dest.symlink_to(tmp_path / "missing-target", target_is_directory=True)
    except OSError as exc:
        pytest.skip(f"symlink creation not permitted: {exc}")
    assert dest.is_symlink()
    assert not dest.exists()  # dangling: rmtree/``if dest.exists()`` would skip it

    PackageCache._clear_dest(dest)
    assert not dest.is_symlink()
    dest.mkdir()
    (dest / "file.txt").write_text("real bytes", encoding="utf-8")
    assert (dest / "file.txt").read_text(encoding="utf-8") == "real bytes"


def test_store_directory_clears_dangling_symlink(tmp_path):
    """A planted symlink must not make the end-to-end store path abort."""
    cache = _cache(tmp_path)
    dest = cache.package_path("pkg", "2.0.0", "lang")
    dest.parent.mkdir(parents=True, exist_ok=True)
    try:
        dest.symlink_to(tmp_path / "missing-target", target_is_directory=True)
    except OSError as exc:
        pytest.skip(f"symlink creation not permitted: {exc}")
    source = tmp_path / "src"
    source.mkdir()
    (source / "file.txt").write_text("ok", encoding="utf-8")
    cached = cache.store_directory("pkg", "2.0.0", source, kind="lang")
    assert not dest.is_symlink()
    assert (cached.path / "file.txt").read_text(encoding="utf-8") == "ok"


def test_cache_has_false_when_recorded_content_hash_is_wrong(tmp_path):
    cache = _cache(tmp_path)
    source = tmp_path / "src"
    source.mkdir()
    (source / "file.txt").write_text("original", encoding="utf-8")
    cache.store_directory("pkg", "1.0.0", source)
    assert cache.has("pkg", "1.0.0", "lang")

    meta_path = cache.package_path("pkg", "1.0.0", "lang") / ".novium-package.json"
    meta = json.loads(meta_path.read_text(encoding="utf-8"))
    meta["contentHash"] = "0" * 64
    meta_path.write_text(json.dumps(meta), encoding="utf-8")

    assert cache.has("pkg", "1.0.0", "lang") is False
    assert cache.get("pkg", "1.0.0", "lang") is None


def test_cache_has_false_when_stored_file_bytes_change(tmp_path):
    cache = _cache(tmp_path)
    source = tmp_path / "src"
    source.mkdir()
    payload = source / "file.txt"
    payload.write_text("original", encoding="utf-8")
    pkg = cache.store_directory("pkg", "2.0.0", source)
    assert cache.has("pkg", "2.0.0", "lang")

    (pkg.path / "file.txt").write_bytes(b"tampered\x00payload")
    assert cache.has("pkg", "2.0.0", "lang") is False
    assert cache.get("pkg", "2.0.0", "lang") is None


def _tar_with(tmp_path: Path, members: list[tuple[str, bytes, str]]) -> Path:
    archive = tmp_path / "cache.tar.gz"
    with tarfile.open(archive, "w:gz") as tf:
        for name, kind, linkname in members:
            info = tarfile.TarInfo(name)
            info.type = kind
            info.linkname = linkname
            if kind == tarfile.REGTYPE:
                info.size = 0
            tf.addfile(info)
    return archive


@pytest.mark.parametrize("kind,link,match", [
    (tarfile.SYMTYPE, "../../../outside", "refusing symlink archive member"),
    (tarfile.LNKTYPE, "../../../outside", "refusing unsafe hardlink target"),
])
def test_import_archive_rejects_symlink_and_escaping_hardlink_members(tmp_path, kind, link, match):
    cache = _cache(tmp_path)
    archive = _tar_with(tmp_path, [
        ("packages/good/1.0.0/file.txt", tarfile.REGTYPE, ""),
        ("packages/evil/link", kind, link),
    ])
    with pytest.raises(ValueError, match=match):
        cache.import_archive(archive)


def test_import_archive_rejects_traversal_member(tmp_path):
    cache = _cache(tmp_path)
    archive = _tar_with(tmp_path, [("packages/../../escape.txt", tarfile.REGTYPE, "")])
    with pytest.raises(ValueError, match="unsafe archive member"):
        cache.import_archive(archive)


def test_import_archive_accepts_safe_members(tmp_path):
    cache = _cache(tmp_path)
    archive = _tar_with(tmp_path, [
        ("packages/foo/1.0.0/.novium-package.json", tarfile.REGTYPE, ""),
        ("objects/sha256/aa/" + "a" * 64 + "/file.txt", tarfile.REGTYPE, ""),
    ])
    assert cache.import_archive(archive) == {"packages": 0, "objects": 1}


# --------------------------------------------------------------------------- #
# downloader redirect guard / atomic parallel publish                          #
# --------------------------------------------------------------------------- #


def test_safe_redirect_strips_authorization_on_cross_host_redirect():
    req = urllib.request.Request(
        "https://registry.example.com/pkg",
        headers={"Authorization": "Bearer s3cr3t", "X-Trace": "keep"},
    )
    redirected = downloader._SafeRedirect().redirect_request(
        req, None, 302, "Found", {}, "https://cdn.attacker.test/pkg"
    )
    assert redirected is not None
    lowered = {key.lower() for key in redirected.headers}
    assert "authorization" not in lowered
    assert "proxy-authorization" not in lowered
    assert any(key.lower() == "x-trace" for key in redirected.headers)


def test_open_uses_safe_opener_only_with_credentials(monkeypatch):
    calls = []

    class FakeSafeOpener:
        def open(self, req, timeout):
            calls.append("safe")
            return "safe"

    monkeypatch.setattr(downloader, "_SAFE_OPENER", FakeSafeOpener())
    monkeypatch.setattr(urllib.request, "urlopen", lambda req, timeout: calls.append("plain") or "plain")

    with_creds = urllib.request.Request("https://x.test", headers={"Authorization": "Bearer t"})
    without_creds = urllib.request.Request("https://x.test")
    assert downloader._open(with_creds, 5) == "safe"
    assert downloader._open(without_creds, 5) == "plain"
    assert calls == ["safe", "plain"]


class _FakeResponse:
    def __init__(self, body: bytes = b"", headers: dict | None = None):
        self.body = body
        self.headers = headers or {}
        self.status = 200

    def __enter__(self):
        return self

    def __exit__(self, *args):
        return False

    def read(self, size=-1):
        if not self.body:
            return b""
        chunk, self.body = self.body[:size] if size > 0 else self.body, self.body[size:] if size > 0 else b""
        return chunk

    def getcode(self):
        return self.status


def test_parallel_download_verifies_before_atomic_publish(tmp_path, monkeypatch):
    monkeypatch.setattr(downloader, "_PARALLEL_MIN_BYTES", 4)
    payload = b"abcdefghijkl"  # 12 bytes -> 3 range workers with the patched threshold
    ranges: list[tuple[int, int]] = []

    def fake_open(req, timeout):
        if req.get_method() == "HEAD":
            return _FakeResponse(headers={
                "Content-Length": str(len(payload)),
                "Accept-Ranges": "bytes",
            })
        match = re.match(r"bytes=(\d+)-(\d+)", str(req.get_header("Range")))
        assert match is not None
        start, end = int(match.group(1)), int(match.group(2))
        ranges.append((start, end))
        return _FakeResponse(payload[start:end + 1])

    monkeypatch.setattr(downloader, "_open", fake_open)
    dest = tmp_path / "pkg.bin"
    dest.write_bytes(b"SENTINEL")

    with pytest.raises(downloader.ChecksumMismatch):
        downloader.download_parallel(
            "https://example.test/pkg.bin", dest, expected_hash="0" * 64, jobs=3
        )
    assert ranges  # the range path really was exercised
    assert dest.read_bytes() == b"SENTINEL"  # bad bytes never published
    assert not list(tmp_path.glob("nupm-par-*"))  # no temp debris left behind

    downloader.download_parallel(
        "https://example.test/pkg.bin", dest,
        expected_hash=hashlib.sha256(payload).hexdigest(), jobs=3,
    )
    assert dest.read_bytes() == payload


# --------------------------------------------------------------------------- #
# install: URL checksums and hashed fetch filenames                            #
# --------------------------------------------------------------------------- #


def test_url_install_rejects_declared_checksum_that_mismatches_archive(tmp_path, monkeypatch):
    monkeypatch.setattr(tempfile, "tempdir", str(tmp_path))
    archive = _zip_bytes({
        ".novium-package.json": json.dumps({
            "name": "pkg", "version": "1.0.0", "kind": "lang", "checksum": "0" * 64,
        }),
        "file.txt": "hello",
    })
    registry = Mock()
    registry.download_package_to_file.side_effect = _fake_downloader(archive)
    cache = Mock()
    manifest = NoviumManifest(name="proj", version="1.0.0")

    rc = install._install_from_url(
        tmp_path / "proj", "https://example.test/pkg.nupkg", cache, registry,
        manifest, "lang", True, 1, False, "", False, True,
    )
    assert rc == 1
    cache.store_archive_file.assert_not_called()


def test_url_install_accepts_matching_declared_checksum(tmp_path, monkeypatch):
    monkeypatch.setattr(tempfile, "tempdir", str(tmp_path))
    # No declared checksum: the installer must compute and use the real digest.
    archive = _zip_bytes({
        ".novium-package.json": json.dumps({"name": "pkg", "version": "1.0.0", "kind": "lang"}),
        "file.txt": "hello",
    })
    registry = Mock()
    registry.download_package_to_file.side_effect = _fake_downloader(archive)
    cache = Mock()
    manifest = NoviumManifest(name="proj", version="1.0.0")
    project = tmp_path / "proj"
    project.mkdir()
    monkeypatch.setattr(install, "get_handler", lambda kind: Mock())
    monkeypatch.setattr(install, "stamp_lockfile", lambda *a, **k: None)

    rc = install._install_from_url(
        project, "https://example.test/pkg.nupkg", cache, registry,
        manifest, "lang", True, 1, False, "", False, True,
    )
    assert rc == 0
    assert cache.store_archive_file.call_args.kwargs["checksum"] == hashlib.sha256(archive).hexdigest()


def _write_frozen_project(tmp_path: Path, source: str, checksum: str) -> Path:
    project = tmp_path / "proj"
    project.mkdir()
    NoviumManifest(
        name="proj", version="1.0.0", dependencies={"pkg": "1.0.0"}
    ).save(project)
    lock = Lockfile()
    lock.packages["lang:pkg"] = LockEntry(
        name="pkg", version=SemVer.parse("1.0.0"), kind="lang",
        source=source, checksum=checksum,
    )
    lock.save(project)
    from nupm.smart import manifest_fingerprint

    raw = json.loads((project / "novium.lock.json").read_text(encoding="utf-8"))
    raw["manifestFingerprint"] = manifest_fingerprint(project)
    (project / "novium.lock.json").write_text(
        json.dumps(raw, indent=2, sort_keys=True) + "\n", encoding="utf-8"
    )
    return project


def test_frozen_install_refuses_lock_entry_without_checksum(tmp_path):
    from nupm.smart import manifest_fingerprint

    manifest = NoviumManifest(name="proj", version="1.0.0")
    manifest.save(tmp_path)
    lock = Lockfile()
    lock.packages["pkg"] = LockEntry(
        name="pkg", version=SemVer.parse("1.0.0"), kind="lang",
        source="https://registry.test/pkg.nupkg", checksum="",
    )
    raw = {"packages": {}, "manifestFingerprint": manifest_fingerprint(tmp_path)}
    (tmp_path / "novium.lock.json").write_text(json.dumps(raw), encoding="utf-8")
    problems = install._frozen_problems(tmp_path, manifest, lock)
    assert any("missing checksum" in problem for problem in problems)


def test_parallel_fetch_filename_is_derived_from_a_hash(tmp_path, monkeypatch):
    archive = _zip_bytes({"file.txt": "payload"})
    digest = hashlib.sha256(archive).hexdigest()
    project = _write_frozen_project(tmp_path, "https://registry.test/pkg.nupkg", digest)
    cache = _cache(tmp_path)

    monkeypatch.setattr(install, "PackageCache", lambda *a, **k: cache)
    monkeypatch.setattr(install, "GLOBAL_OP_LOCK_PATH", tmp_path / "op.lock")
    monkeypatch.setattr(install, "_materialize_environment", lambda *a, **k: None)
    monkeypatch.setattr(install, "_record_install_tools", lambda *a, **k: None)
    monkeypatch.setattr(install, "get_handler", lambda kind: Mock())

    destinations = []

    def fake_fetch(registry, url, dest, **kwargs):
        destinations.append(Path(dest))
        Path(dest).write_bytes(archive)
        return Path(dest)

    monkeypatch.setattr(install, "_download_with_retry", fake_fetch)
    rc = install.execute_install(project, frozen=True, jobs=1, json_out=True)
    assert rc == 0
    assert len(destinations) == 1
    expected = hashlib.sha256(b"lang:pkg").hexdigest()[:24] + ".download"
    assert destinations[0].name == expected
    assert destinations[0].parent == cache.downloads_dir
    assert "pkg" not in destinations[0].name  # no user-controlled path segment


# --------------------------------------------------------------------------- #
# env / shell script escaping                                                  #
# --------------------------------------------------------------------------- #

EVIL = "proj$(touch /tmp/pwned)&calc.exe"


def test_powershell_activator_single_quotes_metacharacters():
    descriptor = {
        "project": EVIL,
        "platform": "win",
        "set": {"NOVIUM_X": "$env:TEMP"},
        "prepend": {"PATH": ["/tmp/$(id)"]},
    }
    script = env_mod._render_powershell(descriptor)
    assert f"Write-Host 'nupm: environment active for {EVIL} (win)'" in script
    assert "$env:NOVIUM_X = '$env:TEMP'" in script
    assert 'Write-Host "nupm: environment active for' not in script


def test_posix_activator_single_quotes_metacharacters():
    descriptor = {
        "project": EVIL,
        "platform": "linux",
        "set": {"NOVIUM_X": "$(id)"},
        "prepend": {"PATH": ["/tmp/$(id)"]},
    }
    script = env_mod._render_posix(descriptor)
    assert f"echo 'nupm: environment active for {EVIL} (linux)'" in script
    assert "export NOVIUM_X='$(id)'" in script
    assert 'echo "nupm: environment active for' not in script


def test_cmd_activator_escapes_metacharacters_and_drops_project_name():
    descriptor = {
        "project": EVIL,
        "set": {"NOVIUM_X": 'a&calc.exe|echo b^c%d%"e'},
        "prepend": {"PATH": ["C:\\a&b"]},
    }
    script = env_mod._render_cmd(descriptor)
    assert EVIL not in script
    assert "echo nupm: environment active" in script
    assert "a^&calc.exe^|echo" in script
    assert "a&calc.exe|echo" not in script
    assert "%%" in script


def test_env_manager_scripts_escape_hostile_project_path(tmp_path):
    project = tmp_path / "evil$(touch pwned)&calc"
    project.mkdir()
    NoviumManifest(name="goodpkg", version="1.0.0").save(project)
    manager = env_mod.EnvironmentManager(project)
    manager.create()

    env_dir = project / ".novium" / "env"
    ps = (env_dir / "activate.ps1").read_text(encoding="utf-8")
    sh = (env_dir / "activate.sh").read_text(encoding="utf-8")
    cmd = (env_dir / "activate.cmd").read_text(encoding="utf-8")
    assert f"$env:NOVIUM_PROJECT_DIR = '{project}'" in ps
    assert f"export NOVIUM_PROJECT_DIR='{project}'" in sh
    assert f'set "NOVIUM_PROJECT_DIR={str(project).replace("%", "%%").replace("&", "^&")}"' in cmd


def test_parse_env_assignment_rejects_metacharacter_names():
    assert shell.parse_env_assignment("NOVIUM_TARGET=novium_n1") == ("NOVIUM_TARGET", "novium_n1")
    assert shell.parse_env_assignment("EMPTY=") == ("EMPTY", "")
    for bad in (
        "$(id)=x", "A;calc=x", "1BAD=x", "A-B=x", "A.B=x",
        "A B=x", "=x", "A&calc=x", "A|id=x", "A\nB=x",
    ):
        with pytest.raises(ValueError):
            shell.parse_env_assignment(bad)


def test_shell_render_rejects_metacharacter_env_name():
    with pytest.raises(ValueError):
        shell.render("bash", envs=["BAD;touch /tmp/pwned=1"])


# --------------------------------------------------------------------------- #
# self-update local reinstall gate                                             #
# --------------------------------------------------------------------------- #


def test_self_update_refuses_local_reinstall_without_opt_in(monkeypatch):
    monkeypatch.setattr(selfupdate, "check_self_update", lambda url="": (True, "1.0.0", "9.9.9"))
    monkeypatch.setattr(selfupdate, "_trusted_checkout", lambda path: True)
    runner = Mock()
    monkeypatch.setattr(selfupdate, "subprocess", runner)

    assert selfupdate.do_self_update() == 1
    runner.run.assert_not_called()


def test_self_update_reinstall_requires_the_explicit_env_flag(monkeypatch):
    monkeypatch.setenv("NOVIUM_SELF_UPDATE_LOCAL", "1")
    monkeypatch.setattr(selfupdate, "check_self_update", lambda url="": (True, "1.0.0", "9.9.9"))
    monkeypatch.setattr(selfupdate, "_trusted_checkout", lambda path: True)
    runner = Mock()
    runner.run.return_value = Mock(returncode=0)
    monkeypatch.setattr(selfupdate, "subprocess", runner)
    monkeypatch.setattr(guard, "audit", lambda *a, **k: None)

    assert selfupdate.do_self_update() == 0
    assert runner.run.call_count == 1


# --------------------------------------------------------------------------- #
# Hypothesis properties                                                        #
# --------------------------------------------------------------------------- #


_TOKEN_ALPHABET = "abcdefghijklmnopqrstuvwxyzABCDEFGHIJKLMNOPQRSTUVWXYZ0123456789._-+/"


@FAST
@given(st.text(alphabet=_TOKEN_ALPHABET, min_size=8, max_size=40))
def test_redact_never_returns_the_original_secret(secret):
    assert secret not in guard.redact(f"TOKEN={secret}")
    assert secret not in guard.redact(f"Bearer {secret}")


@FAST
@given(parts=st.lists(st.sampled_from(["a", "b", "sub", "..", ".", "x y", "a\\b"]),
                      max_size=6))
def test_safe_resolve_generated_relative_paths_never_escape(parts):
    with tempfile.TemporaryDirectory(prefix="nupm-guard-prop-") as td:
        base = Path(td) / "base"
        base.mkdir()
        candidate = Path(*parts) if parts else Path(".")
        try:
            resolved = guard.safe_resolve(base, candidate)
        except guard.SecurityError:
            return
        base = base.resolve()
        assert resolved == base or base in resolved.parents


@FAST
@given(
    name=st.text(alphabet="abABZ_019 -;.$()", min_size=1, max_size=10),
    value=st.text(alphabet="abABZ_019 -;$()=", max_size=8),
)
def test_parse_env_assignment_only_accepts_valid_identifiers(name, value):
    cleaned = name.strip()
    valid = re.fullmatch(r"[A-Za-z_][A-Za-z0-9_]*", cleaned) is not None
    item = f"{name}={value}"
    if valid:
        assert shell.parse_env_assignment(item) == (cleaned, value)
    else:
        with pytest.raises(ValueError):
            shell.parse_env_assignment(item)
