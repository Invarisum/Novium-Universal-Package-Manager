"""Coverage passes for the cache / CAS / env / guard hardening branches.

Every test is hermetic: all paths live under ``tmp_path``, environment knobs are
redirected through an autouse fixture, and no real subprocess/network calls are
made (the only ``subprocess.run`` use is asserted *not* to happen).
"""
from __future__ import annotations

import io
import json
import os
import shutil
import sys
import tarfile
import unittest
import unittest
import zipfile
from pathlib import Path
from types import SimpleNamespace

import pytest

from nupm import cache as cache_mod
from nupm import cas as cas_mod
from nupm import env as env_mod
from nupm import guard
from nupm.cache import PackageCache
from nupm.cas import ContentStore, hash_tree


@pytest.fixture(autouse=True)
def _hermetic(monkeypatch, tmp_path):
    """Clear inherited NOVIUM_* knobs and pin every home/cache lookup locally."""
    for key in [key for key in os.environ if key.startswith("NOVIUM_")]:
        monkeypatch.delenv(key, raising=False)
    monkeypatch.setenv("NOVIUM_HOME", str(tmp_path / "novium_home"))


def _cache(tmp_path: Path) -> PackageCache:
    return PackageCache(custom_root=tmp_path / "cache")


def _zip(files: dict[str, str]) -> bytes:
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as zf:
        for name, content in files.items():
            zf.writestr(name, content)
    return buf.getvalue()


def _tar_with(tmp_path: Path, members: list[tuple[str, str]]) -> Path:
    """Build a tarball whose members are (name, tarfile type constant)."""
    archive = tmp_path / "members.tar.gz"
    with tarfile.open(archive, "w:gz") as tf:
        for name, kind in members:
            info = tarfile.TarInfo(name)
            info.type = kind
            if kind == tarfile.REGTYPE:
                info.size = 0
            tf.addfile(info)
    return archive


def _raise(exc: Exception):
    def call(*args, **kwargs):
        raise exc
    return call


# --------------------------------------------------------------------------- #
# cache.PackageCache.default_cache_root                                        #
# --------------------------------------------------------------------------- #


def test_default_cache_root_env_override(monkeypatch, tmp_path):
    monkeypatch.setenv("NOVIUM_CACHE_DIR", str(tmp_path / "explicit"))
    assert PackageCache.default_cache_root() == (tmp_path / "explicit").resolve()


@unittest.skipIf(sys.platform != "win32", "Windows-only: uses APPDATA/LOCALAPPDATA env vars")
def test_default_cache_root_win_appdata_and_localappdata(monkeypatch, tmp_path):
    monkeypatch.setattr(sys, "platform", "win32")
    monkeypatch.setenv("APPDATA", str(tmp_path / "roaming"))
    assert PackageCache.default_cache_root() == tmp_path / "roaming" / "novium" / "pkg"

    monkeypatch.delenv("APPDATA")
    monkeypatch.setenv("LOCALAPPDATA", str(tmp_path / "local"))
    assert PackageCache.default_cache_root() == tmp_path / "local" / "novium" / "pkg"


def test_default_cache_root_home_fallback(monkeypatch, tmp_path):
    monkeypatch.setattr(Path, "home", classmethod(lambda cls: tmp_path / "home"))
    monkeypatch.setattr(sys, "platform", "win32")
    for key in ("APPDATA", "LOCALAPPDATA"):
        monkeypatch.delenv(key, raising=False)
    assert PackageCache.default_cache_root() == tmp_path / "home" / ".novium" / "pkg"

    monkeypatch.setattr(sys, "platform", "linux")
    assert PackageCache.default_cache_root() == tmp_path / "home" / ".novium" / "pkg"


# --------------------------------------------------------------------------- #
# cache: path safety + content validation                                      #
# --------------------------------------------------------------------------- #


@pytest.mark.parametrize("name", ["..", "C:\\evil", "a\x00b"])
def test_writable_package_path_rejects_unsafe_components(tmp_path, name):
    cache = _cache(tmp_path)
    with pytest.raises(guard.SecurityError, match="unsafe package path component"):
        cache._writable_package_path(name, "1.0.0", "lang")


def test_writable_package_path_rejects_symlink_in_parent(tmp_path, monkeypatch):
    cache = _cache(tmp_path)
    link = cache.packages_dir / "lang"
    original = Path.is_symlink
    monkeypatch.setattr(Path, "is_symlink",
                        lambda self: True if self == link else original(self))
    with pytest.raises(guard.SecurityError, match="symlink in package path"):
        cache._writable_package_path("pkg", "1.0.0", "lang")


def test_content_ok_short_circuits_without_recorded_hash(tmp_path):
    cache = _cache(tmp_path)
    dest = cache.package_path("pkg", "1.0.0", "lang")
    dest.mkdir(parents=True)
    (dest / "file.txt").write_text("x", encoding="utf-8")
    (dest / ".novium-package.json").write_text(json.dumps({"name": "pkg"}), encoding="utf-8")
    assert cache.has("pkg", "1.0.0", "lang") is True


def test_content_ok_hashes_exception_is_not_corruption(tmp_path, monkeypatch):
    cache = _cache(tmp_path)
    source = tmp_path / "src"
    source.mkdir()
    (source / "file.txt").write_text("x", encoding="utf-8")
    cache.store_directory("pkg", "1.0.0", source)
    monkeypatch.setattr(cache_mod, "hash_tree", _raise(RuntimeError("hash exploded")))
    assert cache.has("pkg", "1.0.0", "lang") is False


def test_has_and_get_reject_unreadable_metadata(tmp_path):
    cache = _cache(tmp_path)
    dest = cache.package_path("pkg", "1.0.0", "lang")
    dest.mkdir(parents=True)
    (dest / ".novium-package.json").write_text("{not json", encoding="utf-8")
    assert cache.has("pkg", "1.0.0", "lang") is False
    assert cache.get("pkg", "1.0.0", "lang") is None


# --------------------------------------------------------------------------- #
# cache: archive/file/directory stores                                         #
# --------------------------------------------------------------------------- #


def test_store_archive_file_and_explicit_metadata(tmp_path):
    cache = _cache(tmp_path)
    archive = tmp_path / "pkg.nupkg"
    archive.write_bytes(_zip({"pkg/mod.txt": "hello"}))
    result = cache.store_archive_file(
        "pkg", "1.2.3", archive, metadata={"note": "kept"}, checksum="abc")
    assert (result.path / "pkg" / "mod.txt").read_text(encoding="utf-8") == "hello"
    assert result.checksum == "abc"
    assert result.metadata["note"] == "kept"
    assert result.metadata["kind"] == "lang"


def test_store_archive_computes_checksum_when_absent(tmp_path):
    cache = _cache(tmp_path)
    data = _zip({"mod.txt": "hello"})
    result = cache.store_archive("pkg", "1.0.0", data)
    assert result.checksum == cache_mod.hash_bytes(data)


# --------------------------------------------------------------------------- #
# cache: list / verify / gc / export / import / clean                          #
# --------------------------------------------------------------------------- #


def test_list_packages_skips_non_dirs_bad_metadata_and_missing_root(tmp_path):
    cache = _cache(tmp_path)
    (cache.packages_dir / "kindfile").write_text("x", encoding="utf-8")
    k = cache.packages_dir / "lang"
    k.mkdir()
    (k / "namefile").write_text("x", encoding="utf-8")
    ver = k / "pkg" / "1.0.0"
    ver.mkdir(parents=True)
    (ver / ".novium-package.json").write_text("{bad json", encoding="utf-8")

    assert cache.list_packages() == []
    assert cache.list_packages(kind="kindfile") == []  # k_dir is a file

    shutil.rmtree(cache.packages_dir)
    assert cache.list_packages() == []


def _stored_meta(tmp_path: Path, meta: dict) -> PackageCache:
    """Store a package, then overwrite its descriptor with an arbitrary dict."""
    cache = _cache(tmp_path)
    source = tmp_path / "src"
    source.mkdir()
    (source / "file.txt").write_text("payload", encoding="utf-8")
    pkg = cache.store_directory("pkg", "1.0.0", source)
    (pkg.path / ".novium-package.json").write_text(json.dumps(meta), encoding="utf-8")
    return cache


def test_verify_missing_meta_for_local_dev_and_empty_checksum(tmp_path):
    cache = _stored_meta(tmp_path, {"checksum": "local-dev"})
    result = cache.verify()
    assert "lang:pkg@1.0.0" in result["missing_meta"]


def test_verify_legacy_archive_hash_matches_tree(tmp_path):
    cache = _stored_meta(tmp_path, {})  # descriptor rewritten with no contentHash
    dest = cache.package_path("pkg", "1.0.0", "lang")
    tree_hash = hash_tree(dest)
    (dest / ".novium-package.json").write_text(
        json.dumps({"checksum": tree_hash.upper()}), encoding="utf-8")
    result = cache.verify()
    assert "lang:pkg@1.0.0" in result["ok"]


def test_verify_exception_is_reported_as_corrupt(tmp_path, monkeypatch):
    cache = _cache(tmp_path)
    source = tmp_path / "src"
    source.mkdir()
    (source / "file.txt").write_text("payload", encoding="utf-8")
    cache.store_directory("pkg", "1.0.0", source)
    monkeypatch.setattr(cache_mod, "hash_tree", _raise(RuntimeError("boom")))
    result = cache.verify()
    assert any("boom" in item for item in result["corrupt"])


def test_gc_skips_missing_packages_dir_and_empty_digests(tmp_path):
    cache = _cache(tmp_path)
    source = tmp_path / "src"
    source.mkdir()
    (source / "file.txt").write_text("orphan", encoding="utf-8")
    orphan = cache.content.put_tree(source)

    # A descriptor without contentHash must not be treated as a reference.
    dest = cache.package_path("pkg", "1.0.0", "lang")
    dest.mkdir(parents=True)
    (dest / ".novium-package.json").write_text(json.dumps({"checksum": "x"}), encoding="utf-8")
    assert cache.gc()["removed"] == 1
    assert not cache.content.has(orphan)

    shutil.rmtree(cache.packages_dir)
    assert cache.gc()["removed"] == 0


def test_export_archive_skips_missing_subdirs(tmp_path):
    cache = _cache(tmp_path)
    shutil.rmtree(cache.root / "objects")
    out = tmp_path / "out.tar.gz"
    assert cache.export_archive(out) == out
    assert out.is_file()


def test_import_archive_rejects_special_members(tmp_path):
    cache = _cache(tmp_path)
    archive = _tar_with(tmp_path, [("packages/evil/fifo", tarfile.FIFOTYPE)])
    with pytest.raises(ValueError, match="refusing special archive member"):
        cache.import_archive(archive)


def test_hash_tree_static_wrapper(tmp_path):
    source = tmp_path / "src"
    source.mkdir()
    (source / "file.txt").write_text("x", encoding="utf-8")
    assert PackageCache.hash_tree(source) == hash_tree(source)


def test_clean_dry_run_reports_and_all_removes_downloads(tmp_path, capsys):
    cache = _cache(tmp_path)
    (cache.packages_dir / "adir").mkdir()
    (cache.packages_dir / "afile").write_text("x", encoding="utf-8")
    (cache.root / "objects" / "loose").write_text("x", encoding="utf-8")
    (cache.downloads_dir / "d.bin").write_text("x", encoding="utf-8")
    (cache.downloads_dir / "ddir").mkdir()

    assert cache.clean(dry_run=True) == 3  # adir, objects/sha256, d.bin
    out = capsys.readouterr().out
    assert "[would] remove" in out
    assert (cache.packages_dir / "adir").is_dir()
    assert (cache.downloads_dir / "d.bin").is_file()

    assert cache.clean(all=True) == 3
    assert not (cache.packages_dir / "adir").exists()
    assert not (cache.downloads_dir / "d.bin").exists()


def test_clean_skips_missing_roots(tmp_path):
    cache = _cache(tmp_path)
    shutil.rmtree(cache.packages_dir)
    shutil.rmtree(cache.root / "objects")
    assert cache.clean(all=True) == 0


# --------------------------------------------------------------------------- #
# cas.ContentStore                                                             #
# --------------------------------------------------------------------------- #


def test_put_tree_reraises_real_rename_failure(tmp_path, monkeypatch):
    store = ContentStore(tmp_path / "cache")
    source = tmp_path / "src"
    source.mkdir()
    (source / "file.txt").write_text("x", encoding="utf-8")
    monkeypatch.setattr(Path, "rename", _raise(OSError("rename failed")))
    with pytest.raises(OSError, match="rename failed"):
        store.put_tree(source)
    assert list(store.objects_dir.glob("*/.*")) == []  # temp dir cleaned up


def test_put_tree_tolerates_lost_rename_race(tmp_path, monkeypatch):
    store = ContentStore(tmp_path / "cache")
    source = tmp_path / "src"
    source.mkdir()
    (source / "file.txt").write_text("x", encoding="utf-8")

    def race_rename(self, target):
        Path(target).mkdir(parents=True, exist_ok=True)
        raise OSError("lost race")

    monkeypatch.setattr(Path, "rename", race_rename)
    digest = store.put_tree(source)
    assert store.has(digest)


def test_link_into_missing_object_and_existing_target(tmp_path):
    store = ContentStore(tmp_path / "cache")
    with pytest.raises(FileNotFoundError, match="content object"):
        store.link_into(tmp_path / "dest", "f" * 64)

    source = tmp_path / "src"
    source.mkdir()
    (source / "file.txt").write_text("new", encoding="utf-8")
    digest = store.put_tree(source)
    dest = tmp_path / "dest"
    (dest / "file.txt").parent.mkdir(parents=True)
    (dest / "file.txt").write_text("old", encoding="utf-8")
    store.link_into(dest, digest)
    assert (dest / "file.txt").read_text(encoding="utf-8") == "new"


def test_link_into_refuses_symlink_planted_during_failed_link(tmp_path, monkeypatch):
    store = ContentStore(tmp_path / "cache")
    source = tmp_path / "src"
    source.mkdir()
    (source / "file.txt").write_text("new", encoding="utf-8")
    digest = store.put_tree(source)

    state = {"linked": False}
    original = Path.is_symlink

    def fake_is_symlink(self):
        if state["linked"] and self.name == "file.txt":
            return True
        return original(self)

    def fake_link(src, dst):
        state["linked"] = True
        raise OSError("cannot link")

    monkeypatch.setattr(Path, "is_symlink", fake_is_symlink)
    monkeypatch.setattr(cas_mod.os, "link", fake_link)
    with pytest.raises(guard.SecurityError, match="refusing to write through symlink"):
        store.link_into(tmp_path / "dest", digest)


def test_iter_objects_skips_stray_files_and_nondigest_dirs(tmp_path):
    store = ContentStore(tmp_path / "cache")
    (store.objects_dir / "stray").write_text("x", encoding="utf-8")
    (store.objects_dir / "aa" / "not-a-digest").mkdir(parents=True)
    assert store.iter_objects() == []


def test_verify_reports_tree_drift(tmp_path):
    store = ContentStore(tmp_path / "cache")
    prefix = store.objects_dir / "bb"
    obj = prefix / ("c" * 64)
    obj.mkdir(parents=True)
    (obj / "file.txt").write_text("x", encoding="utf-8")
    result = store.verify()
    assert result["ok"] == []
    assert result["corrupt"] and "mismatch" in result["corrupt"][0]


def test_prune_defensive_branches(tmp_path):
    store = ContentStore(tmp_path / "cache")

    # Missing objects root.
    shutil.rmtree(store.root / "objects")
    assert store.prune(set()) == {
        "removed": 0, "kept": 0, "bytes": 0, "tmp_removed": 0, "dryRun": False,
    }

    # Recreate with stray file, non-digest dir and a .tmp- object.
    store.objects_dir.mkdir(parents=True, exist_ok=True)
    prefix = store.objects_dir / "aa"
    (store.objects_dir / "loose").write_text("x", encoding="utf-8")
    (prefix / "not-a-digest").mkdir(parents=True)
    tmp = prefix / ".tmp-deadbeef"
    tmp.mkdir()
    (tmp / "partial").write_text("x", encoding="utf-8")

    dry = store.prune(set(), dry_run=True)
    assert dry["tmp_removed"] == 1 and tmp.is_dir()
    real = store.prune(set())
    assert real["tmp_removed"] == 1 and not tmp.exists()
    assert real["removed"] == 0


# --------------------------------------------------------------------------- #
# env.EnvironmentManager                                                       #
# --------------------------------------------------------------------------- #


def test_bin_dirs_legacy_python_layout(tmp_path):
    project = tmp_path / "proj"
    project.mkdir()
    mgr = env_mod.EnvironmentManager(project)
    legacy = project / ".novium" / "packages" / "pylib" / "1.0.0" / "bin"
    legacy.mkdir(parents=True)
    stores = [{
        "name": "pylib", "version": "1.0.0", "kind": "python",
        "path": str(project / ".novium" / "python" / "pylib" / "1.0.0"),
    }]
    bins = mgr._bin_dirs(stores, tmp_path / "no-venv")
    assert str(legacy) in bins

    # A package that actually has a bin/ directory is discovered directly.
    regular = project / ".novium" / "python" / "tool" / "1.0.0" / "bin"
    regular.mkdir(parents=True)
    direct = [{
        "name": "tool", "version": "1.0.0", "kind": "python",
        "path": str(regular.parent),
    }]
    assert str(regular) in mgr._bin_dirs(direct, tmp_path / "no-venv")


def test_python_dirs_include_posix_site_packages(tmp_path):
    project = tmp_path / "proj"
    project.mkdir()
    mgr = env_mod.EnvironmentManager(project)
    venv = tmp_path / "venv"
    site = venv / "lib" / "python3.13" / "site-packages"
    site.mkdir(parents=True)
    other = venv / "lib" / "python3.12" / "site-packages"
    other.mkdir(parents=True)
    # A non-directory glob match exercises the ``is_dir`` false branch.
    bogus = venv / "lib" / "python3.11" / "site-packages"
    bogus.parent.mkdir(parents=True)
    bogus.write_text("not a directory", encoding="utf-8")
    dirs = mgr._python_dirs([], venv)
    assert str(site) in dirs and str(other) in dirs


def test_library_dirs_ignores_broken_cdeps_json(tmp_path):
    project = tmp_path / "proj"
    project.mkdir()
    (project / ".novium-cdeps.json").write_text("{not json", encoding="utf-8")
    assert env_mod.EnvironmentManager(project)._library_dirs(tmp_path / "no-venv") == []


def test_create_falls_back_to_dir_name_without_manifest(tmp_path):
    project = tmp_path / "bare-project"
    project.mkdir()
    desc, written = env_mod.EnvironmentManager(project).create(venv=False)
    assert desc.project == "bare-project"
    assert len(written) == 4


def test_make_venv_is_idempotent_when_pyvenv_cfg_exists(tmp_path, monkeypatch):
    project = tmp_path / "proj"
    project.mkdir()
    venv = tmp_path / "venv"
    venv.mkdir()
    (venv / "pyvenv.cfg").write_text("home = x\n", encoding="utf-8")
    monkeypatch.setattr(env_mod.subprocess, "run", _raise(AssertionError("must not run")))
    env_mod.EnvironmentManager(project)._make_venv(venv)


def test_load_descriptor_returns_none_on_bad_json(tmp_path):
    project = tmp_path / "proj"
    env_dir = project / ".novium" / "env"
    env_dir.mkdir(parents=True)
    (env_dir / "env.json").write_text("{not json", encoding="utf-8")
    assert env_mod.EnvironmentManager(project).load_descriptor() is None


# --------------------------------------------------------------------------- #
# guard: policy, paths, permissions, audit                                     #
# --------------------------------------------------------------------------- #


def test_env_flag_returns_default_for_unknown_value(monkeypatch):
    assert guard._env_flag("NOVIUM_COV_FLAG_NOT_SET", True) is True
    assert guard._env_flag("NOVIUM_COV_FLAG_NOT_SET", False) is False
    monkeypatch.setenv("NOVIUM_COV_FLAG", "OFF")
    assert guard._env_flag("NOVIUM_COV_FLAG", True) is False


def test_load_policy_falls_back_on_invalid_max_bytes(monkeypatch):
    monkeypatch.setenv("NOVIUM_MAX_DOWNLOAD_BYTES", "not-an-int")
    assert guard.load_policy().max_archive_bytes == 8 << 30
    monkeypatch.delenv("NOVIUM_MAX_DOWNLOAD_BYTES")
    policy = guard.load_policy({"security": {"max_archive_bytes": "oops"}})
    assert policy.max_archive_bytes == 8 << 30


def test_safe_resolve_detects_symlink_component_without_real_symlink(tmp_path, monkeypatch):
    base = tmp_path / "base"
    base.mkdir()
    original = Path.is_symlink
    monkeypatch.setattr(
        Path, "is_symlink",
        lambda self: True if self.name == "linked" else original(self),
    )
    with pytest.raises(guard.SecurityError, match="symlink component"):
        guard.safe_resolve(base, "linked/child.txt")


def test_safe_resolve_stops_at_a_self_parented_path(monkeypatch):
    """Drive the defensive ``current.parent == current`` guard with fake paths.

    A real filesystem cannot present a self-parented directory that is also
    *outside* the resolved base, so inject a tiny path model to exercise it.
    """
    class FsRoot:
        parent = None  # set to self below

        def is_symlink(self):
            return False

    fsroot = FsRoot()
    fsroot.parent = fsroot

    class Node:
        def __init__(self, parent):
            self.parent = parent

        def is_symlink(self):
            return False

        def relative_to(self, other):
            return self

        def resolve(self):
            return self

    class Base:
        def resolve(self):
            return self

        def __truediv__(self, other):
            return Node(fsroot)

    monkeypatch.setattr(guard, "Path", lambda _: Base())
    assert isinstance(guard.safe_resolve("anything", "child"), Node)


@unittest.skipIf(sys.platform == "win32", "POSIX-only: os.name='posix' raises on Windows")
def test_harden_permissions_posix_branches(tmp_path, monkeypatch):
    # Patch the os module *as seen by guard*, not the real one: a global
    # os.name = "posix" makes pathlib try to build PosixPath on Windows, which
    # raises on Python < 3.13 and masks the actual failure.
    monkeypatch.setattr(guard, "os", SimpleNamespace(name="posix", chmod=os.chmod))
    directory = tmp_path / "dir"
    directory.mkdir()
    target = directory / "file.txt"
    target.write_text("data", encoding="utf-8")
    guard.harden_permissions(directory)
    guard.harden_permissions(target)

    guard.harden_permissions(tmp_path / "does-not-exist")  # best-effort no-op

    monkeypatch.setattr(guard.os, "chmod", _raise(OSError("read-only fs")))
    guard.harden_permissions(directory)  # must swallow the OSError


def test_audit_previous_defaults_to_genesis_for_empty_log(tmp_path, monkeypatch):
    monkeypatch.setenv("NOVIUM_HOME", str(tmp_path / "audit_home"))
    path = guard.audit_path()
    path.parent.mkdir(parents=True)
    path.write_text("", encoding="utf-8")
    entry = guard.audit("first")
    assert entry["prev"] == guard.GENESIS
    assert guard.verify_audit(path) == (True, "ok")


def test_audit_recovers_from_corrupt_last_line(tmp_path, monkeypatch):
    monkeypatch.setenv("NOVIUM_HOME", str(tmp_path / "audit_home"))
    path = guard.audit_path()
    path.parent.mkdir(parents=True)
    path.write_text("{malformed\n", encoding="utf-8")
    entry = guard.audit("after-corruption")
    assert entry["prev"] == guard.GENESIS


def test_verify_audit_reports_unreadable_log(tmp_path):
    path = tmp_path / "audit.log"
    path.write_text("{malformed\n", encoding="utf-8")
    ok, detail = guard.verify_audit(path)
    assert not ok
    assert "unreadable audit log" in detail
