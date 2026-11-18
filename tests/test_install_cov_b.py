"""Coverage for the second half of ``nupm.install`` (lines ~800-1700).

All tests are offline and use temp directories / file:// registries.  They
exercise behaviour (return codes, printed output, lockfile/manifest/cache
state) rather than implementation details.
"""
from __future__ import annotations

import contextlib
import hashlib
import io
import json
import os
import shutil
import sys
import tempfile
import unittest
import zipfile
from pathlib import Path
from unittest import mock

from nupm import install
from nupm.cache import PackageCache
from nupm.lockfile import LockEntry, Lockfile
from nupm.manifest import NoviumManifest, SemVer
from nupm.register import RegisteredSource, save_registrations
from nupm.registry import PackageRegistry
from nupm.resolver import ResolvedNode, ResolverError
from nupm.smart import manifest_fingerprint


class BaseInstallCoverage(unittest.TestCase):
    """Common temp project / cache / environment setup."""

    def setUp(self):
        self._td = tempfile.TemporaryDirectory(prefix="nupm-cov-b-")
        self.addCleanup(self._td.cleanup)
        self.root = Path(self._td.name)
        self.proj = self._fresh_project("proj")
        self.cache_dir = self.root / "cache"

        env = {
            "NOVIUM_CACHE_DIR": str(self.cache_dir),
            "NOVIUM_PKG_CACHE": str(self.cache_dir),
            "NOVIUM_REGISTRATIONS_DIR": str(self.root / "registrations"),
            "NOVIUM_NO_SELF_UPDATE": "1",
            "NOVIUM_REGISTRY": "",
            "NOVIUM_OFFLINE": "",
            "NOVIUM_FROZEN": "",
            "NOVIUM_DRY_RUN": "",
            "NOVIUM_JSON": "",
            "NOVIUM_TARGET": "",
            "NOVIUM_ALLOW_SOURCE": "",
            "NOVIUM_REQUIRE_SIGNATURE": "",
            "NOVIUM_PUBLISHER_KEY": "",
            "NOVIUM_EDITABLE": "",
            "NOVIUM_INTERACTIVE": "",
            "NOVIUM_MISSING_ONLY": "",
            "NOVIUM_INSTALL_TO": "",
            "NOVIUM_REINSTALL": "",
            "NOVIUM_GRACEFUL": "",
            "NOVIUM_JOBS": "2",
        }
        env_patch = mock.patch.dict(os.environ, env, clear=False)
        env_patch.start()
        self.addCleanup(env_patch.stop)

        glob_patch = mock.patch.object(
            install, "GLOBAL_OP_LOCK_PATH", self.root / ".novium-op.lock")
        glob_patch.start()
        self.addCleanup(glob_patch.stop)

        cfg_patch = mock.patch.object(install, "load_config", return_value={})
        cfg_patch.start()
        self.addCleanup(cfg_patch.stop)

    def _fresh_project(self, name, deps=None):
        p = self.root / name
        p.mkdir(parents=True, exist_ok=True)
        m = NoviumManifest(name="app", version="1.0.0")
        if deps:
            m.dependencies = dict(deps)
        m.save(p)
        return p

    def _set_deps(self, proj, deps):
        m = NoviumManifest.load(proj)
        m.dependencies = dict(deps)
        m.save(proj)

    def _call(self, proj=None, **kwargs):
        out, err = io.StringIO(), io.StringIO()
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            rc = install.execute_install(proj or self.proj, **kwargs)
        return rc, out.getvalue(), err.getvalue()

    def _entry(self, name, version, kind="lang", deps=None, options=None):
        pkgs = self.root / "pkgs"
        pkgs.mkdir(exist_ok=True)
        archive = pkgs / f"{name}-{version}.zip"
        meta = {"name": name, "version": version, "kind": kind,
                "dependencies": deps or {}, "checksum": ""}
        with zipfile.ZipFile(archive, "w") as zf:
            zf.writestr(".novium-package.json", json.dumps(meta))
            zf.writestr(f"{name}/__init__.py", f"VERSION = {version!r}\n")
        checksum = hashlib.sha256(archive.read_bytes()).hexdigest()
        entry = {
            "name": name, "version": version, "kind": kind,
            "source": archive.as_uri(), "url": archive.as_uri(),
            "sha256": checksum, "dependencies": deps or {},
            "options": options or {},
        }
        return entry, archive

    def _registry(self, *entries):
        payload = {"registry_version": "1.0", "packages": {}}
        for entry in entries:
            payload["packages"].setdefault(entry["name"], {})[entry["version"]] = entry
        path = self.root / "registry.json"
        path.write_text(json.dumps(payload), encoding="utf-8")
        return path


class TestSourceFallback(BaseInstallCoverage):
    def test_source_without_url_returns_false(self):
        node = ResolvedNode(name="srcpkg", version=SemVer.parse("1.0.0"),
                            kind="cabi", source="", checksum="")
        self.assertFalse(install._install_from_source(
            node, PackageCache(), mock.Mock(), ""))

    def test_source_extract_and_build_paths(self):
        from nupm.builders import ProjectBuilder

        entry, archive = self._entry("srcpkg", "1.0.0", kind="cabi")
        data = archive.read_bytes()
        node = ResolvedNode(name="srcpkg", version=SemVer.parse("1.0.0"),
                            kind="cabi", source="", checksum="",
                            dependencies={})
        reg = mock.Mock()
        reg.download_package_to_file.side_effect = (
            lambda url, dest, **kw: (Path(dest).write_bytes(data), Path(dest))[1])
        cache = PackageCache()
        out = io.StringIO()
        with mock.patch.object(ProjectBuilder, "build") as build, \
             contextlib.redirect_stdout(out):
            build.return_value = mock.Mock(
                success=True, system="cmake", returncode=0, output="ok")
            self.assertTrue(install._install_from_source(
                node, cache, reg, archive.as_uri()))
            self.assertIn("built srcpkg@1.0.0 from source", out.getvalue())
            self.assertTrue(cache.has("srcpkg", "1.0.0", "cabi"))

            build.return_value = mock.Mock(
                success=False, system="cmake", returncode=1, output="bad")
            self.assertFalse(install._install_from_source(
                node, cache, reg, archive.as_uri()))
            self.assertIn("source build failed for srcpkg", out.getvalue())

    def test_source_download_failure_returns_false(self):
        node = ResolvedNode(name="srcpkg", version=SemVer.parse("1.0.0"),
                            kind="cabi", source="", checksum="")
        reg = mock.Mock()
        reg.download_package_to_file.side_effect = RuntimeError("no network")
        out = io.StringIO()
        with mock.patch("nupm.install.time.sleep"), contextlib.redirect_stdout(out):
            ok = install._install_from_source(
                node, PackageCache(), reg, "https://example.invalid/src.tar.gz")
        self.assertFalse(ok)
        self.assertIn("could not fetch source", out.getvalue())

    def _source_registry(self):
        options = {"artifacts": [{
            "kind": "sdist",
            "url": "https://example.invalid/srcpkg-1.0.0.tar.gz",
            "sha256": "abc",
        }]}
        entry, _ = self._entry("srcpkg", "1.0.0", options=options)
        reg = self._registry(entry)
        proj = self._fresh_project("src-ok", deps={"srcpkg": "^1.0.0"})
        return reg, proj

    def test_source_artifact_routes_to_install_from_source(self):
        reg, proj = self._source_registry()
        with mock.patch.object(install, "_install_from_source", return_value=True) as build, \
             mock.patch.object(install, "get_handler", return_value=mock.Mock()):
            rc, out, err = self._call(proj, registry_url=reg.as_uri(), jobs=1)
        self.assertEqual(rc, 0, out + err)
        self.assertTrue(build.called)
        self.assertIn("tar.gz", str(build.call_args))
        lock = Lockfile.load(proj)
        self.assertIn("lang:srcpkg", lock.packages)

    def test_source_build_failure_aborts(self):
        reg, proj = self._source_registry()
        with mock.patch.object(install, "_install_from_source", return_value=False), \
             mock.patch.dict(os.environ, {"NOVIUM_GRACEFUL": ""}):
            rc, out, err = self._call(proj, registry_url=reg.as_uri(), jobs=1)
        self.assertEqual(rc, 1)
        self.assertIn("source build failed", err)

    def test_source_build_failure_degraded(self):
        reg, proj = self._source_registry()
        with mock.patch.object(install, "_install_from_source", return_value=False), \
             mock.patch.object(install, "get_handler", return_value=mock.Mock()), \
             mock.patch.dict(os.environ, {"NOVIUM_GRACEFUL": "1"}):
            rc, out, err = self._call(proj, registry_url=reg.as_uri(), jobs=1)
        self.assertEqual(rc, 0, out + err)
        self.assertIn("degraded: skipping", err)


class TestOperationLock(BaseInstallCoverage):
    def test_timeout_then_success(self):
        fake = mock.Mock()
        fake.acquire.side_effect = [TimeoutError("busy"), fake]
        with mock.patch.object(install, "_global_op_lock", return_value=fake), \
             mock.patch.object(install, "_execute_install_inner", return_value=0) as inner:
            rc, out, err = self._call()
        self.assertEqual(rc, 0)
        self.assertEqual(inner.call_count, 1)
        fake.release.assert_called_once()
        self.assertIn("in progress; waiting", err)

    def test_timeout_twice_returns_one(self):
        fake = mock.Mock()
        fake.acquire.side_effect = TimeoutError("busy")
        with mock.patch.object(install, "_global_op_lock", return_value=fake), \
             mock.patch.object(install, "_execute_install_inner", return_value=0) as inner:
            rc, out, err = self._call()
        self.assertEqual(rc, 1)
        inner.assert_not_called()
        fake.release.assert_not_called()
        self.assertIn("could not acquire operation lock", err)

    def test_no_global_lock_still_installs(self):
        with mock.patch.object(install, "_global_op_lock", return_value=None), \
             mock.patch.object(install, "_execute_install_inner", return_value=0) as inner:
            rc, out, err = self._call()
        self.assertEqual(rc, 0, out + err)
        inner.assert_called_once()


class TestTrustAndReinstall(BaseInstallCoverage):
    def test_publisher_key_pins_trust_store(self):
        trust = mock.Mock()
        with mock.patch("nupm.signing.default_trust_store", return_value=trust):
            rc, out, err = self._call(publisher_key="PUB")
        self.assertEqual(rc, 0, out + err)
        trust.pin_key.assert_called_once_with("PUB")

    def test_require_signature_creates_trust_store(self):
        trust = mock.Mock()
        with mock.patch("nupm.signing.default_trust_store", return_value=trust):
            rc, out, err = self._call(require_signature=True)
        self.assertEqual(rc, 0, out + err)
        trust.pin_key.assert_not_called()

    def _locked_cache_dir(self):
        lock = Lockfile()
        lock.packages["lang:libcore"] = LockEntry(
            name="libcore", version=SemVer.parse("1.0.0"), kind="lang",
            source="x", checksum="c")
        lock.save(self.proj)
        cache = PackageCache()
        d = cache.package_path("libcore", "1.0.0", "lang")
        d.mkdir(parents=True, exist_ok=True)
        (d / "marker").write_text("old", encoding="utf-8")
        return cache, d

    def test_reinstall_evicts_locked_packages(self):
        _cache, d = self._locked_cache_dir()
        rc, out, err = self._call(reinstall=True, offline=True)
        self.assertEqual(rc, 0, out + err)
        self.assertFalse(d.exists())
        self.assertIn("evicted libcore@1.0.0 from cache", out)

    def test_reinstall_eviction_failure_is_nonfatal(self):
        _cache, d = self._locked_cache_dir()
        real_rmtree = shutil.rmtree

        def flaky(path, *args, **kwargs):
            if "libcore" in str(path):
                raise OSError("locked file")
            return real_rmtree(path, *args, **kwargs)

        with mock.patch.object(install.shutil, "rmtree", side_effect=flaky):
            rc, out, err = self._call(reinstall=True, offline=True)
        self.assertEqual(rc, 0, out + err)
        self.assertTrue(d.exists())

    def test_registration_lookup_failure_is_tolerated(self):
        entry, _ = self._entry("libcore", "1.0.0")
        reg = self._registry(entry)

        # First call is from _refresh_registered_sources; the second one is the
        # lookup for package_spec at install.py:1078.
        calls = {"n": 0}

        def flaky(*_args):
            calls["n"] += 1
            if calls["n"] == 2:
                raise RuntimeError("db broken")
            return {}

        with mock.patch.object(install, "load_registrations", side_effect=flaky):
            rc, out, err = self._call(
                package_spec="libcore", registry_url=reg.as_uri(), jobs=1)
        self.assertEqual(rc, 0, out + err)
        self.assertIn("libcore", out)

    def test_url_package_spec_short_circuits(self):
        rc, out, err = self._call(
            package_spec="https://example.invalid/pkg.zip", dry_run=True)
        self.assertEqual(rc, 0, out + err)
        self.assertIn("would install from URL", out)

    def test_reinstall_single_spec_evicts_cache(self):
        entry, _ = self._entry("libcore", "1.0.0")
        reg = self._registry(entry)
        cache = PackageCache()
        d = cache.package_path("libcore", "1.0.0", "lang")
        d.mkdir(parents=True, exist_ok=True)
        (d / "marker").write_text("old", encoding="utf-8")
        rc, out, err = self._call(
            package_spec="libcore@1.0.0", registry_url=reg.as_uri(),
            reinstall=True, jobs=1)
        self.assertEqual(rc, 0, out + err)
        self.assertIn("evicted libcore from cache for reinstall", out)
        self.assertFalse((d / "marker").exists())

    def test_single_spec_eviction_failure_is_nonfatal(self):
        entry, _ = self._entry("libcore", "1.0.0")
        reg = self._registry(entry)
        cache = PackageCache()
        d = cache.package_path("libcore", "1.0.0", "lang")
        d.mkdir(parents=True, exist_ok=True)
        (d / "marker").write_text("old", encoding="utf-8")
        real_rmtree = shutil.rmtree

        def flaky(path, *args, **kwargs):
            if "libcore" in str(path):
                raise OSError("locked file")
            return real_rmtree(path, *args, **kwargs)

        with mock.patch.object(install.shutil, "rmtree", side_effect=flaky):
            rc, out, err = self._call(
                package_spec="libcore@1.0.0", registry_url=reg.as_uri(),
                reinstall=True, jobs=1)
        self.assertEqual(rc, 0, out + err)


class TestEditable(BaseInstallCoverage):
    def _local_pkg(self, name="myedit"):
        d = self.root / name
        d.mkdir(exist_ok=True)
        (d / "mod.nvm").write_text("x = 1\n", encoding="utf-8")
        return d

    def test_editable_symlink_with_existing_dest(self):
        src = self._local_pkg()
        dest = self.proj / ".novium" / "packages" / "myedit" / "0.0.0"
        dest.mkdir(parents=True, exist_ok=True)
        (dest / "stale").write_text("old", encoding="utf-8")

        def fake_symlink(_src, dst, **_kw):
            Path(dst).mkdir(parents=True, exist_ok=True)

        with mock.patch.object(install.os, "symlink", side_effect=fake_symlink), \
             mock.patch.object(install, "get_handler", return_value=mock.Mock()):
            rc, out, err = self._call(package_spec=str(src), editable=True)
        self.assertEqual(rc, 0, out + err)
        self.assertIn("(symlink)", out)
        self.assertFalse((dest / "stale").exists())
        self.assertTrue((dest / ".novium-package.json").is_file())

    def test_editable_copy_when_symlink_unavailable(self):
        src = self._local_pkg()
        with mock.patch.object(install.os, "symlink", side_effect=OSError("no symlink")), \
             mock.patch.object(install, "get_handler", return_value=mock.Mock()):
            rc, out, err = self._call(package_spec=str(src), editable=True)
        self.assertEqual(rc, 0, out + err)
        self.assertIn("(copy)", out)
        dest = self.proj / ".novium" / "packages" / "myedit" / "0.0.0" / "mod.nvm"
        self.assertTrue(dest.is_file())

    def test_editable_post_install_error_degraded(self):
        src = self._local_pkg()
        handler = mock.Mock()
        handler.post_install.side_effect = RuntimeError("hook boom")
        with mock.patch.object(install.os, "symlink", side_effect=OSError("no symlink")), \
             mock.patch.object(install, "get_handler", return_value=handler), \
             mock.patch.dict(os.environ, {"NOVIUM_GRACEFUL": "1"}):
            rc, out, err = self._call(package_spec=str(src), editable=True)
        self.assertEqual(rc, 0, out + err)
        self.assertIn("degraded: post_install", err)

    def test_editable_post_install_error_strict(self):
        src = self._local_pkg()
        handler = mock.Mock()
        handler.post_install.side_effect = RuntimeError("hook boom")
        with mock.patch.object(install.os, "symlink", side_effect=OSError("no symlink")), \
             mock.patch.object(install, "get_handler", return_value=handler), \
             mock.patch.dict(os.environ, {"NOVIUM_GRACEFUL": ""}), self.assertRaises(RuntimeError):
            self._call(package_spec=str(src), editable=True)


class TestFilteredAndUrlSpecs(BaseInstallCoverage):
    def test_missing_only_filters_cached_packages(self):
        cached, _ = self._entry("cachedpkg", "1.0.0")
        fresh, _ = self._entry("freshpkg", "1.0.0")
        reg = self._registry(cached, fresh)
        archive = self.root / "pkgs" / "cachedpkg-1.0.0.zip"
        PackageCache().store_archive_file("cachedpkg", "1.0.0", archive, kind="lang")
        proj = self._fresh_project(
            "missing", deps={"cachedpkg": "^1.0.0", "freshpkg": "^1.0.0"})
        rc, out, err = self._call(
            proj, registry_url=reg.as_uri(), missing_only=True,
            dry_run=True, jobs=1)
        self.assertEqual(rc, 0, out + err)
        self.assertIn("Skipping 1 already-cached package(s)", out)
        self.assertIn("freshpkg", out)

    def test_url_spec_failure_propagates(self):
        proj = self._fresh_project(
            "urlfail", deps={"urlpkg": "https://example.invalid/pkg.zip"})
        with mock.patch.object(install, "_install_from_url", return_value=1):
            rc, out, err = self._call(proj, jobs=1)
        self.assertEqual(rc, 1)

    def test_manifest_url_spec_installs_and_skips_lock_rewrite(self):
        _entry, archive = self._entry("urlpkg", "1.0.0")
        proj = self._fresh_project("urls", deps={"urlpkg": archive.as_uri()})
        rc, out, err = self._call(proj, jobs=1)
        self.assertEqual(rc, 0, out + err)
        self.assertIn("Installed 1 package(s) from URL(s).", out)
        self.assertIn("lang:urlpkg", Lockfile.load(proj).packages)

    def test_empty_manifest_writes_empty_lockfile(self):
        proj = self._fresh_project("emptyproj")
        rc, out, err = self._call(proj)
        self.assertEqual(rc, 0, out + err)
        self.assertIn("Successfully installed and locked 0 package(s).", out)
        self.assertTrue((proj / "novium.lock.json").is_file())

        rc, out2, err2 = self._call(proj, dry_run=True, json_out=True)
        self.assertEqual(rc, 0, out2 + err2)


class TestFastPathAndFrozen(BaseInstallCoverage):
    def test_fast_path_skips_resolution(self):
        entry, _ = self._entry("libcore", "1.0.0")
        reg = self._registry(entry)
        proj = self._fresh_project("fast", deps={"libcore": "^1.0.0"})
        rc, out, err = self._call(proj, registry_url=reg.as_uri(), jobs=1)
        self.assertEqual(rc, 0, out + err)
        rc, out2, err2 = self._call(proj, registry_url=reg.as_uri(), jobs=1)
        self.assertEqual(rc, 0, out2 + err2)
        self.assertIn("skipping resolution", out2)

    def test_corrupt_lock_falls_through_to_resolution(self):
        entry, _ = self._entry("libcore", "1.0.0")
        reg = self._registry(entry)
        proj = self._fresh_project("badlock", deps={"libcore": "^1.0.0"})
        rc, out, err = self._call(proj, registry_url=reg.as_uri(), jobs=1)
        self.assertEqual(rc, 0, out + err)
        (proj / "novium.lock.json").write_text("{not json", encoding="utf-8")
        rc, out2, err2 = self._call(proj, registry_url=reg.as_uri(), jobs=1)
        self.assertEqual(rc, 0, out2 + err2)
        self.assertNotIn("skipping resolution", out2)

    def test_frozen_offline_reports_uncached_packages(self):
        entry, _ = self._entry("libcore", "1.0.0")
        reg = self._registry(entry)
        proj = self._fresh_project("frozen", deps={"libcore": "^1.0.0"})
        rc, out, err = self._call(proj, registry_url=reg.as_uri(), jobs=1)
        self.assertEqual(rc, 0, out + err)
        shutil.rmtree(
            PackageCache().package_path("libcore", "1.0.0", "lang"),
            ignore_errors=True)
        rc, out2, err2 = self._call(proj, frozen=True, offline=True)
        self.assertEqual(rc, 1)
        self.assertIn("--offline but these packages are not cached", err2)


class TestResolutionPaths(BaseInstallCoverage):
    def _libcore(self, project_name):
        entry, _ = self._entry("libcore", "1.0.0")
        reg = self._registry(entry)
        proj = self._fresh_project(project_name, deps={"libcore": "^1.0.0"})
        return reg, proj

    def test_valid_resolution_cache_is_reused(self):
        reg, proj = self._libcore("cache-hit")
        # Keep the cache key stable between runs: the registry index grows a
        # cache-augmented bucket after the first install, so hash_json is pinned.
        with mock.patch.object(install, "hash_json", return_value="fixed"):
            rc, out, err = self._call(proj, registry_url=reg.as_uri(), jobs=1)
            self.assertEqual(rc, 0, out + err)
            rc, out2, err2 = self._call(
                proj, registry_url=reg.as_uri(), jobs=1, skip_fast_path=True)
        self.assertEqual(rc, 0, out2 + err2)
        self.assertIn("Plan resolved: 1 package(s)", out2)

    def test_fingerprint_error_in_fast_path_falls_through(self):
        from nupm import smart

        reg, proj = self._libcore("fp-fail")
        rc, out, err = self._call(proj, registry_url=reg.as_uri(), jobs=1)
        self.assertEqual(rc, 0, out + err)

        real_fp = smart.manifest_fingerprint
        calls = {"n": 0}

        def flaky(path):
            calls["n"] += 1
            if calls["n"] == 1:
                raise OSError("unreadable manifest")
            return real_fp(path)

        with mock.patch.object(smart, "manifest_fingerprint", flaky):
            rc, out2, err2 = self._call(proj, registry_url=reg.as_uri(), jobs=1)
        self.assertEqual(rc, 0, out2 + err2)
        self.assertNotIn("skipping resolution", out2)

    def test_no_plan_produced_returns_one(self):
        reg, proj = self._libcore("noplan")
        with mock.patch.object(install.DependencyResolver, "resolve",
                               return_value=None):
            rc, out, err = self._call(proj, registry_url=reg.as_uri(), jobs=1)
        self.assertEqual(rc, 1)
        self.assertIn("no resolution plan produced", err)

    def test_frozen_without_lockfile_returns_one(self):
        proj = self._fresh_project("no-lock", deps={"libcore": "^1.0.0"})
        rc, out, err = self._call(proj, frozen=True)
        self.assertEqual(rc, 1)
        self.assertIn("--frozen requires a populated lockfile", err)

    def test_non_not_found_resolver_error_propagates(self):
        reg, proj = self._libcore("conflict")
        with mock.patch.object(install.DependencyResolver, "resolve",
                               side_effect=ResolverError("version conflict")), \
             self.assertRaises(ResolverError):
            self._call(proj, registry_url=reg.as_uri(), jobs=1)

    def test_dry_run_json_output(self):
        reg, proj = self._libcore("dryjson")
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            rc = install.execute_install(
                proj, registry_url=reg.as_uri(), jobs=1,
                dry_run=True, json_out=True)
        self.assertEqual(rc, 0)
        payload = json.loads(out.getvalue())
        self.assertTrue(payload["dryRun"])
        self.assertEqual(payload["packages"][0]["name"], "libcore")

    def test_corrupt_resolution_cache_falls_back_to_resolve(self):
        reg, proj = self._libcore("corrupt-cache")
        idx = PackageRegistry(reg.as_uri()).load_index()["packages"]
        key = f"{manifest_fingerprint(proj)}:{install.hash_json(idx)}"
        bad = proj / ".novium" / "resolution-cache" / f"{key}.json"
        bad.parent.mkdir(parents=True, exist_ok=True)
        bad.write_text("{not json", encoding="utf-8")
        rc, out, err = self._call(proj, registry_url=reg.as_uri(), jobs=1)
        self.assertEqual(rc, 0, out + err)
        self.assertIn("libcore", out)

    def test_resolution_cache_write_failure_is_nonfatal(self):
        reg, proj = self._libcore("cache-write-fail")
        real_mkdir = Path.mkdir

        def flaky(path, *args, **kwargs):
            if "resolution-cache" in str(path):
                raise OSError("read-only fs")
            return real_mkdir(path, *args, **kwargs)

        with mock.patch.object(Path, "mkdir", flaky):
            rc, out, err = self._call(proj, registry_url=reg.as_uri(), jobs=1)
        self.assertEqual(rc, 0, out + err)

    def test_typo_correction_retries_with_suggestion(self):
        entry, _ = self._entry("libcore", "1.0.0")
        reg = self._registry(entry)
        with mock.patch.object(install, "suggest_corrections",
                               return_value=["libcore"]), \
             mock.patch.object(install, "prompt_install_correction",
                               return_value="libcore") as prompt, \
             mock.patch.object(install, "get_handler", return_value=mock.Mock()):
            rc, out, err = self._call(
                self.proj, package_spec="maths", registry_url=reg.as_uri(),
                jobs=1, auto_install=True)
        self.assertEqual(rc, 0, out + err)
        prompt.assert_called_once()
        manifest = NoviumManifest.load(self.proj)
        self.assertIn("libcore", manifest.dependencies)
        self.assertNotIn("maths", manifest.dependencies)

    def test_not_found_without_correction_returns_one(self):
        entry, _ = self._entry("libcore", "1.0.0")
        reg = self._registry(entry)
        with mock.patch.object(install, "prompt_install_correction",
                               return_value=None):
            rc, out, err = self._call(
                self.proj, package_spec="maths", registry_url=reg.as_uri(),
                jobs=1)
        self.assertEqual(rc, 1)
        self.assertIn("not found", err)

    def test_target_written_to_lockfile(self):
        reg, proj = self._libcore("target-proj")
        rc, out, err = self._call(
            proj, registry_url=reg.as_uri(), jobs=1, target="novium_n1")
        self.assertEqual(rc, 0, out + err)
        self.assertEqual(Lockfile.load(proj).target, "novium_n1")

    def test_interactive_non_tty_proceeds(self):
        reg, proj = self._libcore("intty")
        with mock.patch.object(sys, "stdin") as stdin:
            stdin.isatty.return_value = False
            rc, out, err = self._call(
                proj, registry_url=reg.as_uri(), jobs=1, interactive=True)
        self.assertEqual(rc, 0, out + err)
        self.assertIn("requires a TTY", err)

    def test_interactive_accepted_proceeds(self):
        reg, proj = self._libcore("intty-yes")
        with mock.patch.object(sys, "stdin") as stdin, \
             mock.patch("builtins.input", return_value="y"):
            stdin.isatty.return_value = True
            rc, out, err = self._call(
                proj, registry_url=reg.as_uri(), jobs=1, interactive=True)
        self.assertEqual(rc, 0, out + err)
        self.assertIn("Successfully installed and locked", out)

    def test_interactive_declined_aborts(self):
        reg, proj = self._libcore("intty-no")
        with mock.patch.object(sys, "stdin") as stdin, \
             mock.patch("builtins.input", return_value="n"):
            stdin.isatty.return_value = True
            rc, out, err = self._call(
                proj, registry_url=reg.as_uri(), jobs=1, interactive=True)
        self.assertEqual(rc, 1)
        self.assertIn("aborted by user", out)


class TestFetchPaths(BaseInstallCoverage):
    def _bogus_registry(self):
        entry = {
            "name": "netpkg", "version": "1.0.0", "kind": "lang",
            "source": "https://example.invalid/netpkg-1.0.0.zip",
            "url": "https://example.invalid/netpkg-1.0.0.zip",
            "sha256": "", "dependencies": {},
        }
        return self._registry(entry)

    def test_fetch_failure_aborts(self):
        reg = self._bogus_registry()
        proj = self._fresh_project("fetchfail", deps={"netpkg": "^1.0.0"})
        with mock.patch.object(install, "_download_with_retry",
                               side_effect=RuntimeError("boom")), \
             mock.patch.dict(os.environ, {"NOVIUM_GRACEFUL": ""}):
            rc, out, err = self._call(proj, registry_url=reg.as_uri(), jobs=2)
        self.assertEqual(rc, 1)
        self.assertIn("fetch failed", err)
        self.assertIn("aborting on failed fetch", err)

    def test_fetch_failure_graceful_continues(self):
        reg = self._bogus_registry()
        proj = self._fresh_project("fetchgrace", deps={"netpkg": "^1.0.0"})
        with mock.patch.object(install, "_download_with_retry",
                               side_effect=RuntimeError("boom")), \
             mock.patch.object(install, "get_handler", return_value=mock.Mock()), \
             mock.patch.dict(os.environ, {"NOVIUM_GRACEFUL": "1"}):
            rc, out, err = self._call(proj, registry_url=reg.as_uri(), jobs=2)
        self.assertEqual(rc, 0, out + err)
        self.assertIn("skipping failed fetches", err)
        self.assertIn("declared source for netpkg", out)

    @staticmethod
    def _pool(payload):
        class FakePool:
            def __init__(self, max_workers=None):
                pass

            def __enter__(self):
                return self

            def __exit__(self, *exc):
                return False

            def map(self, fn, items):
                for key, _value in items:
                    yield key, payload

        return FakePool

    def _zip_bytes(self):
        buf = io.BytesIO()
        with zipfile.ZipFile(buf, "w") as zf:
            zf.writestr(".novium-package.json", json.dumps({
                "name": "netpkg", "version": "1.0.0", "kind": "lang"}))
            zf.writestr("netpkg/__init__.py", "x = 1\n")
        return buf.getvalue()

    def test_bytes_payload_from_fetch_stored_in_cache(self):
        reg = self._bogus_registry()
        proj = self._fresh_project("bytesfetch", deps={"netpkg": "^1.0.0"})
        with mock.patch.object(install, "ThreadPoolExecutor",
                               self._pool(self._zip_bytes())), \
             mock.patch.object(install, "get_handler", return_value=mock.Mock()):
            rc, out, err = self._call(proj, registry_url=reg.as_uri(), jobs=2)
        self.assertEqual(rc, 0, out + err)
        self.assertTrue(PackageCache().has("netpkg", "1.0.0", "lang"))

    def test_cache_store_failure_from_bytes_payload(self):
        reg = self._bogus_registry()
        grace = self._fresh_project("store-bytes-grace",
                                    deps={"netpkg": "^1.0.0"})
        strict = self._fresh_project("store-bytes-strict",
                                     deps={"netpkg": "^1.0.0"})
        kwargs = {"registry_url": reg.as_uri(), "jobs": 2}
        with mock.patch.object(install, "ThreadPoolExecutor",
                               self._pool(self._zip_bytes())), \
             mock.patch.object(install, "get_handler", return_value=mock.Mock()), \
             mock.patch.object(PackageCache, "store_archive",
                               side_effect=OSError("no space")), \
             mock.patch.dict(os.environ, {"NOVIUM_GRACEFUL": "1"}):
            rc, out, err = self._call(grace, **kwargs)
        self.assertEqual(rc, 0, out + err)
        self.assertIn("degraded: skipping", err)

        with mock.patch.object(install, "ThreadPoolExecutor",
                               self._pool(self._zip_bytes())), \
             mock.patch.object(install, "get_handler", return_value=mock.Mock()), \
             mock.patch.object(PackageCache, "store_archive",
                               side_effect=OSError("no space")), \
             mock.patch.dict(os.environ, {"NOVIUM_GRACEFUL": ""}):
            rc, out, err = self._call(strict, **kwargs)
        self.assertEqual(rc, 0, out + err)
        self.assertIn("could not store netpkg", out)

    def test_cache_store_failure_from_path_payload(self):
        reg = self._bogus_registry()
        proj = self._fresh_project("store-path", deps={"netpkg": "^1.0.0"})
        archive = self.root / "payload.zip"
        archive.write_bytes(self._zip_bytes())
        with mock.patch.object(install, "ThreadPoolExecutor",
                               self._pool(archive)), \
             mock.patch.object(install, "get_handler", return_value=mock.Mock()), \
             mock.patch.object(PackageCache, "store_archive_file",
                               side_effect=OSError("no space")), \
             mock.patch.dict(os.environ, {"NOVIUM_GRACEFUL": "1"}):
            rc, out, err = self._call(proj, registry_url=reg.as_uri(), jobs=2)
        self.assertEqual(rc, 0, out + err)
        self.assertIn("degraded: skipping", err)

    def test_no_compatible_artifact_warns(self):
        options = {"artifacts": [{
            "url": "https://example.invalid/nope.nupkg",
            "platform": "no-such-platform-xyz",
            "kind": "binary",
        }]}
        entry, _ = self._entry("noart", "1.0.0", options=options)
        reg = self._registry(entry)
        proj = self._fresh_project("noart", deps={"noart": "^1.0.0"})
        with mock.patch.object(install, "get_handler", return_value=mock.Mock()):
            rc, out, err = self._call(proj, registry_url=reg.as_uri(), jobs=1)
        self.assertEqual(rc, 0, out + err)
        self.assertIn("no compatible artifact for host", out)


class TestInstallLoopErrors(BaseInstallCoverage):
    def _libcore(self, name):
        entry, _ = self._entry("libcore", "1.0.0")
        reg = self._registry(entry)
        proj = self._fresh_project(name, deps={"libcore": "^1.0.0"})
        return reg, proj

    def test_handler_install_failure_strict(self):
        reg, proj = self._libcore("handler-strict")
        handler = mock.Mock()
        handler.install.side_effect = RuntimeError("install blew up")
        with mock.patch.object(install, "get_handler", return_value=handler), \
             mock.patch.dict(os.environ, {"NOVIUM_GRACEFUL": ""}), self.assertRaises(RuntimeError):
            self._call(proj, registry_url=reg.as_uri(), jobs=1)

    def test_handler_install_failure_graceful(self):
        reg, proj = self._libcore("handler-grace")
        handler = mock.Mock()
        handler.install.side_effect = RuntimeError("install blew up")
        with mock.patch.object(install, "get_handler", return_value=handler), \
             mock.patch.dict(os.environ, {"NOVIUM_GRACEFUL": "1"}):
            rc, out, err = self._call(proj, registry_url=reg.as_uri(), jobs=1)
        self.assertEqual(rc, 0, out + err)
        self.assertIn("degraded: skipping", err)

    def test_post_install_failure_strict(self):
        reg, proj = self._libcore("post-strict")
        handler = mock.Mock()
        handler.post_install.side_effect = RuntimeError("hook")
        with mock.patch.object(install, "get_handler", return_value=handler), \
             mock.patch.dict(os.environ, {"NOVIUM_GRACEFUL": ""}), self.assertRaises(RuntimeError):
            self._call(proj, registry_url=reg.as_uri(), jobs=1)

    def test_post_install_failure_graceful(self):
        reg, proj = self._libcore("post-grace")
        handler = mock.Mock()
        handler.post_install.side_effect = RuntimeError("hook")
        with mock.patch.object(install, "get_handler", return_value=handler), \
             mock.patch.dict(os.environ, {"NOVIUM_GRACEFUL": "1"}):
            rc, out, err = self._call(proj, registry_url=reg.as_uri(), jobs=1)
        self.assertEqual(rc, 0, out + err)
        self.assertIn("degraded: post_install", err)

    def test_manifest_save_failure_strict_and_graceful(self):
        entry, _ = self._entry("libcore", "1.0.0")
        reg = self._registry(entry)
        strict = self._fresh_project("manifest-strict")
        grace = self._fresh_project("manifest-grace")
        kwargs = {"package_spec": "libcore", "registry_url": reg.as_uri(),
                  "jobs": 1, "skip_fast_path": True}
        with mock.patch.object(NoviumManifest, "save",
                               side_effect=OSError("disk full")), \
             mock.patch.object(install, "get_handler", return_value=mock.Mock()), \
             mock.patch.dict(os.environ, {"NOVIUM_GRACEFUL": ""}), \
             self.assertRaises(OSError):
            self._call(strict, **kwargs)
        with mock.patch.object(NoviumManifest, "save",
                               side_effect=OSError("disk full")), \
             mock.patch.object(install, "get_handler", return_value=mock.Mock()), \
             mock.patch.dict(os.environ, {"NOVIUM_GRACEFUL": "1"}):
            rc, out, err = self._call(grace, **kwargs)
        self.assertEqual(rc, 0, out + err)
        self.assertIn("degraded: manifest write failed", err)

    def test_lock_save_failure_strict_and_graceful(self):
        entry, _ = self._entry("libcore", "1.0.0")
        reg = self._registry(entry)
        strict = self._fresh_project("lock-strict", deps={"libcore": "^1.0.0"})
        grace = self._fresh_project("lock-grace", deps={"libcore": "^1.0.0"})
        kwargs = {"registry_url": reg.as_uri(), "jobs": 1, "skip_fast_path": True}
        with mock.patch.object(Lockfile, "save", side_effect=OSError("disk full")), \
             mock.patch.object(install, "get_handler", return_value=mock.Mock()), \
             mock.patch.dict(os.environ, {"NOVIUM_GRACEFUL": ""}), \
             self.assertRaises(OSError):
            self._call(strict, **kwargs)
        with mock.patch.object(Lockfile, "save", side_effect=OSError("disk full")), \
             mock.patch.object(install, "get_handler", return_value=mock.Mock()), \
             mock.patch.dict(os.environ, {"NOVIUM_GRACEFUL": "1"}):
            rc, out, err = self._call(grace, **kwargs)
        self.assertEqual(rc, 0, out + err)
        self.assertIn("degraded: lockfile write failed", err)

    def test_stamp_failure_strict_and_graceful(self):
        entry, _ = self._entry("libcore", "1.0.0")
        reg = self._registry(entry)
        strict = self._fresh_project("stamp-strict", deps={"libcore": "^1.0.0"})
        grace = self._fresh_project("stamp-grace", deps={"libcore": "^1.0.0"})
        kwargs = {"registry_url": reg.as_uri(), "jobs": 1, "skip_fast_path": True}
        with mock.patch.object(install, "stamp_lockfile",
                               side_effect=OSError("stamp failed")), \
             mock.patch.object(install, "get_handler", return_value=mock.Mock()), \
             mock.patch.dict(os.environ, {"NOVIUM_GRACEFUL": ""}), \
             self.assertRaises(OSError):
            self._call(strict, **kwargs)
        with mock.patch.object(install, "stamp_lockfile",
                               side_effect=OSError("stamp failed")), \
             mock.patch.object(install, "get_handler", return_value=mock.Mock()), \
             mock.patch.dict(os.environ, {"NOVIUM_GRACEFUL": "1"}):
            rc, out, err = self._call(grace, **kwargs)
        self.assertEqual(rc, 0, out + err)
        self.assertIn("degraded: lockfile stamp failed", err)

    def test_snapshot_of_previous_lock_and_manifest(self):
        reg, proj = self._libcore("snapshot")
        (proj / "novium.lock.json").write_text(json.dumps({
            "version": 1, "packages": {}, "contentHash": "old"}), encoding="utf-8")
        rc, out, err = self._call(proj, registry_url=reg.as_uri(), jobs=1)
        self.assertEqual(rc, 0, out + err)
        self.assertTrue((proj / ".novium" / "lockfile.prev.json").is_file())
        self.assertTrue((proj / ".novium" / "manifest.prev.json").is_file())


class TestRegisteredSource(BaseInstallCoverage):
    def test_registered_source_records_usage(self):
        src_dir = self.root / "regsrc"
        src_dir.mkdir(exist_ok=True)
        (src_dir / "novium.json").write_text(json.dumps({
            "name": "regpkg", "version": "1.0.0", "kind": "lang"}),
            encoding="utf-8")
        save_registrations({"myreg": RegisteredSource(
            name="myreg", source=str(src_dir), kind="local")})
        with mock.patch.object(install, "get_handler", return_value=mock.Mock()), \
             mock.patch.object(install, "record_usage") as record:
            rc, out, err = self._call(self.proj, package_spec="myreg", jobs=1)
        self.assertEqual(rc, 0, out + err)
        record.assert_called_once()
        args = record.call_args.args
        self.assertEqual(args[0], "myreg")
        self.assertEqual(args[2], "myreg")

    def test_record_usage_without_matching_lock_entry(self):
        src_dir = self.root / "regsrc3"
        src_dir.mkdir(exist_ok=True)
        (src_dir / "novium.json").write_text(json.dumps({
            "name": "regpkg", "version": "1.0.0", "kind": "lang"}),
            encoding="utf-8")
        save_registrations({"myreg": RegisteredSource(
            name="myreg", source=str(src_dir), kind="local")})
        with mock.patch.object(install, "get_handler", return_value=mock.Mock()), \
             mock.patch.object(install.Lockfile, "load", return_value=Lockfile()), \
             mock.patch.object(install, "record_usage") as record:
            rc, out, err = self._call(self.proj, package_spec="myreg", jobs=1)
        self.assertEqual(rc, 0, out + err)
        record.assert_called_once()

    def test_refreshed_registered_source_is_reported(self):
        src_dir = self.root / "regsrc4"
        src_dir.mkdir(exist_ok=True)
        payload = src_dir / "data.txt"
        payload.write_text("v1", encoding="utf-8")
        from nupm.register import register_source
        register_source("myreg", str(src_dir), "local")

        proj = self._fresh_project("refresh")
        manifest = NoviumManifest.load(proj)
        manifest.dependencies = {"myreg": {"version": "*", "source": str(src_dir)}}
        manifest.save(proj)
        payload.write_text("v2", encoding="utf-8")

        with mock.patch.object(install, "get_handler", return_value=mock.Mock()), \
             mock.patch.object(install, "record_usage"):
            rc, out, err = self._call(proj, jobs=1)
        self.assertEqual(rc, 0, out + err)
        self.assertIn("registered source(s) changed: myreg", out)

    def test_record_usage_failure_is_nonfatal(self):
        src_dir = self.root / "regsrc2"
        src_dir.mkdir(exist_ok=True)
        (src_dir / "novium.json").write_text(json.dumps({
            "name": "regpkg", "version": "1.0.0", "kind": "lang"}),
            encoding="utf-8")
        save_registrations({"myreg": RegisteredSource(
            name="myreg", source=str(src_dir), kind="local")})
        with mock.patch.object(install, "get_handler", return_value=mock.Mock()), \
             mock.patch.object(install, "record_usage",
                               side_effect=RuntimeError("db locked")):
            rc, out, err = self._call(self.proj, package_spec="myreg", jobs=1)
        self.assertEqual(rc, 0, out + err)


if __name__ == "__main__":
    unittest.main()
