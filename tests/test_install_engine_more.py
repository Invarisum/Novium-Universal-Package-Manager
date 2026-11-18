"""Coverage for the install engine's helper and update paths."""
from __future__ import annotations

import json
import os
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from nupm import install
from nupm.lockfile import LockEntry, Lockfile
from nupm.manifest import NoviumManifest, SemVer
from nupm.registry import PackageRegistry
from nupm.resolver import ResolvedNode


class TestInstallHelpers(unittest.TestCase):
    def test_parse_package_spec(self):
        self.assertEqual(install.parse_package_spec("math"), ("math", "*", "lang"))
        self.assertEqual(install.parse_package_spec("math@^1.2"),
                         ("math", "^1.2", "lang"))
        self.assertEqual(install.parse_package_spec("cabi:runtime@1.0.0"),
                         ("runtime", "1.0.0", "cabi"))
        self.assertEqual(install.parse_package_spec("https://x/y.zip"),
                         ("https://x/y.zip", "https://x/y.zip", "lang"))
        with self.assertRaises(ValueError):
            install.parse_package_spec("@1.0")

    def test_is_url_spec(self):
        self.assertTrue(install.is_url_spec("https://example.com/a.tar.gz"))
        self.assertTrue(install.is_url_spec("file:///tmp/a.zip"))
        self.assertFalse(install.is_url_spec("cabi:runtime@1.0"))

    def test_hash_json_and_graceful(self):
        self.assertEqual(install.hash_json({"b": 1, "a": 2}),
                         install.hash_json({"a": 2, "b": 1}))
        with mock.patch.dict(os.environ, {"NOVIUM_GRACEFUL": "1"}):
            self.assertTrue(install._graceful())
        with mock.patch.dict(os.environ, {}, clear=True):
            self.assertFalse(install._graceful())

    def test_lock_path_env(self):
        with tempfile.TemporaryDirectory() as td, \
             mock.patch.object(install, "GLOBAL_OP_LOCK_PATH", None), \
             mock.patch.dict(os.environ, {"NOVIUM_CACHE_DIR": td}):
            self.assertEqual(install._resolve_global_op_lock_path(),
                             Path(td) / ".novium-operation.lock")
        self.assertIsNotNone(install._global_op_lock())

    def test_extract_missing_name(self):
        self.assertEqual(install._extract_missing_name("Package 'foo' not found"), "foo")
        self.assertIsNone(install._extract_missing_name("version conflict"))

    def test_apply_dependency_all_domains(self):
        m = NoviumManifest(name="app", version="1.0.0")
        for kind in ("lang", "cabi", "model", "dataset", "python",
                     "crate", "skill", "hardware"):
            install._apply_dependency(m, f"p-{kind}", "^1.0", kind)
        self.assertEqual(len(m.all_dependencies()), 8)
        with tempfile.TemporaryDirectory() as td:
            m.save(Path(td))
            install._revert_dependency(m, "p-lang", "lang")
            self.assertEqual(len(m.all_dependencies()), 7)

    def test_load_registry_index(self):
        with tempfile.TemporaryDirectory() as td:
            p = Path(td) / "registry.json"
            p.write_text(json.dumps({"packages": {"foo": {"1.0.0": {
                "sha256": "a", "source": ""}}}}), encoding="utf-8")
            idx = install._load_registry_index(PackageRegistry(p.as_uri()))
            self.assertIn("foo", idx)
            p.write_text("{bad json", encoding="utf-8")
            self.assertEqual(install._load_registry_index(PackageRegistry(p.as_uri())), {})

    def test_frozen_helpers(self):
        lock = Lockfile()
        lock.packages["lang:app"] = LockEntry(
            name="app", version=SemVer.parse("1.0.0"), kind="lang",
            source="", checksum="", dependencies={"lang:dep": "^1.0"})
        lock.packages["lang:dep"] = LockEntry(
            name="dep", version=SemVer.parse("1.0.0"), kind="lang",
            source="", checksum="")
        nodes = install._nodes_from_lock(lock)
        self.assertEqual([n.name for n in nodes], ["dep", "app"])
        with tempfile.TemporaryDirectory() as td:
            proj = Path(td)
            m = NoviumManifest(name="app", version="1.0.0")
            m.save(proj)
            lock.save(proj)
            problems = install._frozen_problems(proj, m, Lockfile.load(proj))
            self.assertIsInstance(problems, list)

    def test_plan_payload(self):
        node = ResolvedNode(name="p", version=SemVer.parse("1.0.0"),
                            kind="lang", source="", checksum="",
                            dependencies={"q": "^1.0"})
        plan = mock.Mock(nodes=[node], key="lang:p")
        payload = install._plan_payload(plan, {"lang:p": {
            "url": "u", "sha256": "s", "reason": "r"}})
        self.assertEqual(payload[0]["name"], "p")
        self.assertEqual(payload[0]["reason"], "r")

    def test_download_retry_success_and_failure(self):
        reg = mock.Mock()
        reg.download_package_to_file.side_effect = [RuntimeError("flaky"), Path("ok")]
        with mock.patch("nupm.install.time.sleep"):
            result = install._download_with_retry(reg, "u", Path("d"), retries=2)
        self.assertEqual(result, Path("ok"))
        self.assertEqual(reg.download_package_to_file.call_count, 2)
        reg.download_package_to_file.side_effect = RuntimeError("always")
        with mock.patch("nupm.install.time.sleep"), self.assertRaises(RuntimeError):
            install._download_with_retry(reg, "u", Path("d"), retries=2)

    def test_extract_url_metadata(self):
        import zipfile
        with tempfile.TemporaryDirectory() as td:
            d = Path(td)
            (d / "novium.json").write_text(
                json.dumps({"name": "from-dir", "version": "1.0.0"}),
                encoding="utf-8")
            self.assertEqual(install._extract_url_metadata(d)["name"], "from-dir")
            archive = d / "pkg.zip"
            with zipfile.ZipFile(archive, "w") as zf:
                zf.writestr(".novium-package.json",
                            json.dumps({"name": "from-zip", "version": "2.0.0"}))
            self.assertEqual(install._extract_url_metadata(archive)["name"], "from-zip")
            (d / "novium.json").write_text("bad", encoding="utf-8")
            self.assertEqual(install._extract_url_metadata(d), {})

    def test_url_install_dry_run(self):
        from nupm.cache import PackageCache
        with tempfile.TemporaryDirectory() as td:
            proj = Path(td)
            for json_out in (False, True):
                rc = install._install_from_url(
                    proj, "https://example.com/pkg.zip", PackageCache(),
                    PackageRegistry("https://example.com/registry.json"),
                    NoviumManifest(name="app", version="1.0.0"), "lang",
                    True, 2, False, "", True, json_out)
                self.assertEqual(rc, 0)

    def test_url_install_real_for_every_kind(self):
        import zipfile

        from nupm.cache import PackageCache
        from nupm.install import _install_from_url
        with tempfile.TemporaryDirectory() as td:
            proj = Path(td)
            archive = Path(td) / "pkg.zip"
            with zipfile.ZipFile(archive, "w") as zf:
                zf.writestr(".novium-package.json", json.dumps({
                    "name": "urlpkg", "version": "2.0.0", "kind": "lang",
                    "checksum": "", "dependencies": {},
                }))
                zf.writestr("urlpkg/__init__.py", "x=1\n")
            data = archive.read_bytes()
            reg = mock.Mock()
            reg.download_package_to_file.side_effect = (
                lambda url, dest, **kw: (Path(dest).write_bytes(data), Path(dest))[1])
            with mock.patch.dict(os.environ, {"NOVIUM_PKG_CACHE": str(proj / "cache")}), \
                 mock.patch("nupm.install.get_handler", return_value=mock.Mock()):
                for kind in ("lang", "cabi", "model", "dataset", "python",
                             "crate", "skill", "hardware"):
                    m = NoviumManifest(name="app", version="1.0.0")
                    rc = _install_from_url(
                        proj, "https://example.com/pkg.zip", PackageCache(), reg,
                        m, kind, True, 2, False, "", False, True)
                    self.assertEqual(rc, 0, kind)

    def test_install_from_source_success_and_failure(self):
        import zipfile

        from nupm.cache import PackageCache
        with tempfile.TemporaryDirectory() as td:
            proj = Path(td)
            archive = Path(td) / "src.zip"
            with zipfile.ZipFile(archive, "w") as zf:
                zf.writestr("CMakeLists.txt", "# cmake\n")
            data = archive.read_bytes()
            reg = mock.Mock()
            reg.download_package_to_file.side_effect = (
                lambda url, dest, **kw: (Path(dest).write_bytes(data), Path(dest))[1])
            node = ResolvedNode(name="srcpkg", version=SemVer.parse("1.0.0"),
                                kind="cabi", source="", checksum="",
                                dependencies={})
            with mock.patch.dict(os.environ, {"NOVIUM_PKG_CACHE": str(proj / "cache")}), \
                 mock.patch("nupm.builders.ProjectBuilder.build") as build:
                build.return_value = mock.Mock(success=True, system="cmake",
                                               returncode=0, output="ok")
                self.assertTrue(install._install_from_source(
                    node, PackageCache(), reg, "https://x/src.zip"))
                build.return_value = mock.Mock(success=False, system="cmake",
                                               returncode=1, output="bad")
                self.assertFalse(install._install_from_source(
                    node, PackageCache(), reg, "https://x/src.zip"))

    def test_install_from_source_without_url(self):
        node = ResolvedNode(name="p", version=SemVer.parse("1.0.0"),
                            kind="lang", source="", checksum="",
                            dependencies={})
        from nupm.cache import PackageCache
        self.assertFalse(install._install_from_source(
            node, PackageCache(), PackageRegistry(""), ""))

    def test_materialize_environment(self):
        with tempfile.TemporaryDirectory() as td:
            proj = Path(td)
            NoviumManifest(name="app", version="1.0.0").save(proj)
            install._materialize_environment(proj, json_out=False)
            self.assertTrue((proj / ".novium" / "env").is_dir())


class TestExecuteInstallVariants(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp(prefix="nupm-install-more-")
        self.proj = Path(self.tmp)

    def tearDown(self):
        import shutil
        shutil.rmtree(self.tmp, ignore_errors=True)

    def _manifest(self, **kw):
        m = NoviumManifest(name="app", version="1.0.0", **kw)
        m.save(self.proj)
        return m

    def test_empty_manifest_dry_run_json(self):
        self._manifest()
        with mock.patch.dict(os.environ, {"NOVIUM_CACHE_DIR": str(self.proj / "cache")}):
            rc = install.execute_install(
                self.proj, dry_run=True, json_out=True, offline=True)
        self.assertEqual(rc, 0)

    def test_missing_only_and_reinstall_flags(self):
        self._manifest()
        with mock.patch.dict(os.environ, {"NOVIUM_CACHE_DIR": str(self.proj / "cache")}):
            rc = install.execute_install(
                self.proj, dry_run=True, missing_only=True, reinstall=True,
                target="novium_n1", offline=True)
        self.assertEqual(rc, 0)

    def test_frozen_without_lockfile_fails(self):
        m = self._manifest()
        m.dependencies = {"foo": "^1.0.0"}
        m.save(self.proj)
        with mock.patch.dict(os.environ, {"NOVIUM_CACHE_DIR": str(self.proj / "cache")}):
            rc = install.execute_install(self.proj, frozen=True)
        self.assertEqual(rc, 1)

    def _file_registry(self):
        """Create a local file:// registry with one installable package."""
        import zipfile
        pkgs = Path(self.tmp) / "pkgs"
        pkgs.mkdir(exist_ok=True)
        archive = pkgs / "libcore-0.1.0.zip"
        with zipfile.ZipFile(archive, "w") as zf:
            zf.writestr("libcore/__init__.py", "print('libcore')\n")
        import hashlib

        digest = hashlib.sha256(archive.read_bytes()).hexdigest()
        reg = Path(self.tmp) / "registry.json"
        reg.write_text(json.dumps({"packages": {"libcore": {"0.1.0": {
            "name": "libcore", "kind": "lang", "source": archive.as_uri(),
            "checksum": digest,
        }}}}), encoding="utf-8")
        m = self._manifest()
        m.dependencies = {"libcore": "^0.1.0"}
        m.save(self.proj)
        return reg

    def test_full_install_flow_and_reinstall(self):
        reg = self._file_registry()
        env = {"NOVIUM_CACHE_DIR": str(Path(self.tmp) / "cache"),
               "NOVIUM_NO_SELF_UPDATE": "1"}
        with mock.patch.dict(os.environ, env, clear=False):
            rc = install.execute_install(self.proj, registry_url=reg.as_uri(),
                                          jobs=2)
            self.assertEqual(rc, 0)
            lock = Lockfile.load(self.proj)
            self.assertIsNotNone(lock)
            self.assertIn("lang:libcore", lock.packages)
            # Frozen + offline reinstall uses only the lockfile and cache.
            rc = install.execute_install(self.proj, frozen=True, offline=True)
            self.assertEqual(rc, 0)
            rc = install.execute_install(self.proj, registry_url=reg.as_uri(),
                                          reinstall=True)
            self.assertEqual(rc, 0)

    def test_dry_run_plan_json(self):
        reg = self._file_registry()
        env = {"NOVIUM_CACHE_DIR": str(Path(self.tmp) / "cache"),
               "NOVIUM_NO_SELF_UPDATE": "1"}
        with mock.patch.dict(os.environ, env, clear=False), \
             mock.patch("builtins.print") as out:
            rc = install.execute_install(self.proj, registry_url=reg.as_uri(),
                                          dry_run=True, json_out=True)
        self.assertEqual(rc, 0)
        self.assertTrue(any("libcore" in str(c) for c in out.call_args_list))

    def test_check_for_updates_local_registry(self):
        self._manifest()
        lock = Lockfile()
        lock.packages["lang:foo"] = LockEntry(
            name="foo", version=SemVer.parse("1.0.0"), kind="lang",
            source="", checksum="", dependencies={})
        lock.save(self.proj)
        reg = Path(self.tmp) / "registry.json"
        reg.write_text(json.dumps({"packages": {"foo": {
            "1.0.0": {"sha256": "a"}, "2.0.0": {"sha256": "b"}}}}),
            encoding="utf-8")
        with mock.patch.dict(os.environ, {"NOVIUM_CACHE_DIR": str(self.proj / "cache")}):
            rc = install.check_for_updates(
                self.proj, registry_url=str(reg), dry_run=True,
                json_out=True, allow_source=False, jobs=2)
        self.assertIn(rc, (0, 1))


if __name__ == "__main__":
    unittest.main()
