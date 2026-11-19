"""Focused coverage for the background job engine."""
from __future__ import annotations

import contextlib
import json
import tempfile
import threading
import unittest
from pathlib import Path
from unittest import mock

from nupm import jobs

_REAL_SLEEP = jobs.time.sleep


class _StopLoop(Exception):
    pass


def _pop_from(items):
    """Pop from a finite sequence; only the main thread receives entries."""
    iterator = iter(items)
    owner = threading.current_thread()

    def pop():
        if threading.current_thread() is not owner:
            return None
        try:
            return next(iterator)
        except StopIteration:
            return None

    return pop


def _sleep_after(times: int):
    """Let the main-thread loop sleep ``times`` times, then stop it."""
    remaining = [times]

    def sleep(_seconds):
        if threading.current_thread() is not threading.main_thread():
            _REAL_SLEEP(0.01)
            return
        if remaining[0] > 0:
            remaining[0] -= 1
            return
        raise _StopLoop

    return sleep


_SLEEP_OR_STOP = _sleep_after(0)


class TestJobState(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)
        jobs._jobs_dir = self.root
        jobs._worker_started = True  # tests never spawn the real worker

    def tearDown(self):
        jobs._jobs_dir = None
        jobs._worker_started = False
        jobs._worker = None
        self.tmp.cleanup()

    def _write(self, name, data):
        (self.root / f"{name}.json").write_text(json.dumps(data), encoding="utf-8")

    def test_jobs_dir_uses_default_cache_root(self):
        jobs._jobs_dir = None
        with mock.patch.dict("os.environ", {}, clear=True), \
             mock.patch.object(jobs, "load_config", return_value={}), \
             mock.patch("nupm.cache.PackageCache.default_cache_root", return_value=self.root):
            self.assertEqual(jobs._jobs_dir_path(), self.root / "jobs")

    def test_list_jobs_skips_non_json_and_corrupt(self):
        self._write("good", {"id": "good", "status": "queued"})
        (self.root / "notes.txt").write_text("x", encoding="utf-8")
        (self.root / "bad.json").write_text("{not json", encoding="utf-8")
        ids = [j["id"] for j in jobs.list_jobs()]
        self.assertEqual(ids, ["good"])

    def test_get_job_corrupt_returns_none(self):
        (self.root / "broken.json").write_text("{", encoding="utf-8")
        self.assertIsNone(jobs.get_job("broken"))
        self.assertIsNone(jobs.get_job("absent"))

    def test_cancel_job_paths(self):
        self.assertFalse(jobs.cancel_job("absent"))
        self._write("done", {"id": "done", "status": "done"})
        self.assertFalse(jobs.cancel_job("done"))
        self._write("queued", {"id": "queued", "status": "queued"})
        self.assertTrue(jobs.cancel_job("queued"))
        self.assertEqual(jobs.get_job("queued")["status"], "cancelled")

    def test_set_job_status_paths(self):
        jobs._set_job_status("absent", "done")
        self._write("a", {"id": "a", "status": "queued"})
        jobs._set_job_status("a", "running", progress=5)
        job = jobs.get_job("a")
        self.assertTrue(job["started"])
        self.assertEqual(job["progress"], 5)
        jobs._set_job_status("a", "done", result={"rc": 0}, error="ignored", progress=100)
        job = jobs.get_job("a")
        self.assertEqual(job["result"], {"rc": 0})
        self.assertEqual(job["error"], "ignored")
        self.assertTrue(job["finished"])

    def test_start_worker_once(self):
        jobs._worker_started = False
        with mock.patch.object(jobs.threading, "Thread") as thread:
            jobs._start_worker()
            jobs._start_worker()
        thread.assert_called_once()

    def test_pop_next_job_paths(self):
        self.assertIsNone(jobs._pop_next_job())
        self._write("invalid", {"id": "invalid"})
        (self.root / "invalid.json").write_text("{", encoding="utf-8")
        self._write("running", {"id": "running", "command": "install",
                                "args": {}, "status": "running"})
        self._write("ready", {"id": "ready", "command": "install",
                              "args": {}, "status": "queued"})
        claimed = jobs._pop_next_job()
        self.assertEqual(claimed["id"], "ready")
        self.assertEqual(jobs.get_job("ready")["status"], "running")


class TestWorkerLoop(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)
        jobs._jobs_dir = self.root
        jobs._worker_started = True

    def tearDown(self):
        jobs._jobs_dir = None
        jobs._worker = None
        jobs._worker_started = False
        self.tmp.cleanup()

    def _job(self, command, **extra):
        job = {"id": "j", "command": command, "args": {},
               "status": "queued", "retries": 0, "max_retries": 0}
        if "max_retries" in extra:
            job["max_retries"] = extra.pop("max_retries")
        job["args"] = extra
        return job

    def _run(self, command, args=None, extra=None):
        job = self._job(command, **(args or {}))
        (self.root / "j.json").write_text(json.dumps(job), encoding="utf-8")
        with mock.patch.object(jobs, "_pop_next_job",
                               side_effect=_pop_from([job, *(extra or [])])), \
             mock.patch.object(jobs.time, "sleep", side_effect=_SLEEP_OR_STOP), \
             contextlib.suppress(_StopLoop):
            jobs._worker_loop()

    def test_unknown_command_marks_failed(self):
        self._run("bogus")
        self.assertEqual(jobs.get_job("j")["status"], "failed")
        self.assertIn("unknown command", jobs.get_job("j")["error"])

    def test_exception_with_retries_then_failure(self):
        with mock.patch.object(jobs, "_run_install_background",
                               side_effect=RuntimeError("boom")):
            self._run("install")
        self.assertEqual(jobs.get_job("j")["status"], "failed")

    def test_exception_reques_for_retry(self):
        job = self._job("install", max_retries=2)
        (self.root / "j.json").write_text(json.dumps(job), encoding="utf-8")
        with mock.patch.object(jobs, "_run_install_background",
                               side_effect=RuntimeError("transient")), \
             mock.patch.object(jobs, "_pop_next_job", side_effect=_pop_from([job])), \
             mock.patch.object(jobs.time, "sleep", side_effect=_sleep_after(1)), \
             contextlib.suppress(_StopLoop):
            jobs._worker_loop()
        state = jobs.get_job("j")
        self.assertEqual(state["status"], "queued")
        self.assertEqual(state["retries"], 1)
        self.assertEqual(state["error"], "transient")

    def test_pop_skips_non_json_and_write_errors(self):
        (self.root / "note.txt").write_text("x", encoding="utf-8")
        (self.root / "good.json").write_text(
            json.dumps(self._job("install")), encoding="utf-8")
        with mock.patch.object(Path, "write_text", side_effect=OSError("readonly")):
            self.assertIsNone(jobs._pop_next_job())

    def test_all_command_branches(self):
        cases = (
            ("update", mock.patch.object(jobs, "check_for_updates", return_value=0)),
            ("install", mock.patch.object(jobs, "execute_install", return_value=0)),
            ("vendor", mock.patch("nupm.commands.cmd_vendor", return_value=0)),
            ("remove", mock.patch("nupm.commands.cmd_remove", return_value=0)),
        )
        for command, patcher in cases:
            with self.subTest(command=command), patcher:
                job = self._job(command)
                (self.root / "j.json").write_text(json.dumps(job), encoding="utf-8")
                with mock.patch.object(jobs, "_pop_next_job",
                                       side_effect=_pop_from([job])), \
                     mock.patch.object(jobs.time, "sleep", side_effect=_SLEEP_OR_STOP), \
                     contextlib.suppress(_StopLoop):
                    jobs._worker_loop()
                self.assertEqual(jobs.get_job("j")["status"], "done")


class TestBackgroundRunners(unittest.TestCase):
    def test_update_runner_forwards_arguments(self):
        with mock.patch.object(jobs, "check_for_updates", return_value=0) as call:
            self.assertEqual(jobs._run_update_background("x", {"bump": "major"}), 0)
        self.assertEqual(call.call_args.kwargs["bump"], "major")

    def test_install_runner_forwards_arguments(self):
        with mock.patch.object(jobs, "execute_install", return_value=0) as call:
            self.assertEqual(jobs._run_install_background("x", {"jobs": 2}), 0)
        self.assertEqual(call.call_args.kwargs["jobs"], 2)

    def test_vendor_and_remove_runners(self):
        with mock.patch("nupm.commands.cmd_vendor", return_value=0) as vendor:
            self.assertEqual(jobs._run_vendor_background("x", {"out": "v"}), 0)
        self.assertEqual(vendor.call_args.args[0].out, "v")
        with mock.patch("nupm.commands.cmd_remove", return_value=0) as remove:
            self.assertEqual(jobs._run_remove_background("x", {"package": "p"}), 0)
        self.assertEqual(remove.call_args.args[0].package, "p")


if __name__ == "__main__":
    unittest.main()
