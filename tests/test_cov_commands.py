"""Offline coverage tests for :mod:`nupm.commands`.

Every test keeps filesystem state inside a temp directory, patches only
module-local globals, and never touches the network (all URL openers and
install engines are mocked).  Command handlers are invoked either through
``nupm.cli.main(argv)`` or directly with an ``argparse.Namespace``.
"""

from __future__ import annotations

import argparse
import contextlib
import io
import json
import os
import shutil
import tarfile
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from nupm import commands
from nupm.cache import CachedPackage
from nupm.lockfile import LockEntry, Lockfile
from nupm.manifest import NoviumManifest, SemVer


class _Base(unittest.TestCase):
    """Temp cwd, isolated NOVIUM_* env, captured stdout/stderr."""

    def setUp(self):
        self.td = Path(tempfile.mkdtemp(prefix="nupm-cov-cmd-"))
        self._cwd = Path.cwd()
        os.chdir(self.td)
        self.env = mock.patch.dict(os.environ, {
            "NOVIUM_CACHE_DIR": str(self.td / "cache"),
            "NOVIUM_NO_SELF_UPDATE": "1",
            "NOVIUM_OFFLINE": "1",
            "NOVIUM_REGISTRY": "",
            "NOVIUM_RUNTIMES_DIR": str(self.td / "runtimes"),
            "NOVIUM_REGISTRATIONS_DIR": str(self.td / "registrations"),
            "NOVIUM_TRUST_STORE": str(self.td / "trust.json"),
        }, clear=False)
        self.env.start()
        self.out = io.StringIO()
        self.err = io.StringIO()
        self._redir = contextlib.ExitStack()
        self._redir.enter_context(contextlib.redirect_stdout(self.out))
        self._redir.enter_context(contextlib.redirect_stderr(self.err))
        self.addCleanup(self._redir.close)

    def tearDown(self):
        self.env.stop()
        os.chdir(self._cwd)
        shutil.rmtree(self.td, ignore_errors=True)

    def _reset(self):
        self.out.seek(0)
        self.out.truncate(0)
        self.err.seek(0)
        self.err.truncate(0)

    @property
    def stdout(self):
        return self.out.getvalue()

    @property
    def stderr(self):
        return self.err.getvalue()

    def _manifest(self, **kw):
        data = {"name": "app", "version": "1.0.0", "edition": "2024",
                "kind": "lang"}
        data.update(kw)
        (self.td / "novium.json").write_text(json.dumps(data), encoding="utf-8")

    def _lock(self, packages=None, **kw):
        data = {"lockfileVersion": 2, "packages": packages or {},
                "contentHash": "0" * 64}
        data.update(kw)
        (self.td / "novium.lock.json").write_text(json.dumps(data), encoding="utf-8")

    @staticmethod
    def _ns(**kw):
        return argparse.Namespace(**kw)

    def _call(self, handler, **kw):
        return handler(self._ns(**kw))


class TestJokeInitJob(_Base):
    def test_joke_delegates(self):
        with mock.patch("nupm.troll.joke_command", return_value=7) as jc:
            rc = self._call(commands.cmd_joke, anything=1)
        self.assertEqual(rc, 7)
        jc.assert_called_once()

    def test_init_existing_without_force_fails(self):
        (self.td / "novium.json").write_text("{}", encoding="utf-8")
        rc = self._call(commands.cmd_init, path=".", force=False, name=None,
                        kind=None, edition=None)
        self.assertEqual(rc, 1)
        self.assertIn("already exists", self.stderr)

    def test_init_force_and_defaults(self):
        (self.td / "novium.json").write_text("{}", encoding="utf-8")
        rc = self._call(commands.cmd_init, path=str(self.td / "New Project"),
                        force=True, name=None, kind=None, edition=None)
        self.assertEqual(rc, 0)
        m = NoviumManifest.load(self.td / "New Project")
        self.assertEqual(m.kind, "lang")
        self.assertEqual(m.version, "0.1.0")
        self.assertIn("Created new Novium package manifest", self.stdout)

    def test_job_list_json_empty_and_rows(self):
        with mock.patch.object(commands, "list_jobs", return_value=[]) as lj:
            rc = self._call(commands.cmd_job, action="list", json=True)
            self.assertEqual(rc, 0)
            self.assertEqual(json.loads(self.stdout), {"jobs": []})
            self._reset()
            rc = self._call(commands.cmd_job, action="list", json=False)
            self.assertEqual(rc, 0)
            self.assertIn("No background jobs.", self.stdout)
        jobs = [{"id": "abc", "status": "done", "command": "install",
                 "created": "2026-01-01T00:00:00.123456"}]
        with mock.patch.object(commands, "list_jobs", return_value=jobs):
            self._reset()
            rc = self._call(commands.cmd_job, action="list", json=False)
        self.assertEqual(rc, 0)
        self.assertIn("abc", self.stdout)
        self.assertIn("2026-01-01T00:00:00", self.stdout)

    def test_job_status_missing_id_not_found_and_json(self):
        rc = self._call(commands.cmd_job, action="status", id="", json=False)
        self.assertEqual(rc, 2)
        self.assertIn("job id required", self.stderr)
        with mock.patch.object(commands, "get_job", return_value=None):
            self._reset()
            rc = self._call(commands.cmd_job, action="status", id="x", json=False)
        self.assertEqual(rc, 1)
        self.assertIn("not found", self.stderr)
        job = {"id": "j1", "command": "add", "status": "failed",
               "error": "boom", "result": None, "progress": 30}
        with mock.patch.object(commands, "get_job", return_value=job):
            self._reset()
            rc = self._call(commands.cmd_job, action="status", id="j1", json=True)
            self.assertEqual(rc, 0)
            self.assertEqual(json.loads(self.stdout)["id"], "j1")
            self._reset()
            rc = self._call(commands.cmd_job, action="status", id="j1", json=False)
        self.assertEqual(rc, 0)
        self.assertIn("Error: boom", self.stdout)
        self.assertIn("Progress: 30%", self.stdout)
        self.assertNotIn("Result:", self.stdout)

    def test_job_status_all_optional_fields(self):
        job = {"id": "j2", "command": "update", "status": "ok",
               "created": "c", "started": "s", "finished": "f",
               "progress": 100, "result": {"ok": True}}
        with mock.patch.object(commands, "get_job", return_value=job):
            rc = self._call(commands.cmd_job, action="status", id="j2", json=False)
        self.assertEqual(rc, 0)
        self.assertIn("Result: {'ok': True}", self.stdout)
        self.assertIn("Started: s", self.stdout)

    def test_job_cancel_missing_not_found_and_success(self):
        rc = self._call(commands.cmd_job, action="cancel", id="", json=False)
        self.assertEqual(rc, 2)
        with mock.patch.object(commands, "cancel_job", return_value=False):
            self._reset()
            rc = self._call(commands.cmd_job, action="cancel", id="x", json=False)
        self.assertEqual(rc, 1)
        self.assertIn("not found or not queued", self.stderr)
        with mock.patch.object(commands, "cancel_job", return_value=True):
            self._reset()
            rc = self._call(commands.cmd_job, action="cancel", id="x", json=False)
        self.assertEqual(rc, 0)
        self.assertIn("cancelled", self.stdout)

    def test_job_unknown_action(self):
        rc = self._call(commands.cmd_job, action="bogus", json=False)
        self.assertEqual(rc, 2)
        self.assertIn("unknown action", self.stderr)


class TestAddRemove(_Base):
    def _add_args(self, **kw):
        base = {"package": "curl@^8", "registry": "", "dev": False, "usual": False,
                    "from_file": "", "dry_run": False, "json": False, "offline": False,
                    "yes": False, "interactive": False, "missing_only": False, "to": "",
                    "target": "", "reinstall": False, "no_source": False, "jobs": 8,
                    "frozen": False, "editable": False, "require_signature": False,
                    "publisher_key": ""}
        base.update(kw)
        return self._ns(**base)

    def test_add_dev_and_usual_mutually_exclusive(self):
        rc = commands.cmd_add(self._add_args(dev=True, usual=True))
        self.assertEqual(rc, 1)
        self.assertIn("mutually exclusive", self.stderr)

    def test_add_from_file_missing(self):
        rc = commands.cmd_add(self._add_args(from_file=str(self.td / "nope.txt")))
        self.assertEqual(rc, 1)
        self.assertIn("cannot read", self.stderr)

    def test_add_from_file_empty(self):
        f = self.td / "specs.txt"
        f.write_text("# only comments\n\n", encoding="utf-8")
        rc = commands.cmd_add(self._add_args(from_file=str(f)))
        self.assertEqual(rc, 1)
        self.assertIn("no package specs", self.stderr)

    def test_add_from_file_tagging(self):
        f = self.td / "specs.txt"
        f.write_text("# c\ncurl@^8\ngit\n", encoding="utf-8")
        self._manifest()
        with (
            mock.patch.object(commands, "execute_install", return_value=0) as ei,
            mock.patch.object(commands, "parse_package_spec",
                              side_effect=lambda s: (s.split("@")[0], "", "")),
        ):
            rc = commands.cmd_add(self._add_args(from_file=str(f), dev=True))
        self.assertEqual(rc, 0)
        self.assertEqual(ei.call_count, 2)
        m = NoviumManifest.load(self.td)
        self.assertEqual(m.profile_dependencies, {"curl": "dev", "git": "dev"})
        self.assertIn("tagged 2 package(s)", self.stdout)

    def test_add_from_file_failure_keeps_rc(self):
        f = self.td / "specs.txt"
        f.write_text("curl\ngit\n", encoding="utf-8")
        self._manifest()
        with mock.patch.object(commands, "execute_install", side_effect=[3, 0]):
            rc = commands.cmd_add(self._add_args(from_file=str(f), usual=True))
        self.assertEqual(rc, 3)
        m = NoviumManifest.load(self.td)
        self.assertEqual(m.profile_dependencies, {"git": "usual"})

    def test_add_single_profiles_and_failure(self):
        self._manifest()
        with (
            mock.patch.object(commands, "execute_install", return_value=5),
            mock.patch.object(commands, "parse_package_spec",
                              return_value=("curl", "", "")),
        ):
            rc = commands.cmd_add(self._add_args(usual=True))
        self.assertEqual(rc, 5)
        self.assertNotIn("curl", NoviumManifest.load(self.td).profile_dependencies)
        with (
            mock.patch.object(commands, "execute_install", return_value=0),
            mock.patch.object(commands, "parse_package_spec",
                              return_value=("curl", "", "")),
        ):
            rc = commands.cmd_add(self._add_args(dev=True))
        self.assertEqual(rc, 0)
        m = NoviumManifest.load(self.td)
        self.assertEqual(m.profile_dependencies["curl"], "dev")

    def _remove_args(self, **kw):
        base = {"package": "curl", "registry": "", "background": False, "dry_run": False,
                    "json": False, "offline": False, "yes": False, "interactive": False,
                    "missing_only": False, "to": "", "target": "", "reinstall": False,
                    "no_source": False, "jobs": 8, "frozen": False,
                    "require_signature": False, "publisher_key": ""}
        base.update(kw)
        return self._ns(**base)

    def test_remove_background(self):
        self._manifest()
        with mock.patch("nupm.jobs.create_job", return_value="job-1") as cj:
            rc = commands.cmd_remove(self._remove_args(background=True, dry_run=True))
        self.assertEqual(rc, 0)
        cj.assert_called_once()
        self.assertIn("Background job queued: job-1", self.stdout)

    def test_remove_all_dependency_domains_and_dry_run(self):
        self._manifest()
        m = NoviumManifest.load(self.td)
        m.dependencies["curl"] = {"version": "1"}
        m.python_dependencies["curl"] = {"version": "1"}
        m.crate_dependencies["curl"] = {"version": "1"}
        m.c_dependencies = [{"name": "curl"}]
        m.model_dependencies = [{"name": "curl"}]
        m.dataset_dependencies = [{"name": "curl"}]
        m.skill_dependencies = [{"name": "curl"}]
        m.hardware_profiles = [{"name": "curl"}]
        m.profile_dependencies["curl"] = "dev"
        m.save(self.td)
        with mock.patch.object(commands, "execute_install", return_value=0):
            rc = commands.cmd_remove(self._remove_args(dry_run=True))
        self.assertEqual(rc, 0)
        self.assertIn("[dry-run] would remove dependency 'curl'.", self.stdout)
        fresh = NoviumManifest.load(self.td)
        self.assertIn("curl", fresh.dependencies)  # dry-run does not save
        with mock.patch.object(commands, "execute_install", return_value=0):
            rc = commands.cmd_remove(self._remove_args(dry_run=False))
        self.assertEqual(rc, 0)
        fresh = NoviumManifest.load(self.td)
        self.assertNotIn("curl", fresh.dependencies)
        self.assertEqual(fresh.c_dependencies, [])
        self.assertNotIn("curl", fresh.profile_dependencies)
        self.assertIn("Removed dependency 'curl'.", self.stdout)


class TestUninstallReinstall(_Base):
    def test_uninstall_no_lockfile(self):
        rc = self._call(commands.cmd_uninstall, package="curl", kind="lang")
        self.assertEqual(rc, 1)
        self.assertIn("No lockfile found", self.stderr)

    def test_uninstall_not_found_plain_fallback(self):
        self._lock(packages={"lang:curl": {"name": "curl", "version": "1.0.0",
                                            "kind": "lang", "checksum": "x"}})
        rc = self._call(commands.cmd_uninstall, package="curl", kind="python")
        self.assertEqual(rc, 0)
        self.assertIn("removed from lockfile", self.stdout)
        self.assertEqual(Lockfile.load(self.td).packages, {})

    def test_uninstall_not_found_at_all(self):
        self._lock(packages={"lang:git": {"name": "git", "version": "1.0.0",
                                          "kind": "lang", "checksum": "x"}})
        rc = self._call(commands.cmd_uninstall, package="curl", kind="lang")
        self.assertEqual(rc, 1)
        self.assertIn("not found in lockfile", self.stderr)

    def test_uninstall_removes_store_dir(self):
        self._lock(packages={"lang:curl": {"name": "curl", "version": "1.0.0",
                                            "kind": "lang", "checksum": "x"}})
        fake_cache = mock.Mock()
        pkg_dir = self.td / "store" / "curl"
        pkg_dir.mkdir(parents=True)
        fake_cache.package_path.return_value = pkg_dir
        with mock.patch.object(commands, "PackageCache", return_value=fake_cache):
            rc = self._call(commands.cmd_uninstall, package="curl", kind="lang")
        self.assertEqual(rc, 0)
        self.assertIn("Uninstalled [lang] curl@1.0.0.", self.stdout)
        self.assertFalse(pkg_dir.exists())

    def test_reinstall_no_lockfile(self):
        rc = self._call(commands.cmd_reinstall, path=str(self.td), registry="",
                        dry_run=False, json=False)
        self.assertEqual(rc, 1)
        self.assertIn("No lockfile found", self.stderr)

    def test_reinstall_evicts_and_installs(self):
        self._lock(packages={"lang:curl": {"name": "curl", "version": "1.0.0",
                                            "kind": "lang", "checksum": "x"}})
        fake_cache = mock.Mock()
        pkg_dir = self.td / "cache" / "curl"
        pkg_dir.mkdir(parents=True)
        fake_cache.package_path.return_value = pkg_dir
        with (
            mock.patch.object(commands, "PackageCache", return_value=fake_cache),
            mock.patch.object(commands, "execute_install", return_value=0) as ei,
        ):
            rc = self._call(commands.cmd_reinstall, path=str(self.td),
                            registry="", dry_run=False, json=False)
        self.assertEqual(rc, 0)
        self.assertFalse(pkg_dir.exists())
        self.assertTrue(ei.call_args.kwargs["reinstall"])

    def test_reinstall_evict_exception_ignored(self):
        self._lock(packages={"lang:curl": {"name": "curl", "version": "1.0.0",
                                            "kind": "lang", "checksum": "x"}})
        fake_cache = mock.Mock()
        fake_cache.package_path.side_effect = RuntimeError("bad path")
        with (
            mock.patch.object(commands, "PackageCache", return_value=fake_cache),
            mock.patch.object(commands, "execute_install", return_value=0),
        ):
            rc = self._call(commands.cmd_reinstall, path=str(self.td), registry="")
        self.assertEqual(rc, 0)


class TestRepair(_Base):
    def _repair_args(self, **kw):
        base = {"path": str(self.td), "registry": "", "yes": False, "no_verify": False,
                    "check": False, "dry_run": False, "json": False, "no_source": False,
                    "jobs": 8, "frozen": False, "offline": False, "yes_": None}
        base.pop("yes_")
        base.update(kw)
        return self._ns(**base)

    @staticmethod
    def _entry(name="curl", version="1.0.0", kind="lang", checksum="chk"):
        return LockEntry(name=name, version=SemVer.parse(version), kind=kind,
                         source="", checksum=checksum, dependencies={}, options={})

    def test_repair_no_lockfile(self):
        rc = commands.cmd_repair(self._repair_args())
        self.assertEqual(rc, 1)
        self.assertIn("No lockfile found", self.stderr)

    def test_repair_all_intact(self):
        self._lock(packages={"lang:curl": self._entry().to_dict()})
        pkg = self.td / "installed" / "curl"
        pkg.mkdir(parents=True)
        fake_cache = mock.Mock()
        fake_cache.package_path.return_value = pkg
        with mock.patch.object(commands, "PackageCache", return_value=fake_cache):
            rc = commands.cmd_repair(self._repair_args(check=True))
        self.assertEqual(rc, 0)
        self.assertIn("intact", self.stdout)

    def test_repair_missing_check_only(self):
        self._lock(packages={"lang:curl": self._entry().to_dict()})
        fake_cache = mock.Mock()
        fake_cache.package_path.return_value = self.td / "missing-dir"
        with mock.patch.object(commands, "PackageCache", return_value=fake_cache):
            rc = commands.cmd_repair(self._repair_args(check=True))
        self.assertEqual(rc, 1)
        self.assertIn("[missing] lang:curl", self.stdout)

    def test_repair_corrupt_checksum_detected(self):
        e = self._entry(checksum="expected")
        self._lock(packages={"lang:curl": e.to_dict()})
        pkg = self.td / "installed" / "curl"
        pkg.mkdir(parents=True)
        (pkg / ".novium-package.json").write_text(
            json.dumps({"checksum": "expected"}), encoding="utf-8")
        fake_cache = mock.Mock()
        fake_cache.package_path.return_value = pkg
        with (
            mock.patch.object(commands, "PackageCache", return_value=fake_cache),
            mock.patch("nupm.cas.hash_tree", return_value="different"),
        ):
            rc = commands.cmd_repair(self._repair_args(check=True))
        self.assertEqual(rc, 1)
        self.assertIn("[corrupt] lang:curl", self.stdout)

    def test_repair_hash_exception_treated_intact(self):
        e = self._entry(checksum="expected")
        self._lock(packages={"lang:curl": e.to_dict()})
        pkg = self.td / "installed" / "curl"
        pkg.mkdir(parents=True)
        (pkg / ".novium-package.json").write_text(
            json.dumps({"checksum": "expected"}), encoding="utf-8")
        fake_cache = mock.Mock()
        fake_cache.package_path.return_value = pkg
        with (
            mock.patch.object(commands, "PackageCache", return_value=fake_cache),
            mock.patch("nupm.cas.hash_tree", side_effect=OSError("nope")),
        ):
            rc = commands.cmd_repair(self._repair_args(check=True))
        self.assertEqual(rc, 0)

    def test_repair_bad_meta_and_skipped_verify(self):
        e = self._entry(checksum="expected")
        self._lock(packages={"lang:curl": e.to_dict()})
        pkg = self.td / "installed" / "curl"
        pkg.mkdir(parents=True)
        (pkg / ".novium-package.json").write_text("{broken", encoding="utf-8")
        fake_cache = mock.Mock()
        fake_cache.package_path.return_value = pkg
        with mock.patch.object(commands, "PackageCache", return_value=fake_cache):
            rc = commands.cmd_repair(self._repair_args(check=True))
            self.assertEqual(rc, 0)  # unreadable meta => recorded '' => intact
            rc = commands.cmd_repair(self._repair_args(check=True, no_verify=True))
        self.assertEqual(rc, 0)

    def test_repair_non_interactive_and_abort(self):
        self._lock(packages={"lang:curl": self._entry().to_dict()})
        fake_cache = mock.Mock()
        fake_cache.package_path.return_value = self.td / "missing-dir"
        with (
            mock.patch.object(commands, "PackageCache", return_value=fake_cache),
            mock.patch.object(commands.sys.stdin, "isatty", return_value=False),
        ):
            rc = commands.cmd_repair(self._repair_args())
        self.assertEqual(rc, 1)
        self.assertIn("pass --yes", self.stderr)
        with (
            mock.patch.object(commands, "PackageCache", return_value=fake_cache),
            mock.patch.object(commands.sys.stdin, "isatty", return_value=True),
            mock.patch("builtins.input", return_value="n"),
        ):
            rc = commands.cmd_repair(self._repair_args())
        self.assertEqual(rc, 0)
        self.assertIn("aborted", self.stdout)

    def test_repair_applies_and_materialize_warning(self):
        self._lock(packages={"lang:curl": self._entry().to_dict(),
                             "lang:git": self._entry(name="git").to_dict()})
        fake_cache = mock.Mock()
        fake_cache.package_path.return_value = self.td / "missing-dir"
        with (
            mock.patch.object(commands, "PackageCache", return_value=fake_cache),
            mock.patch.object(commands, "execute_install", return_value=0) as ei,
            mock.patch.object(commands, "_materialize_environment",
                              side_effect=OSError("no env")),
        ):
            rc = commands.cmd_repair(self._repair_args(yes=True))
        self.assertEqual(rc, 0)
        self.assertEqual(ei.call_count, 2)
        self.assertIn("repaired 2 package(s)", self.stdout)
        self.assertIn("could not materialize", self.stderr)

    def test_repair_install_failure_aborts(self):
        self._lock(packages={"lang:curl": self._entry().to_dict()})
        fake_cache = mock.Mock()
        fake_cache.package_path.return_value = self.td / "missing-dir"
        with (
            mock.patch.object(commands, "PackageCache", return_value=fake_cache),
            mock.patch.object(commands, "execute_install", return_value=9),
        ):
            rc = commands.cmd_repair(self._repair_args(yes=True))
        self.assertEqual(rc, 9)
        self.assertIn("failed to repair", self.stderr)


class TestProfile(_Base):
    def test_profile_list_empty(self):
        with mock.patch.object(commands, "profile_names", return_value=[]):
            rc = self._call(commands.cmd_profile, action="list", platform="")
        self.assertEqual(rc, 0)
        self.assertIn("No profiles available.", self.stdout)

    def test_profile_list_with_skipped(self):
        pkg = mock.Mock()
        with (
            mock.patch.object(commands, "profile_names", return_value=["dev", "custom"]),
            mock.patch.object(commands, "get_profile", return_value=[pkg, pkg, pkg]),
            mock.patch.object(commands, "filter_for_platform", return_value=[pkg]),
            mock.patch.object(commands, "get_host_platform", return_value="linux"),
        ):
            rc = self._call(commands.cmd_profile, action="list", platform=None)
        self.assertEqual(rc, 0)
        self.assertIn("(built-in)", self.stdout)
        self.assertIn("(custom)", self.stdout)
        self.assertIn("2 skipped on linux", self.stdout)

    def test_profile_show_missing_name_not_found_and_ok(self):
        rc = self._call(commands.cmd_profile, action="show", name="", platform="")
        self.assertEqual(rc, 2)
        with (
            mock.patch.object(commands, "get_profile", return_value=[]),
            mock.patch.object(commands, "profile_names", return_value=["dev"]),
        ):
            self._reset()
            rc = self._call(commands.cmd_profile, action="show", name="nope", platform="")
        self.assertEqual(rc, 1)
        self.assertIn("Available profiles: dev", self.stderr)
        with (
            mock.patch.object(commands, "get_profile", return_value=[mock.Mock()]),
            mock.patch.object(commands, "format_profile_table", return_value="TABLE"),
        ):
            self._reset()
            rc = self._call(commands.cmd_profile, action="show", name="dev", platform="")
        self.assertEqual(rc, 0)
        self.assertIn("Profile: dev (built-in)", self.stdout)
        self.assertIn("TABLE", self.stdout)

    def test_profile_remove_validation_and_builtin(self):
        rc = self._call(commands.cmd_profile, action="remove", name="")
        self.assertEqual(rc, 2)
        rc = self._call(commands.cmd_profile, action="remove", name="dev")
        self.assertEqual(rc, 1)
        self.assertIn("cannot remove built-in", self.stderr)

    def test_profile_remove_not_found(self):
        self._manifest()
        gp = self.td / "global-profiles.json"
        with (
            mock.patch("nupm.profiles.GLOBAL_PROFILES_FILE", gp),
            mock.patch.object(commands, "profile_names", return_value=[]),
        ):
            rc = self._call(commands.cmd_profile, action="remove", name="custom")
        self.assertEqual(rc, 1)
        self.assertIn("not found", self.stderr)

    def test_profile_remove_from_manifest_and_global(self):
        self._manifest(profiles={"custom": ["curl"]})
        gp = self.td / "global-profiles.json"
        gp.write_text(json.dumps({"glob": ["git"], "custom": ["x"]}), encoding="utf-8")
        with mock.patch("nupm.profiles.GLOBAL_PROFILES_FILE", gp):
            rc = self._call(commands.cmd_profile, action="remove", name="custom")
        self.assertEqual(rc, 0)
        self.assertNotIn("custom", NoviumManifest.load(self.td).profiles)
        self.assertNotIn("custom", json.loads(gp.read_text(encoding="utf-8")))
        self.assertIn("removed custom profile 'custom' from novium.json", self.stdout)
        self.assertIn("global profiles file", self.stdout)
        # Global-only removal.
        with mock.patch("nupm.profiles.GLOBAL_PROFILES_FILE", gp):
            rc = self._call(commands.cmd_profile, action="remove", name="glob")
        self.assertEqual(rc, 0)

    def test_profile_remove_exception_suppressed(self):
        with (
            mock.patch.object(commands, "NoviumManifest", side_effect=OSError("bad")),
            mock.patch("nupm.profiles.GLOBAL_PROFILES_FILE",
                       self.td / "no-global.json"),
        ):
            rc = self._call(commands.cmd_profile, action="remove", name="custom")
        self.assertEqual(rc, 1)

    def test_profile_unknown_action(self):
        rc = self._call(commands.cmd_profile, action="bogus")
        self.assertEqual(rc, 2)


class TestBundle(_Base):
    def _args(self, **kw):
        base = {"path": str(self.td), "action": "list", "name": "b", "specs": [],
                    "force": False, "yes": False, "registry": "", "dry_run": False,
                    "json": False, "offline": False}
        base.update(kw)
        return self._ns(**base)

    def test_bundle_create_no_specs(self):
        rc = commands.cmd_bundle(self._args(action="create"))
        self.assertEqual(rc, 2)
        self.assertIn("at least one package spec", self.stderr)

    def test_bundle_create_existing_and_force(self):
        base = self.td / ".novium" / "bundles"
        base.mkdir(parents=True)
        (base / "b.json").write_text(
            json.dumps({"name": "b", "packages": ["old"]}), encoding="utf-8")
        rc = commands.cmd_bundle(self._args(action="create", specs=["curl"]))
        self.assertEqual(rc, 1)
        self.assertIn("already exists", self.stderr)
        rc = commands.cmd_bundle(self._args(action="create", specs=["curl", "git"],
                                            force=True))
        self.assertEqual(rc, 0)
        data = json.loads((base / "b.json").read_text(encoding="utf-8"))
        self.assertEqual(data["packages"], ["curl", "git"])
        self.assertIn("created 'b'", self.stdout)

    def test_bundle_list_no_dir_empty_and_unreadable(self):
        rc = commands.cmd_bundle(self._args(action="list"))
        self.assertEqual(rc, 0)
        self.assertIn("No bundles found.", self.stdout)
        bdir = self.td / ".novium" / "bundles"
        bdir.mkdir(parents=True)
        self._reset()
        rc = commands.cmd_bundle(self._args(action="list"))
        self.assertEqual(rc, 0)
        (bdir / "bad.json").write_text("{oops", encoding="utf-8")
        (bdir / "many.json").write_text(
            json.dumps({"packages": [f"p{i}" for i in range(8)]}), encoding="utf-8")
        self._reset()
        rc = commands.cmd_bundle(self._args(action="list"))
        self.assertEqual(rc, 0)
        self.assertIn("(unreadable)", self.stdout)
        self.assertIn("and 3 more", self.stdout)

    def test_bundle_install_missing_empty_and_results(self):
        rc = commands.cmd_bundle(self._args(action="install"))
        self.assertEqual(rc, 1)
        self.assertIn("not found", self.stderr)
        commands._save_bundle(self.td, "b", {"name": "b", "packages": []})
        self._reset()
        rc = commands.cmd_bundle(self._args(action="install"))
        self.assertEqual(rc, 0)
        self.assertIn("is empty", self.stdout)
        commands._save_bundle(self.td, "b", {"name": "b", "packages": ["curl", "git"]})
        self._reset()
        with mock.patch.object(commands, "execute_install", side_effect=[0, 4]):
            rc = commands.cmd_bundle(self._args(action="install"))
        self.assertEqual(rc, 4)
        self.assertIn("completed with errors", self.stderr)
        with mock.patch.object(commands, "execute_install", return_value=0):
            self._reset()
            rc = commands.cmd_bundle(self._args(action="install"))
        self.assertEqual(rc, 0)
        self.assertIn("installed successfully", self.stdout)

    def test_bundle_remove_missing_noninteractive_abort_and_ok(self):
        rc = commands.cmd_bundle(self._args(action="remove"))
        self.assertEqual(rc, 1)
        self.assertIn("not found", self.stderr)
        commands._save_bundle(self.td, "b", {"name": "b", "packages": ["curl"]})
        with mock.patch.object(commands.sys.stdin, "isatty", return_value=False):
            self._reset()
            rc = commands.cmd_bundle(self._args(action="remove"))
        self.assertEqual(rc, 1)
        self.assertIn("pass --yes", self.stderr)
        with (
            mock.patch.object(commands.sys.stdin, "isatty", return_value=True),
            mock.patch("builtins.input", return_value="no"),
        ):
            self._reset()
            rc = commands.cmd_bundle(self._args(action="remove"))
        self.assertEqual(rc, 1)
        self.assertIn("aborted", self.stdout)
        self._reset()
        rc = commands.cmd_bundle(self._args(action="remove", yes=True))
        self.assertEqual(rc, 0)
        self.assertIn("removed 'b'", self.stdout)
        self.assertIsNone(commands._load_bundle(self.td, "b"))

    def test_bundle_unknown_action(self):
        rc = commands.cmd_bundle(self._args(action="bogus"))
        self.assertEqual(rc, 2)

    def test_bundle_load_bad_json(self):
        bdir = self.td / ".novium" / "bundles"
        bdir.mkdir(parents=True)
        (bdir / "b.json").write_text("{oops", encoding="utf-8")
        self.assertIsNone(commands._load_bundle(self.td, "b"))


class TestFixRollback(_Base):
    def test_fix_healthy(self):
        self._manifest()
        self._lock(packages={"lang:curl": {"name": "curl", "version": "1.0.0",
                                            "kind": "lang", "checksum": "x"}},
                   manifestFingerprint="fp")
        envdir = self.td / ".novium" / "env"
        envdir.mkdir(parents=True)
        (envdir / "env.json").write_text("{}", encoding="utf-8")
        mgr = mock.Mock()
        mgr.env_dir = envdir
        with (
            mock.patch.object(commands, "EnvironmentManager", return_value=mgr),
            mock.patch("nupm.smart.manifest_fingerprint", return_value="fp"),
        ):
            rc = self._call(commands.cmd_fix, path=str(self.td), yes=False)
        self.assertEqual(rc, 0)
        self.assertIn("no issues found", self.stdout)

    def test_fix_finds_issues_noninteractive(self):
        self._manifest()
        self._lock(packages={"lang:curl": {"name": "curl", "version": "1.0.0",
                                            "kind": "lang", "checksum": "x"}},
                   manifestFingerprint="stale")
        res_cache = self.td / ".novium" / "resolution-cache"
        res_cache.mkdir(parents=True)
        (res_cache / "junk").write_text("x", encoding="utf-8")
        mgr = mock.Mock()
        mgr.env_dir = self.td / "no-env"
        with (
            mock.patch.object(commands, "EnvironmentManager", return_value=mgr),
            mock.patch("nupm.smart.manifest_fingerprint", return_value="fp"),
            mock.patch.object(commands.sys.stdin, "isatty", return_value=False),
        ):
            rc = self._call(commands.cmd_fix, path=str(self.td), yes=False)
        self.assertEqual(rc, 1)
        for issue in ("lockfile out of date", "missing environment", "stale resolution"):
            self.assertIn(issue, self.stdout)

    def test_fix_applies_all(self):
        self._manifest()
        self._lock(manifestFingerprint="stale")
        res_cache = self.td / ".novium" / "resolution-cache"
        res_cache.mkdir(parents=True)
        (res_cache / "junk").write_text("x", encoding="utf-8")
        mgr = mock.Mock()
        mgr.env_dir = self.td / "no-env"
        with (
            mock.patch.object(commands, "EnvironmentManager", return_value=mgr),
            mock.patch.object(commands, "execute_install", return_value=0),
            mock.patch.object(commands, "_materialize_environment") as mat,
        ):
            rc = self._call(commands.cmd_fix, path=str(self.td), yes=True,
                            registry="")
        self.assertEqual(rc, 0)
        mat.assert_called_once()
        self.assertIn("applied 3/3", self.stdout)
        self.assertFalse(res_cache.exists())

    def test_fix_apply_failures(self):
        self._manifest()
        self._lock(manifestFingerprint="stale")
        mgr = mock.Mock()
        mgr.env_dir = self.td / "no-env"
        with (
            mock.patch.object(commands, "EnvironmentManager", return_value=mgr),
            mock.patch.object(commands, "execute_install", return_value=6),
            mock.patch.object(commands, "_materialize_environment",
                              side_effect=OSError("env fail")),
        ):
            rc = self._call(commands.cmd_fix, path=str(self.td), yes=True,
                            registry="")
        self.assertEqual(rc, 1)
        self.assertIn("lockfile refresh failed", self.stderr)
        self.assertIn("environment creation failed", self.stderr)

    def test_fix_profile_missing_from_lockfile(self):
        self._manifest(profile_dependencies={"curl": "dev"})
        self._lock(packages={"lang:git": {"name": "git", "version": "1.0.0",
                                            "kind": "lang", "checksum": "x"}},
                   manifestFingerprint="fp")
        envdir = self.td / ".novium" / "env"
        envdir.mkdir(parents=True)
        (envdir / "env.json").write_text("{}", encoding="utf-8")
        mgr = mock.Mock()
        mgr.env_dir = envdir
        with (
            mock.patch.object(commands, "EnvironmentManager", return_value=mgr),
            mock.patch("nupm.smart.manifest_fingerprint", return_value="fp"),
            mock.patch.object(commands.sys.stdin, "isatty", return_value=False),
        ):
            rc = self._call(commands.cmd_fix, path=str(self.td), yes=False)
        self.assertEqual(rc, 1)
        self.assertIn("profile package 'curl' (dev) missing from lockfile", self.stdout)

    def test_rollback_no_snapshot(self):
        rc = self._call(commands.cmd_rollback, path=str(self.td), registry="")
        self.assertEqual(rc, 1)
        self.assertIn("no previous snapshot", self.stderr)

    def test_rollback_noninteractive_and_abort(self):
        snap = self.td / ".novium" / "lockfile.prev.json"
        snap.parent.mkdir(parents=True)
        snap.write_text("{}", encoding="utf-8")
        with mock.patch.object(commands.sys.stdin, "isatty", return_value=False):
            rc = self._call(commands.cmd_rollback, path=str(self.td), registry="")
        self.assertEqual(rc, 1)
        self.assertIn("pass --yes", self.stderr)
        with (
            mock.patch.object(commands.sys.stdin, "isatty", return_value=True),
            mock.patch("builtins.input", return_value="n"),
        ):
            rc = self._call(commands.cmd_rollback, path=str(self.td), registry="")
        self.assertEqual(rc, 1)
        self.assertIn("aborted", self.stdout)

    def test_rollback_restores_files_and_reinstall(self):
        snap = self.td / ".novium" / "lockfile.prev.json"
        man_snap = self.td / ".novium" / "manifest.prev.json"
        snap.parent.mkdir(parents=True)
        snap.write_text('{"lockfileVersion": 2}', encoding="utf-8")
        man_snap.write_text('{"name": "restored"}', encoding="utf-8")
        with mock.patch.object(commands, "execute_install", return_value=0):
            rc = self._call(commands.cmd_rollback, path=str(self.td), registry="", yes=True)
        self.assertEqual(rc, 0)
        self.assertIn("restored novium.json", self.stdout)
        self.assertIn("reinstalled to match", self.stdout)
        self.assertEqual(json.loads((self.td / "novium.json").read_text())["name"],
                         "restored")

    def test_rollback_reinstall_failure(self):
        snap = self.td / ".novium" / "lockfile.prev.json"
        snap.parent.mkdir(parents=True)
        snap.write_text("{}", encoding="utf-8")
        with mock.patch.object(commands, "execute_install", return_value=8):
            rc = self._call(commands.cmd_rollback, path=str(self.td), registry="", yes=True)
        self.assertEqual(rc, 8)
        self.assertIn("reinstall failed", self.stderr)


class TestInstall(_Base):
    def _args(self, **kw):
        base = {"package": "", "registry": "", "from_file": "", "dry_run": False,
                    "json": False, "offline": False, "yes": False, "interactive": False,
                    "missing_only": False, "to": "", "target": "", "reinstall": False,
                    "no_source": False, "jobs": 8, "frozen": False,
                    "require_signature": False, "publisher_key": "", "dev": False,
                    "usual": False, "no_dev": False, "no_usual": False, "pin": False,
                    "platform": "", "background": False, "editable": False}
        base.update(kw)
        return self._ns(**base)

    def test_install_spec_toolchain(self):
        with (
            mock.patch("nupm.family.toolchain_install_spec",
                       return_value=("rust", "1.70", "local", "runtime")),
            mock.patch.object(commands, "cmd_runtime", return_value=0) as rt,
        ):
            rc = commands.cmd_install(self._args(package="rust@1.70"))
        self.assertEqual(rc, 0)
        self.assertIn("installing runtime toolchain", self.stdout)
        self.assertEqual(rt.call_args.args[0].name, "rust")

    def test_install_spec_delegates_to_add(self):
        with (
            mock.patch("nupm.family.toolchain_install_spec", return_value=None),
            mock.patch.object(commands, "cmd_add", return_value=4) as add,
        ):
            rc = commands.cmd_install(self._args(package="curl@^8"))
        self.assertEqual(rc, 4)
        add.assert_called_once()

    def test_install_profile_conflicts(self):
        self._manifest()
        rc = commands.cmd_install(self._args(dev=True, usual=True))
        self.assertEqual(rc, 1)
        self.assertIn("--dev and --usual", self.stderr)
        rc = commands.cmd_install(self._args(no_dev=True, no_usual=True))
        self.assertEqual(rc, 1)
        self.assertIn("--no-dev and --no-usual", self.stderr)

    def test_install_no_dev_removes_profile_packages(self):
        self._manifest(dependencies={"curl": {"version": "1"}},
                       python_dependencies={"git": {"version": "1"}},
                       crate_dependencies={"z": {"version": "1"}},
                       profile_dependencies={"curl": "dev", "git": "dev",
                                             "z": "usual"})
        with mock.patch.object(commands, "execute_install", return_value=0):
            rc = commands.cmd_install(self._args(no_dev=True))
        self.assertEqual(rc, 0)
        m = NoviumManifest.load(self.td)
        self.assertNotIn("curl", m.profile_dependencies)
        self.assertNotIn("git", m.dependencies)
        self.assertIn("z", m.profile_dependencies)
        self.assertIn("removed 2 package(s) from 'dev' profile", self.stdout)

    def test_install_unknown_profile(self):
        self._manifest()
        with (
            mock.patch.object(commands, "get_profile", return_value=[]),
            mock.patch.object(commands, "profile_names", return_value=["dev"]),
        ):
            rc = commands.cmd_install(self._args(dev=True))
        self.assertEqual(rc, 1)
        self.assertIn("unknown profile 'dev'", self.stderr)

    def test_install_adds_profile_packages_with_platform_and_pin(self):
        self._manifest()
        pkg1 = mock.Mock(requirement="^3.11", kind="python",
                         source="src", pinned=True)
        pkg1.name = "p1"
        pkg2 = mock.Mock(requirement="*", kind="lang", source="", pinned=False)
        pkg2.name = "p2"
        with (
            mock.patch.object(commands, "get_profile", return_value=[pkg1, pkg2]),
            mock.patch.object(commands, "filter_for_platform", return_value=[pkg1]),
            mock.patch.object(commands, "_apply_dependency") as apply,
            mock.patch.object(commands, "execute_install", return_value=0),
        ):
            rc = commands.cmd_install(self._args(usual=True, pin=True,
                                                  platform="linux"))
        self.assertEqual(rc, 0)
        apply.assert_called_once()
        m = NoviumManifest.load(self.td)
        self.assertIn("p1", m.profile_dependencies)
        self.assertIn("1 skipped on this platform", self.stdout)

    def test_install_auto_adds_manifest_profiles(self):
        self._manifest(profiles={"custom": ["curl", "unknown"]})
        p = mock.Mock(name="curl", requirement="^8", kind="lang", source="")
        p.name = "curl"
        def fake_profile(name):
            return [p] if name == "custom" else []
        with (
            mock.patch.object(commands, "get_profile", side_effect=fake_profile),
            mock.patch.object(commands, "_apply_dependency"),
            mock.patch.object(commands, "execute_install", return_value=0),
        ):
            rc = commands.cmd_install(self._args())
        self.assertEqual(rc, 0)
        self.assertIn("auto-installed 1 package(s)", self.stdout)
        self.assertEqual(NoviumManifest.load(self.td).profile_dependencies["curl"],
                         "custom")

    def test_install_background(self):
        self._manifest()
        with mock.patch("nupm.jobs.create_job", return_value="bg-1") as cj:
            rc = commands.cmd_install(self._args(background=True, dry_run=True,
                                                 json=True, frozen=True,
                                                 offline=True, require_signature=True,
                                                 publisher_key="KEY"))
        self.assertEqual(rc, 0)
        payload = cj.call_args.args[1]
        self.assertTrue(payload["frozen"])
        self.assertEqual(payload["publisher_key"], "KEY")
        self.assertIn("Background job queued: bg-1", self.stdout)

    def test_install_from_file_missing_empty_and_results(self):
        self._manifest()
        rc = commands.cmd_install(self._args(from_file=str(self.td / "nope")))
        self.assertEqual(rc, 1)
        self.assertIn("cannot read", self.stderr)
        f = self.td / "specs.txt"
        f.write_text("# comment\n", encoding="utf-8")
        rc = commands.cmd_install(self._args(from_file=str(f)))
        self.assertEqual(rc, 1)
        self.assertIn("no package specs", self.stderr)
        f.write_text("curl\ngit\n", encoding="utf-8")
        with mock.patch.object(commands, "execute_install", side_effect=[0, 7]):
            rc = commands.cmd_install(self._args(from_file=str(f)))
        self.assertEqual(rc, 7)

    def test_install_normal(self):
        self._manifest()
        with mock.patch.object(commands, "execute_install", return_value=0) as ei:
            rc = commands.cmd_install(self._args(dry_run=True, json=True))
        self.assertEqual(rc, 0)
        self.assertTrue(ei.call_args.kwargs["dry_run"])


class TestSearchList(_Base):
    def _args(self, **kw):
        base = {"query": "", "kind": "", "registry": "", "json": False}
        base.update(kw)
        return self._ns(**base)

    def test_search_signature_error(self):
        from nupm.registry import RegistrySignatureError
        with mock.patch.object(commands, "_load_registry_index",
                               side_effect=RegistrySignatureError("bad sig")):
            rc = commands.cmd_search(self._args(query="curl"))
        self.assertEqual(rc, 1)
        self.assertIn("bad sig", self.stderr)

    @staticmethod
    def _index():
        return {
            "curl": {
                "1.0.0": {"name": "curl", "kind": "lang",
                          "description": "URL tool", "tags": ["http", "cli"]},
                "2.0.0": {"name": "curl", "description": "URL tool v2"},
                "bad": "not-a-dict",
            },
            "lang:curl": {"9.0.0": {"kind": "lang"}},  # skipped duplicate
            "weird": "not-a-dict",
            "git": {"1.0.0": {"kind": "python", "description": "python git"}},
        }

    def test_search_json_and_filters(self):
        with mock.patch.object(commands, "_load_registry_index",
                               return_value=self._index()):
            rc = commands.cmd_search(self._args(json=True))
            self.assertEqual(rc, 0)
            data = json.loads(self.stdout)
            names = {(r["name"], r["kind"]) for r in data["results"]}
            self.assertEqual(names, {("curl", "lang"), ("git", "python")})
            self.assertEqual(data["query"], "")
            self._reset()
            rc = commands.cmd_search(self._args(query="python"))
            self.assertEqual(rc, 0)
            self.assertIn("git [python]", self.stdout)
            self._reset()
            rc = commands.cmd_search(self._args(kind="lang"))
            self.assertEqual(rc, 0)
            self.assertNotIn("git [python]", self.stdout)
            self._reset()
            rc = commands.cmd_search(self._args(query="nothing-matches"))
        self.assertEqual(rc, 0)
        self.assertIn("No packages matched", self.stdout)

    def test_search_description_and_version_list(self):
        idx = {"curl": {f"1.{i}.0": {"name": "curl", "description": "desc"}
                        for i in range(10)}}
        with mock.patch.object(commands, "_load_registry_index", return_value=idx):
            rc = commands.cmd_search(self._args(query="curl"))
        self.assertEqual(rc, 0)
        self.assertIn("desc", self.stdout)
        self.assertIn("latest 1.9.0", self.stdout)
        self.assertIn("…", self.stdout)

    def test_list_no_lock_and_filters(self):
        rc = self._call(commands.cmd_list, kind="", profile="", json=False)
        self.assertEqual(rc, 0)
        self.assertIn("No packages locked", self.stdout)
        self._lock(packages={
            "lang:curl": {"name": "curl", "version": "1.0.0", "kind": "lang",
                          "checksum": "x", "source": "http://x"},
            "python:git": {"name": "git", "version": "2.0.0", "kind": "python",
                           "checksum": "y", "source": ""},
        })
        # Profile dependencies are keyed by plain package name.
        self._manifest(profile_dependencies={"curl": "dev"})
        self._reset()
        rc = self._call(commands.cmd_list, kind="python", profile="", json=False)
        self.assertEqual(rc, 0)
        self.assertIn("[python] python:git v2.0.0", self.stdout)
        self.assertNotIn("[lang] curl", self.stdout)
        self._reset()
        rc = self._call(commands.cmd_list, kind="", profile="dev", json=True)
        self.assertEqual(rc, 0)
        data = json.loads(self.stdout)
        self.assertEqual(data["count"], 1)
        # JSON reports the package's real name, not the kind-qualified lock key.
        self.assertEqual(data["packages"][0]["name"], "curl")
        self.assertEqual(data["packages"][0]["profile"], "dev")


class TestPackPublish(_Base):
    def test_pack(self):
        with mock.patch.object(commands.PackageRegistry, "pack",
                               return_value=(Path("pkg.nupkg"), {"sha256": "abc"})) as pk:
            rc = self._call(commands.cmd_pack, path=str(self.td), out="")
        self.assertEqual(rc, 0)
        self.assertIn("Successfully packaged", self.stdout)
        self.assertIn("abc", self.stdout)
        pk.assert_called_once()

    def test_publish_signing_unavailable(self):
        with mock.patch("nupm.signing.crypto_available", return_value=False):
            rc = self._call(commands.cmd_publish, path=str(self.td),
                            registry=str(self.td), key="k", publisher="me")
        self.assertEqual(rc, 2)
        self.assertIn("requires 'cryptography'", self.stderr)

    def test_publish_publisher_requires_key(self):
        with mock.patch("nupm.signing.crypto_available", return_value=True):
            rc = self._call(commands.cmd_publish, path=str(self.td),
                            registry=str(self.td), key="", publisher="me")
        self.assertEqual(rc, 2)
        self.assertIn("--publisher requires --key", self.stderr)

    def test_publish_signed_and_unsigned(self):
        key = self.td / "key.pem"
        key.write_text("PRIVATE", encoding="utf-8")
        with (
            mock.patch("nupm.signing.crypto_available", return_value=True),
            mock.patch.object(commands.PackageRegistry, "publish_local",
                              return_value={"name": "app", "version": "1.0.0"}),
        ):
            rc = self._call(commands.cmd_publish, path=str(self.td),
                            registry=str(self.td), key=str(key), publisher="me")
            self.assertEqual(rc, 0)
            self.assertIn("(signed)", self.stdout)
            self._reset()
            rc = self._call(commands.cmd_publish, path=str(self.td),
                            registry=str(self.td), key="", publisher="")
        self.assertEqual(rc, 0)
        self.assertNotIn("(signed)", self.stdout)


class TestVendorPrune(_Base):
    @staticmethod
    def _entry(name="curl", version="1.0.0", kind="lang"):
        return LockEntry(name=name, version=SemVer.parse(version), kind=kind,
                         source="", checksum="x", dependencies={}, options={})

    def _vendor_args(self, **kw):
        base = {"path": str(self.td), "out": "", "dry_run": False, "json": False}
        base.update(kw)
        return self._ns(**base)

    def test_vendor_no_lock(self):
        rc = commands.cmd_vendor(self._vendor_args())
        self.assertEqual(rc, 1)
        self.assertIn("No packages locked", self.stderr)

    def test_vendor_dry_run_json_missing(self):
        self._lock(packages={"lang:curl": self._entry().to_dict()})
        cache = mock.Mock()
        cache.get.return_value = None
        with (
            mock.patch.object(commands, "PackageCache", return_value=cache),
            mock.patch("nupm.cache.local_store_dir",
                       return_value=self.td / "absent"),
        ):
            rc = commands.cmd_vendor(self._vendor_args(dry_run=True, json=True))
        self.assertEqual(rc, 0)
        data = json.loads(self.stdout)
        self.assertEqual(data["vendored"][0]["status"], "missing")
        self.assertTrue(data["dryRun"])

    def test_vendor_dry_run_human_and_cache_source(self):
        self._lock(packages={"lang:curl": self._entry().to_dict()})
        src = self.td / "src" / "curl"
        src.mkdir(parents=True)
        cached = CachedPackage(name="curl", version=SemVer.parse("1.0.0"),
                               kind="lang", path=src, checksum="x", metadata={})
        cache = mock.Mock()
        cache.get.return_value = cached
        with mock.patch.object(commands, "PackageCache", return_value=cache):
            rc = commands.cmd_vendor(self._vendor_args(dry_run=True))
        self.assertEqual(rc, 0)
        self.assertIn("[would] lang:curl@1.0.0", self.stdout)

    def test_vendor_symlink_and_copy_json(self):
        self._lock(packages={"lang:curl": self._entry().to_dict()})
        src = self.td / "src" / "curl"
        src.mkdir(parents=True)
        (src / "file.txt").write_text("hi", encoding="utf-8")
        cached = CachedPackage(name="curl", version=SemVer.parse("1.0.0"),
                               kind="lang", path=src, checksum="x", metadata={})
        cache = mock.Mock()
        cache.get.return_value = cached
        with (
            mock.patch.object(commands, "PackageCache", return_value=cache),
            mock.patch("nupm.cache.local_store_dir", return_value=src),
            mock.patch.object(commands.os, "symlink", return_value=None),
        ):
            rc = commands.cmd_vendor(self._vendor_args(json=True))
            self.assertEqual(rc, 0)
            data = json.loads(self.stdout)
            self.assertEqual(data["vendored"][0]["method"], "symlink")
            self._reset()
            with mock.patch.object(commands.os, "symlink", side_effect=OSError("no")):
                rc = commands.cmd_vendor(self._vendor_args())
        self.assertEqual(rc, 0)
        self.assertIn("(copy)", self.stdout)
        self.assertTrue((self.td / "vendor" / "lang" / "curl" / "1.0.0" /
                         "file.txt").is_file())

    def test_prune_no_lock_json(self):
        self._manifest()
        rc = self._call(commands.cmd_prune, path=str(self.td), dry_run=False,
                        json=True)
        self.assertEqual(rc, 0)
        self.assertEqual(json.loads(self.stdout.split("No packages locked")[0])["pruned"],
                         [])
        self.assertIn("Nothing to prune", self.stdout)

    def _prepare_prune(self):
        self._manifest(dependencies={"curl": {"version": "1.0.0"}})
        self._lock(packages={
            "lang:curl": self._entry().to_dict(),
            "lang:stale": self._entry(name="stale").to_dict(),
        })

    def test_prune_dry_run_json_and_human(self):
        self._prepare_prune()
        cache = mock.Mock()
        cache.package_path.return_value = self.td / "cache" / "stale"
        with mock.patch.object(commands, "PackageCache", return_value=cache):
            rc = self._call(commands.cmd_prune, path=str(self.td), dry_run=True,
                            json=True)
            self.assertEqual(rc, 0)
            data = json.loads(self.stdout)
            self.assertTrue(data["dryRun"])
            self.assertEqual(len(data["pruned"]), 1)
            self.assertEqual(data["pruned"][0]["status"], "would-prune")
            self.assertEqual(data["kept"], 1)
            self._reset()
            rc = self._call(commands.cmd_prune, path=str(self.td), dry_run=True,
                            json=False)
        self.assertEqual(rc, 0)
        self.assertIn("[would] prune lang:stale@1.0.0", self.stdout)
        self.assertIn("would be removed", self.stdout)

    def test_prune_applies_and_json(self):
        self._prepare_prune()
        store = self.td / ".novium" / "packages" / "stale" / "1.0.0"
        cache_dir = self.td / "cache" / "stale" / "1.0.0"
        store.mkdir(parents=True)
        cache_dir.mkdir(parents=True)
        cache = mock.Mock()
        cache.package_path.return_value = cache_dir
        with (
            mock.patch.object(commands, "PackageCache", return_value=cache),
            mock.patch("nupm.cache.local_store_dir", return_value=store),
            mock.patch.object(commands, "_materialize_environment") as mat,
        ):
            rc = self._call(commands.cmd_prune, path=str(self.td), dry_run=False,
                            json=True)
            self.assertEqual(rc, 0)
            data = json.loads(self.stdout)
            self.assertFalse(data["dryRun"])
            self.assertEqual(data["pruned"][0]["status"], "pruned")
            mat.assert_called_once()
        self.assertFalse(store.exists())
        self.assertFalse(cache_dir.exists())
        self.assertNotIn("lang:stale", Lockfile.load(self.td).packages)

    def test_prune_human_output(self):
        self._prepare_prune()
        cache = mock.Mock()
        cache.package_path.return_value = self.td / "absent"
        with (
            mock.patch.object(commands, "PackageCache", return_value=cache),
            mock.patch("nupm.cache.local_store_dir",
                       return_value=self.td / "absent"),
            mock.patch.object(commands, "_materialize_environment",
                              side_effect=OSError("boom")),
        ):
            rc = self._call(commands.cmd_prune, path=str(self.td), dry_run=False,
                            json=False)
        self.assertEqual(rc, 0)
        self.assertIn("[ok] pruned lang:stale@1.0.0", self.stdout)
        self.assertIn("Pruned 1 package(s), 1 kept.", self.stdout)


class TestConfigExportImport(_Base):
    def test_config_list_and_get(self):
        defaults = {"registry": "https://r", "jobs": 8, "color": True}
        cfg = {"registry": "https://cfg", "jobs": 4, "color": False}
        (self.td / "nupm.conf").write_text("", encoding="utf-8")
        with (
            mock.patch("nupm.config.DEFAULTS", defaults),
            mock.patch("nupm.config.load_config", return_value=cfg),
            mock.patch("nupm.config._candidate_paths",
                       return_value=[self.td / "nupm.conf"]),
        ):
            rc = self._call(commands.cmd_config, action="list", json=True)
            self.assertEqual(rc, 0)
            self.assertEqual(json.loads(self.stdout)["jobs"], 4)
            self._reset()
            rc = self._call(commands.cmd_config, action="list", json=False)
            self.assertEqual(rc, 0)
            self.assertIn("NUPM configuration", self.stdout)
            self.assertIn("(exists)", self.stdout)
            self._reset()
            rc = self._call(commands.cmd_config, action="get", key="unknown",
                            json=False)
            self.assertEqual(rc, 2)
            self.assertIn("unknown key", self.stderr)
            self._reset()
            rc = self._call(commands.cmd_config, action="get", key="jobs")
            self.assertEqual(rc, 0)
            self.assertEqual(self.stdout.strip(), "4")

    def test_config_set_unknown_and_types(self):
        defaults = {"registry": "https://r", "jobs": 8, "color": True}
        with (
            mock.patch("nupm.config.DEFAULTS", defaults),
            mock.patch("nupm.config.load_config", return_value={}),
        ):
            rc = self._call(commands.cmd_config, action="set", key="nope",
                            value="x")
            self.assertEqual(rc, 2)
            conf = self.td / "nupm.conf"
            conf.write_text("# comment\njobs = 2\n", encoding="utf-8")
            rc = self._call(commands.cmd_config, action="set", key="color",
                            value="YES")
            self.assertEqual(rc, 0)
            rc = self._call(commands.cmd_config, action="set", key="jobs",
                            value="16")
            self.assertEqual(rc, 0)
            rc = self._call(commands.cmd_config, action="set", key="registry",
                            value="https://new")
        self.assertEqual(rc, 0)
        text = conf.read_text(encoding="utf-8")
        self.assertIn("color = true", text)
        self.assertIn("jobs = 16", text)
        self.assertIn('registry = "https://new"', text)
        self.assertEqual(text.count("jobs ="), 1)

    def test_config_set_false_bool_and_unknown_action(self):
        defaults = {"color": True}
        with (
            mock.patch("nupm.config.DEFAULTS", defaults),
            mock.patch("nupm.config.load_config", return_value={}),
        ):
            (self.td / "nupm.conf").write_text("", encoding="utf-8")
            rc = self._call(commands.cmd_config, action="set", key="color",
                            value="no")
            self.assertEqual(rc, 0)
            self.assertIn("color = false", (self.td / "nupm.conf").read_text())
            rc = self._call(commands.cmd_config, action="bogus")
        self.assertEqual(rc, 2)
        self.assertIn("unknown action", self.stderr)

    def test_export_no_lock(self):
        rc = self._call(commands.cmd_export, path=str(self.td), out="",
                        dry_run=False, json=False)
        self.assertEqual(rc, 1)
        self.assertIn("No packages locked", self.stderr)

    def _prepare_export(self):
        self._manifest()
        self._lock(packages={"lang:curl": {"name": "curl", "version": "1.0.0",
                                            "kind": "lang", "checksum": "x"}})
        d = self.td / ".novium" / "packages" / "curl"
        d.mkdir(parents=True)
        (d / "payload.txt").write_text("data", encoding="utf-8")

    def test_export_dry_run_and_actual(self):
        self._prepare_export()
        rc = self._call(commands.cmd_export, path=str(self.td), out="",
                        dry_run=True, json=True)
        self.assertEqual(rc, 0)
        data = json.loads(self.stdout)
        self.assertTrue(data["dryRun"])
        self.assertEqual(data["count"], 3)
        self._reset()
        out = self.td / "export.tar.gz"
        rc = self._call(commands.cmd_export, path=str(self.td), out=str(out),
                        dry_run=False, json=False)
        self.assertEqual(rc, 0)
        self.assertIn("[ok] novium.json", self.stdout)
        self.assertTrue(out.is_file())
        with tarfile.open(out, "r:gz") as tf:
            names = tf.getnames()
        self.assertIn("novium.json", names)
        self.assertIn(".novium/packages/curl/payload.txt", names)

    @staticmethod
    def _make_tar(path: Path, entries: dict[str, bytes], symlinks=()):
        with tarfile.open(path, "w:gz") as tf:
            for name, data in entries.items():
                info = tarfile.TarInfo(name)
                info.size = len(data)
                tf.addfile(info, io.BytesIO(data))
            for name, target in symlinks:
                info = tarfile.TarInfo(name)
                info.type = tarfile.SYMTYPE
                info.linkname = target
                tf.addfile(info)

    def test_import_validation_errors(self):
        rc = self._call(commands.cmd_import, path=str(self.td), file="",
                        json=False, dry_run=False)
        self.assertEqual(rc, 2)
        self.assertIn("archive path required", self.stderr)
        rc = self._call(commands.cmd_import, path=str(self.td),
                        file=str(self.td / "nope.tar.gz"), json=False,
                        dry_run=False)
        self.assertEqual(rc, 1)
        self.assertIn("archive not found", self.stderr)

    def test_import_unsafe_members(self):
        archive = self.td / "bad.tar.gz"
        for name in ("../evil", "a/../b", "/absolute/path", "C:/absolute"):
            self._make_tar(archive, {name: b"x"})
            rc = self._call(commands.cmd_import, path=str(self.td),
                            file=str(archive), json=False, dry_run=True)
            self.assertEqual(rc, 1)
            self.assertIn("rejecting unsafe archive member", self.stderr)
        self._make_tar(archive, {}, symlinks=[("link", "target")])
        self._reset()
        rc = self._call(commands.cmd_import, path=str(self.td),
                        file=str(archive), json=True, dry_run=True)
        self.assertEqual(rc, 1)
        self.assertEqual(self.stderr, "")

    def test_import_dry_run_and_actual(self):
        archive = self.td / "good.tar.gz"
        self._make_tar(archive, {"novium.json": b'{"name":"restored"}'})
        rc = self._call(commands.cmd_import, path=str(self.td),
                        file=str(archive), json=True, dry_run=True)
        self.assertEqual(rc, 0)
        data = json.loads(self.stdout)
        self.assertTrue(data["dryRun"])
        self.assertEqual(data["members"], ["novium.json"])
        self._reset()
        with mock.patch("nupm.install.execute_install", return_value=0) as ei:
            rc = self._call(commands.cmd_import, path=str(self.td),
                            file=str(archive), json=False, dry_run=False)
        self.assertEqual(rc, 0)
        ei.assert_called_once()
        self.assertIn("Imported 1 member(s)", self.stdout)
        self.assertEqual(json.loads((self.td / "novium.json").read_text())["name"],
                         "restored")


class TestCache(_Base):
    def _args(self, **kw):
        base = {"action": "list", "kind": None, "dry_run": False, "all": False,
                    "out": "", "file": "", "json": False}
        base.update(kw)
        return self._ns(**base)

    def _cache(self):
        cache = mock.Mock()
        cache.root = self.td / "cache"
        cache.content.objects_dir = self.td / "objects"
        return cache

    def test_cache_list_empty_and_populated(self):
        cache = self._cache()
        cache.list_packages.return_value = []
        with mock.patch.object(commands, "PackageCache", return_value=cache):
            rc = commands.cmd_cache(self._args())
        self.assertEqual(rc, 0)
        self.assertIn("(Cache is empty)", self.stdout)
        pkg = CachedPackage(name="curl", version=SemVer.parse("1.0.0"),
                            kind="lang", path=self.td / "curl", checksum="x",
                            metadata={})
        cache.list_packages.return_value = [pkg]
        with mock.patch.object(commands, "PackageCache", return_value=cache):
            self._reset()
            rc = commands.cmd_cache(self._args(kind="lang"))
        self.assertEqual(rc, 0)
        self.assertIn("- [lang] curl v1.0.0", self.stdout)

    def test_cache_objects_gc_and_clean(self):
        cache = self._cache()
        cache.content.stats.return_value = {"bytes": 1048576, "count": 2}
        cache.gc.return_value = {"dryRun": True, "removed": 3, "kept": 4,
                                 "bytes": 2097152, "tmp_removed": 1}
        cache.clean.return_value = 5
        with mock.patch.object(commands, "PackageCache", return_value=cache):
            rc = commands.cmd_cache(self._args(action="objects"))
            self.assertEqual(rc, 0)
            self.assertIn("2 object(s), 1.00 MiB", self.stdout)
            self._reset()
            rc = commands.cmd_cache(self._args(action="gc", dry_run=True))
            self.assertEqual(rc, 0)
            self.assertIn("would prune 3", self.stdout)
            self.assertIn("cleared 1 incomplete", self.stdout)
            self._reset()
            rc = commands.cmd_cache(self._args(action="clean", dry_run=True))
        self.assertEqual(rc, 0)
        self.assertIn("Would clean 5 item(s)", self.stdout)
        cache.clean.assert_called_with(dry_run=True, all=False)

    def test_cache_export_and_import(self):
        cache = self._cache()
        exported = self.td / "cache.tar.gz"
        exported.write_bytes(b"abc")
        cache.export_archive.return_value = exported
        cache.import_archive.return_value = {"packages": 2, "objects": 3}
        with (
            mock.patch.object(commands, "PackageCache", return_value=cache),
            mock.patch("nupm.platform_tag.host_platform", return_value="linux"),
        ):
            rc = commands.cmd_cache(self._args(action="export"))
            self.assertEqual(rc, 0)
            self.assertIn("exported cache", self.stdout)
            self._reset()
            rc = commands.cmd_cache(self._args(action="import", file=""))
            self.assertEqual(rc, 2)
            self.assertIn("usage:", self.stderr)
            self._reset()
            cache.import_archive.side_effect = ValueError("bad archive")
            rc = commands.cmd_cache(self._args(action="import", file="x"))
            self.assertEqual(rc, 1)
            self.assertIn("bad archive", self.stderr)
            self._reset()
            cache.import_archive.side_effect = None
            rc = commands.cmd_cache(self._args(action="import", file="x"))
        self.assertEqual(rc, 0)
        self.assertIn("imported cache: 2 package(s), 3 object(s)", self.stdout)

    def test_cache_verify_clean_and_corrupt(self):
        cache = self._cache()
        cache.verify.return_value = {"ok": ["lang:curl"],
                                     "missing_meta": ["lang:git"], "corrupt": []}
        cache.verify_objects.return_value = {"ok": ["obj1"], "corrupt": []}
        with mock.patch.object(commands, "PackageCache", return_value=cache):
            rc = commands.cmd_cache(self._args(action="verify"))
            self.assertEqual(rc, 0)
            self.assertIn("[ok] lang:curl", self.stdout)
            self.assertIn("[unverifiable] lang:git", self.stdout)
            self.assertIn("no corruption detected", self.stdout)
            self._reset()
            cache.verify.return_value["corrupt"].append("lang:bad")
            cache.verify_objects.return_value["corrupt"].append("deadbeef")
            rc = commands.cmd_cache(self._args(action="verify"))
        self.assertEqual(rc, 1)
        self.assertIn("[CORRUPT] lang:bad", self.stdout)
        self.assertIn("[CORRUPT object] deadbeef", self.stdout)

    def test_cache_unknown_action_is_noop(self):
        with mock.patch.object(commands, "PackageCache", return_value=self._cache()):
            rc = commands.cmd_cache(self._args(action="bogus"))
        self.assertEqual(rc, 0)


class TestOutdatedAuditDoctorManifest(_Base):
    def test_outdated_single_project_json_and_human(self):
        self._manifest()
        rows = ["  [UP-TO-DATE] lang:curl: locked 1.0.0, newest matching 1.0.0"]
        with mock.patch.object(commands, "_outdated_rows", return_value=rows):
            rc = self._call(commands.cmd_outdated, registry="", workspace=False,
                            json=True)
            self.assertEqual(rc, 0)
            self.assertEqual(json.loads(self.stdout)["rows"], rows)
            self._reset()
            rc = self._call(commands.cmd_outdated, registry="", workspace=False,
                            json=False)
        self.assertEqual(rc, 0)
        self.assertIn("Outdated check for app", self.stdout)
        self.assertIn("UP-TO-DATE", self.stdout)

    def test_outdated_workspace_json_and_human(self):
        mem1 = mock.Mock(key="a", path=self.td)
        mem2 = mock.Mock(key="b", path=self.td / "missing")
        ws = mock.Mock()
        ws.members = {"a": mem1, "b": mem2}
        with (
            mock.patch.object(commands, "WorkspaceManager", return_value=ws),
            mock.patch.object(commands, "_outdated_rows",
                              side_effect=lambda p, u: ["row-a"]
                              if p == self.td else []),
        ):
            rc = self._call(commands.cmd_outdated, registry="", workspace=True,
                            json=True)
            self.assertEqual(rc, 0)
            self.assertEqual(json.loads(self.stdout)["members"], {"a": ["row-a"]})
            self._reset()
            rc = self._call(commands.cmd_outdated, registry="", workspace=True,
                            json=False)
        self.assertEqual(rc, 0)
        self.assertIn("Outdated check across 2 member(s): 1 requirement(s).",
                      self.stdout)

    def test_audit_invalid_manifest_and_no_lockfile(self):
        rc = self._call(commands.cmd_audit, json=False, no_vuln=True,
                        advisories="")
        self.assertEqual(rc, 1)
        self.assertIn("manifest:", self.stdout)
        self.assertIn("no lockfile", self.stdout)
        self._manifest()
        self._reset()
        with mock.patch.object(commands, "WorkspaceManager") as wsm:
            wsm.return_value.audit.return_value = []
            rc = self._call(commands.cmd_audit, json=True, no_vuln=True,
                            advisories="")
            self.assertEqual(rc, 0)
            self.assertEqual(json.loads(self.stdout)["problems"], [])

    def test_audit_lock_problems_advisory_error_and_findings(self):
        from nupm.audit import AuditError
        self._manifest()
        lock = mock.Mock()
        lock.packages = {}
        lock.verify_checksums.return_value = ["checksum mismatch"]
        finding = {"id": "ADV-1", "severity": "high", "package": "curl",
                   "version": "1.0.0", "summary": "bad", "fixed": "1.0.1"}
        with (
            mock.patch.object(commands, "Lockfile") as lf,
            mock.patch("nupm.audit.load_advisories") as load,
            mock.patch("nupm.audit.scan", return_value=[finding]),
            mock.patch.object(commands, "WorkspaceManager") as wsm,
        ):
            load.side_effect = AuditError("no feeds")
            lf.load.return_value = lock
            wsm.return_value.audit.return_value = []
            rc = self._call(commands.cmd_audit, json=True, no_vuln=False,
                            advisories="feed")
            self.assertEqual(rc, 1)
            data = json.loads(self.stdout)
            self.assertIn("lockfile: checksum mismatch", data["problems"])
            self.assertIn("advisories: no feeds", data["problems"])
            self._reset()
            load.side_effect = None
            load.return_value = []
            rc = self._call(commands.cmd_audit, json=False, no_vuln=False,
                            advisories="")
        self.assertEqual(rc, 1)
        self.assertIn("vulnerabilities: 1 advisory match(es)", self.stdout)
        self.assertIn("fixed in 1.0.1", self.stdout)
        self.assertIn("audit: 1 problem(s)", self.stdout)

    def test_audit_workspace_findings_and_clean(self):
        self._manifest()
        finding = mock.Mock(severity="warn", title="Manifest issue",
                            details="d", location=self.td / "x")
        with (
            mock.patch.object(commands, "WorkspaceManager") as wsm,
            mock.patch("nupm.audit.scan", return_value=[]),
            mock.patch("nupm.audit.load_advisories", return_value=[]),
        ):
            wsm.return_value.audit.return_value = [finding]
            rc = self._call(commands.cmd_audit, json=False, no_vuln=False)
            self.assertEqual(rc, 1)
            self.assertIn("[warn] Manifest issue", self.stdout)
            self._reset()
            wsm.return_value.audit.return_value = []
            rc = self._call(commands.cmd_audit, json=False, no_vuln=True)
        self.assertEqual(rc, 0)
        self.assertIn("audit: clean.", self.stdout)

    def test_doctor_no_registry_repair(self):
        rc = self._call(commands.cmd_doctor, registry="", repair=False, path=".")
        self.assertEqual(rc, 0)
        self.assertIn("(none configured)", self.stdout)
        self.assertIn("workspace:", self.stdout)

    def test_doctor_registry_reachable_and_unreachable(self):
        with mock.patch.object(commands.PackageRegistry, "load_index",
                               return_value={"packages": {"curl": {}}}):
            rc = self._call(commands.cmd_doctor,
                            registry="https://example.invalid", repair=False,
                            path=".")
        self.assertEqual(rc, 0)
        self.assertIn("reachable: 1 package(s) indexed", self.stdout)
        self._reset()
        with mock.patch.object(commands.PackageRegistry, "load_index",
                               side_effect=OSError("connection refused")):
            rc = self._call(commands.cmd_doctor,
                            registry="https://example.invalid", repair=False,
                            path=".")
        self.assertEqual(rc, 1)
        self.assertIn("UNREACHABLE: connection refused", self.stdout)

    def test_doctor_repair_delegates(self):
        with mock.patch.object(commands, "cmd_repair", return_value=5) as rep:
            rc = self._call(commands.cmd_doctor, registry="", repair=True,
                            path=str(self.td), yes=True, no_verify=True,
                            dry_run=True, json=True, no_source=True, jobs=3,
                            require_signature=True, publisher_key="K",
                            offline=True, frozen=True, interactive=True,
                            missing_only=True, to="dst", from_file="f")
        self.assertEqual(rc, 5)
        rep_args = rep.call_args.args[0]
        self.assertTrue(rep_args.no_verify)
        self.assertTrue(rep_args.check is False)
        self.assertEqual(rep_args.jobs, 3)
        self.assertIn("running repair check", self.stdout)

    def test_manifest_valid_invalid_and_json(self):
        self._manifest(ecosystem={"stress": {"suite": "core"},
                                  "nupm": {"lint": "echo ok"}})
        rc = self._call(commands.cmd_manifest, path=str(self.td), json=True)
        self.assertEqual(rc, 0)
        self.assertIn("manifest app@1.0.0", self.stdout)
        self.assertIn("core", self.stdout)
        self.assertIn("nupm hook: present", self.stdout)
        self.assertIn('"name": "app"', self.stdout)
        (self.td / "novium.json").write_text('{"name": "bad"}', encoding="utf-8")
        self._reset()
        rc = self._call(commands.cmd_manifest, path=str(self.td), json=False)
        self.assertEqual(rc, 1)
        self.assertIn("manifest INVALID", self.stderr)


class TestStressWorkspaceServe(_Base):
    def test_stress_unknown_software_and_framework_missing(self):
        with mock.patch.object(commands, "_resolve_workspace_member",
                               return_value=None):
            rc = self._call(commands.cmd_stress, software="ghost", path=".",
                            tier="quick")
        self.assertEqual(rc, 1)
        self.assertIn("unknown software", self.stderr)
        ws = mock.Mock()
        ws.root = self.td
        with (
            mock.patch.object(commands, "WorkspaceManager", return_value=ws),
            mock.patch.object(commands, "_resolve_workspace_member",
                              return_value=self.td),
        ):
            rc = self._call(commands.cmd_stress, software="ok", path=".",
                            tier="quick")
        self.assertEqual(rc, 1)
        self.assertIn("stress framework not found", self.stderr)

    def test_stress_builds_command_and_returns_rc(self):
        tf = self.td / "Novium Test framework" / "universal_stress"
        tf.mkdir(parents=True)
        ws = mock.Mock()
        ws.root = self.td
        self._manifest(ecosystem={"stress": {"suite": "core"}})
        with (
            mock.patch.object(commands, "WorkspaceManager", return_value=ws),
            mock.patch("subprocess.run",
                       return_value=mock.Mock(returncode=3)) as run,
        ):
            rc = self._call(commands.cmd_stress, software=None, path=str(self.td),
                            tier="quick", only="", changed=False, base="main",
                            reuse="auto", extra_args="--verbose -x")
        self.assertEqual(rc, 3)
        cmd = run.call_args.args[0]
        self.assertIn("--only", cmd)
        self.assertIn("core", cmd)
        self.assertIn("auto found no cached report", self.stdout)
        self.assertIn("--verbose", cmd)
        self._reset()
        art = self.td / "stress-artifacts"
        art.mkdir()
        report = art / "stress-2026.json"
        report.write_text("{}", encoding="utf-8")
        with (
            mock.patch.object(commands, "WorkspaceManager", return_value=ws),
            mock.patch("subprocess.run",
                       return_value=mock.Mock(returncode=0)) as run,
        ):
            rc = self._call(commands.cmd_stress, software=None, path=str(self.td),
                            tier="full", only="explicit", changed=True,
                            base="main", reuse="auto", extra_args="")
        self.assertEqual(rc, 0)
        self.assertIn(str(report), run.call_args.args[0])
        self.assertIn("explicit", run.call_args.args[0])
        self.assertIn("--changed", run.call_args.args[0])
        self.assertIn("--base", run.call_args.args[0])

    def test_stress_launch_failure(self):
        (self.td / "Novium Test framework" / "universal_stress").mkdir(parents=True)
        ws = mock.Mock()
        ws.root = self.td
        with (
            mock.patch.object(commands, "WorkspaceManager", return_value=ws),
            mock.patch("subprocess.run", side_effect=OSError("cannot launch")),
        ):
            rc = self._call(commands.cmd_stress, path=str(self.td), tier="quick",
                            software=None, only="", changed=False, reuse="",
                            extra_args="")
        self.assertEqual(rc, 1)
        self.assertIn("failed to launch framework", self.stderr)

    def test_newest_report_helpers(self):
        self.assertEqual(commands._report_mtime(self.td / "absent"), 0.0)
        self.assertEqual(commands._newest_report(self.td), "")
        art = self.td / "stress-artifacts"
        art.mkdir()
        (art / "stress-config.json").write_text("{}", encoding="utf-8")
        (art / "stress-baseline.json").write_text("{}", encoding="utf-8")
        self.assertEqual(commands._newest_report(self.td), "")

    def test_workspace_status_audit_sync(self):
        mem = mock.Mock()
        mem.manifest.version = "2.0.0"
        mem.path = self.td
        mem.role = "lib"
        missing = mock.Mock()
        missing.manifest = None
        missing.path = self.td / "gone"
        missing.role = "app"
        ws = mock.Mock()
        ws.root = self.td
        ws.members = {"a": mem, "b": missing}
        with mock.patch.object(commands, "WorkspaceManager", return_value=ws):
            rc = self._call(commands.cmd_workspace, path=str(self.td),
                            action="status")
            self.assertEqual(rc, 0)
            self.assertIn("[MISSING]", self.stdout)
            self.assertIn("v2.0.0", self.stdout)
            self._reset()
            ws.audit.return_value = []
            rc = self._call(commands.cmd_workspace, path=str(self.td),
                            action="audit")
            self.assertEqual(rc, 0)
            self.assertIn("All stack contracts", self.stdout)
            self._reset()
            finding = mock.Mock(severity="err", title="T", details="D",
                                location="L")
            ws.audit.return_value = [finding]
            rc = self._call(commands.cmd_workspace, path=str(self.td),
                            action="audit")
            self.assertEqual(rc, 0)
            self.assertIn("[err] T: D (L)", self.stdout)
            self._reset()
            ws.sync.return_value = {"linked_includes": [1], "linked_libraries": []}
            rc = self._call(commands.cmd_workspace, path=str(self.td),
                            action="sync")
        self.assertEqual(rc, 0)
        self.assertIn("Workspace synchronized", self.stdout)

    def test_workspace_install_branches(self):
        present = mock.Mock(key="a", path=self.td)
        absent = mock.Mock(key="b", path=self.td / "gone")
        ws = mock.Mock()
        ws.members = {"a": present, "b": absent}
        with (
            mock.patch.object(commands, "WorkspaceManager", return_value=ws),
            mock.patch("nupm.install.execute_install",
                       side_effect=[0, 0, 4]) as ei,
        ):
            # b's directory is missing -> skipped, no install call for it.
            rc = self._call(commands.cmd_workspace, path=str(self.td),
                            action="install", members="a,b", member=None,
                            frozen=True, offline=True, target="novium_n1", jobs=2)
            self.assertEqual(rc, 0)
            self.assertIn("[SKIP] b: directory missing", self.stdout)
            self.assertTrue(ei.call_args.kwargs["frozen"])
            self._reset()
            # Make b present so its install fails.
            absent.path = self.td
            rc = self._call(commands.cmd_workspace, path=str(self.td),
                            action="install", members="a,b", member=None)
            self.assertEqual(rc, 1)
            self.assertIn("failed member(s): b", self.stderr)
            self._reset()
            rc = self._call(commands.cmd_workspace, path=str(self.td),
                            action="install", members="", member="ghost")
        self.assertEqual(rc, 1)
        self.assertIn("unknown member(s): ghost", self.stderr)

    def test_workspace_graph_and_build(self):
        ws = mock.Mock()
        ws.members = {"a": mock.Mock(), "b": mock.Mock()}
        ws.member_graph.return_value = {"a": ["b"]}
        ws._render_graph.return_value = "digraph {}"
        res_ok = mock.Mock(success=True, system="linux", returncode=0, output="")
        res_bad = mock.Mock(success=False, system="linux", returncode=1,
                            output="failure output")
        with mock.patch.object(commands, "WorkspaceManager", return_value=ws):
            rc = self._call(commands.cmd_workspace, path=str(self.td),
                            action="graph", format="json")
            self.assertEqual(rc, 0)
            self.assertEqual(self.stdout, "digraph {}")
            self._reset()
            ws.topo_order.return_value = ["a", "b"]
            ws.build_selected.return_value = {"a": res_ok, "b": res_bad}
            rc = self._call(commands.cmd_workspace, path=str(self.td),
                            action="build", members="", member=None,
                            profile="release")
            self.assertEqual(rc, 1)
            self.assertIn("Building entire Novium stack", self.stdout)
            self.assertIn("[FAIL] b", self.stdout)
            self.assertIn("failure output", self.stdout)
            self._reset()
            rc = self._call(commands.cmd_workspace, path=str(self.td),
                            action="build", members="ghost", member=None,
                            profile="release")
        self.assertEqual(rc, 1)
        self.assertIn("unknown member(s): ghost", self.stderr)

    def test_serve(self):
        with mock.patch.object(commands.PackageRegistry, "serve") as serve:
            rc = self._call(commands.cmd_serve, dir="", host="127.0.0.1",
                            port=8080)
        self.assertEqual(rc, 0)
        serve.assert_called_once()
        self.assertEqual(serve.call_args.kwargs["port"], 8080)


class TestFetchIndex(_Base):
    def _args(self, **kw):
        base = {"urls": [], "algo": "sha256", "sha256": "", "checksum": "", "stdout": False,
                    "timeout": 30, "max_bytes": 0, "no_resume": False, "out": "", "json": False,
                    "jobs": 1}
        base.update(kw)
        return self._ns(**base)

    @staticmethod
    def _make_outcome(url="https://example.invalid/a"):
        o = mock.Mock()
        o.resumed_from = 10
        o.path = Path("a")
        o.size = 12
        o.algorithm = "sha256"
        o.digest = "abcdef0123456789"
        o.to_dict.return_value = {"path": "a", "size": 12, "ok": True}
        return o

    def test_fetch_validation(self):
        rc = commands.cmd_fetch(self._args())
        self.assertEqual(rc, 2)
        self.assertIn("at least one URL", self.stderr)
        rc = commands.cmd_fetch(self._args(urls=["a", "b"], sha256="abc"))
        self.assertEqual(rc, 2)
        self.assertIn("requires exactly one URL", self.stderr)
        rc = commands.cmd_fetch(self._args(urls=["a", "b"], stdout=True))
        self.assertEqual(rc, 2)
        self.assertIn("--stdout requires exactly one URL", self.stderr)

    def test_fetch_stdout_success_and_failure(self):
        with mock.patch("nupm.downloader.download_to_stream",
                        return_value=42) as dts:
            rc = commands.cmd_fetch(self._args(urls=["https://x"], stdout=True,
                                                checksum="sum"))
            self.assertEqual(rc, 0)
            self.assertIn("streamed 42 byte(s)", self.stderr)
            self.assertEqual(dts.call_args.kwargs["expected_hash"], "sum")
        self._reset()
        with mock.patch("nupm.downloader.download_to_stream",
                        side_effect=RuntimeError("boom")):
            rc = commands.cmd_fetch(self._args(urls=["https://x"], stdout=True))
        self.assertEqual(rc, 1)
        self.assertIn("nupm fetch: boom", self.stderr)

    def test_fetch_single_and_multi_json(self):
        with mock.patch("nupm.downloader.download",
                        return_value=self._make_outcome()) as dl:
            rc = commands.cmd_fetch(self._args(urls=["https://x"],
                                                out=str(self.td / "f")))
            self.assertEqual(rc, 0)
            self.assertIn("-> a", self.stdout)
            self.assertIn("(resumed)", self.stdout)
            self.assertEqual(dl.call_args.args[1], self.td / "f")
        self._reset()
        with mock.patch("nupm.downloader.download", side_effect=OSError("fail")):
            rc = commands.cmd_fetch(self._args(urls=["https://x"], json=True))
        self.assertEqual(rc, 1)
        self.assertFalse(json.loads(self.stdout)[0]["ok"])
        self._reset()
        with mock.patch("nupm.downloader.download_many", return_value={
                "a": self._make_outcome("a"), "b": OSError("nope")}) as dm:
            rc = commands.cmd_fetch(self._args(urls=["a", "b"], jobs=4,
                                                json=True))
        self.assertEqual(rc, 1)
        self.assertEqual(len(json.loads(self.stdout)), 2)
        self.assertEqual(dm.call_args.kwargs["jobs"], 4)
        self._reset()
        with mock.patch("nupm.downloader.download_many", return_value={
                "a": self._make_outcome("a"), "b": self._make_outcome("b")}):
            rc = commands.cmd_fetch(self._args(urls=["a", "b"], jobs=4,
                                                json=True))
        self.assertEqual(rc, 0)

    def test_fetch_dir_target_detection(self):
        self.assertFalse(commands._fetch_is_dir_target(""))
        self.assertTrue(commands._fetch_is_dir_target("out/"))
        self.assertTrue(commands._fetch_is_dir_target("out\\"))
        (self.td / "adir").mkdir()
        self.assertTrue(commands._fetch_is_dir_target(str(self.td / "adir")))
        self.assertFalse(commands._fetch_is_dir_target("newfile.bin"))

    def test_index_unknown_and_client_error(self):
        from nupm.indexes import IndexClientError
        rc = self._call(commands.cmd_index, ecosystem="bogus", package="x",
                        version=None, all=False, no_deps=False, json=False)
        self.assertEqual(rc, 2)
        self.assertIn("unknown ecosystem", self.stderr)
        with mock.patch("nupm.indexes.PyPIIndex") as pypi:
            pypi.return_value.release.side_effect = IndexClientError("404")
            rc = self._call(commands.cmd_index, ecosystem="pypi", package="x",
                            version=None, all=False, no_deps=False, json=False)
        self.assertEqual(rc, 1)
        self.assertIn("nupm index: 404", self.stderr)

    def test_index_pypi_release_and_all(self):
        entry = {"kind": "python", "version": "1.0.0", "source": "https://s",
                 "checksum": "abc", "artifacts": [{"kind": "wheel"},
                                                  {"kind": "sdist"}],
                 "dependencies": {"curl": "^8"}}
        with mock.patch("nupm.indexes.PyPIIndex") as pypi:
            pypi.return_value.release.return_value = entry
            rc = self._call(commands.cmd_index, ecosystem="pypi", package="x",
                            version=None, all=False, no_deps=False, json=True)
            self.assertEqual(rc, 0)
            self.assertEqual(json.loads(self.stdout)["version"], "1.0.0")
            self._reset()
            rc = self._call(commands.cmd_index, ecosystem="pypi", package="x",
                            version=None, all=False, no_deps=False, json=False)
            self.assertEqual(rc, 0)
            self.assertIn("pypi:python x@1.0.0", self.stdout)
            self.assertIn("artifacts: 2 (sdist, wheel)", self.stdout)
            self.assertIn("- curl ^8", self.stdout)
            self._reset()
            pypi.return_value.index.return_value = {
                "0.9.0": {"source": "old"}, "1.0.0": {"dependencies": {"a": "1"}}}
            rc = self._call(commands.cmd_index, ecosystem="pypi", package="x",
                            version=None, all=True, no_deps=False, json=False)
        self.assertEqual(rc, 0)
        self.assertIn("2 version(s)", self.stdout)
        self.assertIn("[1 dep(s)]", self.stdout)

    def test_index_crates_and_show_index_json(self):
        entry = {"kind": "crate", "version": "2.0.0"}
        with mock.patch("nupm.indexes.CratesIndex") as crates:
            crates.return_value.release.return_value = entry
            rc = self._call(commands.cmd_index, ecosystem="crates", package="x",
                            version="2.0.0", all=False, no_deps=True, json=False)
            self.assertEqual(rc, 0)
            self.assertIn("crates:crate x@2.0.0", self.stdout)
            self.assertFalse(crates.return_value.release.call_args.kwargs[
                "with_dependencies"])
            self._reset()
            crates.return_value.index.return_value = {"1.0.0": {"source": "s"}}
            rc = self._call(commands.cmd_index, ecosystem="crates", package="x",
                            version=None, all=True, no_deps=False, json=True)
        self.assertEqual(rc, 0)
        self.assertEqual(list(json.loads(self.stdout)), ["1.0.0"])


class TestQueryHandlers(_Base):
    def test_export_cdeps_with_and_without_lock(self):
        handler = mock.Mock()
        with mock.patch.object(commands, "get_handler", return_value=handler):
            rc = self._call(commands.cmd_export_cdeps)
            self.assertEqual(rc, 0)
            handler.post_install.assert_called_once()
            self.assertIn("Generated", self.stdout)
            self._lock(packages={"lang:curl": {"name": "curl", "version":
                                                 "1.0.0", "kind": "lang",
                                                 "checksum": "x"}})
            self._reset()
            rc = self._call(commands.cmd_export_cdeps)
        self.assertEqual(rc, 0)

    def test_info_from_cache_full_metadata(self):
        pkg = CachedPackage(
            name="curl", version=SemVer.parse("2.0.0"), kind="lang",
            path=self.td / "curl", checksum="abc",
            metadata={"description": "URL tool", "license": "MIT",
                      "dependencies": {"zlib": "^1"}, "released": "2026-01-01",
                      "maintainers": "team", "advisory": "ADV-9"})
        with mock.patch.object(commands, "PackageCache") as cache:
            cache.return_value.list_packages.return_value = [pkg]
            rc = self._call(commands.cmd_info, package="curl", registry="")
        self.assertEqual(rc, 0)
        for text in ("Description: URL tool", "License:     MIT",
                     "Last release: 2026-01-01", "Maintainers:  team",
                     "Advisory:     ADV-9", "- zlib (^1)"):
            self.assertIn(text, self.stdout)

    def test_info_registry_error_empty_and_success(self):
        with (
            mock.patch.object(commands, "PackageCache") as cache,
            mock.patch.object(commands.PackageRegistry, "get_package_versions",
                              side_effect=OSError("no network")),
        ):
            cache.return_value.list_packages.return_value = []
            rc = self._call(commands.cmd_info, package="curl", registry="http://r")
        self.assertEqual(rc, 1)
        self.assertIn("could not query registry", self.stderr)
        with (
            mock.patch.object(commands, "PackageCache") as cache,
            mock.patch.object(commands.PackageRegistry, "get_package_versions",
                              return_value={}),
        ):
            cache.return_value.list_packages.return_value = []
            self._reset()
            rc = self._call(commands.cmd_info, package="curl", registry="http://r")
        self.assertEqual(rc, 1)
        self.assertIn("not found in registry", self.stderr)
        versions = {"1.0.0": {"kind": "lang", "description": "old"},
                    "2.0.0": {"kind": "lang", "dependencies": {"zlib": "1"}},
                    "bad": "not-a-dict"}
        with (
            mock.patch.object(commands, "PackageCache") as cache,
            mock.patch.object(commands.PackageRegistry, "get_package_versions",
                              return_value=versions),
        ):
            cache.return_value.list_packages.return_value = []
            self._reset()
            rc = self._call(commands.cmd_info, package="curl", registry="http://r")
        self.assertEqual(rc, 0)
        self.assertIn("Latest:   2.0.0", self.stdout)
        self.assertIn("- zlib (1)", self.stdout)

    def test_info_lockfile_fallback_and_not_found(self):
        self._lock(packages={"lang:curl": {"name": "curl", "version": "1.0.0",
                                            "kind": "lang", "checksum": "x",
                                            "dependencies": {"zlib": "1"}}})
        with mock.patch.object(commands, "PackageCache") as cache:
            cache.return_value.list_packages.return_value = []
            rc = self._call(commands.cmd_info, package="curl", registry="")
        self.assertEqual(rc, 0)
        self.assertIn("Package (Locked in project): curl", self.stdout)
        with mock.patch.object(commands, "PackageCache") as cache:
            cache.return_value.list_packages.return_value = []
            self._reset()
            rc = self._call(commands.cmd_info, package="ghost", registry="")
        self.assertEqual(rc, 1)
        self.assertIn("not found in cache or local project", self.stderr)
        self.assertIn("nupm joke", self.stderr)

    def test_tree_no_lock_and_graph(self):
        self._manifest()
        rc = self._call(commands.cmd_tree)
        self.assertEqual(rc, 0)
        self.assertIn("(No packages locked", self.stdout)
        self._lock(packages={
            "lang:app": {"name": "app", "version": "1.0.0", "kind": "lang",
                         "checksum": "x", "dependencies": {"curl": "^8",
                                                           "ghost": "*"}},
            "lang:curl": {"name": "curl", "version": "8.0.0", "kind": "lang",
                          "checksum": "y", "dependencies": {"app": "*"}},
        })
        self._manifest(dependencies={"app": {"version": "1"}})
        self._reset()
        rc = self._call(commands.cmd_tree)
        self.assertEqual(rc, 0)
        self.assertIn("(cycle)", self.stdout)
        self.assertIn("ghost (unresolved)", self.stdout)

    def test_why_direct_and_not_found_and_transitive(self):
        self._manifest(dependencies={"curl": {"version": "1"}})
        rc = self._call(commands.cmd_why, package="curl")
        self.assertEqual(rc, 0)
        self.assertIn("Direct dependency in novium.json", self.stdout)
        self._reset()
        rc = self._call(commands.cmd_why, package="ghost")
        self.assertEqual(rc, 1)
        self.assertIn("not required by any", self.stdout)
        self._lock(packages={"lang:app": {"name": "app", "version": "1.0.0",
                                          "kind": "lang", "checksum": "x",
                                          "dependencies": {"zlib": "^1"}}})
        self._reset()
        rc = self._call(commands.cmd_why, package="zlib")
        self.assertEqual(rc, 0)
        self.assertIn("Dependency of [lang]", self.stdout)

    def test_verify_no_lock_and_issues(self):
        rc = self._call(commands.cmd_verify)
        self.assertEqual(rc, 0)
        self.assertIn("Nothing to verify", self.stdout)
        self._lock(packages={
            "lang:missing": {"name": "missing", "version": "1.0.0",
                             "kind": "lang", "checksum": "x"},
            "lang:nometa": {"name": "nometa", "version": "1.0.0",
                            "kind": "lang", "checksum": "x"},
            "lang:mismatch": {"name": "mismatch", "version": "1.0.0",
                              "kind": "lang", "checksum": "expected"},
            "lang:brokenjson": {"name": "brokenjson", "version": "1.0.0",
                                "kind": "lang", "checksum": "x"},
        })
        folders = {name: self.td / "store" / name
                   for name in ("nometa", "mismatch", "brokenjson")}
        for d in folders.values():
            d.mkdir(parents=True)
        (folders["mismatch"] / ".novium-package.json").write_text(
            json.dumps({"checksum": "different"}), encoding="utf-8")
        (folders["brokenjson"] / ".novium-package.json").write_text(
            "{oops", encoding="utf-8")
        with mock.patch("nupm.cache.local_store_dir",
                        side_effect=lambda p, k, n, v:
                        folders.get(n.split(":", 1)[-1], p / "absent")):
            rc = self._call(commands.cmd_verify)
        self.assertEqual(rc, 1)
        for label in ("[MISSING]", "[CORRUPT]", "[CHECKSUM MISMATCH]", "[ERROR]"):
            self.assertIn(label, self.stdout)
        with mock.patch("nupm.cache.local_store_dir",
                        return_value=self.td / "absent"):
            self._reset()
            rc = self._call(commands.cmd_verify)
        self.assertEqual(rc, 1)

    def test_verify_uses_plain_package_name_for_store_path(self):
        self._lock(packages={"lang:curl": {"name": "curl", "version": "1.0.0",
                                           "kind": "lang", "checksum": "x"}})
        folder = self.td / "store" / "curl"
        folder.mkdir(parents=True)
        (folder / ".novium-package.json").write_text(
            json.dumps({"checksum": "x"}), encoding="utf-8")
        with mock.patch("nupm.cache.local_store_dir", return_value=folder) as store:
            rc = self._call(commands.cmd_verify)
        self.assertEqual(rc, 0)
        self.assertEqual(store.call_args.args[2], "curl")

    def test_verify_all_ok(self):
        self._lock(packages={"lang:curl": {"name": "curl", "version": "1.0.0",
                                            "kind": "lang", "checksum": "x"}})
        folder = self.td / "store" / "curl"
        folder.mkdir(parents=True)
        (folder / ".novium-package.json").write_text(
            json.dumps({"checksum": "x"}), encoding="utf-8")
        with mock.patch("nupm.cache.local_store_dir", return_value=folder):
            rc = self._call(commands.cmd_verify)
        self.assertEqual(rc, 0)
        self.assertIn("All installed packages verified", self.stdout)

    def test_clean_all_and_selective(self):
        rc = self._call(commands.cmd_clean, software="ghost", all=False)
        self.assertEqual(rc, 1)
        self.assertIn("unknown software", self.stderr)
        novium = self.td / ".novium" / "packages" / "curl"
        novium.mkdir(parents=True)
        (self.td / "novium.lock.json").write_text("{}", encoding="utf-8")
        (self.td / ".novium-cdeps.json").write_text("{}", encoding="utf-8")
        rc = self._call(commands.cmd_clean, software=None, all=False)
        self.assertEqual(rc, 0)
        self.assertIn("Cleaned 1 directory/file path(s)", self.stdout)
        self.assertFalse(novium.exists())
        self.assertTrue((self.td / "novium.lock.json").exists())
        self._reset()
        rc = self._call(commands.cmd_clean, software=None, all=True)
        self.assertEqual(rc, 0)
        self.assertIn("Cleaned 3 directory/file path(s)", self.stdout)
        self.assertFalse((self.td / "novium.lock.json").exists())
        self._reset()
        rc = self._call(commands.cmd_clean, software=None, all=False)
        self.assertEqual(rc, 0)
        self.assertIn("Nothing to clean", self.stdout)

    def test_clean_declared_task(self):
        with (
            mock.patch.object(commands, "_resolve_workspace_member",
                              return_value=self.td),
            mock.patch("nupm.smart.declared_task", return_value="echo clean"),
            mock.patch("nupm.smart._run_shell", return_value=0) as run,
        ):
            rc = self._call(commands.cmd_clean, software="some", all=False)
        self.assertEqual(rc, 0)
        self.assertIn("targeting workspace member", self.stdout)
        run.assert_called_once()


class TestGitRuntime(_Base):
    def _git_args(self, **kw):
        base = {"action": "status", "path": str(self.td)}
        base.update(kw)
        return self._ns(**base)

    def test_git_ignore_new_and_existing(self):
        rc = commands.cmd_git(self._git_args(action="ignore"))
        self.assertEqual(rc, 0)
        text = (self.td / ".gitignore").read_text(encoding="utf-8")
        self.assertIn(".novium/", text)
        self.assertIn("added Novium entries", self.stdout)
        self._reset()
        rc = commands.cmd_git(self._git_args(action="ignore"))
        self.assertEqual(rc, 0)
        self.assertIn("already contains Novium entries", self.stdout)
        (self.td / ".gitignore").write_text("no-newline", encoding="utf-8")
        self._reset()
        rc = commands.cmd_git(self._git_args(action="ignore"))
        self.assertEqual(rc, 0)

    def test_git_status_git_unavailable_not_repo_and_ok(self):
        with mock.patch("subprocess.run", side_effect=FileNotFoundError("no git")):
            rc = commands.cmd_git(self._git_args(action="status"))
        self.assertEqual(rc, 1)
        self.assertIn("git not available", self.stderr)
        def fake_result(args, **kw):
            if "rev-parse" in args and "--show-toplevel" in args:
                return mock.Mock(returncode=128, stdout="")
            return mock.Mock(returncode=0, stdout="")
        with mock.patch("subprocess.run", side_effect=fake_result):
            self._reset()
            rc = commands.cmd_git(self._git_args(action="status"))
        self.assertEqual(rc, 1)
        self.assertIn("not a git repository", self.stderr)
        (self.td / "novium.json").write_text("{}", encoding="utf-8")
        (self.td / ".novium").mkdir()
        def fake_ok(args, **kw):
            if "check-ignore" in args or "ls-files" in args:
                code = 0 if "novium.json" in args else 1
                return mock.Mock(returncode=code, stdout="")
            return mock.Mock(returncode=0, stdout="ROOT\n")
        with mock.patch("subprocess.run", side_effect=fake_ok):
            self._reset()
            rc = commands.cmd_git(self._git_args(action="status"))
        self.assertEqual(rc, 0)
        self.assertIn("Git root: ROOT", self.stdout)
        self.assertIn("novium.json: tracked", self.stdout)

    def test_git_init_branches(self):
        def inside(args, **kw):
            return mock.Mock(returncode=0)
        with mock.patch("subprocess.run", side_effect=inside) as run:
            self._reset()
            rc = commands.cmd_git(self._git_args(action="init"))
        self.assertEqual(rc, 0)
        self.assertIn("git repository already exists", self.stdout)
        def outside(args, **kw):
            if "--is-inside-work-tree" in args:
                return mock.Mock(returncode=128)
            if args[:2] == ["git", "commit"]:
                return mock.Mock(returncode=0, stderr="")
            return mock.Mock(returncode=0)
        (self.td / "novium.json").write_text("{}", encoding="utf-8")
        with mock.patch("subprocess.run", side_effect=outside) as run:
            self._reset()
            rc = commands.cmd_git(self._git_args(action="init"))
        self.assertEqual(rc, 0)
        self.assertIn("initialized git repository", self.stdout)
        self.assertIn("committed novium.json", self.stdout)
        self.assertTrue(any(c.args[0][:2] == ["git", "init"]
                            for c in run.call_args_list))
        def failed_commit(args, **kw):
            if args[:2] == ["git", "commit"]:
                return mock.Mock(returncode=1, stderr="nothing to commit")
            if "--is-inside-work-tree" in args:
                return mock.Mock(returncode=128)
            return mock.Mock(returncode=0)
        with mock.patch("subprocess.run", side_effect=failed_commit):
            self._reset()
            rc = commands.cmd_git(self._git_args(action="init"))
        self.assertEqual(rc, 0)
        self.assertIn("commit skipped", self.stdout)

    def test_git_unknown_action(self):
        rc = commands.cmd_git(self._git_args(action="bogus"))
        self.assertEqual(rc, 2)
        self.assertIn("unknown action", self.stderr)

    def test_runtime_install_and_use_branches(self):
        entry = mock.Mock(active=True, kind="runtime", version="1.0.0",
                          path=self.td / "rt", checksum="abcdefghijklmnop")
        entry.name = "rt"
        with (
            mock.patch("nupm.runtime.install_runtime", return_value=entry) as inst,
            mock.patch("nupm.runtime.use_runtime", return_value=entry),
        ):
            rc = self._call(commands.cmd_runtime, action="install", name="rt",
                            version="1.0.0", source="src", kind="runtime",
                            active=True)
            self.assertEqual(rc, 0)
            self.assertIn("(active)", self.stdout)
            self.assertTrue(inst.call_args.kwargs["set_active"])
            self._reset()
            rc = self._call(commands.cmd_runtime, action="use", name="rt",
                            version="1.0.0", kind="runtime")
        self.assertEqual(rc, 0)
        self.assertIn("Active runtime: runtime:rt@1.0.0", self.stdout)
        with mock.patch("nupm.runtime.install_runtime",
                        side_effect=ValueError("duplicate")):
            self._reset()
            rc = self._call(commands.cmd_runtime, action="install", name="rt",
                            version="1.0.0", source="src", kind="runtime")
        self.assertEqual(rc, 1)
        self.assertIn("duplicate", self.stderr)
        with mock.patch("nupm.runtime.use_runtime", side_effect=ValueError("missing")):
            self._reset()
            rc = self._call(commands.cmd_runtime, action="use", name="rt",
                            version="1.0.0", kind="runtime")
        self.assertEqual(rc, 1)
        self.assertIn("missing", self.stderr)

    def test_runtime_list_current_remove_and_unknown(self):
        entry = mock.Mock(active=False, kind="lang", version="1.0.0",
                          path=self.td / "rt", checksum="abcdefghijklmnop",
                          installed_at="2026")
        entry.name = "rt"
        active = mock.Mock(active=True, kind="lang", version="1.0.0",
                           path=self.td / "a", checksum="abc",
                           installed_at="2026")
        active.name = "a"
        with (
            mock.patch("nupm.runtime.list_runtimes", side_effect=[[], [entry]]),
            mock.patch("nupm.runtime.get_active_runtime", side_effect=[None, active]),
            mock.patch("nupm.runtime.remove_runtime", side_effect=[True, False]),
        ):
            rc = self._call(commands.cmd_runtime, action="list", active=False)
            self.assertEqual(rc, 0)
            self.assertIn("No runtimes installed", self.stdout)
            self._reset()
            rc = self._call(commands.cmd_runtime, action="list", active=True)
            self.assertEqual(rc, 0)
            self.assertIn("lang:rt@1.0.0", self.stdout)
            self._reset()
            rc = self._call(commands.cmd_runtime, action="current")
            self.assertEqual(rc, 1)
            self.assertIn("No active runtime", self.stdout)
            self._reset()
            rc = self._call(commands.cmd_runtime, action="current")
            self.assertEqual(rc, 0)
            self.assertIn("Checksum: abc", self.stdout)
            self._reset()
            rc = self._call(commands.cmd_runtime, action="remove", name="rt",
                            version="1.0.0", kind="lang")
            self.assertEqual(rc, 0)
            self.assertIn("Removed runtime", self.stdout)
            self._reset()
            rc = self._call(commands.cmd_runtime, action="remove", name="rt",
                            version="1.0.0", kind="lang")
        self.assertEqual(rc, 1)
        self.assertIn("not installed", self.stderr)
        rc = self._call(commands.cmd_runtime, action="bogus")
        self.assertEqual(rc, 2)


class TestXUpdateActions(_Base):
    def test_x_local_directory_entrypoint(self):
        src = self.td / "srcpkg"
        src.mkdir()
        (src / "novium.json").write_text(
            json.dumps({"name": "pkg", "version": "1.2.3"}), encoding="utf-8")
        (src / "run").write_text("#!/bin/sh\n", encoding="utf-8")
        cache = mock.Mock()
        cache.package_path.return_value = src
        with (
            mock.patch.object(commands, "PackageCache", return_value=cache),
            mock.patch("nupm.install.parse_package_spec",
                       return_value=("pkg", str(src), "lang")),
            mock.patch("subprocess.run",
                       return_value=mock.Mock(returncode=0)) as run,
        ):
            rc = self._call(commands.cmd_x, package="pkg", extra=["--flag"],
                            registry="")
        self.assertEqual(rc, 0)
        self.assertIn("--flag", run.call_args.args[0])
        self.assertEqual(run.call_args.kwargs["cwd"], src)

    def test_x_python_entrypoint(self):
        src = self.td / "srcpkg"
        src.mkdir()
        (src / "novium.json").write_text(
            json.dumps({"name": "pkg", "version": "1.2.3"}), encoding="utf-8")
        (src / "main.py").write_text("print(1)\n", encoding="utf-8")
        cache = mock.Mock()
        cache.package_path.return_value = src
        with (
            mock.patch.object(commands, "PackageCache", return_value=cache),
            mock.patch("nupm.install.parse_package_spec",
                       return_value=("pkg", str(src), "lang")),
            mock.patch("subprocess.run",
                       return_value=mock.Mock(returncode=2)) as run,
        ):
            rc = self._call(commands.cmd_x, package="pkg", extra=[], registry="")
        self.assertEqual(rc, 2)
        self.assertEqual(run.call_args.args[0][0], "python")

    def test_x_registry_install_failure_and_missing_entry(self):
        cache = mock.Mock()
        cache.package_path.return_value = self.td / "absent"
        with (
            mock.patch.object(commands, "PackageCache", return_value=cache),
            mock.patch("nupm.install.parse_package_spec",
                       return_value=("pkg", "^1", "lang")),
            mock.patch("nupm.install.execute_install", return_value=6),
        ):
            rc = self._call(commands.cmd_x, package="pkg", extra=[], registry="")
        self.assertEqual(rc, 6)
        fake_lock = mock.Mock()
        fake_lock.packages = {}
        with (
            mock.patch.object(commands, "PackageCache", return_value=cache),
            mock.patch("nupm.install.parse_package_spec",
                       return_value=("pkg", "^1", "lang")),
            mock.patch("nupm.install.execute_install", return_value=0),
            mock.patch("nupm.lockfile.Lockfile.load", return_value=fake_lock),
        ):
            self._reset()
            rc = self._call(commands.cmd_x, package="pkg", extra=[], registry="")
        self.assertEqual(rc, 1)
        self.assertIn("not found after install", self.stderr)

    def test_x_no_entrypoint_and_launch_failure(self):
        src = self.td / "srcpkg"
        src.mkdir()
        # Only the metadata file: the fallback entrypoint scan skips it.
        (src / ".novium-package.json").write_text(
            json.dumps({"name": "pkg", "version": "1.2.3"}), encoding="utf-8")
        cache = mock.Mock()
        cache.package_path.return_value = src
        with (
            mock.patch.object(commands, "PackageCache", return_value=cache),
            mock.patch("nupm.install.parse_package_spec",
                       return_value=("pkg", str(src), "lang")),
        ):
            rc = self._call(commands.cmd_x, package="pkg", extra=[], registry="")
            self.assertEqual(rc, 1)
            self.assertIn("no executable entrypoint", self.stderr)
            self._reset()
            (src / "run").write_text("x", encoding="utf-8")
            with mock.patch("subprocess.run", side_effect=FileNotFoundError("gone")):
                rc = self._call(commands.cmd_x, package="pkg", extra=[],
                                registry="")
        self.assertEqual(rc, 127)
        self.assertIn("could not execute", self.stderr)

    def test_update_background_package_and_all(self):
        self._manifest()
        with mock.patch("nupm.jobs.create_job", return_value="u-1") as cj:
            rc = self._call(commands.cmd_update, registry="", dry_run=True,
                            json=True, background=True, package="curl",
                            bump="minor", all=False)
        self.assertEqual(rc, 0)
        self.assertEqual(cj.call_args.args[1]["bump"], "minor")
        self.assertNotIn("Updating dependencies", self.stdout)
        self._reset()
        mem = mock.Mock(key="a", path=self.td)
        ws = mock.Mock()
        ws.members = {"a": mem}
        with (
            mock.patch("nupm.workspace.WorkspaceManager", return_value=ws),
            mock.patch.object(commands, "_update_one", side_effect=[0, 3]),
        ):
            rc = self._call(commands.cmd_update, registry="", dry_run=False,
                            json=False, background=False, package=None,
                            bump="patch", all=True)
            self.assertEqual(rc, 0)
            self._reset()
            rc = self._call(commands.cmd_update, registry="", dry_run=False,
                            json=False, background=False, package=None,
                            bump="patch", all=True)
        self.assertEqual(rc, 1)

    def test_update_package_and_no_package_paths(self):
        self._manifest()
        with (
            mock.patch.object(commands, "execute_install", return_value=0) as ei,
            mock.patch("nupm.smart.stamp_lockfile") as stamp,
        ):
            rc = self._call(commands.cmd_update, registry="", dry_run=False,
                            json=False, background=False, package="curl",
                            bump="minor", all=False)
            self.assertEqual(rc, 0)
            self.assertTrue(ei.call_args.kwargs["package_spec"] == "curl")
            stamp.assert_called_once()
        with (
            mock.patch.object(commands, "execute_install", return_value=0),
            mock.patch("nupm.smart.stamp_lockfile", side_effect=OSError("x")),
        ):
            self._reset()
            rc = self._call(commands.cmd_update, registry="", dry_run=False,
                            json=False, background=False, package=None,
                            bump="minor", all=False)
        self.assertEqual(rc, 0)
        self._lock(packages={"lang:curl": {"name": "curl", "version": "1.0.0",
                                            "kind": "lang", "checksum": "x"}})
        with mock.patch("nupm.install.check_for_updates", return_value=2) as cf:
            self._reset()
            rc = self._call(commands.cmd_update, registry="", dry_run=True,
                            json=True, background=False, package=None,
                            bump="major", all=False)
        self.assertEqual(rc, 2)
        self.assertTrue(cf.call_args.kwargs["dry_run"])

    def test_update_one_and_install_flags_simple(self):
        self._manifest()
        with mock.patch.object(commands, "execute_install", return_value=0) as ei:
            rc = commands._update_one(self.td, "", "curl", "minor", False, False)
            self.assertEqual(rc, 0)
            self.assertEqual(ei.call_args.kwargs["jobs"], 8)
            self._lock(packages={"lang:curl": {"name": "curl", "version":
                                                 "1.0.0", "kind": "lang",
                                                 "checksum": "x"}})
            with mock.patch("nupm.install.check_for_updates", return_value=0):
                rc = commands._update_one(self.td, "", None, "minor", False, False)
        self.assertEqual(rc, 0)

    def test_resolve_workspace_member(self):
        self.assertIsNone(commands._resolve_workspace_member("ghost"))
        with mock.patch("nupm.workspace.WorkspaceManager") as wsm:
            mem = mock.Mock(key="my-key", path=self.td)
            wsm.return_value.members = {"my-key": mem}
            self.assertEqual(commands._resolve_workspace_member("My_Key"), self.td)
            self.assertEqual(commands._resolve_workspace_member(str(self.td)),
                             self.td)

    def test_shell_commit_and_install(self):
        with (
            mock.patch("nupm.shell.default_profile", return_value=self.td / "rc"),
            mock.patch("nupm.shell.resolve_root", return_value=self.td),
            mock.patch("nupm.shell.render", return_value="SCRIPT"),
            mock.patch("nupm.shell.install", return_value=self.td / "rc"),
        ):
            rc = self._call(commands.cmd_shell, action="bogus", shell="bash",
                            root="", env=[], python="python", install=False,
                            profile="")
            self.assertEqual(rc, 2)
            self.assertIn("unknown action", self.stderr)
            self._reset()
            rc = self._call(commands.cmd_shell, action="init", shell="bash",
                            root="", env=[], python="python", install=False,
                            profile="")
            self.assertEqual(rc, 0)
            self.assertEqual(self.stdout, "SCRIPT")
            self._reset()
            rc = self._call(commands.cmd_shell, action="init", shell="bash",
                            root="", env=[], python="python", install=True,
                            profile="")
        self.assertEqual(rc, 0)
        self.assertIn("installed bash init", self.stdout)
        with (
            mock.patch("nupm.shell.resolve_root", side_effect=ValueError("bad root")),
            mock.patch("nupm.shell.render", return_value=""),
        ):
            self._reset()
            rc = self._call(commands.cmd_shell, action="init", shell="bash",
                            root="", env=[], python="python", install=False,
                            profile="")
        self.assertEqual(rc, 2)
        self.assertIn("bad root", self.stderr)

    def test_novium_delegation(self):
        with mock.patch("nupm.family.main", return_value=9) as fam:
            rc = self._call(commands.cmd_novium, extra=["list"], stack="stack1",
                            dry_run=True)
        self.assertEqual(rc, 9)
        self.assertEqual(fam.call_args.args[0],
                         ["--dry-run", "--stack", "stack1", "list"])

    def test_action_commands_unknown_and_declared(self):
        with mock.patch.object(commands, "_resolve_workspace_member",
                               return_value=None):
            for handler, _label in ((commands.cmd_b, "nupm b"),
                                   (commands.cmd_r, "nupm run"),
                                   (commands.cmd_t, "nupm test"),
                                   (commands.cmd_lint, "nupm lint")):
                with self.subTest(handler=handler.__name__):
                    self._reset()
                    rc = self._call(handler, software="ghost", registry="")
                    self.assertEqual(rc, 1)
                    self.assertIn("unknown software", self.stderr)
        with (
            mock.patch("nupm.selfupdate.maybe_self_update") as msu,
            mock.patch("nupm.actions.do_build", return_value=0) as build,
        ):
            rc = self._call(commands.cmd_b, software=None, registry="http://r",
                            profile="release", no_sync=False)
        self.assertEqual(rc, 0)
        msu.assert_called_once()
        self.assertTrue(build.call_args.kwargs["no_sync"] is False)
        with (
            mock.patch("nupm.selfupdate.maybe_self_update"),
            mock.patch("nupm.actions.do_run", return_value=0) as run,
        ):
            rc = self._call(commands.cmd_r, software=None, registry="",
                            extra=["--no-sync", "--no-env", "--", "echo"],
                            no_sync=False, no_env=False)
        self.assertEqual(rc, 0)
        self.assertTrue(run.call_args.kwargs["no_sync"])
        self.assertFalse(run.call_args.kwargs["use_env"])
        self.assertEqual(run.call_args.kwargs["extra_args"], ["echo"])

    def test_test_and_lint_declared_task(self):
        with (
            mock.patch("nupm.smart.declared_task", return_value="echo test"),
            mock.patch("nupm.smart._run_shell", return_value=0) as shell,
        ):
            rc = self._call(commands.cmd_t, software=None, tier="quick",
                            only="", path=".")
        self.assertEqual(rc, 0)
        shell.assert_called_once()
        with (
            mock.patch("nupm.smart.declared_task", return_value=""),
            mock.patch.object(commands, "cmd_stress", return_value=5) as stress,
        ):
            rc = self._call(commands.cmd_t, software=None, tier="quick",
                            only="", path=".")
        self.assertEqual(rc, 5)
        self.assertEqual(stress.call_args.args[0].software, None)
        with mock.patch("nupm.smart.declared_task", return_value=""):
            self._reset()
            rc = self._call(commands.cmd_lint, software=None)
        self.assertEqual(rc, 0)
        self.assertIn("no 'ecosystem.nupm.lint' declared", self.stdout)
        with (
            mock.patch("nupm.smart.declared_task", return_value="ruff check"),
            mock.patch("nupm.smart._run_shell", return_value=1),
        ):
            rc = self._call(commands.cmd_lint, software=None)
        self.assertEqual(rc, 1)

    def test_self_update_harden_and_lock(self):
        with mock.patch("nupm.selfupdate.do_self_update", return_value=0) as su:
            rc = self._call(commands.cmd_self_update, registry="http://r")
        self.assertEqual(rc, 0)
        su.assert_called_once_with("http://r")
        with mock.patch("nupm.harden.harden_project") as hp:
            hp.return_value = mock.Mock(failed=True)
            with mock.patch("nupm.harden.render_report", return_value="REPORT"):
                rc = self._call(commands.cmd_harden, path=str(self.td),
                                registry="", no_workspace=True)
        self.assertEqual(rc, 1)
        self.assertIn("REPORT", self.stdout)
        rc = self._call(commands.cmd_lock, path=str(self.td), action="hash")
        self.assertEqual(rc, 1)
        self.assertIn("No lockfile found", self.stderr)
        good = mock.Mock()
        good.packages = {}
        good.version = 2
        good.platform = "linux"
        good.arch = "x86_64"
        good.python = "3.13"
        good.generated_at = "2026-01-01"
        good.verify_checksums.return_value = []
        good.verify_content_hash.return_value = []
        good.compute_content_hash.return_value = "0" * 64
        with mock.patch.object(commands, "Lockfile") as lf:
            lf.load.return_value = good
            for action in ("hash", "show", "verify"):
                with self.subTest(action=action):
                    self._reset()
                    rc = self._call(commands.cmd_lock, path=str(self.td),
                                    action=action)
                    self.assertEqual(rc, 0)
            self.assertIn("lock: OK", self.stdout)
        lock = mock.Mock()
        lock.packages = {}
        lock.verify_checksums.return_value = ["bad checksum"]
        lock.verify_content_hash.return_value = ["bad hash"]
        with mock.patch.object(commands, "Lockfile") as lf:
            lf.load.return_value = lock
            self._reset()
            rc = self._call(commands.cmd_lock, path=str(self.td), action="verify")
        self.assertEqual(rc, 1)
        self.assertIn("2 problem(s)", self.stdout)


class TestSbomLicensesCompletion(_Base):
    def test_sbom_component_map_variants(self):
        cyclonedx = self.td / "cdx.json"
        cyclonedx.write_text(json.dumps({"bomFormat": "CycloneDX",
                                         "components": [{"name": "curl",
                                                         "version": "1.0"}]}))
        self.assertEqual(commands._sbom_component_map(cyclonedx),
                         {"curl": "1.0"})
        spdx = self.td / "spdx.json"
        spdx.write_text(json.dumps({"spdxVersion": "SPDX-2.3",
                                    "packages": [{"name": "git",
                                                  "versionInfo": "2.0"}]}))
        self.assertEqual(commands._sbom_component_map(spdx), {"git": "2.0"})
        self._lock(packages={"lang:curl": {"name": "curl", "version": "1.0.0",
                                            "kind": "lang", "checksum": "x"}})
        self.assertIn("curl", commands._sbom_component_map(
            self.td / "novium.lock.json"))
        bad = self.td / "bad.json"
        bad.write_text("{oops", encoding="utf-8")
        with self.assertRaises(ValueError):
            commands._sbom_component_map(bad)
        plain = self.td / "plain.json"
        plain.write_text("{}", encoding="utf-8")
        self.assertIsInstance(commands._sbom_component_map(plain), dict)
        self._manifest()
        self.assertIsInstance(commands._sbom_component_map(self.td), dict)
        # Directory without a manifest falls back to a synthetic one.
        empty = self.td / "empty"
        empty.mkdir()
        self.assertIsInstance(commands._sbom_component_map(empty), dict)

    def test_sbom_diff_branches(self):
        before = self.td / "before.json"
        after = self.td / "after.json"
        before.write_text(json.dumps({"bomFormat": "CycloneDX", "components": [
            {"name": "curl", "version": "1.0"},
            {"name": "git", "version": "1.0"}]}), encoding="utf-8")
        after.write_text(json.dumps({"bomFormat": "CycloneDX", "components": [
            {"name": "curl", "version": "2.0"},
            {"name": "zlib", "version": "1.0"}]}), encoding="utf-8")
        args = {"path": str(self.td), "format": "cyclonedx", "timestamp": False,
                    "diff": [str(before), str(after)], "workspace": False, "json": True,
                    "out": ""}
        rc = self._call(commands.cmd_sbom, **args)
        self.assertEqual(rc, 1)
        payload = json.loads(self.stdout)
        self.assertEqual([a["name"] for a in payload["added"]], ["zlib"])
        self.assertEqual([r["name"] for r in payload["removed"]], ["git"])
        self.assertEqual(payload["changed"][0]["name"], "curl")
        self._reset()
        args["json"] = False
        rc = self._call(commands.cmd_sbom, **args)
        self.assertEqual(rc, 1)
        self.assertIn("[+] zlib", self.stdout)
        self.assertIn("[-] git", self.stdout)
        self.assertIn("[~] curl 1.0 -> 2.0", self.stdout)
        self._reset()
        args["diff"] = [str(before), str(before)]
        rc = self._call(commands.cmd_sbom, **args)
        self.assertEqual(rc, 0)
        self.assertIn("(no dependency changes)", self.stdout)
        bad = self.td / "bad.json"
        bad.write_text("{oops", encoding="utf-8")
        self._reset()
        args["diff"] = [str(bad), str(after)]
        rc = self._call(commands.cmd_sbom, **args)
        self.assertEqual(rc, 1)
        self.assertIn("nupm sbom --diff", self.stderr)

    def test_sbom_single_spdx_and_output_file(self):
        self._manifest()
        doc = {"components": [{"name": "app"}]}
        with mock.patch("nupm.sbom.build_spdx", return_value=doc) as spdx:
            rc = self._call(commands.cmd_sbom, path=str(self.td), format="spdx",
                            timestamp=True, diff=None, workspace=False,
                            json=False, out="")
        self.assertEqual(rc, 0)
        self.assertEqual(json.loads(self.stdout)["components"][0]["name"], "app")
        self.assertTrue(spdx.call_args.kwargs["timestamp"])
        self._reset()
        out = self.td / "sbom.json"
        with mock.patch("nupm.sbom.build_sbom", return_value=doc):
            rc = self._call(commands.cmd_sbom, path=str(self.td),
                            format="cyclonedx", timestamp=False, diff=None,
                            workspace=False, json=False, out=str(out))
        self.assertEqual(rc, 0)
        self.assertIn("wrote cyclonedx SBOM", self.stdout)
        self.assertTrue(out.is_file())

    def test_sbom_no_lockfile_manifest_error_and_workspace(self):
        self._manifest()
        with mock.patch("nupm.commands.Lockfile.load", return_value=None):
            self._reset()
            rc = self._call(commands.cmd_sbom, path=str(self.td),
                            format="cyclonedx", timestamp=False, diff=None,
                            workspace=False, json=False, out="")
        self.assertEqual(rc, 0)
        self.assertIn("no lockfile found", self.stderr)
        (self.td / "novium.json").write_text('{"name": "bad"}', encoding="utf-8")
        self._reset()
        rc = self._call(commands.cmd_sbom, path=str(self.td), format="cyclonedx",
                        timestamp=False, diff=None, workspace=False, json=False,
                        out="")
        self.assertEqual(rc, 1)
        self.assertIn("nupm sbom:", self.stderr)
        ws = mock.Mock()
        ws.members = {}
        ws.config = {}
        ws.root = self.td
        with mock.patch("nupm.workspace.WorkspaceManager", return_value=ws):
            self._reset()
            rc = self._call(commands.cmd_sbom, path=str(self.td),
                            format="cyclonedx", timestamp=False, diff=None,
                            workspace=True, json=False, out="")
        self.assertEqual(rc, 1)
        self.assertIn("no workspace members", self.stderr)
        mem = mock.Mock()
        mem.manifest = NoviumManifest(name="m", version="1.0.0")
        mem.path = self.td
        ws.members = {"m": mem}
        with (
            mock.patch("nupm.workspace.WorkspaceManager", return_value=ws),
            mock.patch("nupm.sbom.build_workspace",
                       return_value={"components": [1, 2]}),
        ):
            self._reset()
            rc = self._call(commands.cmd_sbom, path=str(self.td),
                            format="cyclonedx", timestamp=False, diff=None,
                            workspace=True, json=False, out="")
        self.assertEqual(rc, 0)
        self.assertEqual(len(json.loads(self.stdout)["components"]), 2)

    def test_license_policy_loading(self):
        pol = commands._load_license_policy(self.td)
        self.assertEqual(pol, {"allow": [], "deny": [], "strict": False})
        d = self.td / ".novium"
        d.mkdir()
        (d / "policy.json").write_text(json.dumps({
            "licenses": {"allow": "MIT, Apache-2.0", "deny": ["GPL"],
                         "strict": True}}), encoding="utf-8")
        pol = commands._load_license_policy(self.td)
        self.assertEqual(pol["allow"], ["MIT", "Apache-2.0"])
        self.assertEqual(pol["deny"], ["GPL"])
        self.assertTrue(pol["strict"])
        (d / "policy.json").write_text("{oops", encoding="utf-8")
        self._manifest(policy={"licenses": {"allow": ["BSD"], "strict": False}})
        pol = commands._load_license_policy(self.td)
        self.assertEqual(pol["allow"], ["BSD"])
        self.assertEqual(commands._split_csv(("a", " b ", "")), ["a", "b"])

    def test_licenses_branches(self):
        rows = [{"name": "app", "version": "1", "kind": "lang",
                 "license": "MIT", "root": True},
                {"name": "curl", "version": "8", "kind": "lang",
                 "license": "UNKNOWN", "root": False}]
        (self.td / "novium.json").write_text('{"name": "bad"}', encoding="utf-8")
        rc = self._call(commands.cmd_licenses, path=str(self.td), json=False,
                        allow="", deny="", strict=False)
        self.assertEqual(rc, 1)
        self.assertIn("nupm licenses:", self.stderr)
        self._manifest()
        with (
            mock.patch("nupm.sbom.license_report", return_value=rows),
            mock.patch("nupm.sbom.evaluate_license_policy",
                       return_value=[{"name": "curl", "version": "8",
                                      "reason": "UNKNOWN not allowed"}]),
        ):
            rc = self._call(commands.cmd_licenses, path=str(self.td), json=True,
                            allow="MIT", deny="", strict=True)
            self.assertEqual(rc, 1)
            payload = json.loads(self.stdout)
            self.assertEqual(payload["unknown"], 1)
            self.assertTrue(payload["policy"]["strict"])
            self._reset()
            rc = self._call(commands.cmd_licenses, path=str(self.td), json=False,
                            allow="", deny="", strict=False)
        self.assertEqual(rc, 1)
        self.assertIn("[POLICY] curl", self.stdout)
        self.assertIn("license policy: 1 violation(s)", self.stdout)
        self.assertIn("component(s) declare no license", self.stdout)

    def test_completion_success_and_value_error(self):
        with mock.patch("nupm.completion.render", return_value="SCRIPT"):
            rc = self._call(commands.cmd_completion, shell="bash")
        self.assertEqual(rc, 0)
        self.assertEqual(self.stdout, "SCRIPT")
        self._reset()
        with mock.patch("nupm.completion.render", side_effect=ValueError("bad shell")):
            rc = self._call(commands.cmd_completion, shell="fish")
        self.assertEqual(rc, 2)
        self.assertIn("nupm completion: bad shell", self.stderr)


class TestCiEnvSigningRegister(_Base):
    def _ci_args(self, **kw):
        base = {"path": str(self.td), "registry": "", "json": False, "offline": False,
                    "frozen": False, "no_build": True, "no_test": True, "no_sbom": True,
                    "no_audit": True, "no_harden": True, "no_workspace": True, "tier": "quick"}
        base.update(kw)
        return self._ns(**base)

    def test_ci_all_skips_json_and_human(self):
        with mock.patch.object(commands, "execute_install", return_value=0):
            rc = commands.cmd_ci(self._ci_args(json=True))
            self.assertEqual(rc, 0)
            payload = json.loads(self.stdout)
            self.assertTrue(payload["ok"])
            self.assertTrue(all(s["status"] in ("pass", "skip")
                                for s in payload["stages"]))
            self._reset()
            rc = commands.cmd_ci(self._ci_args(json=False))
        self.assertEqual(rc, 0)
        self.assertIn("ci: PASS", self.stdout)
        self.assertIn("[PASS] sync", self.stdout)

    def test_ci_stages_fail_and_no_lockfile(self):
        self._manifest()
        with (
            mock.patch.object(commands, "execute_install", return_value=4),
            mock.patch("nupm.actions.do_build", return_value=1),
            mock.patch("nupm.smart.declared_task", return_value="false"),
            mock.patch("nupm.smart._run_shell", return_value=2),
            mock.patch("nupm.harden.harden_project") as harden,
            mock.patch("nupm.sbom.build_sbom", return_value={"components": []}),
            mock.patch.object(commands, "Lockfile"),
        ):
            commands.Lockfile.load.return_value = None
            harden.return_value = mock.Mock(failed=True, findings=["f"])
            rc = commands.cmd_ci(self._ci_args(json=True, no_build=False,
                                               no_test=False, no_harden=False,
                                               no_sbom=False, no_audit=False))
        self.assertEqual(rc, 1)
        payload = json.loads(self.stdout)
        stages = {s["stage"]: s for s in payload["stages"]}
        self.assertEqual(stages["sync"]["status"], "fail")
        self.assertEqual(stages["build"]["status"], "fail")
        self.assertEqual(stages["test"]["detail"], "rc=2 (declared task)")
        self.assertEqual(stages["harden"]["status"], "fail")
        self.assertEqual(stages["lock"]["status"], "skip")
        self.assertEqual(stages["audit"]["status"], "skip")
        self.assertEqual(stages["sbom"]["status"], "pass")

    def test_ci_audit_error_and_no_declared_test(self):
        from nupm.audit import AuditError
        lock = mock.Mock()
        lock.packages = {}
        lock.verify_checksums.return_value = []
        lock.verify_content_hash.return_value = []
        with (
            mock.patch.object(commands, "execute_install", return_value=0),
            mock.patch("nupm.smart.declared_task", return_value=""),
            mock.patch("nupm.harden.harden_project") as harden,
            mock.patch("nupm.sbom.build_sbom", side_effect=OSError("no sbom")),
            mock.patch("nupm.audit.load_advisories",
                       side_effect=AuditError("no advisories")),
            mock.patch.object(commands, "Lockfile") as lf,
            mock.patch.object(commands, "WorkspaceManager") as ws,
        ):
            lf.load.return_value = lock
            ws.return_value.root = self.td
            harden.return_value = mock.Mock(failed=False, findings=[])
            rc = commands.cmd_ci(self._ci_args(json=True, no_test=False,
                                               no_harden=False, no_sbom=False,
                                               no_audit=False))
        self.assertEqual(rc, 1)
        stages = {s["stage"]: s for s in json.loads(self.stdout)["stages"]}
        self.assertEqual(stages["test"]["status"], "skip")
        self.assertEqual(stages["audit"]["status"], "fail")
        self.assertIn("no advisories", stages["audit"]["detail"])
        self.assertEqual(stages["sbom"]["status"], "fail")

    def _env_args(self, **kw):
        base = {"action": "show", "path": ".", "venv": False, "dry_run": False,
                    "extra": []}
        base.update(kw)
        return self._ns(**base)

    def test_env_extra_parsing_and_create(self):
        descriptor = mock.Mock()
        descriptor.to_dict.return_value = {"project": "app"}
        descriptor.packages = []
        descriptor.venv = None
        descriptor.prepend = {}
        mgr = mock.Mock()
        mgr.env_dir = self.td / "env"
        mgr.create.return_value = (descriptor, None)
        with (
            mock.patch("nupm.env.EnvironmentManager", return_value=mgr) as em,
            mock.patch("nupm.env.apply_to_environ", return_value={}),
        ):
            rc = commands.cmd_env(self._env_args(action="create", dry_run=True,
                                                  extra=["--path", str(self.td),
                                                         "--venv", "--dry-run"]))
            self.assertEqual(rc, 0)
            self.assertEqual(json.loads(self.stdout), {"project": "app"})
            self.assertTrue(em.call_args.args[0] == self.td.resolve())
            self.assertTrue(mgr.create.call_args.kwargs["venv"])
            self._reset()
            rc = commands.cmd_env(self._env_args(action="create", extra=[
                f"--path={self.td}", "--"]))
        self.assertEqual(rc, 0)
        self.assertIn("Environment materialized", self.stdout)
        self.assertIn("Activate with:", self.stdout)

    def test_env_show_activate_missing_and_ok(self):
        mgr = mock.Mock()
        mgr.env_dir = self.td / "env"
        mgr.load_descriptor.return_value = None
        with mock.patch("nupm.env.EnvironmentManager", return_value=mgr):
            rc = commands.cmd_env(self._env_args(action="show"))
            self.assertEqual(rc, 1)
            self.assertIn("No environment", self.stderr)
            self._reset()
            rc = commands.cmd_env(self._env_args(action="activate"))
            self.assertEqual(rc, 1)
            self._reset()
            mgr.load_descriptor.return_value = {
                "project": "app", "platform": "linux", "arch": "x64",
                "env_dir": "env", "venv": ".venv", "set": {"B": "2", "A": "1"},
                "prepend": {"PATH": ["/a", "/b"]}}
            rc = commands.cmd_env(self._env_args(action="show"))
            self.assertEqual(rc, 0)
            self.assertIn("A, B", self.stdout)
            self.assertIn("/a", self.stdout)
            self._reset()
            rc = commands.cmd_env(self._env_args(action="activate"))
        self.assertEqual(rc, 0)
        self.assertIn("Run one of the following", self.stdout)

    def test_env_run_clean_and_unknown(self):
        mgr = mock.Mock()
        mgr.load_descriptor.return_value = {"project": "app"}
        descriptor = mock.Mock()
        descriptor.to_dict.return_value = {"project": "derived"}
        mgr.create.return_value = (descriptor, None)
        mgr.clean.return_value = True
        with (
            mock.patch("nupm.env.EnvironmentManager", return_value=mgr),
            mock.patch("nupm.env.apply_to_environ", return_value={}),
        ):
            rc = commands.cmd_env(self._env_args(action="run", extra=[]))
            self.assertEqual(rc, 2)
            self.assertIn("usage: nupm env run", self.stderr)
            self._reset()
            mgr.load_descriptor.return_value = None
            with mock.patch("subprocess.run",
                            return_value=mock.Mock(returncode=3)) as run:
                rc = commands.cmd_env(self._env_args(action="run",
                                                      extra=["--", "echo", "hi"]))
                self.assertEqual(rc, 3)
                self.assertEqual(run.call_args.args[0], ["echo", "hi"])
                self.assertIn("derived one", self.stdout)
            self._reset()
            mgr.load_descriptor.return_value = None
            with mock.patch("subprocess.run", side_effect=FileNotFoundError("gone")):
                rc = commands.cmd_env(self._env_args(action="run",
                                                      extra=["echo"]))
            self.assertEqual(rc, 1)
            self.assertIn("nupm env run: gone", self.stderr)
            self._reset()
            rc = commands.cmd_env(self._env_args(action="clean"))
            self.assertEqual(rc, 0)
            self.assertIn("Environment removed", self.stdout)
            self._reset()
            mgr.clean.return_value = False
            rc = commands.cmd_env(self._env_args(action="clean"))
            self.assertEqual(rc, 0)
            self.assertIn("No environment to remove", self.stdout)
            self._reset()
            rc = commands.cmd_env(self._env_args(action="bogus"))
        self.assertEqual(rc, 1)

    def test_keygen_and_sign_index(self):
        with mock.patch("nupm.signing.crypto_available", return_value=False):
            rc = self._call(commands.cmd_keygen, out="")
            self.assertEqual(rc, 2)
            self.assertIn("requires 'cryptography'", self.stderr)
        kp = mock.Mock(key_id="KID", private_key="PRIV", public_key="PUB")
        with (
            mock.patch("nupm.signing.crypto_available", return_value=True),
            mock.patch("nupm.signing.generate_keypair", return_value=kp),
        ):
            rc = self._call(commands.cmd_keygen, out=str(self.td / "keys"))
        self.assertEqual(rc, 0)
        self.assertIn("KID", self.stdout)
        self.assertTrue((self.td / "keys" / "novium-signing.key").is_file())
        with mock.patch("nupm.signing.crypto_available", return_value=False):
            rc = self._call(commands.cmd_sign_index, registry_dir=str(self.td),
                            key="k", publisher="")
        self.assertEqual(rc, 2)
        with mock.patch("nupm.signing.crypto_available", return_value=True):
            rc = self._call(commands.cmd_sign_index, registry_dir=str(self.td),
                            key="k", publisher="")
            self.assertEqual(rc, 1)
            self.assertIn("no registry.json", self.stderr)
            (self.td / "registry.json").write_text("{}", encoding="utf-8")
            self._reset()
            rc = self._call(commands.cmd_sign_index, registry_dir=str(self.td),
                            key="k", publisher="")
            self.assertEqual(rc, 1)
            self.assertIn("signing key not found", self.stderr)
            (self.td / "k").write_text("KEY", encoding="utf-8")
            self._reset()
            with mock.patch("nupm.signing.sign_index", return_value={"signed": 1}):
                rc = self._call(commands.cmd_sign_index,
                                registry_dir=str(self.td), key="k",
                                publisher="me")
        self.assertEqual(rc, 0)
        self.assertIn("signed", self.stdout)
        self.assertEqual(json.loads((self.td / "registry.json").read_text()),
                         {"signed": 1})

    def test_trust_all_actions(self):
        from nupm.signing import TrustError
        store = mock.Mock()
        store.path = self.td / "trust.json"
        store.as_dict.return_value = {"publishers": {}, "keys": {}}
        with mock.patch("nupm.signing.default_trust_store", return_value=store):
            rc = self._call(commands.cmd_trust, action="list", publisher="",
                            key="")
            self.assertEqual(rc, 0)
            self.assertIn("(empty)", self.stdout)
            self._reset()
            store.as_dict.return_value = {"publishers": {"me": "KID"}, "keys": {}}
            rc = self._call(commands.cmd_trust, action="list", publisher="",
                            key="")
            self.assertEqual(rc, 0)
            self.assertIn("me -> KID", self.stdout)
            self._reset()
            rc = self._call(commands.cmd_trust, action="add", publisher="",
                            key="")
            self.assertEqual(rc, 2)
            store.pin_publisher.return_value = "KID"
            rc = self._call(commands.cmd_trust, action="add", publisher="me",
                            key="PUB")
            self.assertEqual(rc, 0)
            self.assertIn("pinned publisher me -> KID", self.stdout)
            self._reset()
            rc = self._call(commands.cmd_trust, action="rotate", publisher="",
                            key="")
            self.assertEqual(rc, 2)
            store.rotate_publisher.side_effect = TrustError("no pin")
            rc = self._call(commands.cmd_trust, action="rotate", publisher="me",
                            key="PUB")
            self.assertEqual(rc, 1)
            self.assertIn("no pin", self.stderr)
            self._reset()
            store.rotate_publisher.side_effect = None
            store.rotate_publisher.return_value = ("KID", "KID")
            rc = self._call(commands.cmd_trust, action="rotate", publisher="me",
                            key="PUB")
            self.assertEqual(rc, 0)
            self.assertIn("no change", self.stdout)
            self._reset()
            store.rotate_publisher.return_value = ("OLD", "NEW")
            rc = self._call(commands.cmd_trust, action="rotate", publisher="me",
                            key="PUB")
            self.assertEqual(rc, 0)
            self.assertIn("OLD -> NEW", self.stdout)
            self._reset()
            rc = self._call(commands.cmd_trust, action="remove", publisher="")
            self.assertEqual(rc, 2)
            store.remove_publisher.return_value = True
            rc = self._call(commands.cmd_trust, action="remove", publisher="me")
            self.assertEqual(rc, 0)
            self.assertIn("removed me", self.stdout)
            self._reset()
            store.remove_publisher.return_value = False
            rc = self._call(commands.cmd_trust, action="remove", publisher="me")
            self.assertEqual(rc, 0)
            self.assertIn("no pin for me", self.stdout)
            self._reset()
            rc = self._call(commands.cmd_trust, action="bogus", publisher="",
                            key="")
        self.assertEqual(rc, 2)

    def test_register_commands(self):
        src = mock.Mock()
        src.name = "src"
        src.source = "/tmp/src"
        src.checksum = "abcdefghijkl"
        src.kind = "local"
        src.used_by = []
        src.last_synced = ""
        with mock.patch.object(commands, "register_source",
                               side_effect=ValueError("missing")):
            rc = self._call(commands.cmd_register_local, name="n", path="/bad")
            self.assertEqual(rc, 1)
            self.assertIn("nupm register-local", self.stderr)
            self._reset()
            rc = self._call(commands.cmd_register_cloud, name="n",
                            url="http://bad")
        self.assertEqual(rc, 1)
        self.assertIn("nupm register-cloud", self.stderr)
        with mock.patch.object(commands, "register_source", return_value=src):
            self._reset()
            rc = self._call(commands.cmd_register_local, name="n", path="/ok")
            self.assertEqual(rc, 0)
            self.assertIn("Registered local source", self.stdout)
            self._reset()
            rc = self._call(commands.cmd_register_cloud, name="n",
                            url="http://ok")
        self.assertEqual(rc, 0)
        self.assertIn("Registered cloud source", self.stdout)
        with (
            mock.patch.object(commands, "list_sources", side_effect=[[], [src]]),
            mock.patch.object(commands, "sync_sources", return_value=0) as sync,
            mock.patch.object(commands, "remove_source",
                              side_effect=[True, False]),
            mock.patch.object(commands.time, "sleep",
                              side_effect=KeyboardInterrupt),
        ):
            self._reset()
            rc = self._call(commands.cmd_register, action="list")
            self.assertEqual(rc, 0)
            self.assertIn("No registered sources", self.stdout)
            self._reset()
            rc = self._call(commands.cmd_register, action="list")
            self.assertEqual(rc, 0)
            self.assertIn("Registered sources", self.stdout)
            self._reset()
            rc = self._call(commands.cmd_register, action="sync", json=True)
            self.assertEqual(rc, 0)
            sync.assert_called_once_with(json_out=True)
            self._reset()
            rc = self._call(commands.cmd_register, action="watch", interval=0,
                            json=False)
            self.assertEqual(rc, 0)
            self.assertIn("watch stopped", self.stdout)
            self._reset()
            rc = self._call(commands.cmd_register, action="remove", name="")
            self.assertEqual(rc, 2)
            rc = self._call(commands.cmd_register, action="remove", name="n")
            self.assertEqual(rc, 0)
            self.assertIn("removed source", self.stdout)
            self._reset()
            rc = self._call(commands.cmd_register, action="remove", name="n")
            self.assertEqual(rc, 1)
            self._reset()
            rc = self._call(commands.cmd_register, action="bogus")
        self.assertEqual(rc, 2)

    def test_why_not(self):
        rc = self._call(commands.cmd_why_not, spec="", path=".", registry="",
                        json=False)
        self.assertEqual(rc, 2)
        self.assertIn("a spec is required", self.stderr)
        with mock.patch("nupm.why.explain", return_value="EXPLAIN"):
            rc = self._call(commands.cmd_why_not, spec="curl@8", path=".",
                            registry="", json=False)
            self.assertEqual(rc, 0)
            self.assertEqual(self.stdout.strip(), "EXPLAIN")
        self._reset()
        with mock.patch("nupm.why.explain_spec", return_value={"ok": True}):
            rc = self._call(commands.cmd_why_not, spec="curl@8", path=".",
                            registry="", json=True)
        self.assertEqual(rc, 0)
        self.assertTrue(json.loads(self.stdout)["ok"])


class TestParserHelpers(_Base):
    def test_signature_and_common_install_flags(self):
        p = argparse.ArgumentParser()
        # _add_common_install_flags already registers the signature flags.
        commands._add_common_install_flags(p)
        commands._add_frozen_flag(p)
        args = p.parse_args([])
        self.assertFalse(args.require_signature)
        self.assertEqual(args.publisher_key, "")
        self.assertFalse(args.dry_run)
        self.assertFalse(args.json)
        self.assertFalse(args.frozen)
        self.assertEqual(args.to, "")
        args = p.parse_args([
            "--require-signature", "--publisher-key", "KEY", "--dry-run",
            "--json", "--offline", "--yes", "--interactive", "--missing-only",
            "--to", "dest", "--from-file", "f", "--reinstall", "--target", "t",
            "--frozen",
        ])
        flags = commands._install_flags(args)
        self.assertTrue(flags["require_signature"])
        self.assertEqual(flags["publisher_key"], "KEY")
        self.assertTrue(flags["dry_run"])
        self.assertTrue(flags["json_out"])
        self.assertTrue(flags["frozen"])
        self.assertTrue(flags["offline"])
        self.assertEqual(flags["install_to"], "dest")
        self.assertEqual(flags["from_file"], "f")
        self.assertEqual(flags["target"], "t")
        self.assertTrue(flags["reinstall"])
        self.assertTrue(flags["auto_install"])
        self.assertTrue(flags["interactive"])
        self.assertTrue(flags["missing_only"])
        self.assertTrue(flags["allow_source"])
        self.assertEqual(commands._signature_kwargs(args)["publisher_key"], "KEY")


class TestResidualBranches(_Base):
    def _args(self, **kw):
        base = {"urls": [], "algo": "sha256", "sha256": "", "checksum": "",
                    "stdout": False, "timeout": 30, "max_bytes": 0, "no_resume": False,
                    "out": "", "json": False, "jobs": 1}
        base.update(kw)
        return self._ns(**base)

    def _ci_args(self, **kw):
        base = {"path": str(self.td), "registry": "", "json": False, "offline": False,
                    "frozen": False, "no_build": True, "no_test": True, "no_sbom": True,
                    "no_audit": True, "no_harden": True, "no_workspace": True,
                    "tier": "quick"}
        base.update(kw)
        return self._ns(**base)

    def _repair_args(self, **kw):
        base = {"path": str(self.td), "registry": "", "yes": False, "no_verify": False,
                    "check": False, "dry_run": False, "json": False, "no_source": False,
                    "jobs": 8, "frozen": False, "offline": False}
        base.update(kw)
        return self._ns(**base)

    def test_outdated_rows_direct(self):
        self._manifest(dependencies={"curl": {"version": ">=8.0.0"}})
        self._lock(packages={"lang:curl": {"name": "curl", "version": "8.0.0",
                                            "kind": "lang", "checksum": "x"}})
        cache = mock.Mock()
        cache.list_packages.return_value = []
        idx = {"curl": {"8.0.0": {"kind": "lang"}, "9.0.0": {"kind": "lang"}}}
        with (
            mock.patch.object(commands, "PackageCache", return_value=cache),
            mock.patch.object(commands, "_load_registry_index",
                              return_value=idx),
        ):
            rows = commands._outdated_rows(self.td, "")
            self.assertTrue(any("UPDATE AVAILABLE" in r and "9.0.0" in r
                                for r in rows))
            self._reset()
            with mock.patch.object(commands, "_load_registry_index",
                                   return_value={}):
                rows = commands._outdated_rows(self.td, "")
            self.assertIn("no registry data", rows[0])
            with mock.patch.object(commands, "_load_registry_index",
                                   return_value={"curl": {"1.0.0": {}}}):
                rows = commands._outdated_rows(self.td, "")
            self.assertIn("NO version satisfies", rows[0])
            # (not locked) and local-cache injection into the registry index.
            (self.td / "novium.lock.json").unlink()
            pkg = CachedPackage(name="curl", version=SemVer.parse("8.5.0"),
                                kind="lang", path=self.td / "curl", checksum="x",
                                metadata={"dependencies": {}})
            cache.list_packages.return_value = [pkg]
            rows = commands._outdated_rows(self.td, "")
            self.assertIn("(not locked)", rows[0])

    def test_repair_rmtree_exception_ignored(self):
        self._lock(packages={"lang:curl": {"name": "curl", "version": "1.0.0",
                                            "kind": "lang", "checksum":
                                            "expected"}})
        pkg = self.td / "installed" / "curl"
        pkg.mkdir(parents=True)
        (pkg / ".novium-package.json").write_text(
            json.dumps({"checksum": "expected"}), encoding="utf-8")
        cache = mock.Mock()
        cache.package_path.return_value = pkg
        with (
            mock.patch.object(commands, "PackageCache", return_value=cache),
            mock.patch("nupm.cas.hash_tree", return_value="different"),
            mock.patch.object(commands.shutil, "rmtree",
                              side_effect=OSError("locked")),
            mock.patch.object(commands, "execute_install", return_value=0),
            mock.patch.object(commands, "_materialize_environment"),
        ):
            rc = commands.cmd_repair(self._repair_args(yes=True))
        self.assertEqual(rc, 0)

    def test_profile_remove_global_bad_manifest_and_global_json(self):
        self._manifest()
        gp = self.td / "globals.json"
        gp.write_text("{oops", encoding="utf-8")
        gp_mock = mock.Mock()
        gp_mock.is_file.return_value = True
        gp_mock.read_text.side_effect = OSError("bad")
        with mock.patch("nupm.profiles.GLOBAL_PROFILES_FILE", gp_mock):
            rc = self._call(commands.cmd_profile, action="remove", name="x")
        self.assertEqual(rc, 1)
        # Manifest-load failure is suppressed.
        with (
            mock.patch.object(commands.NoviumManifest, "load",
                              side_effect=OSError("bad manifest")),
            mock.patch("nupm.profiles.GLOBAL_PROFILES_FILE",
                       self.td / "missing.json"),
        ):
            self._reset()
            rc = self._call(commands.cmd_profile, action="remove", name="x")
        self.assertEqual(rc, 1)

    def test_bundle_datetime_failure_and_confirm_yes(self):
        with mock.patch("datetime.datetime") as dt:
            dt.now.side_effect = OSError("no clock")
            rc = self._call(commands.cmd_bundle, path=str(self.td),
                            action="create", name="b", specs=["curl"],
                            force=False)
        self.assertEqual(rc, 0)
        self.assertIn("created 'b'", self.stdout)
        with (
            mock.patch.object(commands.sys.stdin, "isatty", return_value=True),
            mock.patch("builtins.input", return_value="YES"),
        ):
            self._reset()
            rc = self._call(commands.cmd_bundle, path=str(self.td),
                            action="remove", name="b", yes=False)
        self.assertEqual(rc, 0)
        self.assertIn("removed 'b'", self.stdout)

    def test_fix_interactive_yes_and_rmtree_failure(self):
        self._manifest()
        self._lock(manifestFingerprint="stale")
        res_cache = self.td / ".novium" / "resolution-cache"
        res_cache.mkdir(parents=True)
        (res_cache / "junk").write_text("x", encoding="utf-8")
        mgr = mock.Mock()
        mgr.env_dir = self.td / "no-env"
        with (
            mock.patch.object(commands, "EnvironmentManager", return_value=mgr),
            mock.patch.object(commands, "execute_install", return_value=0),
            mock.patch.object(commands, "_materialize_environment"),
            mock.patch.object(commands.sys.stdin, "isatty", return_value=True),
            mock.patch("builtins.input", return_value="y"),
            mock.patch.object(commands.shutil, "rmtree",
                              side_effect=OSError("locked")),
        ):
            rc = self._call(commands.cmd_fix, path=str(self.td), yes=False,
                            registry="")
        self.assertEqual(rc, 1)
        self.assertIn("cache clear failed", self.stderr)

    def test_config_set_defaults_to_home_xdg(self):
        home = self.td / "home"
        with (
            mock.patch("nupm.config.DEFAULTS", {"jobs": 8}),
            mock.patch("nupm.config.load_config", return_value={}),
            mock.patch("pathlib.Path.home", return_value=home),
        ):
            rc = self._call(commands.cmd_config, action="set", key="jobs",
                            value="12")
        self.assertEqual(rc, 0)
        self.assertEqual((home / ".config" / "nupm" / "nupm.conf").read_text(),
                         "jobs = 12\n")

    def test_export_dry_run_human_and_import_dry_run_human(self):
        self._manifest()
        self._lock(packages={"lang:curl": {"name": "curl", "version": "1.0.0",
                                            "kind": "lang", "checksum": "x"}})
        self._reset()
        rc = self._call(commands.cmd_export, path=str(self.td), out="",
                        dry_run=True, json=False)
        self.assertEqual(rc, 0)
        self.assertIn("[would] novium.json", self.stdout)
        archive = self.td / "a.tar.gz"
        with tarfile.open(archive, "w:gz") as tf:
            info = tarfile.TarInfo("novium.json")
            info.size = 2
            tf.addfile(info, io.BytesIO(b"{}"))
        self._reset()
        rc = self._call(commands.cmd_import, path=str(self.td),
                        file=str(archive), json=False, dry_run=True)
        self.assertEqual(rc, 0)
        self.assertIn("Import dry-run: 1 member(s)", self.stdout)
        self.assertIn("[would] novium.json", self.stdout)

    def test_audit_lockfile_ok_and_workspace_build_member(self):
        self._manifest()
        lock = mock.Mock()
        lock.packages = {}
        lock.verify_checksums.return_value = []
        with (
            mock.patch.object(commands, "Lockfile") as lf,
            mock.patch.object(commands, "WorkspaceManager") as wsm,
        ):
            lf.load.return_value = lock
            wsm.return_value.audit.return_value = []
            rc = self._call(commands.cmd_audit, json=False, no_vuln=True)
            self.assertEqual(rc, 0)
            self.assertIn("lockfile: OK (0 package(s))", self.stdout)
            self._reset()
            present = mock.Mock(key="a", path=self.td)
            ws = mock.Mock()
            ws.members = {"a": present}
            ws.topo_order.return_value = ["a"]
            ws.build_selected.return_value = {}
            wsm.return_value = ws
            rc = self._call(commands.cmd_workspace, path=str(self.td),
                            action="install", members="", member="a")
            self.assertEqual(rc, 0)
            self._reset()
            rc = self._call(commands.cmd_workspace, path=str(self.td),
                            action="build", members="", member="a",
                            profile="release")
        self.assertEqual(rc, 0)

    def test_fetch_human_failure_info_no_advisory_tree_fallback(self):
        with mock.patch("nupm.downloader.download", side_effect=OSError("nope")):
            rc = commands.cmd_fetch(self._args(urls=["https://x"], out="",
                                                json=False))
        self.assertEqual(rc, 1)
        self.assertIn("FAILED https://x: nope", self.stderr)
        pkg = CachedPackage(name="curl", version=SemVer.parse("1.0.0"),
                            kind="lang", path=self.td / "curl", checksum="x",
                            metadata={})
        with mock.patch.object(commands, "PackageCache") as cache:
            cache.return_value.list_packages.return_value = [pkg]
            self._reset()
            rc = self._call(commands.cmd_info, package="curl", registry="")
        self.assertEqual(rc, 0)
        self.assertIn("Advisory:     none known", self.stdout)
        self._manifest()
        self._lock(packages={"lang:curl": {"name": "curl", "version": "1.0.0",
                                            "kind": "lang", "checksum": "x"}})
        self._reset()
        rc = self._call(commands.cmd_tree)
        self.assertEqual(rc, 0)
        self.assertIn("[lang] curl v1.0.0", self.stdout)

    def test_verify_lockfile_problems_and_git_init_no_newline(self):
        self._manifest()
        lock = mock.Mock()
        lock.packages = {"lang:curl": LockEntry(
            name="curl", version=SemVer.parse("1.0.0"), kind="lang",
            source="", checksum="x", dependencies={}, options={})}
        lock.verify_checksums.return_value = ["bad checksum"]
        with (
            mock.patch.object(commands, "Lockfile") as lf,
            mock.patch("nupm.cache.local_store_dir",
                       return_value=self.td / "absent"),
        ):
            lf.load.return_value = lock
            self._reset()
            rc = self._call(commands.cmd_verify)
        self.assertEqual(rc, 1)
        self.assertIn("[LOCKFILE] bad checksum", self.stdout)
        with mock.patch("subprocess.run", return_value=mock.Mock(returncode=0)):
            (self.td / ".gitignore").write_text("existing", encoding="utf-8")
            self._reset()
            rc = self._call(commands.cmd_git, action="init",
                            path=str(self.td))
        self.assertEqual(rc, 0)
        self.assertTrue((self.td / ".gitignore").read_text().startswith(
            "existing\n"))

    def test_x_bad_meta_and_local_store_fallback(self):
        src = self.td / "srcpkg"
        src.mkdir()
        (src / ".novium-package.json").write_text("{oops", encoding="utf-8")
        (src / "run").write_text("x", encoding="utf-8")
        cache = mock.Mock()
        cache.package_path.return_value = src
        with (
            mock.patch.object(commands, "PackageCache", return_value=cache),
            mock.patch("nupm.install.parse_package_spec",
                       return_value=("pkg", str(src), "lang")),
            mock.patch("subprocess.run",
                       return_value=mock.Mock(returncode=0)),
        ):
            rc = self._call(commands.cmd_x, package="pkg", extra=[], registry="")
        self.assertEqual(rc, 0)  # invalid meta -> version "*" -> 0.0.0
        # Registry path with cache miss falling back to the local store.
        store = self.td / "store" / "pkg"
        store.mkdir(parents=True)
        (store / "run").write_text("x", encoding="utf-8")
        entry = LockEntry(name="pkg", version=SemVer.parse("1.0.0"),
                          kind="lang", source="", checksum="x",
                          dependencies={}, options={})
        fake_lock = mock.Mock()
        fake_lock.packages = {"lang:pkg": entry}
        with (
            mock.patch.object(commands, "PackageCache", return_value=cache),
            mock.patch("nupm.install.parse_package_spec",
                       return_value=("pkg", "^1", "lang")),
            mock.patch("nupm.install.execute_install", return_value=0),
            mock.patch("nupm.lockfile.Lockfile.load", return_value=fake_lock),
            mock.patch("nupm.cache.local_store_dir", return_value=store),
            mock.patch("subprocess.run", return_value=mock.Mock(returncode=0)),
        ):
            self._reset()
            rc = self._call(commands.cmd_x, package="pkg", extra=[], registry="")
        self.assertEqual(rc, 0)

    def test_update_skip_missing_member_stamp_failure_and_simple_no_lock(self):
        self._manifest()
        missing = mock.Mock(key="m", path=self.td / "gone")
        ws = mock.Mock()
        ws.members = {"m": missing}
        with (
            mock.patch("nupm.workspace.WorkspaceManager", return_value=ws),
            mock.patch.object(commands, "_update_one") as one,
        ):
            rc = self._call(commands.cmd_update, registry="", dry_run=False,
                            json=False, background=False, package=None,
                            bump="patch", all=True)
            self.assertEqual(rc, 0)
            one.assert_not_called()
        with (
            mock.patch.object(commands, "execute_install", return_value=0),
            mock.patch("nupm.smart.stamp_lockfile", side_effect=OSError("x")),
        ):
            self._reset()
            rc = self._call(commands.cmd_update, registry="", dry_run=False,
                            json=False, background=False, package="curl",
                            bump="minor", all=False)
        self.assertEqual(rc, 0)
        with (
            mock.patch.object(commands, "execute_install", return_value=0) as ei,
        ):
            rc = commands._update_one(self.td, "", None, "minor", False, False)
        self.assertEqual(rc, 0)
        ei.assert_called_once()

    def test_action_handlers_with_resolved_member(self):
        with (
            mock.patch.object(commands, "_resolve_workspace_member",
                              return_value=self.td),
            mock.patch("nupm.selfupdate.maybe_self_update"),
            mock.patch("nupm.actions.do_build", return_value=0),
            mock.patch("nupm.actions.do_run", return_value=0),
            mock.patch("nupm.smart.declared_task", return_value="echo ok"),
            mock.patch("nupm.smart._run_shell", return_value=0),
        ):
            for handler in (commands.cmd_b, commands.cmd_r, commands.cmd_t,
                            commands.cmd_lint):
                with self.subTest(handler=handler.__name__):
                    self._reset()
                    rc = self._call(handler, software="member", registry="",
                                    tier="quick", only="", path=".",
                                    extra=[], no_sync=False, no_env=False)
                    self.assertEqual(rc, 0)
                    if handler is not commands.cmd_lint:
                        self.assertIn("targeting workspace member", self.stdout)

    def test_sbom_component_map_lockfile_none_and_workspace_skip(self):
        plain = self.td / "plain.json"
        plain.write_text("{}", encoding="utf-8")
        with (
            mock.patch("nupm.lockfile.Lockfile.load", return_value=None),
            self.assertRaises(ValueError),
        ):
            commands._sbom_component_map(plain)
        ws = mock.Mock()
        no_manifest = mock.Mock(manifest=None, key="x")
        mem = mock.Mock(manifest=NoviumManifest(name="m", version="1.0.0"),
                        path=self.td, key="m")
        ws.members = {"x": no_manifest, "m": mem}
        ws.config = {}
        ws.root = self.td
        with (
            mock.patch("nupm.workspace.WorkspaceManager", return_value=ws),
            mock.patch("nupm.sbom.build_workspace",
                       return_value={"components": [1]}),
        ):
            rc = self._call(commands.cmd_sbom, path=str(self.td),
                            format="cyclonedx", timestamp=False, diff=None,
                            workspace=True, json=False, out="")
        self.assertEqual(rc, 0)

    def test_licenses_clean_and_ci_stress_audit_success(self):
        self._manifest()
        rows = [{"name": "app", "version": "1", "kind": "lang",
                 "license": "MIT", "root": True}]
        with (
            mock.patch("nupm.sbom.license_report", return_value=rows),
            mock.patch("nupm.sbom.evaluate_license_policy", return_value=[]),
        ):
            rc = self._call(commands.cmd_licenses, path=str(self.td),
                            json=False, allow="", deny="", strict=False)
        self.assertEqual(rc, 0)
        # CI: stress fallback and successful audit.
        good_lock = Lockfile()
        good_lock.packages["lang:curl"] = LockEntry(
            name="curl", version=SemVer.parse("1.0.0"), kind="lang",
            source="", checksum="abc", dependencies={}, options={})
        good_lock.save(self.td)
        (self.td / "Novium Test framework" / "novium_stress").mkdir(parents=True)
        ws = mock.Mock()
        ws.root = self.td
        self._reset()
        with (
            mock.patch.object(commands, "execute_install", return_value=0),
            mock.patch("nupm.smart.declared_task", return_value=""),
            mock.patch.object(commands, "cmd_stress", return_value=0),
            mock.patch("nupm.audit.load_advisories", return_value=[]),
            mock.patch("nupm.audit.scan", return_value=[]),
            mock.patch("nupm.harden.harden_project") as harden,
            mock.patch("nupm.sbom.build_sbom", return_value={"components": []}),
            mock.patch.object(commands, "WorkspaceManager", return_value=ws),
        ):
            harden.return_value = mock.Mock(failed=False, findings=[])
            rc = commands.cmd_ci(self._ci_args(json=True, no_test=False,
                                               no_audit=False, no_harden=False,
                                               no_sbom=False))
        self.assertEqual(rc, 0)
        stages = {s["stage"]: s for s in json.loads(self.stdout)["stages"]}
        self.assertEqual(stages["test"]["detail"], "rc=0 (stress)")
        self.assertEqual(stages["audit"]["status"], "pass")

    def test_env_create_prepend_and_run_loaded(self):
        descriptor = mock.Mock()
        descriptor.packages = []
        descriptor.venv = ".venv"
        descriptor.prepend = {"PATH": ["/a", "/b"]}
        mgr = mock.Mock()
        mgr.env_dir = self.td / "env"
        mgr.create.return_value = (descriptor, None)
        mgr.load_descriptor.return_value = {"project": "app"}
        with (
            mock.patch("nupm.env.EnvironmentManager", return_value=mgr),
            mock.patch("nupm.env.apply_to_environ", return_value={}),
            mock.patch("subprocess.run",
                       return_value=mock.Mock(returncode=0)),
        ):
            rc = self._call(commands.cmd_env, action="create", path=".",
                            venv=False, dry_run=False, extra=[])
            self.assertEqual(rc, 0)
            self.assertIn("prepend PATH: 2 path(s)", self.stdout)
            self._reset()
            rc = self._call(commands.cmd_env, action="run", path=".",
                            venv=False, dry_run=False, extra=["echo"])
        self.assertEqual(rc, 0)

    def test_register_list_last_synced(self):
        src = mock.Mock()
        src.name = "s"
        src.kind = "local"
        src.source = "/tmp/s"
        src.checksum = "abcdefghijkl"
        src.used_by = []
        src.last_synced = "2026-01-01"
        with mock.patch.object(commands, "list_sources", return_value=[src]):
            rc = self._call(commands.cmd_register, action="list")
        self.assertEqual(rc, 0)
        self.assertIn("last synced: 2026-01-01", self.stdout)


class TestFinalMargins(_Base):
    def _vendor_args(self, **kw):
        base = {"path": str(self.td), "out": "", "dry_run": False, "json": False}
        base.update(kw)
        return self._ns(**base)

    def test_fix_drift_exception_and_interactive_abort(self):
        self._manifest()
        self._lock(packages={"lang:curl": {"name": "curl", "version": "1.0.0",
                                            "kind": "lang", "checksum": "x"}},
                   manifestFingerprint="fp")
        mgr = mock.Mock()
        mgr.env_dir = self.td / "env"
        (mgr.env_dir).mkdir(parents=True)
        (mgr.env_dir / "env.json").write_text("{}", encoding="utf-8")
        with (
            mock.patch.object(commands, "EnvironmentManager", return_value=mgr),
            mock.patch("nupm.smart.manifest_fingerprint",
                       side_effect=OSError("broken fingerprint")),
            mock.patch.object(commands.sys.stdin, "isatty", return_value=True),
            mock.patch("builtins.input", return_value="n"),
        ):
            rc = self._call(commands.cmd_fix, path=str(self.td), yes=False,
                            registry="")
        self.assertEqual(rc, 1)
        self.assertIn("aborted", self.stdout)

    def test_install_profile_continue_branches(self):
        self._manifest(profiles={"dev": ["ignored"],
                                 "custom": ["already", "unknown", "p"]},
                       profile_dependencies={"already": "dev"})
        p = mock.Mock(requirement="*", kind="lang", source="", pinned=True)
        p.name = "p"
        with (
            mock.patch.object(commands, "get_profile",
                              side_effect=lambda n: [p] if n == "custom" else []),
            mock.patch.object(commands, "_apply_dependency"),
            mock.patch.object(commands, "execute_install", return_value=0),
        ):
            rc = self._call(commands.cmd_install, registry="", dev=False,
                            usual=False, pin=True)
        self.assertEqual(rc, 0)
        self.assertIn("auto-installed 1 package(s)", self.stdout)

    def test_vendor_missing_human_would_json_and_existing_dest(self):
        self._lock(packages={"lang:curl": {"name": "curl", "version": "1.0.0",
                                            "kind": "lang", "checksum": "x"}})
        cache = mock.Mock()
        cache.get.return_value = None
        with (
            mock.patch.object(commands, "PackageCache", return_value=cache),
            mock.patch("nupm.cache.local_store_dir",
                       return_value=self.td / "absent"),
        ):
            rc = commands.cmd_vendor(self._vendor_args(dry_run=False,
                                                        json=False))
            self.assertEqual(rc, 0)
            self.assertIn("[skip] lang:curl@1.0.0", self.stderr)
            src_dir = self.td / "src" / "curl"
            src_dir.mkdir(parents=True)
            cache.get.return_value = CachedPackage(
                name="curl", version=SemVer.parse("1.0.0"), kind="lang",
                path=src_dir, checksum="x", metadata={})
            self._reset()
            rc = commands.cmd_vendor(self._vendor_args(dry_run=True, json=True))
            self.assertEqual(rc, 0)
        self.assertEqual(json.loads(self.stdout)["vendored"][0]["status"],
                         "would-vendor")
        src = self.td / "src" / "curl"
        src.mkdir(parents=True, exist_ok=True)
        (src / "payload").write_text("x", encoding="utf-8")
        cached = CachedPackage(name="curl", version=SemVer.parse("1.0.0"),
                               kind="lang", path=src, checksum="x", metadata={})
        cache.get.return_value = cached
        dest = self.td / "vendor" / "lang" / "curl" / "1.0.0"
        dest.mkdir(parents=True)
        (dest / "stale").write_text("old", encoding="utf-8")
        with (
            mock.patch.object(commands, "PackageCache", return_value=cache),
            mock.patch("nupm.cache.local_store_dir", return_value=src),
            mock.patch.object(commands.os, "symlink", return_value=None),
        ):
            self._reset()
            rc = commands.cmd_vendor(self._vendor_args(json=False))
        self.assertEqual(rc, 0)
        self.assertIn("[ok] lang:curl@1.0.0", self.stdout)

    def test_workspace_install_no_explicit_selection(self):
        present = mock.Mock(key="a", path=self.td)
        ws = mock.Mock()
        ws.members = {"a": present}
        with (
            mock.patch.object(commands, "WorkspaceManager", return_value=ws),
            mock.patch("nupm.install.execute_install", return_value=0),
        ):
            rc = self._call(commands.cmd_workspace, path=str(self.td),
                            action="install", members="", member=None)
        self.assertEqual(rc, 0)
        self.assertIn("Workspace install complete (1 member(s)).", self.stdout)

    def test_x_registry_cache_miss_uses_local_store(self):
        store = self.td / "store" / "pkg" / "1.0.0"
        store.mkdir(parents=True)
        (store / "run").write_text("x", encoding="utf-8")
        entry = LockEntry(name="pkg", version=SemVer.parse("1.0.0"),
                          kind="lang", source="", checksum="x",
                          dependencies={}, options={})
        fake_lock = mock.Mock()
        fake_lock.packages = {"lang:pkg": entry}
        cache = mock.Mock()
        cache.package_path.return_value = self.td / "cache-miss"
        with (
            mock.patch.object(commands, "PackageCache", return_value=cache),
            mock.patch("nupm.install.parse_package_spec",
                       return_value=("pkg", "^1", "lang")),
            mock.patch("nupm.install.execute_install", return_value=0),
            mock.patch("nupm.lockfile.Lockfile.load", return_value=fake_lock),
            mock.patch("nupm.cache.local_store_dir", return_value=store),
            mock.patch("subprocess.run", return_value=mock.Mock(returncode=0)),
        ):
            rc = self._call(commands.cmd_x, package="pkg", extra=[], registry="")
        self.assertEqual(rc, 0)

    def test_test_handler_with_resolved_member_no_declared_task(self):
        with (
            mock.patch.object(commands, "_resolve_workspace_member",
                              return_value=self.td),
            mock.patch("nupm.smart.declared_task", return_value=""),
            mock.patch.object(commands, "cmd_stress", return_value=0) as stress,
        ):
            rc = self._call(commands.cmd_t, software="member", tier="quick",
                            only="", path=".", extra=[], no_sync=False)
        self.assertEqual(rc, 0)
        self.assertIsNone(stress.call_args.args[0].software)
        self.assertEqual(stress.call_args.args[0].path, str(self.td))


if __name__ == "__main__":
    unittest.main()
