"""Focused unit coverage for the first half (lines 1-800) of nupm/install.py.

All tests are offline and isolate cache/registration state in temporary
directories.  Nothing here touches the network or mutates global state
permanently.
"""
from __future__ import annotations

import contextlib
import io
import json
import os
import tempfile
import unittest
import zipfile
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

from nupm import install
from nupm.cache import PackageCache
from nupm.lockfile import LockEntry, Lockfile
from nupm.manifest import NoviumManifest, SemVer
from nupm.register import RegisteredSource
from nupm.registry import PackageRegistry, RegistrySignatureError
from nupm.resolver import ResolvedNode


class Base(unittest.TestCase):
    """Temporary project + isolated cache/registration environment."""

    def setUp(self):
        tmp = tempfile.TemporaryDirectory(prefix="nupm-cov-a-")
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.proj = self.root / "proj"
        self.proj.mkdir()
        env = mock.patch.dict(os.environ, {
            "NOVIUM_CACHE_DIR": str(self.root / "cache"),
            "NOVIUM_OFFLINE": "",
            "NOVIUM_FROZEN": "",
            "NOVIUM_GRACEFUL": "",
        })
        env.start()
        self.addCleanup(env.stop)

    def write_manifest(self, manifest=None):
        m = manifest or NoviumManifest(name="app", version="1.0.0")
        m.save(self.proj)
        return m

    def write_lock(self, triples):
        lock = Lockfile()
        for key, name, version, kind in triples:
            lock.packages[key] = LockEntry(
                name=name, version=SemVer.parse(version), kind=kind,
                source="s", checksum="c")
        lock.save(self.proj)
        return lock

    @staticmethod
    def index(name, versions):
        return {name: {v: {"kind": "lang", "source": "s"} for v in versions}}


class TestGlobalLockAndSmallHelpers(Base):
    def test_global_lock_path_resolution(self):
        with mock.patch.object(install, "GLOBAL_OP_LOCK_PATH", None), \
             mock.patch.dict(os.environ, {"NOVIUM_CACHE_DIR": str(self.root)}):
            self.assertEqual(install._resolve_global_op_lock_path(),
                             self.root / ".novium-operation.lock")
            self.assertIsNotNone(install._global_op_lock())

        with mock.patch.object(install, "GLOBAL_OP_LOCK_PATH", None), \
             mock.patch.dict(os.environ, {}, clear=True), \
             mock.patch("nupm.cache.PackageCache.default_cache_root",
                        return_value=Path("C:/cache")):
            self.assertEqual(install._resolve_global_op_lock_path(),
                             Path("C:/cache/.novium-operation.lock"))

        with mock.patch.object(install, "FileLock", side_effect=OSError("denied")):
            self.assertIsNone(install._global_op_lock())

    def test_parse_package_spec(self):
        self.assertEqual(install.parse_package_spec("math"), ("math", "*", "lang"))
        self.assertEqual(install.parse_package_spec("math@^1.2"), ("math", "^1.2", "lang"))
        self.assertEqual(install.parse_package_spec("https://x/y.zip"),
                         ("https://x/y.zip", "https://x/y.zip", "lang"))
        self.assertEqual(install.parse_package_spec("file:///a.zip"),
                         ("file:///a.zip", "file:///a.zip", "lang"))
        # Unknown prefixes are not stripped.
        self.assertEqual(install.parse_package_spec("weird:thing"),
                         ("weird:thing", "*", "lang"))
        for kind in ("lang", "cabi", "model", "dataset", "crate", "python",
                     "skill", "hardware"):
            self.assertEqual(install.parse_package_spec(f"{kind}:p@1.0"),
                             ("p", "1.0", kind))
        local = self.root / "localpkg"
        local.mkdir()
        name, req, kind = install.parse_package_spec(str(local))
        self.assertEqual((name, req, kind), ("localpkg", str(local.resolve()), "lang"))
        with self.assertRaises(ValueError):
            install.parse_package_spec("@1.0")

    def test_is_url_spec_hash_and_graceful(self):
        self.assertTrue(install.is_url_spec("https://example.com/a.tar.gz"))
        self.assertTrue(install.is_url_spec("http://example.com/a.zip"))
        self.assertTrue(install.is_url_spec("file:///tmp/a.zip"))
        self.assertFalse(install.is_url_spec("cabi:runtime@1.0"))
        self.assertEqual(install.hash_json({"b": 1, "a": 2}),
                         install.hash_json({"a": 2, "b": 1}))
        for value in ("1", "true", "yes"):
            with mock.patch.dict(os.environ, {"NOVIUM_GRACEFUL": value}):
                self.assertTrue(install._graceful())
        for value in ("0", "false", ""):
            with mock.patch.dict(os.environ, {"NOVIUM_GRACEFUL": value}):
                self.assertFalse(install._graceful())


class TestCheckForUpdates(Base):
    def test_no_lockfile_with_and_without_json(self):
        with contextlib.redirect_stdout(io.StringIO()) as out:
            rc = install.check_for_updates(self.proj)
        self.assertEqual((rc, out.getvalue()), (0, ""))

        with contextlib.redirect_stdout(io.StringIO()) as out:
            rc = install.check_for_updates(self.proj, json_out=True)
        self.assertEqual(rc, 0)
        self.assertEqual(json.loads(out.getvalue())["updated"], [])

    def test_signature_setup_without_publisher_key(self):
        self.write_manifest()
        self.write_lock([("lang:foo", "foo", "1.0.0", "lang")])
        trust = mock.Mock()
        with mock.patch("nupm.signing.default_trust_store", return_value=trust), \
             mock.patch.object(install, "_load_registry_index", return_value={}):
            rc = install.check_for_updates(self.proj, require_signature=True)
        self.assertEqual(rc, 0)
        trust.pin_key.assert_not_called()

    def test_signature_setup_with_publisher_key(self):
        self.write_manifest()
        self.write_lock([("lang:foo", "foo", "1.0.0", "lang")])
        trust = mock.Mock()
        with mock.patch("nupm.signing.default_trust_store", return_value=trust), \
             mock.patch.object(install, "_load_registry_index", return_value={}):
            rc = install.check_for_updates(self.proj, publisher_key="PUBKEY")
        self.assertEqual(rc, 0)
        trust.pin_key.assert_called_once_with("PUBKEY")

    def test_non_string_and_unparseable_versions_are_skipped(self):
        self.write_manifest()
        self.write_lock([("lang:foo", "foo", "1.0.0", "lang")])
        idx = {"foo": {
            None: {"kind": "lang"},
            7: {"kind": "lang"},
            "not-a-version": {"kind": "lang"},
        }}
        with mock.patch.object(install, "_load_registry_index", return_value=idx), \
             contextlib.redirect_stdout(io.StringIO()) as out:
            rc = install.check_for_updates(self.proj)
        self.assertEqual(rc, 0)
        self.assertIn("already at their newest versions", out.getvalue())

    def test_bump_levels_dry_run_json(self):
        self.write_manifest()
        self.write_lock([("lang:foo", "foo", "1.0.0", "lang")])
        idx = self.index("foo", ["1.0.0", "1.0.1", "1.1.0", "2.0.0"])
        for bump, expected in (("patch", "1.0.1"), ("minor", "1.1.0"),
                               ("major", "2.0.0")):
            with self.subTest(bump=bump), \
                 mock.patch.object(install, "_load_registry_index", return_value=idx), \
                 contextlib.redirect_stdout(io.StringIO()) as out:
                rc = install.check_for_updates(self.proj, bump=bump,
                                               dry_run=True, json_out=True)
            self.assertEqual(rc, 0)
            payload = json.loads(out.getvalue())
            self.assertEqual(payload["dryRun"], True)
            self.assertEqual(payload["updated"][0]["to"], expected)

    def test_dry_run_text_output(self):
        self.write_manifest()
        self.write_lock([("lang:foo", "foo", "1.0.0", "lang")])
        idx = self.index("foo", ["1.0.0", "2.0.0"])
        with mock.patch.object(install, "_load_registry_index", return_value=idx), \
             contextlib.redirect_stdout(io.StringIO()) as out:
            rc = install.check_for_updates(self.proj, bump="major", dry_run=True)
        self.assertEqual(rc, 0)
        self.assertIn("Would update 1 package(s):", out.getvalue())
        self.assertIn("[lang] foo: 1.0.0 -> 2.0.0", out.getvalue())

    def test_dry_run_no_changes_no_print(self):
        self.write_manifest()
        self.write_lock([("lang:foo", "foo", "1.0.0", "lang")])
        with mock.patch.object(install, "_load_registry_index", return_value={}), \
             contextlib.redirect_stdout(io.StringIO()) as out:
            rc = install.check_for_updates(self.proj, dry_run=True)
        self.assertEqual(rc, 0)
        self.assertEqual(out.getvalue(), "")

    def test_no_matching_bump_is_skipped(self):
        self.write_manifest()
        self.write_lock([("lang:foo", "foo", "1.0.0", "lang")])
        idx = self.index("foo", ["2.0.0"])
        with mock.patch.object(install, "_load_registry_index", return_value=idx), \
             contextlib.redirect_stdout(io.StringIO()) as out:
            rc = install.check_for_updates(self.proj, bump="patch", json_out=True)
        self.assertEqual(rc, 0)
        payload = json.loads(out.getvalue())
        self.assertEqual(payload["updated"], [])
        self.assertIn("no patch bump available", payload["skipped"][0]["reason"])

    def test_manifest_updates_for_every_kind(self):
        m = self.write_manifest()
        m.c_dependencies.append({"name": "cabiexisting", "version": "^1.0.0"})
        m.model_dependencies.append({"name": "modelexisting", "version": "^1.0.0"})
        m.dataset_dependencies.append({"name": "datasetexisting", "version": "^1.0.0"})
        m.skill_dependencies.append({"name": "skillexisting", "version": "^1.0.0"})
        m.hardware_profiles.append({"name": "hardwareexisting", "version": "^1.0.0"})

        kinds = {
            "langnew": "lang", "pythonnew": "python", "cratenew": "crate",
            "cabiexisting": "cabi", "cabinew": "cabi",
            "modelexisting": "model", "modelnew": "model",
            "datasetexisting": "dataset", "datasetnew": "dataset",
            "skillexisting": "skill", "skillnew": "skill",
            "hardwareexisting": "hardware", "hardwarenew": "hardware",
        }
        # An unrecognised kind falls through every manifest-update branch.
        kinds["weird"] = "unknown-kind"
        self.write_lock([(f"{k}:{n}", n, "1.0.0", k) for n, k in kinds.items()])
        idx = {n: {"1.0.0": {}, "1.1.0": {}} for n in kinds}
        with mock.patch("nupm.install.NoviumManifest.load", return_value=m), \
             mock.patch.object(install, "_load_registry_index", return_value=idx), \
             contextlib.redirect_stdout(io.StringIO()):
            rc = install.check_for_updates(self.proj, dry_run=True)
        self.assertEqual(rc, 0)
        self.assertEqual(m.dependencies["langnew"], "^1.1.0")
        self.assertEqual(m.python_dependencies["pythonnew"], "^1.1.0")
        self.assertEqual(m.crate_dependencies["cratenew"], "^1.1.0")
        list_fields = {
            "cabi": "c_dependencies", "model": "model_dependencies",
            "dataset": "dataset_dependencies", "skill": "skill_dependencies",
            "hardware": "hardware_profiles",
        }
        for kind, field in list_fields.items():
            entries = getattr(m, field)
            by_name = {e["name"]: e for e in entries}
            self.assertEqual(by_name[f"{kind}existing"]["version"], "^1.1.0")
            self.assertEqual(by_name[f"{kind}new"]["version"], "^1.1.0")

    def test_apply_updates_json_success_and_failure(self):
        self.write_manifest()
        self.write_lock([("lang:foo", "foo", "1.0.0", "lang")])
        idx = self.index("foo", ["1.0.0", "2.0.0"])
        with mock.patch.object(install, "_load_registry_index", return_value=idx) as load_idx, \
             mock.patch.object(install, "execute_install", return_value=0) as exe, \
             contextlib.redirect_stdout(io.StringIO()) as out:
            rc = install.check_for_updates(self.proj, bump="major", json_out=True)
        self.assertEqual(rc, 0)
        payload = json.loads(out.getvalue())
        self.assertEqual(payload["updated"][0]["to"], "2.0.0")
        self.assertEqual(load_idx.call_count, 2)
        exe.assert_called_once()

        with mock.patch.object(install, "_load_registry_index", return_value=idx), \
             mock.patch.object(install, "execute_install", return_value=1), \
             contextlib.redirect_stdout(io.StringIO()) as out:
            rc = install.check_for_updates(self.proj, bump="major", json_out=True)
        self.assertEqual(rc, 1)
        payload = json.loads(out.getvalue())
        self.assertEqual(payload["updated"], [])
        self.assertEqual(payload["errors"][0]["reason"], "install failed with rc=1")

        # A failed install without JSON output returns rc without extra JSON.
        with mock.patch.object(install, "_load_registry_index", return_value=idx), \
             mock.patch.object(install, "execute_install", return_value=1), \
             contextlib.redirect_stdout(io.StringIO()) as out:
            rc = install.check_for_updates(self.proj, bump="major")
        self.assertEqual(rc, 1)
        self.assertNotIn('"errors"', out.getvalue())

    def test_apply_updates_text_success(self):
        self.write_manifest()
        self.write_lock([("lang:foo", "foo", "1.0.0", "lang")])
        idx = self.index("foo", ["1.0.0", "2.0.0"])
        with mock.patch.object(install, "_load_registry_index", return_value=idx), \
             mock.patch.object(install, "execute_install", return_value=0), \
             contextlib.redirect_stdout(io.StringIO()) as out:
            rc = install.check_for_updates(self.proj, bump="major")
        self.assertEqual(rc, 0)
        self.assertIn("Updating 1 dependency(ies)...", out.getvalue())
        self.assertIn("Successfully updated 1 package(s).", out.getvalue())

        # Already-latest packages under a text run print an informational line.
        with mock.patch.object(install, "_load_registry_index", return_value={}), \
             contextlib.redirect_stdout(io.StringIO()) as out:
            rc = install.check_for_updates(self.proj)
        self.assertEqual(rc, 0)
        self.assertIn("already at their newest versions", out.getvalue())

    def test_offline_update_skips_registry_reload(self):
        self.write_manifest()
        self.write_lock([("lang:foo", "foo", "1.0.0", "lang")])
        cached = SimpleNamespace(name="foo", version=SemVer(2, 0, 0), kind="lang",
                                 checksum="c", metadata={}, path=Path("foo"))
        reg = mock.Mock()
        reg.list_packages.return_value = [cached]
        with mock.patch.object(install, "PackageCache", return_value=reg), \
             mock.patch.object(install, "_load_registry_index", return_value={}) as load_idx, \
             mock.patch.object(install, "execute_install", return_value=0), \
             mock.patch.dict(os.environ, {"NOVIUM_OFFLINE": "1"}), \
             contextlib.redirect_stdout(io.StringIO()) as out:
            rc = install.check_for_updates(self.proj, bump="major", json_out=True)
        self.assertEqual(rc, 0)
        load_idx.assert_not_called()
        self.assertEqual(json.loads(out.getvalue())["updated"][0]["to"], "2.0.0")


class TestExtractUrlMetadata(Base):
    def test_directory_metadata(self):
        d = self.root / "extracted"
        d.mkdir()
        (d / ".novium-package.json").write_text(
            json.dumps({"name": "from-novium-package", "version": "1.0.0"}),
            encoding="utf-8")
        self.assertEqual(install._extract_url_metadata(d)["name"], "from-novium-package")

        (d / ".novium-package.json").unlink()
        (d / "novium.json").write_text(
            json.dumps({"name": "from-novium-json"}), encoding="utf-8")
        self.assertEqual(install._extract_url_metadata(d)["name"], "from-novium-json")

        (d / "novium.json").write_text("bad json", encoding="utf-8")
        self.assertEqual(install._extract_url_metadata(d), {})

    def test_archive_metadata_paths(self):
        primary = self.root / "primary.zip"
        with zipfile.ZipFile(primary, "w") as zf:
            zf.writestr(".novium-package.json", json.dumps({"name": "primary"}))
            zf.writestr("novium.json", json.dumps({"name": "secondary"}))
        self.assertEqual(install._extract_url_metadata(primary)["name"], "primary")

        secondary = self.root / "secondary.zip"
        with zipfile.ZipFile(secondary, "w") as zf:
            zf.writestr("novium.json", json.dumps({"name": "secondary"}))
        self.assertEqual(install._extract_url_metadata(secondary)["name"], "secondary")

        empty = self.root / "empty.zip"
        with zipfile.ZipFile(empty, "w") as zf:
            zf.writestr("other.txt", "x")
        self.assertEqual(install._extract_url_metadata(empty), {})

        not_zip = self.root / "not-a-zip.txt"
        not_zip.write_text("plain text", encoding="utf-8")
        self.assertEqual(install._extract_url_metadata(not_zip), {})

        class ExplodingZip:
            def __enter__(self):
                return self

            def __exit__(self, *args):
                return False

            def read(self, name):
                raise ValueError("corrupt entry")

        with mock.patch("zipfile.ZipFile", return_value=ExplodingZip()):
            self.assertEqual(install._extract_url_metadata(Path("anything.zip")), {})


class TestInstallFromUrl(Base):
    def _archive(self, meta, filename):
        archive = self.root / filename
        with zipfile.ZipFile(archive, "w") as zf:
            zf.writestr(".novium-package.json", json.dumps(meta))
            zf.writestr(f"{(meta.get('name') or 'pkg')}/__init__.py", "x=1\n")
        return archive

    def _prepare(self, kind="lang", name="urlpkg", version="2.0.0"):
        meta = {"name": name, "version": version, "kind": kind,
                "checksum": "", "dependencies": {}}
        archive = self._archive(meta, filename=f"{name}-{kind}.zip")
        data = archive.read_bytes()
        reg = mock.Mock()
        reg.download_package_to_file.side_effect = (
            lambda url, dest, **kw: (Path(dest).write_bytes(data), Path(dest))[1])
        cache = PackageCache(custom_root=self.root / "cache")
        manifest = NoviumManifest(name="app", version="1.0.0")
        return meta, archive, reg, cache, manifest

    def _run(self, reg, cache, manifest, kind, dry_run=False, json_out=True):
        return install._install_from_url(
            self.proj, "https://example.com/p.zip", cache, reg, manifest,
            kind, True, 2, False, "", dry_run, json_out)

    def test_dry_run(self):
        _, _, reg, cache, manifest = self._prepare()
        for json_out in (False, True):
            with contextlib.redirect_stdout(io.StringIO()) as out:
                rc = self._run(reg, cache, manifest, "lang", dry_run=True,
                               json_out=json_out)
            self.assertEqual(rc, 0)
            if json_out:
                self.assertEqual(out.getvalue(), "")
            else:
                self.assertIn("would install from URL", out.getvalue())

    def test_happy_path_text_output_and_lock(self):
        _, _, reg, cache, manifest = self._prepare()
        with mock.patch("nupm.install.get_handler", return_value=mock.Mock()), \
             contextlib.redirect_stdout(io.StringIO()) as out:
            rc = self._run(reg, cache, manifest, "lang", json_out=False)
        self.assertEqual(rc, 0)
        text = out.getvalue()
        self.assertIn("-> Installing [lang] urlpkg @ 2.0.0", text)
        self.assertIn("[ok] Installed [lang] urlpkg", text)
        self.assertEqual(manifest.dependencies["urlpkg"], "https://example.com/p.zip")
        lock = Lockfile.load(self.proj)
        self.assertIn("lang:urlpkg", lock.packages)

    def test_unknown_kind_skips_manifest_recording(self):
        _, _, reg, cache, manifest = self._prepare(kind="mystery", name="mysterypkg")
        with mock.patch("nupm.install.get_handler", return_value=mock.Mock()), \
             contextlib.redirect_stdout(io.StringIO()):
            rc = self._run(reg, cache, manifest, "mystery")
        self.assertEqual(rc, 0)
        self.assertEqual(manifest.all_dependencies(), [])

    def test_records_dependency_for_every_kind(self):
        dict_fields = {"python": "python_dependencies", "crate": "crate_dependencies"}
        list_fields = {
            "cabi": "c_dependencies", "model": "model_dependencies",
            "dataset": "dataset_dependencies", "skill": "skill_dependencies",
            "hardware": "hardware_profiles",
        }
        for kind in ("python", "crate", *list_fields):
            with self.subTest(kind=kind):
                name = f"u-{kind}"
                _, _, reg, cache, manifest = self._prepare(kind, name=name)
                with mock.patch("nupm.install.get_handler", return_value=mock.Mock()), \
                     contextlib.redirect_stdout(io.StringIO()):
                    rc = self._run(reg, cache, manifest, kind)
                self.assertEqual(rc, 0)
                if kind in dict_fields:
                    self.assertEqual(getattr(manifest, dict_fields[kind])[name],
                                     "https://example.com/p.zip")
                else:
                    entry = next(e for e in getattr(manifest, list_fields[kind])
                                 if e["name"] == name)
                    self.assertEqual(entry["version"], "https://example.com/p.zip")
                    self.assertEqual(entry["source"], "https://example.com/p.zip")

    def test_derives_name_from_archive_filename(self):
        meta = {"version": "3.0.0", "kind": "lang", "dependencies": {}}
        archive = self._archive(meta, filename="derived.zip")
        data = archive.read_bytes()
        reg = mock.Mock()
        reg.download_package_to_file.side_effect = (
            lambda url, dest, **kw: (Path(dest).write_bytes(data), Path(dest))[1])
        cache = PackageCache(custom_root=self.root / "cache")
        manifest = NoviumManifest(name="app", version="1.0.0")
        with mock.patch("nupm.install.get_handler", return_value=mock.Mock()), \
             contextlib.redirect_stdout(io.StringIO()):
            rc = self._run(reg, cache, manifest, "lang")
        self.assertEqual(rc, 0)
        # With no metadata name, the original URL filename (p.zip -> p) is
        # used rather than the temporary download filename ("package").
        self.assertIn("p", manifest.dependencies)
        self.assertNotIn("package", manifest.dependencies)

    def test_download_failure(self):
        _, _, reg, cache, manifest = self._prepare()
        reg.download_package_to_file.side_effect = RuntimeError("network down")
        with contextlib.redirect_stderr(io.StringIO()) as err:
            rc = self._run(reg, cache, manifest, "lang")
        self.assertEqual(rc, 1)
        self.assertIn("could not download", err.getvalue())

    def test_extract_failure_falls_back_to_archive(self):
        _, _, reg, cache, manifest = self._prepare()
        with mock.patch("nupm.security.safe_extract_file",
                        side_effect=RuntimeError("bad zip")), \
             mock.patch("nupm.install.get_handler", return_value=mock.Mock()), \
             contextlib.redirect_stdout(io.StringIO()):
            rc = self._run(reg, cache, manifest, "lang")
        self.assertEqual(rc, 0)
        self.assertIn("urlpkg", manifest.dependencies)

    def test_cache_failure(self):
        _, _, reg, cache, manifest = self._prepare()
        with mock.patch.object(cache, "store_archive_file",
                               side_effect=RuntimeError("disk full")), \
             contextlib.redirect_stderr(io.StringIO()) as err:
            rc = self._run(reg, cache, manifest, "lang")
        self.assertEqual(rc, 1)
        self.assertIn("could not cache urlpkg", err.getvalue())

    def test_manifest_save_failure_graceful_and_strict(self):
        _, _, reg, cache, manifest = self._prepare()
        with mock.patch("nupm.install.get_handler", return_value=mock.Mock()), \
             mock.patch.object(manifest, "save", side_effect=RuntimeError("read-only")), \
             mock.patch.object(install, "_graceful", return_value=True), \
             contextlib.redirect_stderr(io.StringIO()) as err, \
             contextlib.redirect_stdout(io.StringIO()):
            rc = self._run(reg, cache, manifest, "lang")
        self.assertEqual(rc, 0)
        self.assertIn("degraded: manifest write failed", err.getvalue())

        _, _, reg, cache, manifest = self._prepare(name="strictpkg")
        with mock.patch("nupm.install.get_handler", return_value=mock.Mock()), \
             mock.patch.object(manifest, "save", side_effect=RuntimeError("read-only")), \
             mock.patch.object(install, "_graceful", return_value=False), \
             contextlib.redirect_stdout(io.StringIO()), \
             self.assertRaises(RuntimeError):
            self._run(reg, cache, manifest, "lang")


class TestManifestMutationHelpers(Base):
    def test_apply_dependency_all_kinds_and_unknown(self):
        m = NoviumManifest(name="app", version="1.0.0")
        for kind in ("lang", "cabi", "model", "dataset", "python",
                     "crate", "skill", "hardware"):
            install._apply_dependency(m, f"p-{kind}", "^1.0", kind,
                                      source="src", editable=True)
        install._apply_dependency(m, "plain-lang", "^1.0", "lang")
        install._apply_dependency(m, "mystery", "^1.0", "unknown-kind")
        self.assertEqual(len(m.all_dependencies()), 9)
        self.assertEqual(m.dependencies["p-lang"]["editable"], True)
        self.assertEqual(m.dependencies["p-lang"]["source"], "src")
        self.assertEqual(m.dependencies["plain-lang"], "^1.0")
        self.assertNotIn("mystery", {s.name for s in m.all_dependencies()})

    def test_revert_dependency_all_kinds(self):
        m = NoviumManifest(name="app", version="1.0.0")
        for kind in ("lang", "cabi", "model", "dataset", "python",
                     "crate", "skill", "hardware"):
            install._apply_dependency(m, f"p-{kind}", "^1.0", kind)
        self.assertEqual(len(m.all_dependencies()), 8)
        for kind in ("lang", "cabi", "model", "dataset", "python",
                     "crate", "skill", "hardware"):
            install._revert_dependency(m, f"p-{kind}", kind)
        self.assertEqual(m.all_dependencies(), [])
        # Unknown kinds are a no-op.
        install._revert_dependency(m, "nope", "unknown-kind")

    def test_extract_missing_name(self):
        self.assertEqual(install._extract_missing_name(
            "Package 'lang:maths' not found in registry"), "maths")
        self.assertEqual(install._extract_missing_name("Package 'foo' not found"), "foo")
        self.assertIsNone(install._extract_missing_name("version conflict"))


class TestRegistryIndexAndSuggestions(Base):
    def test_load_registry_index(self):
        reg_file = self.root / "registry.json"
        reg_file.write_text(json.dumps({"packages": {"foo": {"1.0.0": {}}}}),
                            encoding="utf-8")
        self.assertIn("foo", install._load_registry_index(
            PackageRegistry(reg_file.as_uri())))

        reg = mock.Mock()
        reg.url = "https://registry.example/index.json"
        reg.load_index.side_effect = RuntimeError("unreachable")
        with contextlib.redirect_stderr(io.StringIO()) as err:
            self.assertEqual(install._load_registry_index(reg), {})
        self.assertIn("unavailable", err.getvalue())

        silent = mock.Mock()
        silent.url = ""
        silent.load_index.side_effect = RuntimeError("boom")
        with contextlib.redirect_stderr(io.StringIO()) as err:
            self.assertEqual(install._load_registry_index(silent), {})
        self.assertEqual(err.getvalue(), "")

        bad_sig = mock.Mock()
        bad_sig.url = "https://registry.example/index.json"
        bad_sig.load_index.side_effect = RegistrySignatureError("bad signature")
        with self.assertRaises(RegistrySignatureError):
            install._load_registry_index(bad_sig)

    def test_print_not_found_suggestion(self):
        with contextlib.redirect_stderr(io.StringIO()) as err:
            install._print_not_found_suggestion("boom", {}, None)
        self.assertEqual(err.getvalue(), "boom\n")

        with contextlib.redirect_stderr(io.StringIO()) as err:
            install._print_not_found_suggestion(
                "Package 'maths' not found", {"lang:math": {}}, None)
        text = err.getvalue()
        self.assertIn("Did you mean 'math'?", text)
        self.assertIn("nupm install math", text)
        self.assertIn("nupm add math", text)

        with contextlib.redirect_stderr(io.StringIO()) as err:
            install._print_not_found_suggestion(
                "Package 'zzzqqqxyz' not found", {"math": {}}, "zzzqqqxyz")
        text = err.getvalue()
        self.assertIn("No close match for 'zzzqqqxyz'", text)
        self.assertIn("nupm search", text)

        # No close match and no package spec -> only the message is printed.
        with contextlib.redirect_stderr(io.StringIO()) as err:
            install._print_not_found_suggestion(
                "Package 'zzzqqqxyz' not found", {"math": {}}, None)
        self.assertEqual(err.getvalue(), "Package 'zzzqqqxyz' not found\n")


class TestRegisteredSources(Base):
    def test_no_registrations_returns_empty(self):
        manifest = NoviumManifest(name="app", version="1.0.0")
        cache = PackageCache(custom_root=self.root / "cache")
        with mock.patch.object(install, "load_registrations", return_value={}):
            self.assertEqual(
                install._refresh_registered_sources(manifest, cache, self.proj), [])

    def test_unchanged_registrations_do_not_save(self):
        m = NoviumManifest(name="app", version="1.0.0")
        m.dependencies = {"same": {"version": "*", "source": "/src/same"}}
        sources = {
            "same": RegisteredSource(name="same", source="/src/same",
                                     kind="local", checksum="current"),
        }
        cache = PackageCache(custom_root=self.root / "cache")
        with mock.patch.object(install, "load_registrations", return_value=sources), \
             mock.patch.object(install, "source_checksum", return_value="current"), \
             mock.patch.object(install, "save_registrations") as save:
            changed = install._refresh_registered_sources(m, cache, self.proj)
        self.assertEqual(changed, [])
        save.assert_not_called()

    def test_evicts_changed_sources(self):
        m = NoviumManifest(name="app", version="1.0.0")
        m.dependencies = {
            "changed": {"version": "*", "source": "/src/changed"},
            "defaultver": {"version": "*", "source": "/src/defaultver"},
            "same": {"version": "*", "source": "/src/same"},
            "unmatched": {"version": "*", "source": "/src/unmatched"},
            "broken": {"version": "*", "source": "/src/broken"},
        }
        sources = {
            "changed": RegisteredSource(name="changed", source="/src/changed",
                                        kind="local", checksum="old"),
            "defaultver": RegisteredSource(name="defaultver", source="/src/defaultver",
                                           kind="local", checksum="old"),
            "same": RegisteredSource(name="same", source="/src/same",
                                     kind="local", checksum="same"),
            "broken": RegisteredSource(name="broken", source="/src/broken",
                                       kind="local", checksum="old"),
        }
        lock = Lockfile()
        lock.packages["lang:changed"] = LockEntry(
            name="changed", version=SemVer(2, 0, 0), kind="lang",
            source="", checksum="")
        lock.save(self.proj)

        def checksum(src):
            if src == "/src/broken":
                raise RuntimeError("offline")
            if src == "/src/same":
                return "same"
            return "new"

        cache = PackageCache(custom_root=self.root / "cache")
        with mock.patch.object(install, "load_registrations", return_value=sources), \
             mock.patch.object(install, "source_checksum", side_effect=checksum), \
             mock.patch.object(install, "save_registrations") as save, \
             mock.patch.object(install.shutil, "rmtree") as rmtree:
            changed = install._refresh_registered_sources(m, cache, self.proj)
        self.assertEqual(changed, ["changed", "defaultver"])
        save.assert_called_once()
        self.assertEqual(rmtree.call_count, 2)
        self.assertEqual(sources["changed"].checksum, "new")
        self.assertEqual(sources["defaultver"].checksum, "new")


class TestEnvironmentAndFrozen(Base):
    def test_detect_shell(self):
        with mock.patch.dict(os.environ, {"COMSPEC": "C:\\Windows\\cmd.exe",
                                          "SHELL": ""}, clear=True):
            self.assertEqual(install._detect_shell(), "cmd")
        with mock.patch.dict(os.environ, {"COMSPEC": "C:\\Windows\\powershell.exe",
                                          "SHELL": ""}, clear=True):
            self.assertEqual(install._detect_shell(), "powershell")
        with mock.patch.dict(os.environ, {"SHELL": "/usr/bin/pwsh"}, clear=True):
            self.assertEqual(install._detect_shell(), "powershell")
        with mock.patch.dict(os.environ, {"SHELL": "/bin/bash"}, clear=True):
            self.assertEqual(install._detect_shell(), "bash")
        with mock.patch.dict(os.environ, {"SHELL": "/usr/bin/tcsh"}, clear=True), \
             mock.patch("nupm.install.sys.platform", "linux"):
            self.assertEqual(install._detect_shell(), "sh")
        with mock.patch.dict(os.environ, {}, clear=True), \
             mock.patch("nupm.install.sys.platform", "win32"):
            self.assertEqual(install._detect_shell(), "cmd")
        with mock.patch.dict(os.environ, {}, clear=True), \
             mock.patch("nupm.install.sys.platform", "linux"):
            self.assertEqual(install._detect_shell(), "sh")

    def test_materialize_environment_output(self):
        descriptor = mock.Mock()
        descriptor.to_dict.return_value = {"prepend": {"PATH": ["C:/bin"]}}
        mgr = mock.Mock()
        mgr.env_dir = Path("C:/fake/env")
        mgr.create.return_value = (descriptor, None)
        with mock.patch("nupm.install.EnvironmentManager", return_value=mgr):
            with contextlib.redirect_stdout(io.StringIO()) as out:
                install._materialize_environment(self.proj, json_out=True)
            self.assertEqual(out.getvalue(), "")

            for shell, token in (("powershell", "PowerShell:"),
                                 ("cmd", "cmd.exe:"), ("bash", "bash:")):
                with self.subTest(shell=shell), \
                     mock.patch.object(install, "_detect_shell", return_value=shell), \
                     contextlib.redirect_stdout(io.StringIO()) as out:
                    install._materialize_environment(self.proj)
                text = out.getvalue()
                self.assertIn("Installed software is available on PATH", text)
                self.assertIn("C:/bin", text)
                self.assertIn("Activate the environment", text)
                self.assertIn(token, text)

            descriptor.to_dict.return_value = {}
            with contextlib.redirect_stdout(io.StringIO()) as out:
                install._materialize_environment(self.proj)
            self.assertNotIn("available on PATH", out.getvalue())

    def test_nodes_from_lock_order_and_cycle(self):
        lock = Lockfile()
        lock.packages["lang:app"] = LockEntry(
            name="app", version=SemVer(1, 0, 0), kind="lang", source="", checksum="",
            dependencies={"lang:dep": "^1.0"})
        lock.packages["lang:dep"] = LockEntry(
            name="dep", version=SemVer(1, 0, 0), kind="lang", source="", checksum="")
        lock.packages["lang:cyc1"] = LockEntry(
            name="cyc1", version=SemVer(1, 0, 0), kind="lang", source="", checksum="",
            dependencies={"lang:cyc2": "*"})
        lock.packages["lang:cyc2"] = LockEntry(
            name="cyc2", version=SemVer(1, 0, 0), kind="lang", source="", checksum="",
            dependencies={"lang:cyc1": "*"})
        nodes = install._nodes_from_lock(lock)
        names = [n.name for n in nodes]
        self.assertEqual(len(names), 4)
        self.assertLess(names.index("dep"), names.index("app"))
        self.assertIsInstance(nodes[0], ResolvedNode)

    def test_frozen_problems(self):
        from nupm.smart import manifest_fingerprint

        m = self.write_manifest()
        m.dependencies["foo"] = "^1.0.0"
        m.save(self.proj)
        lock = Lockfile()
        lock.packages["lang:foo"] = LockEntry(
            name="foo", version=SemVer(1, 0, 0), kind="lang", source="", checksum="c")
        lock.save(self.proj)
        loaded = Lockfile.load(self.proj)
        self.assertEqual(install._frozen_problems(self.proj, m, loaded), [])

        (self.proj / "novium.lock.json").unlink()
        self.assertEqual(install._frozen_problems(self.proj, m, loaded), [])

        (self.proj / "novium.lock.json").write_text("{bad", encoding="utf-8")
        self.assertEqual(install._frozen_problems(self.proj, m, loaded), [])

        raw = {"manifestFingerprint": "stale"}
        (self.proj / "novium.lock.json").write_text(json.dumps(raw), encoding="utf-8")
        self.assertIn("manifest changed since the lockfile was written",
                      install._frozen_problems(self.proj, m, loaded))

        raw["manifestFingerprint"] = manifest_fingerprint(self.proj)
        (self.proj / "novium.lock.json").write_text(json.dumps(raw), encoding="utf-8")
        self.assertEqual(install._frozen_problems(self.proj, m, loaded), [])

        m.dependencies["bar"] = "^1.0.0"
        m.save(self.proj)
        problems = install._frozen_problems(self.proj, m, loaded)
        self.assertIn("'lang:bar' is declared but absent from the lockfile", problems)

        with mock.patch.object(loaded, "verify_content_hash", return_value=["hash bad"]):
            self.assertIn("hash bad", install._frozen_problems(self.proj, m, loaded))

    def test_frozen_plan_errors_and_success(self):
        m = self.write_manifest()
        m.dependencies["foo"] = "^1.0.0"
        m.save(self.proj)
        with contextlib.redirect_stderr(io.StringIO()) as err:
            plan = install._frozen_plan(self.proj, m, False)
        self.assertIsNone(plan)
        self.assertIn("requires a populated lockfile", err.getvalue())

        lock = Lockfile()
        lock.packages["lang:foo"] = LockEntry(
            name="foo", version=SemVer(1, 0, 0), kind="lang", source="", checksum="c")
        lock.save(self.proj)
        with contextlib.redirect_stdout(io.StringIO()) as out:
            plan = install._frozen_plan(self.proj, m, False)
        self.assertIsNotNone(plan)
        self.assertIn("Frozen install: 1 locked package(s).", out.getvalue())

        with contextlib.redirect_stdout(io.StringIO()) as out:
            plan = install._frozen_plan(self.proj, m, True)
        self.assertIsNotNone(plan)
        self.assertEqual(out.getvalue(), "")

        m.dependencies["bar"] = "^1.0.0"
        m.save(self.proj)
        with contextlib.redirect_stderr(io.StringIO()) as err:
            plan = install._frozen_plan(self.proj, m, False)
        self.assertIsNone(plan)
        self.assertIn("lockfile out of date", err.getvalue())
        self.assertIn("refusing --frozen", err.getvalue())


if __name__ == "__main__":
    unittest.main()
