"""Direct coverage for profile, smart, job, runtime and family helpers."""
from __future__ import annotations

import contextlib
import io
import json
import os
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from nupm import family, jobs, profiles, runtime, smart


class TestProfiles(unittest.TestCase):
    def test_profile_names_and_builtins(self):
        names = profiles.profile_names()
        self.assertIn("dev", names)
        self.assertIn("usual", names)
        self.assertGreater(len(profiles.get_profile("dev")), 0)
        self.assertEqual(profiles.get_profile("no-such-profile"), [])

    def test_parse_spec_and_filter(self):
        p = profiles._parse_spec("git")
        self.assertEqual(p.name, "git")
        p2 = profiles._parse_spec({"name": "cmake", "version": "^3.0",
                                   "platforms": ["windows"]})
        self.assertEqual(p2.name, "cmake")
        self.assertEqual(len(profiles.filter_for_platform([p, p2], "windows")), 2)
        self.assertIn("git", profiles.format_profile_table([p]))

    def test_custom_profile(self):
        with tempfile.TemporaryDirectory() as td, \
             mock.patch("nupm.profiles._load_custom_profile_names",
                        return_value={"mine"}), \
             mock.patch("nupm.profiles._load_custom_profile",
                        return_value=[profiles._parse_spec("git")]):
            self.assertIn("mine", profiles.profile_names())
            self.assertEqual(len(profiles.get_profile("mine")), 1)


class TestSmart(unittest.TestCase):
    def test_fingerprint_and_needs_sync(self):
        with tempfile.TemporaryDirectory() as td:
            proj = Path(td)
            (proj / "novium.json").write_text(
                json.dumps({"name": "app", "version": "1.0.0"}), encoding="utf-8")
            self.assertTrue(smart.manifest_fingerprint(proj))
            self.assertEqual(smart.needs_sync(proj)[0], True)
            smart.stamp_lockfile(proj)
            self.assertNotEqual(smart.manifest_fingerprint(proj), "")
            self.assertEqual(smart._load_manifest_dict(proj)["name"], "app")

    def test_declared_task_and_run_plan(self):
        with tempfile.TemporaryDirectory() as td:
            proj = Path(td)
            (proj / "novium.json").write_text(json.dumps({
                "name": "app", "version": "1.0.0",
                "ecosystem": {"nupm": {"test": "echo ok", "lint": "echo lint"}},
            }), encoding="utf-8")
            self.assertEqual(smart.declared_task(proj, "test"), "echo ok")
            self.assertEqual(smart.declared_task(proj, "build"), "")
            plan = smart.detect_run_plan(proj)
            self.assertIsInstance(plan, dict)

    def test_launcher_and_quoting(self):
        self.assertEqual(smart.quote_args(["a", "b c"]), '"a" "b c"')
        with mock.patch.dict(os.environ, {"NOVIUM_CACHE_DIR": tempfile.mkdtemp()}), \
             mock.patch("nupm.smart.shutil.which", return_value=None):
            bindir = smart.ensure_nupm_launcher()
            self.assertTrue(bindir)


class TestJobs(unittest.TestCase):
    def test_job_lifecycle(self):
        with tempfile.TemporaryDirectory() as td, \
             mock.patch("nupm.jobs._jobs_dir_path", return_value=Path(td)), \
             mock.patch("nupm.jobs._start_worker"):
            job_id = jobs.create_job("install", {"package": "foo"})
            self.assertTrue(job_id)
            self.assertIsNotNone(jobs.get_job(job_id))
            self.assertGreaterEqual(len(jobs.list_jobs()), 1)
            jobs._set_job_status(job_id, "done", 0)
            self.assertEqual(jobs.get_job(job_id)["status"], "done")
            self.assertFalse(jobs.cancel_job(job_id))
            self.assertEqual(jobs.get_job("missing"), None)
            jobs._pop_next_job()


class TestRuntime(unittest.TestCase):
    def test_runtime_lifecycle(self):
        with tempfile.TemporaryDirectory() as td, \
             mock.patch.dict(os.environ, {"NOVIUM_RUNTIMES_DIR": td}):
            src = Path(td) / "src"
            src.mkdir()
            (src / "bin").mkdir()
            (src / "bin" / "rt").write_text("#!/bin/sh\n", encoding="utf-8")
            (src / "novium-upm.py").write_text("print(1)\n", encoding="utf-8")
            entry = runtime.install_runtime("rt", "1.0.0", src, kind="runtime",
                                            set_active=True)
            self.assertTrue(entry.path.is_dir())
            self.assertEqual(runtime.runtime_key("rt", "1.0.0", "runtime"),
                             "runtime:rt@1.0.0")
            self.assertEqual(len(runtime.list_runtimes()), 1)
            self.assertIsNotNone(runtime.get_active_runtime())
            runtime.use_runtime("rt", "1.0.0")
            self.assertIsNotNone(runtime.resolve_runtime_binary("runtime", "rt"))
            self.assertTrue(runtime.remove_runtime("rt", "1.0.0"))
            self.assertEqual(runtime.list_runtimes(), [])
            self.assertEqual(runtime.list_runtimes(active_only=True), [])


class TestFamilyExtraActions(unittest.TestCase):
    def test_dry_run_actions(self):
        with tempfile.TemporaryDirectory() as td:
            (Path(td) / "novium.workspace.json").write_text(json.dumps({
                "members": {"tiny": {"path": "tiny", "version": "1.0.0"}},
            }), encoding="utf-8")
            tiny = Path(td) / "tiny"
            tiny.mkdir()
            (tiny / "novium.json").write_text(
                json.dumps({"name": "tiny", "version": "1.0.0"}), encoding="utf-8")
            for action in ("build", "test", "lint", "outdated", "ci", "status",
                           "manifest", "doctor"):
                out = io.StringIO()
                with contextlib.redirect_stdout(out):
                    rc = family.main(["--stack", td, "--dry-run", action, "tiny"])
                self.assertEqual(rc, 0, (action, out.getvalue()))
                self.assertIn("tiny" if action == "status" else "nupm",
                              out.getvalue())


if __name__ == "__main__":
    unittest.main()
