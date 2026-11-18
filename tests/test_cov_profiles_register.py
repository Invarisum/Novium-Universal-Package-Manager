"""Focused offline coverage tests for profiles, register and runtime modules.

Every test keeps all data inside a temp directory (via NOVIUM_* env overrides),
patches only module-local globals, and never touches the network.
"""

from __future__ import annotations

import contextlib
import hashlib
import io
import json
import os
import shutil
import tempfile
import unittest
import zipfile
from pathlib import Path
from unittest import mock

from nupm import profiles, register, runtime
from nupm.cache import PackageCache
from nupm.cas import hash_tree
from nupm.lockfile import Lockfile
from nupm.manifest import NoviumManifest
from nupm.security import hash_file


class _EnvIsolation:
    """Point the NUPM data dirs at a temp root; restore the env on exit."""

    _KEYS = ("NOVIUM_RUNTIMES_DIR", "NOVIUM_REGISTRATIONS_DIR",
             "NOVIUM_CACHE_DIR", "NOVIUM_PKG_CACHE")

    def __init__(self, root: Path):
        self.root = root
        self.saved: dict[str, str | None] = {}

    def __enter__(self):
        for key in self._KEYS:
            self.saved[key] = os.environ.get(key)
        os.environ["NOVIUM_RUNTIMES_DIR"] = str(self.root / "runtimes")
        os.environ["NOVIUM_REGISTRATIONS_DIR"] = str(self.root / "registrations")
        os.environ["NOVIUM_CACHE_DIR"] = str(self.root / "cache")
        os.environ.pop("NOVIUM_PKG_CACHE", None)
        return self

    def __exit__(self, *exc):
        for key, value in self.saved.items():
            if value is None:
                os.environ.pop(key, None)
            else:
                os.environ[key] = value


class _IsolatedTestCase(unittest.TestCase):
    def setUp(self):
        self.td = Path(tempfile.mkdtemp(prefix="nupm-cov-pr-"))
        self._cwd = Path.cwd()
        self.env = _EnvIsolation(self.td)
        self.env.__enter__()

    def tearDown(self):
        self.env.__exit__(None, None, None)
        os.chdir(self._cwd)
        shutil.rmtree(self.td, ignore_errors=True)

    def _write_json(self, path: Path, data) -> None:
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(json.dumps(data), encoding="utf-8")


class TestProfiles(_IsolatedTestCase):
    def test_get_host_platform_variants(self):
        cases = (
            ("win32", profiles.PLATFORM_WINDOWS),
            ("win", profiles.PLATFORM_WINDOWS),
            ("darwin", profiles.PLATFORM_MACOS),
            ("darwin22", profiles.PLATFORM_MACOS),
            ("linux", profiles.PLATFORM_LINUX),
            ("freebsd", profiles.PLATFORM_LINUX),
        )
        for platform_name, expected in cases:
            with (
                self.subTest(platform_name=platform_name),
                mock.patch.object(profiles.sys, "platform", platform_name),
            ):
                self.assertEqual(profiles.get_host_platform(), expected)

    def test_global_profile_names_missing_valid_and_invalid(self):
        gp = self.td / "profiles.json"
        with mock.patch.object(profiles, "GLOBAL_PROFILES_FILE", gp):
            self.assertEqual(profiles._load_global_profile_names(), set())
            self._write_json(gp, {"alpha": [], "beta": []})
            self.assertEqual(profiles._load_global_profile_names(),
                             {"alpha", "beta"})
            gp.write_text("not-json", encoding="utf-8")
            self.assertEqual(profiles._load_global_profile_names(), set())

    def test_get_profile_global_custom(self):
        gp = self.td / "profiles.json"
        self._write_json(gp, {
            "g": [
                "python@^3.11",
                {"name": "curl", "kind": "lang", "requirement": "*",
                 "pinned": True, "platform": ["linux"]},
            ],
        })
        os.chdir(self.td)  # no manifest -> project custom lookup fails
        with mock.patch.object(profiles, "GLOBAL_PROFILES_FILE", gp):
            pkgs = profiles.get_profile("g")
            self.assertEqual(profiles.get_profile("unknown"), [])
        self.assertEqual([p.name for p in pkgs], ["python", "curl"])
        self.assertEqual(pkgs[0].requirement, "^3.11")
        self.assertTrue(pkgs[1].pinned)
        self.assertEqual(pkgs[1].platform, ["linux"])

    def test_get_profile_global_invalid_json(self):
        gp = self.td / "profiles.json"
        gp.write_text("{broken", encoding="utf-8")
        os.chdir(self.td)
        with mock.patch.object(profiles, "GLOBAL_PROFILES_FILE", gp):
            self.assertEqual(profiles.get_profile("anything"), [])

    def test_profile_names_without_manifest_and_builtin_lookup(self):
        os.chdir(self.td)  # no novium.json here
        missing_global = self.td / "no-global" / "profiles.json"
        with mock.patch.object(profiles, "GLOBAL_PROFILES_FILE", missing_global):
            self.assertEqual(profiles.profile_names(), ["dev", "usual"])
            self.assertEqual([p.name for p in profiles.get_profile("dev")],
                             [p.name for p in profiles.DEV_PACKAGES])
            self.assertEqual(profiles.get_profile("unknown"), [])

    def test_custom_profile_with_empty_specs(self):
        proj = self.td / "proj"
        proj.mkdir()
        NoviumManifest(name="app", profiles={"empty": []}).save(proj)
        os.chdir(proj)
        self.assertEqual(profiles.get_profile("empty"), [])

    def test_custom_profile_from_manifest_and_profile_names(self):
        proj = self.td / "proj"
        proj.mkdir()
        NoviumManifest(name="app", profiles={"c": ["git@^2", "ninja"]}).save(proj)
        os.chdir(proj)
        gp = self.td / "global.json"
        self._write_json(gp, {"glob": ["curl"]})
        with mock.patch.object(profiles, "GLOBAL_PROFILES_FILE", gp):
            names = profiles.profile_names()
            pkgs = profiles.get_profile("c")
        self.assertTrue({"dev", "usual", "c", "glob"}.issubset(names))
        self.assertEqual([p.name for p in pkgs], ["git", "ninja"])
        self.assertEqual(pkgs[0].requirement, "^2")

    def test_parse_spec_variants(self):
        self.assertEqual(profiles._parse_spec(42).name, "42")
        empty_name = profiles._parse_spec("@1.2.3")
        self.assertEqual(empty_name.name, "@1.2.3")
        self.assertEqual(empty_name.requirement, "*")

        pkg = profiles._parse_spec({"name": "x", "kind": "python",
                                    "requirement": "^1", "source": "s",
                                    "description": "d", "platform": ["windows"],
                                    "pinned": True})
        self.assertEqual((pkg.name, pkg.kind, pkg.requirement),
                         ("x", "python", "^1"))
        self.assertEqual((pkg.source, pkg.description), ("s", "d"))
        self.assertEqual(pkg.platform, ["windows"])
        self.assertTrue(pkg.pinned)

        named = profiles._parse_spec("  git@^2  ")
        self.assertEqual((named.name, named.requirement), ("git", "^2"))
        plain = profiles._parse_spec("plain")
        self.assertEqual((plain.name, plain.requirement), ("plain", "*"))

    def test_filter_for_platform_and_format_table(self):
        all_pkg = profiles._pkg("all")
        win_pkg = profiles._pkg("win", platform=[profiles.PLATFORM_WINDOWS])
        lin_pkg = profiles._pkg("lin", platform=[profiles.PLATFORM_LINUX],
                                requirement="^1.0", pinned=True,
                                description="linux only")
        packages = [all_pkg, win_pkg, lin_pkg]

        with mock.patch.object(profiles.sys, "platform", "linux"):
            self.assertEqual(profiles.filter_for_platform(packages),
                             [all_pkg, lin_pkg])
            table = profiles.format_profile_table(packages)
        self.assertIn("[skipped on this platform]", table)
        self.assertIn("lin@^1.0 (pinned)", table)
        self.assertIn("linux only", table)
        self.assertEqual(profiles.format_profile_table([]), "  (no packages)")
        explicit = profiles.format_profile_table(packages, profiles.PLATFORM_WINDOWS)
        self.assertIn("[skipped on this platform]", explicit)

        with mock.patch.object(profiles.sys, "platform", "win32"):
            self.assertEqual(profiles.filter_for_platform(packages),
                             [all_pkg, win_pkg])
        self.assertEqual(
            profiles.filter_for_platform(packages, profiles.PLATFORM_WINDOWS),
            [all_pkg, win_pkg],
        )


class TestRegisterEdges(_IsolatedTestCase):
    def test_load_bad_json_and_non_dict_items(self):
        path = register.registrations_path()
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text("{not json", encoding="utf-8")
        self.assertEqual(register.load_registrations(), {})

        self._write_json(path, {"sources": {
            "good": {"name": "good", "source": "/tmp/x", "kind": "local"},
            "bad": "not-a-dict",
        }})
        loaded = register.load_registrations()
        self.assertEqual(set(loaded), {"good"})
        self.assertEqual(loaded["good"].name, "good")

    def test_register_source_invalid_kind(self):
        lib = self.td / "lib"
        lib.mkdir()
        with self.assertRaises(ValueError):
            register.register_source("x", str(lib), "bogus")
        self.assertEqual(register.load_registrations(), {})

    def test_record_usage_unknown_source_is_noop(self):
        register.record_usage("missing", str(self.td / "p"), "pkg", "lang", "1.0.0")
        self.assertFalse(register.registrations_path().exists())

    def test_apply_dependency_registered_all_kinds(self):
        manifest = NoviumManifest(name="app")
        dep = {"name": "x", "version": "1.2.3", "source": "src",
               "registered-source": True}

        register._apply_dependency_registered(manifest, "x", "1.2.3",
                                              "lang", "src")
        self.assertEqual(manifest.dependencies["x"], dep)
        register._apply_dependency_registered(manifest, "x", "1.2.3",
                                              "python", "src")
        self.assertEqual(manifest.python_dependencies["x"], dep)
        register._apply_dependency_registered(manifest, "x", "1.2.3",
                                              "crate", "src")
        self.assertEqual(manifest.crate_dependencies["x"], dep)

        for kind, attr in (("cabi", "c_dependencies"),
                           ("model", "model_dependencies"),
                           ("dataset", "dataset_dependencies"),
                           ("skill", "skill_dependencies"),
                           ("hardware", "hardware_profiles")):
            with self.subTest(kind=kind):
                getattr(manifest, attr).append({"name": "x", "version": "0.0.1",
                                                "source": "old"})
                register._apply_dependency_registered(manifest, "x", "1.2.3",
                                                      kind, "src")
                self.assertEqual(getattr(manifest, attr), [dep])

        fresh = NoviumManifest(name="fresh")
        register._apply_dependency_registered(fresh, "x", "1.2.3", "hardware", "src")
        self.assertEqual(fresh.hardware_profiles, [dep])

        # Unknown kinds fall through the whole chain without changing anything.
        untouched = NoviumManifest(name="fresh")
        register._apply_dependency_registered(untouched, "x", "1.2.3",
                                              "unknown", "src")
        self.assertEqual(untouched.to_dict(), NoviumManifest(name="fresh").to_dict())

    def test_register_source_missing_local_path(self):
        with self.assertRaises(ValueError):
            register.register_source("ghost", str(self.td / "does-not-exist"),
                                     "local")

    def test_source_checksum_cloud_download(self):
        payload = b"cloud payload"
        url = "https://example.invalid/file.bin"
        with mock.patch.object(register.urllib.request, "urlopen",
                               return_value=io.BytesIO(payload)) as urlopen:
            got = register.source_checksum(url)
        self.assertEqual(got, hashlib.sha256(payload).hexdigest())
        urlopen.assert_called_once_with(url, timeout=60)

    def test_register_remove_list_and_record_usage_round_trip(self):
        lib = self.td / "lib"
        lib.mkdir()
        (lib / "a.txt").write_text("a", encoding="utf-8")
        src = register.register_source("mylib", str(lib), "local")
        self.assertEqual(src.name, "mylib")
        self.assertTrue(src.checksum)
        with self.assertRaises(ValueError):
            register.register_source("mylib", str(lib), "local")

        self.assertEqual([s.name for s in register.list_sources()], ["mylib"])
        register.record_usage("mylib", str(self.td / "p1"), "mylib", "lang", "1.0.0")
        register.record_usage("mylib", str(self.td / "p1"), "mylib", "lang", "1.0.0")
        self.assertEqual(len(register.list_sources()[0].used_by), 1)
        self.assertTrue(register.remove_source("mylib"))
        self.assertFalse(register.remove_source("mylib"))
        self.assertEqual(register.list_sources(), [])

    def test_reinstall_local_source_refreshes_lock_and_manifest(self):
        cache = PackageCache()
        proj = self.td / "proj"
        proj.mkdir()
        src = self.td / "live"
        src.mkdir()
        (src / "note.txt").write_text("new", encoding="utf-8")

        stale = cache.package_path("locals", "1.0.0", "lang")
        stale.mkdir(parents=True)
        (stale / "old.txt").write_text("old")

        NoviumManifest(name="app").save(proj)
        Lockfile().save(proj)

        register._reinstall_source(proj, "locals", "1.0.0", "lang", str(src), cache)
        self.assertFalse(stale.exists())
        installed = proj / ".novium" / "packages" / "locals" / "1.0.0" / "note.txt"
        self.assertEqual(installed.read_text(), "new")

        lock = Lockfile.load(proj)
        self.assertEqual(lock.packages["lang:locals"].source, str(src))
        manifest = NoviumManifest.load(proj)
        self.assertEqual(manifest.dependencies["locals"]["source"], str(src))
        self.assertTrue(manifest.dependencies["locals"]["registered-source"])

    def test_sync_in_sync_skips_save_and_reports_json(self):
        src_file = self.td / "src.txt"
        src_file.write_text("v1", encoding="utf-8")
        source = register.RegisteredSource(
            name="s", source=str(src_file), kind="local",
            checksum=register.source_checksum(str(src_file)),
        )
        register.save_registrations({"s": source})
        with mock.patch.object(register, "save_registrations") as save:
            buf = io.StringIO()
            with contextlib.redirect_stdout(buf):
                rc = register.sync_sources(json_out=True)
        self.assertEqual(rc, 0)
        self.assertEqual(json.loads(buf.getvalue())["sources"][0]["status"],
                         "in-sync")
        save.assert_not_called()

    def test_sync_changed_non_json_reinstalls(self):
        src_file = self.td / "src.txt"
        src_file.write_text("v1", encoding="utf-8")
        source = register.RegisteredSource(
            name="s", source=str(src_file), kind="local",
            checksum=register.source_checksum(str(src_file)),
            used_by=[{"project": str(self.td / "proj"), "package": "s",
                      "kind": "lang", "version": "1.0.0"}],
        )
        register.save_registrations({"s": source})
        src_file.write_text("v2", encoding="utf-8")
        with (
            mock.patch.object(register, "_reinstall_source") as reinstall,
            contextlib.redirect_stdout(io.StringIO()) as buf,
        ):
            rc = register.sync_sources()
        self.assertEqual(rc, 0)
        reinstall.assert_called_once()
        self.assertIn("re-installed into 1 project(s)", buf.getvalue())

    def test_sync_json_output_skips_empty_project(self):
        src_file = self.td / "src.txt"
        src_file.write_text("v1", encoding="utf-8")
        original = register.source_checksum(str(src_file))
        source = register.RegisteredSource(
            name="s", source=str(src_file), kind="local", checksum=original,
            used_by=[{"project": "", "package": "s", "kind": "lang",
                      "version": "1.0.0"}],
        )
        register.save_registrations({"s": source})
        src_file.write_text("v2", encoding="utf-8")

        buf = io.StringIO()
        with contextlib.redirect_stdout(buf):
            rc = register.sync_sources(json_out=True)
        self.assertEqual(rc, 0)
        payload = json.loads(buf.getvalue())
        self.assertEqual(len(payload["sources"]), 1)
        self.assertEqual(payload["sources"][0]["status"], "synced")
        self.assertEqual(payload["sources"][0]["projects_updated"], 0)
        self.assertEqual(register.load_registrations()["s"].checksum,
                         register.source_checksum(str(src_file)))

    def test_reinstall_cloud_non_archive_falls_back_and_refreshes(self):
        cache = PackageCache()
        proj = self.td / "proj"
        proj.mkdir()
        archive_bytes = b"this is not an archive"
        url = "https://example.invalid/pkg.dat"

        with (
            mock.patch.object(register.urllib.request, "urlopen",
                              return_value=io.BytesIO(archive_bytes)) as urlopen,
            mock.patch.object(register, "safe_extract_file",
                              side_effect=RuntimeError("not extractable")) as extract,
        ):
            register._reinstall_source(proj, "cloudpkg", "1.0.0", "lang",
                                       url, cache)
        urlopen.assert_called_once_with(url, timeout=60)
        extract.assert_called_once()

        cached = cache.get("cloudpkg", "1.0.0", "lang")
        self.assertIsNotNone(cached)
        self.assertTrue(cached.metadata["url_installed"])
        self.assertEqual(cached.metadata["registered-source"], "cloudpkg")
        self.assertEqual(cached.checksum,
                         hashlib.sha256(archive_bytes).hexdigest())

        store = proj / ".novium" / "packages" / "cloudpkg" / "1.0.0"
        self.assertEqual((store / "package").read_bytes(), archive_bytes)

        lock = Lockfile.load(proj)
        self.assertIsNotNone(lock)
        entry = lock.packages["lang:cloudpkg"]
        self.assertEqual(entry.source, url)
        self.assertEqual(str(entry.version), "1.0.0")


class TestRuntimeEdges(_IsolatedTestCase):
    def _index_path(self) -> Path:
        return runtime.runtimes_dir() / "index.json"

    def _source(self, name: str) -> Path:
        d = self.td / f"src-{name}"
        d.mkdir(exist_ok=True)
        (d / "tool.txt").write_text(name, encoding="utf-8")
        return d

    @staticmethod
    def _fake_urlopen(payload: bytes):
        return mock.patch.object(runtime.urllib.request, "urlopen",
                                 return_value=io.BytesIO(payload))

    def test_load_runtimes_bad_json_and_non_dict_items(self):
        path = self._index_path()
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text("{oops", encoding="utf-8")
        self.assertEqual(runtime.load_runtimes(), {})

        self._write_json(path, {"runtimes": {
            "bad": "not-a-dict",
            "good": {"name": "g", "version": "1.0.0", "kind": "runtime",
                     "path": str(self.td / "g"), "checksum": "abc"},
        }})
        loaded = runtime.load_runtimes()
        self.assertEqual(set(loaded), {"good"})
        self.assertEqual(loaded["good"].name, "g")

    def test_runtime_checksum_file_and_dir(self):
        blob = self.td / "blob.bin"
        blob.write_bytes(b"abc")
        self.assertEqual(runtime.runtime_checksum(blob), hash_file(blob))

        tree = self.td / "tree"
        tree.mkdir()
        (tree / "a.txt").write_text("a", encoding="utf-8")
        self.assertEqual(runtime.runtime_checksum(tree), hash_tree(tree))

    def test_install_local_runtime_existing_dest_duplicate_and_active(self):
        src = self._source("rt")
        dest = runtime.runtimes_dir() / "lang" / "rt" / "1.0.0"
        dest.mkdir(parents=True)
        (dest / "stale.txt").write_text("stale", encoding="utf-8")

        entry = runtime.install_runtime("rt", "1.0.0", src, kind="lang",
                                        set_active=True)
        self.assertEqual(entry.name, "rt")
        self.assertEqual(entry.checksum, hash_tree(src))
        self.assertTrue((dest / "tool.txt").is_file())
        self.assertFalse((dest / "stale.txt").exists())
        self.assertTrue(entry.active)
        self.assertEqual(runtime.get_active_runtime().name, "rt")

        with self.assertRaises(ValueError):
            runtime.install_runtime("rt", "1.0.0", src, kind="lang")

        second = runtime.install_runtime("rt2", "1.0.0", self._source("rt2"),
                                         kind="lang", set_active=False)
        self.assertFalse(second.active)
        self.assertEqual(runtime.get_active_runtime().name, "rt")
        self.assertEqual(len(runtime.list_runtimes(active_only=True)), 1)

    def test_install_url_runtime_zip_single_dir(self):
        buf = io.BytesIO()
        with zipfile.ZipFile(buf, "w") as zf:
            zf.writestr("pkg/tool.py", "print(1)")
            zf.writestr("pkg/README", "hi")
        with self._fake_urlopen(buf.getvalue()):
            entry = runtime.install_runtime("zrt", "1.0.0",
                                            "https://example.invalid/zrt.zip")
        self.assertEqual(entry.kind, "runtime")
        self.assertTrue((entry.path / "tool.py").is_file())
        self.assertEqual(entry.checksum, hash_tree(entry.path))

    def test_install_url_runtime_zip_multiple_entries(self):
        buf = io.BytesIO()
        with zipfile.ZipFile(buf, "w") as zf:
            zf.writestr("one/a.txt", "a")
            zf.writestr("two/b.txt", "b")
        with self._fake_urlopen(buf.getvalue()):
            entry = runtime.install_runtime("mrt", "1.0.0",
                                            "https://example.invalid/mrt.zip")
        self.assertTrue((entry.path / "one" / "a.txt").is_file())
        self.assertTrue((entry.path / "two" / "b.txt").is_file())
        self.assertEqual(entry.checksum, hash_tree(entry.path))

    def test_install_url_runtime_plain_file(self):
        payload = b"opaque runtime bytes"
        # Regression: install must create the parent chain itself (copy2 does not).
        self.assertFalse((runtime.runtimes_dir() / "runtime" / "frt").exists())
        with self._fake_urlopen(payload):
            entry = runtime.install_runtime("frt", "1.0.0",
                                            "https://example.invalid/frt.bin")
        self.assertTrue(entry.path.is_file())
        self.assertEqual(entry.path.read_bytes(), payload)
        self.assertEqual(entry.checksum, hashlib.sha256(payload).hexdigest())

    def test_use_runtime_switches_active(self):
        runtime.install_runtime("a", "1.0.0", self._source("a"),
                                kind="lang", set_active=True)
        runtime.install_runtime("b", "1.0.0", self._source("b"), kind="lang")
        self.assertEqual(runtime.get_active_runtime().name, "a")

        switched = runtime.use_runtime("b", "1.0.0", "lang")
        self.assertEqual(switched.name, "b")
        self.assertEqual(runtime.get_active_runtime().name, "b")
        self.assertEqual(len(runtime.list_runtimes(active_only=True)), 1)
        with self.assertRaises(ValueError):
            runtime.use_runtime("missing", "1.0.0", "lang")

    def test_remove_runtime_non_active_and_missing_path(self):
        runtime.install_runtime("a", "1.0.0", self._source("a"),
                                kind="lang", set_active=True)
        b = runtime.install_runtime("b", "1.0.0", self._source("b"), kind="lang")
        self.assertFalse(runtime.remove_runtime("nope", "1.0.0", "lang"))

        b_path = b.path
        self.assertTrue(runtime.remove_runtime("b", "1.0.0", "lang"))
        self.assertFalse(b_path.exists())
        self.assertEqual(runtime.get_active_runtime().name, "a")

        c = runtime.install_runtime("c", "1.0.0", self._source("c"), kind="lang")
        shutil.rmtree(c.path)
        self.assertTrue(runtime.remove_runtime("c", "1.0.0", "lang"))
        self.assertEqual(runtime.get_active_runtime().name, "a")

    def test_remove_active_runtime_promotes_remaining(self):
        runtime.install_runtime("a", "1.0.0", self._source("a"),
                                kind="lang", set_active=True)
        b = runtime.install_runtime("b", "1.0.0", self._source("b"), kind="lang")
        with mock.patch.object(runtime, "list_runtimes", return_value=[b]):
            self.assertTrue(runtime.remove_runtime("a", "1.0.0", "lang"))
        self.assertEqual(runtime.get_active_runtime().name, "b")
        self.assertEqual(len(runtime.list_runtimes()), 1)

    def test_remove_active_runtime_no_stale_list_keyerror(self):
        # Regression: the removed entry used to be reloaded from disk and handed
        # to _set_active_runtime(), raising KeyError when it sorted first.
        runtime.install_runtime("a", "1.0.0", self._source("a"),
                                kind="lang", set_active=True)
        runtime.install_runtime("b", "1.0.0", self._source("b"), kind="lang")
        self.assertTrue(runtime.remove_runtime("a", "1.0.0", "lang"))
        active = runtime.get_active_runtime()
        self.assertIsNotNone(active)
        self.assertEqual(active.name, "b")

    def test_remove_last_active_runtime_saves_empty(self):
        runtime.install_runtime("only", "1.0.0", self._source("only"),
                                kind="runtime", set_active=True)
        with mock.patch.object(runtime, "list_runtimes", return_value=[]):
            self.assertTrue(runtime.remove_runtime("only", "1.0.0", "runtime"))
        self.assertEqual(runtime.load_runtimes(), {})

    def test_resolve_runtime_binary(self):
        self.assertIsNone(runtime.resolve_runtime_binary("novium"))

        entry = runtime.install_runtime("nrt", "1.0.0", self._source("nrt"),
                                        kind="runtime", set_active=True)
        self.assertIsNone(runtime.resolve_runtime_binary("novium"))

        bin_dir = entry.path / "bin"
        bin_dir.mkdir()
        (bin_dir / "unrelated.txt").write_text("x", encoding="utf-8")
        self.assertIsNone(runtime.resolve_runtime_binary("novium"))

        exe = bin_dir / "novium.exe"
        exe.write_text("binary", encoding="utf-8")
        self.assertEqual(Path(runtime.resolve_runtime_binary("novium")), exe)


if __name__ == "__main__":
    unittest.main()
