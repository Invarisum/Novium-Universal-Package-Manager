"""Extra hermetic, mocked coverage tests for the remaining defensive branches.

Everything stays inside a per-test temp directory: subprocess/shutil probes,
network openers and system package managers are always mocked.  Command
handlers are invoked directly with ``argparse.Namespace`` objects, following
the pattern in ``tests/test_cov_commands.py``.
"""
from __future__ import annotations

import argparse
import contextlib
import io
import json
import os
import shutil
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

import nupm.backends as backends
import nupm.commands as commands
import nupm.install as install
import nupm.jobs as jobs
import nupm.registry as registry
import nupm.runner as runner
import nupm.tasktrust as tasktrust
import nupm.ux as ux
from nupm import guard
from nupm.audit import AuditError
from nupm.manifest import ManifestError, SemVer
from nupm.signing import TrustError


class _StopLoop(Exception):
    pass


def _pop_from(items):
    """Pop from a finite sequence; return None once exhausted (thread-safe)."""
    iterator = iter(items)

    def pop():
        try:
            return next(iterator)
        except StopIteration:
            return None

    return pop


def _sleep_or_stop(_seconds):
    raise _StopLoop


class _Base(unittest.TestCase):
    """Temp cwd, isolated NOVIUM_* env and captured stdout/stderr."""

    def setUp(self):
        self.td = Path(tempfile.mkdtemp(prefix="nupm-cov-final-"))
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
            "NOVIUM_SHARE_TOKEN": "",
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

    def reset(self):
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

    @staticmethod
    def ns(**kw):
        return argparse.Namespace(**kw)

    def manifest(self, **kw):
        data = {"name": "app", "version": "1.0.0", "edition": "2024", "kind": "lang"}
        data.update(kw)
        (self.td / "novium.json").write_text(json.dumps(data), encoding="utf-8")


# ---------------------------------------------------------------------------
# Small modules: registry, runner, jobs, install, backends, tasktrust, ux
# ---------------------------------------------------------------------------
class TestRegistryExtra(_Base):
    def test_headers_for_urlparse_failure(self):
        reg = registry.PackageRegistry("https://example.test")
        reg.headers.update({"Authorization": "secret"})
        with mock.patch("urllib.parse.urlparse", side_effect=ValueError("bad url")):
            headers = reg._headers_for("https://example.test/x")
        self.assertNotIn("authorization", {k.lower() for k in headers})


class TestRunnerExtra(_Base):
    def test_global_actions_dry_run_and_dispatch(self):
        with mock.patch.object(runner, "_dispatch", return_value=0) as dispatch:
            rc = runner.main(["software", "list"])
        self.assertEqual(rc, 0)
        dispatch.assert_called_once_with(["software", "list"])

        self.reset()
        with mock.patch.object(runner, "_dispatch", return_value=0) as dispatch:
            rc = runner.main(["--dry-run", "toolchain", "x"])
        self.assertEqual(rc, 0)
        dispatch.assert_not_called()
        self.assertIn("dry-run -> nupm toolchain x", self.stdout)


class TestJobsExtra(_Base):
    def setUp(self):
        super().setUp()
        patcher = mock.patch.object(jobs, "_jobs_dir", self.td / "jobs")
        patcher.start()
        self.addCleanup(patcher.stop)
        started = mock.patch.object(jobs, "_worker_started", True)
        started.start()
        self.addCleanup(started.stop)

    def _job(self, command, **extra):
        job = {"id": "j", "command": command, "args": {},
               "status": "queued", "retries": 0, "max_retries": 0}
        job["args"] = extra
        return job

    def _store(self, job):
        jobs_dir = jobs._jobs_dir
        jobs_dir.mkdir(parents=True, exist_ok=True)
        (jobs_dir / "j.json").write_text(json.dumps(job), encoding="utf-8")

    def test_run_fetch_background(self):
        args = {
            "urls": ["http://example.test/x"], "out": "", "from_file": "",
            "checksum": "", "sha256": "", "algo": "sha256", "jobs": 4,
            "timeout": 30.0, "max_bytes": 0, "no_resume": False,
            "json_out": True,
        }
        with mock.patch("nupm.commands.cmd_fetch", return_value=0) as fetch:
            rc = jobs._run_fetch_background("j", args)
        self.assertEqual(rc, 0)
        ns = fetch.call_args.args[0]
        self.assertEqual(ns.urls, ["http://example.test/x"])
        self.assertTrue(ns.json)

    def test_worker_loop_fetch_command(self):
        job = self._job("fetch")
        self._store(job)
        with mock.patch.object(jobs, "_run_fetch_background", return_value=0) as runner_fn, \
             mock.patch.object(jobs, "_pop_next_job", side_effect=_pop_from([job])), \
             mock.patch.object(jobs.time, "sleep", side_effect=_sleep_or_stop), \
             contextlib.suppress(_StopLoop):
            jobs._worker_loop()
        runner_fn.assert_called_once()
        self.assertEqual(jobs.get_job("j")["status"], "done")

    def test_pop_skips_malformed_job(self):
        jobs_dir = jobs._jobs_dir
        jobs_dir.mkdir(parents=True, exist_ok=True)
        (jobs_dir / "malformed.json").write_text(
            json.dumps({"id": "j"}), encoding="utf-8")
        self.assertIsNone(jobs._pop_next_job())


class TestInstallExtra(_Base):
    def test_best_effort_helpers_swallow_errors(self):
        with mock.patch("nupm.ux.note", side_effect=RuntimeError("boom")):
            install._install_summary(0.0, 1, self.td)
        with mock.patch("nupm.guard.audit", side_effect=RuntimeError("boom")):
            install._audit_install("event", self.td)
        with mock.patch("nupm.software.scan", side_effect=RuntimeError("boom")):
            install._record_install_tools(self.td)

    def test_download_retry_reraises_security_failure(self):
        reg = mock.Mock()
        reg.download_package_to_file.side_effect = registry.RegistrySignatureError("sig")
        with self.assertRaises(registry.RegistrySignatureError):
            install._download_with_retry(
                reg, "http://example.test/x", self.td / "f", retries=2, delay=0)


class TestBackendsExtra(_Base):
    def test_normalizers_and_format_result(self):
        self.assertEqual(backends._as_packages(None), [])
        self.assertEqual(backends._as_packages(7), ["7"])
        self.assertEqual(backends._as_query(None), "")
        self.assertEqual(backends._as_query(7), "7")
        self.assertEqual(backends._truncate(None), "")
        result = backends.BackendResult(
            "pip", "list", ["pip", "list"], 0, "x" * 300, "", True)
        self.assertIn("...", backends.format_result(result))

    def test_record_backend_usage_repairs_bad_ledger(self):
        ledger = {"backends": {"pip": {
            "count": "bad", "actions": {"list": "bad"},
            "packages": "not-a-list", "projects": "not-a-list",
        }}}
        with mock.patch("nupm.software.global_ledger_path", return_value=self.td / "l.json"), \
             mock.patch("nupm.software.load_ledger", return_value=ledger), \
             mock.patch("nupm.software.save_ledger"):
            backends.record_backend_usage("pip", "list", "curl", self.td)
        entry = ledger["backends"]["pip"]
        self.assertEqual(entry["count"], 1)
        self.assertEqual(entry["actions"]["list"], 1)

    def test_record_backend_usage_missing_sections(self):
        ledger = {"backends": {"pip": "not-a-dict"}}
        with mock.patch("nupm.software.global_ledger_path", return_value=self.td / "l.json"), \
             mock.patch("nupm.software.load_ledger", return_value=ledger), \
             mock.patch("nupm.software.save_ledger"):
            backends.record_backend_usage("pip", "list", None, None)
        entry = ledger["backends"]["pip"]
        self.assertEqual(entry["count"], 1)
        self.assertIsInstance(entry["actions"], dict)


class TestTaskTrustExtra(_Base):
    def test_normalize_repairs_non_string_command(self):
        out = tasktrust._normalize({
            "allow": [{"hash": "h", "command": 123}], "deny": [],
        })
        self.assertEqual(out["allow"][0]["command"], "")

    def test_save_trust_temp_file_failure(self):
        with mock.patch("nupm.tasktrust.tempfile.NamedTemporaryFile",
                        side_effect=OSError("boom")), self.assertRaises(OSError):
            tasktrust.save_trust(self.td, {"version": 1})

    def test_policy_for_falls_back_to_ask(self):
        (self.td / ".novium").mkdir()
        tasktrust.trust_file(self.td).write_text(json.dumps({
            "version": 1, "allow": [], "deny": [], "policy": "bogus",
        }), encoding="utf-8")
        mode = tasktrust.policy_for(
            self.td, config={tasktrust.CONFIG_KEY: "bad"},
            env={tasktrust.ENV_POLICY: "nope"})
        self.assertEqual(mode, "ask")

    def test_stdin_probe_failure(self):
        bad = mock.Mock()
        bad.isatty.side_effect = OSError("boom")
        with mock.patch.object(sys, "stdin", bad):
            self.assertFalse(tasktrust._stdin_is_tty())


class TestUxExtra(_Base):
    def tearDown(self):
        ux._state.update(ux._DEFAULTS)
        super().tearDown()

    def test_quiet_suppresses_note_and_warn(self):
        ux._state["quiet"] = True
        ux.note("hello")
        ux.warn("hi")
        self.assertEqual(self.stdout, "")
        self.assertEqual(self.stderr, "")

    def test_confirm_empty_and_explicit_answers(self):
        ux._state.update({"yes": False, "non_interactive": False,
                          "quiet": False, "json": False})
        with mock.patch("builtins.input", return_value=""):
            self.assertFalse(ux.confirm("sure?", default=False))
        with mock.patch("builtins.input", return_value="yes"):
            self.assertTrue(ux.confirm("sure?", default=False))

    def test_progress_json_suppressed_and_no_total(self):
        ux._state.update({"quiet": False, "json": True})
        ux.Progress("x")(10, None)
        self.assertEqual(self.stderr, "")

        ux._state["json"] = False
        reporter = ux.Progress("x", interval=0.0, min_bytes=1)
        reporter(2048, None)
        self.assertIn("elapsed", self.stderr)
        reporter.finish()


# ---------------------------------------------------------------------------
# commands.py
# ---------------------------------------------------------------------------
class TestCommandsDelegates(_Base):
    def test_delegate_backend_error_and_json(self):
        with mock.patch("nupm.backends.run_backend",
                        side_effect=backends.BackendError("no backend")), \
             mock.patch("nupm.backends.record_backend_usage"):
            rc = commands.cmd_remove(self.ns(
                via="pip", package="curl", registry="", json=False,
                dry_run=False, yes=False))
        self.assertEqual(rc, 2)
        self.assertIn("no backend", self.stderr)

        result = backends.BackendResult(
            "pip", "list", ["pip", "list"], 0, "", "", True)
        with mock.patch("nupm.backends.run_backend", return_value=result), \
             mock.patch("nupm.backends.record_backend_usage"):
            rc = commands.cmd_list(self.ns(
                via="pip", json=True, dry_run=False, yes=False))
        self.assertEqual(rc, 0)
        self.assertIn('"ok": true', self.stdout)

    def test_pin_requirement_paths(self):
        self.assertEqual(
            commands._pin_requirement("curl", "1.2.3", "", self.td), "1.2.3")

        lock = mock.Mock()
        lock.packages = {"curl": argparse.Namespace(
            name="curl", version=SemVer.parse("2.0.0"))}
        with mock.patch.object(commands.Lockfile, "load", return_value=lock):
            self.assertEqual(
                commands._pin_requirement("curl", "^1", "", self.td), "2.0.0")

        with mock.patch.object(commands.Lockfile, "load",
                               side_effect=OSError("bad lock")), \
             mock.patch("nupm.registry.PackageRegistry") as pr:
            pr.return_value.get_package_versions.return_value = [
                "1.0.0", "oops", "3.0.0"]
            self.assertEqual(
                commands._pin_requirement("curl", "~1", "http://r", self.td),
                "3.0.0")

        with mock.patch.object(commands.Lockfile, "load", return_value=None), \
             mock.patch("nupm.registry.PackageRegistry",
                        side_effect=OSError("offline")):
            self.assertEqual(
                commands._pin_requirement("curl", "*", "http://r", self.td), "*")

    def test_estimate_install_branches(self):
        node = argparse.Namespace(
            name="curl", kind="lang", version=SemVer.parse("1.0.0"), source="")
        plan = argparse.Namespace(nodes=[node])
        manifest = mock.Mock()
        manifest.all_dependencies.return_value = [object()]

        with mock.patch("nupm.manifest.NoviumManifest.load", return_value=manifest), \
             mock.patch("nupm.install._load_registry_index", return_value={
                 "curl": {"1.0.0": {"size": "1234"}}}), \
             mock.patch("nupm.resolver.DependencyResolver") as resolver, \
             mock.patch.object(commands, "PackageCache") as cache:
            resolver.return_value.resolve.return_value = plan
            cache.return_value.has.return_value = False
            rc = commands._estimate_install(self.td, "", False)
            self.assertEqual(rc, 0)
            self.assertIn("1.2KB", self.stdout)

            self.reset()
            rc = commands._estimate_install(self.td, "", True)
            self.assertEqual(rc, 0)
            self.assertIn('"total_bytes"', self.stdout)

            manifest.all_dependencies.return_value = []
            self.reset()
            rc = commands._estimate_install(self.td, "", False)
            self.assertEqual(rc, 0)
            self.assertIn("No dependencies", self.stdout)

            manifest.all_dependencies.return_value = [object()]
            resolver.return_value.resolve.side_effect = RuntimeError("nope")
            self.reset()
            rc = commands._estimate_install(self.td, "", False)
            self.assertEqual(rc, 1)
            self.assertIn("cannot resolve", self.stderr)
            resolver.return_value.resolve.side_effect = None

            # HEAD request for an http:// source without size metadata.
            resolver.return_value.resolve.return_value = argparse.Namespace(
                nodes=[argparse.Namespace(
                    name="curl", kind="lang", version=SemVer.parse("1.0.0"),
                    source="https://example.test/pkg.tar.gz")])
            with mock.patch("nupm.install._load_registry_index", return_value={}), \
                 mock.patch("urllib.request.urlopen") as urlopen:
                response = urlopen.return_value.__enter__.return_value
                response.headers.get.return_value = "2048"
                self.reset()
                rc = commands._estimate_install(self.td, "", False)
                self.assertEqual(rc, 0)
                self.assertIn("2.0KB", self.stdout)

            # Cached package with no size metadata -> measure directory.
            (self.td / "blob").mkdir()
            (self.td / "blob" / "f").write_bytes(b"abc")
            cached = mock.Mock()
            cached.path = self.td / "blob"
            cache.return_value.has.return_value = True
            cache.return_value.get.return_value = cached
            with mock.patch("nupm.install._load_registry_index", return_value={}):
                self.reset()
                rc = commands._estimate_install(self.td, "", False)
                self.assertEqual(rc, 0)
                self.assertIn("cached", self.stdout)


class TestCommandsCache(_Base):
    def _cache(self):
        cache = mock.Mock()
        cache.root = self.td / "cache"
        cache.packages_dir = self.td / "cache" / "packages"
        cache.content.objects_dir = self.td / "cache" / "objects"
        cache.downloads_dir = self.td / "cache" / "downloads"
        return cache

    def test_dir_size_and_cache_du(self):
        folder = self.td / "somedir"
        folder.mkdir()
        (folder / "f").write_bytes(b"12345")
        self.assertEqual(commands._dir_size(folder), 5)
        self.assertEqual(commands._dir_size(self.td / "missing"), 0)

        cache = self._cache()
        pkg_dir = cache.packages_dir / "lang" / "curl" / "1.0.0"
        pkg_dir.mkdir(parents=True)
        (pkg_dir / "f").write_bytes(b"abc")
        (cache.packages_dir / "lang" / "note.txt").write_text("x", encoding="utf-8")
        (cache.packages_dir / "lang" / "curl" / "note.txt").write_text(
            "x", encoding="utf-8")
        cache.gc.return_value = {"bytes": 10}

        with mock.patch.object(commands, "PackageCache", return_value=cache):
            rc = commands.cmd_cache(self.ns(action="du", json=True, top=10))
            self.assertEqual(rc, 0)
            data = json.loads(self.stdout)
            self.assertEqual(data["largest"][0]["name"], "curl")
            self.reset()
            rc = commands.cmd_cache(self.ns(action="du", json=False, top=10))
        self.assertEqual(rc, 0)
        self.assertIn("Largest packages:", self.stdout)

    def test_cache_share_error_and_success(self):
        cache = self._cache()
        with mock.patch.object(commands, "PackageCache", return_value=cache), \
             mock.patch.object(commands.Lockfile, "load", return_value=None):
            rc = commands.cmd_cache(self.ns(action="share", path=".", out=""))
        self.assertEqual(rc, 1)
        self.assertIn("no locked packages", self.stderr)

        entry = argparse.Namespace(name="curl", version=SemVer.parse("1.0.0"),
                                   kind="lang")
        lock = mock.Mock()
        lock.packages = {"curl": entry}
        source = self.td / "src"
        source.mkdir()
        (source / ".novium-package.json").write_text(
            json.dumps({"contentHash": "ab" * 32}), encoding="utf-8")
        obj = self.td / "obj"
        obj.mkdir()
        (obj / "f").write_text("x", encoding="utf-8")
        cache.package_path.return_value = source
        cache.content.object_path.return_value = obj
        with mock.patch.object(commands, "PackageCache", return_value=cache), \
             mock.patch.object(commands.Lockfile, "load", return_value=lock), \
             mock.patch("nupm.platform_tag.host_platform", return_value="linux"):
            rc = commands.cmd_cache(self.ns(
                action="share", path=".", out=str(self.td / "bundle.tar.gz")))
        self.assertEqual(rc, 0)
        self.assertTrue((self.td / "bundle.tar.gz").is_file())


class TestCommandsDigest(_Base):
    def test_print_digest(self):
        commands._print_update_digest("Title", [])
        self.assertIn("Everything is current.", self.stdout)
        self.reset()
        commands._print_update_digest("Title", [
            "  [UPDATE AVAILABLE] lang:curl: locked 1.0.0, newest matching 2.0.0"])
        self.assertIn("nupm add curl@^2.0.0", self.stdout)

    def test_outdated_workspace_digest_and_json(self):
        member = argparse.Namespace(key="a", path=self.td / "a")
        member.path.mkdir()
        ws = mock.Mock()
        ws.members = {"a": member}
        with mock.patch.object(commands, "WorkspaceManager", return_value=ws), \
             mock.patch.object(commands, "_outdated_rows", return_value=[]):
            rc = commands.cmd_outdated(self.ns(
                digest=True, json=False, workspace=True, registry=""))
            self.assertEqual(rc, 0)
            self.reset()
            rc = commands.cmd_outdated(self.ns(
                digest=False, json=True, workspace=True, registry=""))
            self.assertEqual(rc, 0)
            self.assertIn('"members"', self.stdout)
            self.reset()
            rc = commands.cmd_outdated(self.ns(
                digest=False, json=False, workspace=True, registry=""))
            self.assertEqual(rc, 0)
            self.assertIn("Outdated check across 1 member(s)", self.stdout)


class TestCommandsResolveMember(_Base):
    def test_resolve_workspace_member_paths(self):
        member = argparse.Namespace(
            key="test-framework", path=self.td / "Test Framework")
        ws = mock.Mock()
        ws.members = {"m": member}
        with mock.patch("nupm.workspace.WorkspaceManager", return_value=ws):
            self.assertEqual(
                commands._resolve_workspace_member("test_framework"), member.path)
            self.assertEqual(
                commands._resolve_workspace_member(str(self.td / "Test Framework")),
                member.path)

            original = Path.resolve

            def bad_candidate(self, *a, **k):
                if "missing" in str(self):
                    raise OSError("bad path")
                return original(self, *a, **k)

            with mock.patch.object(Path, "resolve", bad_candidate):
                self.assertIsNone(
                    commands._resolve_workspace_member(str(self.td / "missing")))

            def bad_member(self, *a, **k):
                if "Framework" in str(self):
                    raise OSError("bad member")
                return original(self, *a, **k)

            with mock.patch.object(Path, "resolve", bad_member):
                self.assertIsNone(
                    commands._resolve_workspace_member(str(self.td / "other")))


class TestCommandsTasks(_Base):
    def test_cmd_task_all_actions(self):
        with mock.patch("nupm.tasktrust.allow_command") as allow:
            rc = commands.cmd_task(self.ns(action="allow", command=[], path="."))
            self.assertEqual(rc, 2)
            rc = commands.cmd_task(self.ns(
                action="allow", command=["--", "build", "x"], path="."))
            self.assertEqual(rc, 0)
            allow.assert_called_once()
        with mock.patch("nupm.tasktrust.deny_command") as deny:
            rc = commands.cmd_task(self.ns(action="deny", command=["echo", "x"]))
            self.assertEqual(rc, 0)
            deny.assert_called_once()
        with mock.patch("nupm.tasktrust.clear_trust"):
            rc = commands.cmd_task(self.ns(action="clear"))
            self.assertEqual(rc, 0)

        data = {"allow": [{"command": "ok"}], "deny": [{"command": "bad"}]}
        with mock.patch("nupm.tasktrust.load_trust", return_value=data), \
             mock.patch("nupm.tasktrust.policy_for", return_value="ask"), \
             mock.patch("nupm.tasktrust.list_trusted",
                        return_value=[{"command": "ok"}]):
            rc = commands.cmd_task(self.ns(action="trust"))
            self.assertEqual(rc, 0)
            self.assertIn("Task policy: ask", self.stdout)
            self.reset()
            rc = commands.cmd_task(self.ns(action="list", json=True))
            self.assertEqual(rc, 0)
            self.assertIn('"policy"', self.stdout)
            self.reset()
            rc = commands.cmd_task(self.ns(action="list", json=False))
            self.assertEqual(rc, 0)
            self.assertIn("allow: ok", self.stdout)
            self.assertIn("deny:  bad", self.stdout)


class TestCommandsShare(_Base):
    def args(self, **kw):
        base = {"token": "", "action": "list", "dir": ".", "host": "127.0.0.1",
                "port": 1234, "allow_upload": False, "peer": "", "name": "",
                "json": False, "sha256": "", "out": ""}
        base.update(kw)
        return self.ns(**base)

    def test_share_branches(self):
        with mock.patch("nupm.share.start_server") as start:
            rc = commands.cmd_share(self.args(
                action="serve", dir=str(self.td / "nope")))
            self.assertEqual(rc, 2)
            start.side_effect = KeyboardInterrupt
            rc = commands.cmd_share(self.args(
                action="serve", dir=str(self.td), allow_upload=True))
            self.assertEqual(rc, 0)
            self.assertIn("stopped", self.stdout)

        rc = commands.cmd_share(self.args(action="list"))
        self.assertEqual(rc, 2)

        self.reset()
        with mock.patch("nupm.share.list_files", return_value=[]):
            rc = commands.cmd_share(self.args(action="list", peer="p", json=True))
            self.assertEqual(rc, 0)
            self.assertEqual(json.loads(self.stdout), [])
            self.reset()
            rc = commands.cmd_share(self.args(action="list", peer="p"))
            self.assertEqual(rc, 0)
            self.assertIn("No files shared", self.stdout)
        with mock.patch("nupm.share.list_files",
                        return_value=[{"name": "a", "size": 10}]):
            self.reset()
            rc = commands.cmd_share(self.args(action="list", peer="p"))
            self.assertEqual(rc, 0)
            self.assertIn("Files on p:", self.stdout)

        rc = commands.cmd_share(self.args(action="pull", peer="p"))
        self.assertEqual(rc, 2)
        with mock.patch("nupm.share.pull_file", side_effect=OSError("no")):
            rc = commands.cmd_share(self.args(
                action="pull", peer="p", name="a"))
            self.assertEqual(rc, 1)
            self.assertIn("pull: no", self.stderr)
        with mock.patch("nupm.share.pull_file", return_value=self.td / "got"):
            rc = commands.cmd_share(self.args(
                action="pull", peer="p", name="a"))
            self.assertEqual(rc, 0)

        rc = commands.cmd_share(self.args(
            action="push", peer="p", name=str(self.td / "nope")))
        self.assertEqual(rc, 2)
        with mock.patch("nupm.share.push_file", side_effect=OSError("no")):
            source = self.td / "file"
            source.write_text("x", encoding="utf-8")
            rc = commands.cmd_share(self.args(
                action="push", peer="p", name=str(source)))
            self.assertEqual(rc, 1)
        with mock.patch("nupm.share.push_file"):
            rc = commands.cmd_share(self.args(
                action="push", peer="p", name=str(source)))
            self.assertEqual(rc, 0)


class TestCommandsShellHelpExplain(_Base):
    def shell_args(self, **kw):
        base = {"action": "init", "shell": "bash", "root": "", "env": [],
                "python": "", "install": False, "profile": "", "path": ".",
                "command": [], "theme": "", "no_color": False}
        base.update(kw)
        return self.ns(**base)

    def test_shell_branches(self):
        with mock.patch("nupm.shell.resolve_root", return_value=self.td), \
             mock.patch("nupm.shell.render", return_value="SNIP"):
            rc = commands.cmd_shell(self.shell_args(shell=""))
            self.assertEqual(rc, 2)
            rc = commands.cmd_shell(self.shell_args(action="bogus"))
            self.assertEqual(rc, 2)
            with mock.patch("nupm.shell.render", side_effect=ValueError("bad")):
                rc = commands.cmd_shell(self.shell_args())
                self.assertEqual(rc, 2)
            self.reset()
            rc = commands.cmd_shell(self.shell_args())
            self.assertEqual(rc, 0)
            self.assertIn("SNIP", self.stdout)
            with mock.patch("nupm.shell.default_profile",
                            return_value=self.td / "profile"), \
                 mock.patch("nupm.shell.install",
                            return_value=self.td / "profile"):
                rc = commands.cmd_shell(self.shell_args(install=True))
                self.assertEqual(rc, 0)

        with mock.patch("nupm.smart._load_manifest_dict", return_value={}), \
             mock.patch("nupm.runtime.get_active_runtime", return_value=None), \
             mock.patch("nupm.smart.needs_sync", return_value=(False, "")), \
             mock.patch("nupm.software.recommend",
                        return_value={"missing": []}), \
             mock.patch("nupm.shell.render_prompt", side_effect=ValueError("bad")):
            rc = commands.cmd_shell(self.shell_args(action="prompt"))
            self.assertEqual(rc, 2)

    def test_cmd_help(self):
        rc = commands.cmd_help(self.ns())
        self.assertEqual(rc, 0)

    def test_cmd_explain_branches(self):
        recs = {"detected": ["git"], "missing": [], "upgrades": []}
        with mock.patch("nupm.guard.verify_audit", return_value=(True, "ok")), \
             mock.patch("nupm.guard.load_policy",
                        return_value=guard.SecurityPolicy()), \
             mock.patch("nupm.guard.audit_path", return_value=self.td / "audit.log"), \
             mock.patch("nupm.software.recommend", return_value=recs):
            rc = commands.cmd_explain(self.ns(
                path=".",
                command=["--json", "--path", str(self.td), "--", "build"],
                json=False))
            self.assertEqual(rc, 0)
            self.assertIn('"command"', self.stdout)

            self.reset()
            rc = commands.cmd_explain(self.ns(path=".", command=[], json=False))
            self.assertEqual(rc, 0)
            self.assertIn("No missing tools detected.", self.stdout)

            (self.td / "audit.log").write_text(
                json.dumps({"event": "install x"}) + "\n", encoding="utf-8")
            self.reset()
            rc = commands.cmd_explain(self.ns(
                path=".", command=["install"], json=False))
            self.assertEqual(rc, 0)
            self.assertIn("recent audit events", self.stdout)

            (self.td / "audit.log").write_text("{bad json}\n", encoding="utf-8")
            self.reset()
            rc = commands.cmd_explain(self.ns(
                path=".", command=["install"], json=False))
            self.assertEqual(rc, 0)
            self.assertIn("(none for this command)", self.stdout)


class TestCommandsQuickSoftwareToolchain(_Base):
    def test_quickstart_branches(self):
        with mock.patch("nupm.smart._load_manifest_dict", return_value=None):
            rc = commands.cmd_quickstart(self.ns(path="."))
            self.assertEqual(rc, 1)
            self.assertIn("No manifest found", self.stdout)
        recs = {"detected": ["git"],
                "missing": [{"name": "x", "reason": "r", "hint": "h"}]}
        with mock.patch("nupm.smart._load_manifest_dict",
                        return_value={"name": "p"}), \
             mock.patch("nupm.software.scan"), \
             mock.patch("nupm.software.recommend", return_value=recs):
            rc = commands.cmd_quickstart(self.ns(path="."))
            self.assertEqual(rc, 0)
            self.assertIn("Your toolchain", self.stdout)

    def test_software_branches(self):
        ledger = {"tools": {"git": {"version": "1", "path": "/g"}},
                  "projects": {}, "packages": {"curl": "1"}}
        recs = {"detected": [], "missing": [], "upgrades": []}
        with mock.patch("nupm.software.scan", return_value=ledger), \
             mock.patch("nupm.software.load_ledger", return_value=ledger), \
             mock.patch("nupm.software.global_ledger_path",
                        return_value=self.td / "g.json"), \
             mock.patch("nupm.software.project_ledger_path",
                        return_value=self.td / "p.json"), \
             mock.patch("nupm.software.recommend", return_value=recs):
            rc = commands.cmd_software(self.ns(
                path=".", action="scan", json=False))
            self.assertEqual(rc, 0)
            self.assertIn("Known projects", self.stdout)
            self.reset()
            rc = commands.cmd_software(self.ns(path=".", action="list", json=True))
            self.assertEqual(rc, 0)
            self.assertIn('"tools"', self.stdout)
            self.reset()
            rc = commands.cmd_software(self.ns(path=".", action="list", json=False))
            self.assertEqual(rc, 0)
            self.assertIn("NUPM packages:", self.stdout)
            self.reset()
            rc = commands.cmd_software(self.ns(
                path=".", action="recommend", json=False))
            self.assertEqual(rc, 0)
            self.assertIn("No missing tools detected.", self.stdout)

        recs = {"detected": [],
                "missing": [{"name": "x", "reason": "r", "hint": "h"}],
                "upgrades": [{"name": "y", "current": "1", "hint": "h2"}]}
        with mock.patch("nupm.software.recommend", return_value=recs):
            self.reset()
            rc = commands.cmd_software(self.ns(
                path=".", action="recommend", json=False))
            self.assertEqual(rc, 0)
            self.assertIn("Missing tools:", self.stdout)
            self.assertIn("Upgrade suggestions:", self.stdout)

    def test_toolchain_branches(self):
        tools = {"git": {"version": "1", "kind": "vcs", "path": "/g"}}
        recs = {"detected": [], "missing": [], "upgrades": []}
        with mock.patch("nupm.software.detect_tools", return_value=tools), \
             mock.patch("nupm.software.exec_tool", return_value=0) as exec_tool, \
             mock.patch("nupm.software.materialize_shims", return_value=[]), \
             mock.patch("nupm.software.shim_dir", return_value=self.td / "shims"), \
             mock.patch("nupm.software.recommend", return_value=recs):
            rc = commands.cmd_toolchain(self.ns(
                action="detect", path=".", tool="",
                extra=["--json", "--tool", "git", "--path", str(self.td), "--", "x"],
                json=False, registry=""))
            self.assertEqual(rc, 0)
            self.assertIn('"git"', self.stdout)
            self.reset()
            rc = commands.cmd_toolchain(self.ns(
                action="list", path=".", tool="", extra=[], json=False))
            self.assertEqual(rc, 0)
            self.assertIn("Not found:", self.stdout)
            self.reset()
            rc = commands.cmd_toolchain(self.ns(
                action="exec", path=".", tool="", extra=[], json=False))
            self.assertEqual(rc, 2)
            rc = commands.cmd_toolchain(self.ns(
                action="exec", path=".", tool="git", extra=["status"], json=False))
            self.assertEqual(rc, 0)
            exec_tool.assert_called()
            rc = commands.cmd_toolchain(self.ns(
                action="shims", path=".", tool="", extra=[], json=False))
            self.assertEqual(rc, 0)
            self.assertIn("tool shim(s)", self.stdout)
            rc = commands.cmd_toolchain(self.ns(
                action="recommend", path=".", tool="", extra=[], json=True))
            self.assertEqual(rc, 0)
            self.assertIn('"detected"', self.stdout)
            self.reset()
            rc = commands.cmd_toolchain(self.ns(
                action="recommend", path=".", tool="", extra=[], json=False))
            self.assertEqual(rc, 0)


class TestCommandsActionShortcuts(_Base):
    def action_args(self, **kw):
        base = {"software": None, "registry": "", "profile": "release",
                "no_sync": False, "no_env": False, "extra": [],
                "tier": "quick", "only": "", "extra_args": ""}
        base.update(kw)
        return self.ns(**base)

    def test_novium_delegation(self):
        with mock.patch("nupm.family.main", return_value=0) as family:
            rc = commands.cmd_novium(self.ns(
                extra=["list"], stack="s", dry_run=True))
        self.assertEqual(rc, 0)
        family.assert_called_once_with(["--dry-run", "--stack", "s", "list"])

    def test_unknown_workspace_members(self):
        with mock.patch.object(commands, "_resolve_workspace_member",
                               return_value=None):
            for fn in (commands.cmd_b, commands.cmd_r, commands.cmd_t,
                       commands.cmd_lint):
                with self.subTest(fn=fn.__name__):
                    rc = fn(self.action_args(software="ghost"))
                    self.assertEqual(rc, 1)

    def test_build_run_test_lint_declared(self):
        with mock.patch.object(commands, "_resolve_workspace_member",
                               return_value=self.td), \
             mock.patch("nupm.actions.do_build", return_value=0), \
             mock.patch("nupm.actions.do_run", return_value=0), \
             mock.patch("nupm.smart.declared_task", return_value="echo hi"), \
             mock.patch("nupm.smart._run_shell", return_value=0) as shell, \
             mock.patch("nupm.commands.cmd_stress", return_value=0):
            self.assertEqual(commands.cmd_b(self.action_args(
                software="app")), 0)
            self.assertEqual(commands.cmd_r(self.action_args(
                software="app", extra=["--no-sync", "--no-env", "--", "x"])), 0)
            self.assertEqual(commands.cmd_t(self.action_args(
                software="app")), 0)
            shell.assert_called()
            self.assertEqual(commands.cmd_lint(self.action_args(
                software="app")), 0)

        with mock.patch("nupm.smart.declared_task", return_value=None), \
             mock.patch("nupm.commands.cmd_stress", return_value=0) as stress:
            self.assertEqual(commands.cmd_t(self.action_args()), 0)
            stress.assert_called_once()

        with mock.patch("nupm.smart.declared_task", return_value=None):
            self.assertEqual(commands.cmd_lint(self.action_args()), 0)
            self.assertIn("no 'ecosystem.nupm.lint'", self.stdout)

    def test_self_update_and_harden(self):
        with mock.patch("nupm.selfupdate.check_self_update",
                        side_effect=[(True, "1", "2"), (False, "1", "1")]), \
             mock.patch("nupm.selfupdate.do_self_update", return_value=0):
            self.assertEqual(commands.cmd_self_update(self.ns(
                check=True, registry="")), 0)
            self.assertIn("->", self.stdout)
            self.reset()
            self.assertEqual(commands.cmd_self_update(self.ns(
                check=True, registry="")), 0)
            self.assertIn("already current", self.stdout)
            self.assertEqual(commands.cmd_self_update(self.ns(
                check=False, registry="")), 0)

        report = mock.Mock()
        report.failed = True
        report.findings = []
        with mock.patch("nupm.harden.harden_project", return_value=report), \
             mock.patch("nupm.harden.render_report", return_value="REPORT"):
            self.assertEqual(commands.cmd_harden(self.ns(
                path=".", registry="", no_workspace=False)), 1)
            self.assertIn("Needs attention", self.stdout)
        report.failed = False
        with mock.patch("nupm.harden.harden_project", return_value=report), \
             mock.patch("nupm.harden.render_report", return_value="REPORT"):
            self.assertEqual(commands.cmd_harden(self.ns(
                path=".", registry="", no_workspace=False)), 0)
            self.assertIn("All checks look good.", self.stdout)


class TestCommandsLockSbom(_Base):
    def test_cmd_lock_branches(self):
        with mock.patch.object(commands.Lockfile, "load", return_value=None):
            self.assertEqual(commands.cmd_lock(self.ns(
                path=".", action="verify")), 1)
        lock = mock.Mock()
        lock.packages = {}
        lock.version = 2
        lock.platform = "linux"
        lock.arch = "x64"
        lock.python = "3.11"
        lock.generated_at = None
        lock.compute_content_hash.return_value = "abc"
        lock.verify_checksums.return_value = []
        lock.verify_content_hash.return_value = []
        with mock.patch.object(commands.Lockfile, "load", return_value=lock):
            self.assertEqual(commands.cmd_lock(self.ns(
                path=".", action="hash")), 0)
            self.assertEqual(commands.cmd_lock(self.ns(
                path=".", action="show")), 0)
            self.assertIn("contentHash: abc", self.stdout)
            self.reset()
            self.assertEqual(commands.cmd_lock(self.ns(
                path=".", action="verify")), 0)
            self.assertIn("lock: OK", self.stdout)
            lock.verify_checksums.return_value = ["bad"]
            self.reset()
            self.assertEqual(commands.cmd_lock(self.ns(
                path=".", action="verify")), 1)
            self.assertIn("1 problem(s)", self.stdout)

    def test_sbom_component_map(self):
        d = {"bomFormat": "CycloneDX",
             "components": [{"name": "curl", "version": "1"}]}
        sbom = self.td / "sbom.json"
        sbom.write_text(json.dumps(d), encoding="utf-8")
        self.assertEqual(commands._sbom_component_map(sbom), {"curl": "1"})

        spdx = self.td / "spdx.json"
        spdx.write_text(json.dumps({"spdxVersion": "SPDX-2.3", "packages": [
            {"name": "curl", "versionInfo": "1"}]}), encoding="utf-8")
        self.assertEqual(commands._sbom_component_map(spdx), {"curl": "1"})

        bad = self.td / "bad.json"
        bad.write_text("{bad", encoding="utf-8")
        with self.assertRaises(ValueError):
            commands._sbom_component_map(bad)

        lockfile = self.td / "novium.lock.json"
        lockfile.write_text("{}", encoding="utf-8")
        with mock.patch.object(commands.Lockfile, "load",
                               return_value=None), self.assertRaises(ValueError):
            commands._sbom_component_map(lockfile)
        with mock.patch.object(commands.Lockfile, "load",
                               return_value=mock.Mock()), \
             mock.patch.object(commands.NoviumManifest, "load",
                               side_effect=OSError("no manifest")), \
             mock.patch("nupm.sbom.build_sbom", return_value=d):
            self.assertEqual(commands._sbom_component_map(self.td), {"curl": "1"})

    def test_cmd_sbom_branches(self):
        document = {"bomFormat": "CycloneDX",
                    "components": [{"name": "curl", "version": "1"}]}
        self.manifest()
        before = self.td / "before.json"
        after = self.td / "after.json"
        before.write_text(json.dumps({
            "bomFormat": "CycloneDX",
            "components": [{"name": "curl", "version": "1.0"},
                           {"name": "git", "version": "1.0"}]}), encoding="utf-8")
        after.write_text(json.dumps({
            "bomFormat": "CycloneDX",
            "components": [{"name": "git", "version": "2.0"}]}), encoding="utf-8")
        bad = self.td / "bad.json"
        bad.write_text("{bad", encoding="utf-8")

        with mock.patch("nupm.sbom.build_sbom", return_value=document), \
             mock.patch("nupm.sbom.build_spdx", return_value=document), \
             mock.patch("nupm.sbom.build_workspace", return_value=document):
            base = {"path": ".", "format": "cyclonedx", "timestamp": False,
                    "workspace": False, "out": "", "diff": None, "json": False}

            def sbom_args(**kw):
                merged = base.copy()
                merged.update(kw)
                return self.ns(**merged)

            rc = commands.cmd_sbom(sbom_args(
                diff=[str(before), str(after)], json=True))
            self.assertEqual(rc, 1)
            self.assertIn('"added"', self.stdout)
            self.reset()
            rc = commands.cmd_sbom(sbom_args(diff=[str(before), str(after)]))
            self.assertEqual(rc, 1)
            self.assertIn("[-] curl", self.stdout)
            self.assertIn("[~] git", self.stdout)
            self.reset()
            rc = commands.cmd_sbom(sbom_args(diff=[str(before), str(before)]))
            self.assertEqual(rc, 0)
            self.assertIn("(no dependency changes)", self.stdout)
            self.reset()
            rc = commands.cmd_sbom(sbom_args(diff=[str(bad), str(after)]))
            self.assertEqual(rc, 1)
            self.assertIn("--diff", self.stderr)

            ws = mock.Mock()
            ws.members = {}
            with mock.patch("nupm.workspace.WorkspaceManager", return_value=ws):
                self.reset()
                rc = commands.cmd_sbom(sbom_args(workspace=True))
                self.assertEqual(rc, 1)

            with mock.patch.object(commands.NoviumManifest, "load",
                                   side_effect=ManifestError("bad")):
                self.reset()
                rc = commands.cmd_sbom(sbom_args())
                self.assertEqual(rc, 1)

            with mock.patch.object(commands.Lockfile, "load", return_value=None):
                self.reset()
                rc = commands.cmd_sbom(sbom_args(format="spdx"))
                self.assertEqual(rc, 0)
                self.assertIn("bomFormat", self.stdout)

            self.reset()
            rc = commands.cmd_sbom(sbom_args(out=str(self.td / "out" / "sbom.json")))
            self.assertEqual(rc, 0)
            self.assertIn("wrote cyclonedx SBOM", self.stdout)


class TestCommandsLicenses(_Base):
    def test_split_csv_and_policy_files(self):
        self.assertEqual(commands._split_csv([" a ", " ", "b"]), ["a", "b"])
        self.assertEqual(commands._split_csv("a, b, "), ["a", "b"])
        (self.td / ".novium").mkdir()
        (self.td / ".novium" / "policy.json").write_text(json.dumps({
            "licenses": {"allow": ["MIT", "Apache"], "deny": [], "strict": True},
        }), encoding="utf-8")
        policy = commands._load_license_policy(self.td)
        self.assertEqual(policy["allow"], ["MIT", "Apache"])
        self.assertTrue(policy["strict"])

        (self.td / ".novium" / "policy.json").unlink()
        self.manifest(policy={"licenses": {"deny": "GPL"}})
        policy = commands._load_license_policy(self.td)
        self.assertEqual(policy["deny"], ["GPL"])

    def test_cmd_licenses_branches(self):
        rows = [{"name": "curl", "version": "1", "kind": "lang",
                 "license": "MIT", "root": False}]
        violation = [{"name": "curl", "version": "1", "reason": "bad"}]
        with mock.patch.object(commands.NoviumManifest, "load",
                               return_value=mock.Mock()), \
             mock.patch("nupm.sbom.license_report", return_value=rows), \
             mock.patch("nupm.sbom.evaluate_license_policy",
                        side_effect=[[], [], violation]):
            base = {"path": ".", "allow": "", "deny": "", "strict": False,
                    "json": False}

            def lic_args(**kw):
                merged = base.copy()
                merged.update(kw)
                return self.ns(**merged)

            self.assertEqual(commands.cmd_licenses(lic_args(json=True)), 0)
            self.assertIn('"packages"', self.stdout)
            self.reset()
            self.assertEqual(commands.cmd_licenses(lic_args()), 0)
            self.assertIn("component(s)", self.stdout)
            self.reset()
            self.assertEqual(commands.cmd_licenses(lic_args()), 1)
            self.assertIn("[POLICY]", self.stdout)

        with mock.patch.object(commands.NoviumManifest, "load",
                               side_effect=ManifestError("bad")):
            self.assertEqual(commands.cmd_licenses(self.ns(
                path=".", allow="", deny="", strict=False, json=False)), 1)


class TestCommandsCiEnv(_Base):
    def ci_args(self, **kw):
        base = {"path": ".", "registry": "", "json": True, "offline": True,
                "frozen": True, "no_build": False, "no_test": False,
                "no_sbom": False, "no_audit": False, "no_harden": False,
                "no_workspace": False, "tier": "quick"}
        base.update(kw)
        return self.ns(**base)

    def test_ci_all_pass(self):
        self.manifest()
        report = mock.Mock()
        report.failed = False
        report.findings = []
        lock = mock.Mock()
        lock.verify_checksums.return_value = []
        lock.verify_content_hash.return_value = []
        lock.packages = {}
        with mock.patch.object(commands, "execute_install", return_value=0), \
             mock.patch("nupm.actions.do_build", return_value=0), \
             mock.patch("nupm.smart.declared_task", return_value="echo hi"), \
             mock.patch("nupm.smart._run_shell", return_value=0), \
             mock.patch("nupm.harden.harden_project", return_value=report), \
             mock.patch.object(commands.Lockfile, "load", return_value=lock), \
             mock.patch("nupm.audit.load_advisories", return_value=[]), \
             mock.patch("nupm.audit.scan", return_value=[]), \
             mock.patch("nupm.sbom.build_sbom", return_value={"components": []}):
            rc = commands.cmd_ci(self.ci_args())
        self.assertEqual(rc, 0)
        payload = json.loads(self.stdout)
        self.assertTrue(payload["ok"])
        self.assertEqual(payload["stages"][0]["stage"], "sync")

        with mock.patch.object(commands, "execute_install", return_value=0), \
             mock.patch("nupm.harden.harden_project", return_value=report):
            self.reset()
            rc = commands.cmd_ci(self.ci_args(json=False, no_build=True,
                                              no_test=True, no_sbom=True,
                                              no_audit=True, no_harden=True))
        self.assertEqual(rc, 0)
        self.assertIn("SKIP", self.stdout)

    def test_ci_skip_and_failure_paths(self):
        report = mock.Mock()
        report.failed = True
        report.findings = [object()]
        lock = mock.Mock()
        lock.verify_checksums.return_value = ["bad"]
        lock.verify_content_hash.return_value = []
        lock.packages = {}
        with mock.patch.object(commands, "execute_install", return_value=0), \
             mock.patch("nupm.actions.do_build", return_value=0), \
             mock.patch("nupm.smart.declared_task", return_value=None), \
             mock.patch("nupm.harden.harden_project", return_value=report), \
             mock.patch.object(commands.Lockfile, "load", return_value=lock), \
             mock.patch("nupm.audit.load_advisories", return_value=[]), \
             mock.patch("nupm.audit.scan", side_effect=AuditError("advisory")), \
             mock.patch("nupm.sbom.build_sbom", side_effect=ValueError("nope")), \
             mock.patch("nupm.commands.cmd_stress", return_value=0):
            rc = commands.cmd_ci(self.ci_args())
        self.assertEqual(rc, 1)
        payload = json.loads(self.stdout)
        self.assertFalse(payload["ok"])

        with mock.patch.object(commands, "execute_install", return_value=0), \
             mock.patch("nupm.actions.do_build", return_value=0), \
             mock.patch("nupm.smart.declared_task", return_value=None), \
             mock.patch("nupm.harden.harden_project", return_value=report), \
             mock.patch.object(commands.Lockfile, "load", return_value=None):
            self.reset()
            rc = commands.cmd_ci(self.ci_args(no_sbom=True))
        self.assertEqual(rc, 1)
        self.assertIn("no lockfile", self.stdout)

    def test_env_branches(self):
        descriptor = mock.Mock()
        descriptor.to_dict.return_value = {"set": {}}
        descriptor.packages = []
        descriptor.venv = False
        descriptor.prepend = {"PATH": ["a"]}
        mgr = mock.Mock()
        mgr.env_dir = self.td / "env"
        mgr.create.return_value = (descriptor, [])
        mgr.clean.return_value = True
        with mock.patch("nupm.env.EnvironmentManager", return_value=mgr), \
             mock.patch("nupm.env.apply_to_environ", return_value={}):
            rc = commands.cmd_env(self.ns(
                action="create",
                extra=["--path", str(self.td), "--venv", "--dry-run"],
                path=".", venv=False, dry_run=False))
            self.assertEqual(rc, 0)
            self.assertIn('"set"', self.stdout)

            mgr.load_descriptor.return_value = None
            self.reset()
            self.assertEqual(commands.cmd_env(self.ns(
                action="show", extra=[], path=".")), 1)
            self.reset()
            self.assertEqual(commands.cmd_env(self.ns(
                action="activate", extra=[], path=".")), 1)

            mgr.load_descriptor.return_value = {
                "project": "p", "platform": "x", "arch": "y", "env_dir": "e",
                "set": {"A": "1"}, "prepend": {"PATH": ["/a"]}}
            self.reset()
            self.assertEqual(commands.cmd_env(self.ns(
                action="show", extra=[], path=".")), 0)
            self.assertIn("/a", self.stdout)
            self.reset()
            self.assertEqual(commands.cmd_env(self.ns(
                action="activate", extra=[], path=".")), 0)
            self.assertIn("PowerShell", self.stdout)

            self.reset()
            self.assertEqual(commands.cmd_env(self.ns(
                action="run", extra=[], path=".")), 2)
            with mock.patch("subprocess.run",
                            return_value=argparse.Namespace(returncode=0)):
                self.reset()
                self.assertEqual(commands.cmd_env(self.ns(
                    action="run", extra=["--", "echo", "hi"], path=".")), 0)
            with mock.patch("subprocess.run", side_effect=FileNotFoundError("no")):
                self.reset()
                self.assertEqual(commands.cmd_env(self.ns(
                    action="run", extra=["--", "echo"], path=".")), 1)

            self.assertEqual(commands.cmd_env(self.ns(
                action="clean", extra=[], path=".")), 0)
            self.assertEqual(commands.cmd_env(self.ns(
                action="bogus", extra=[], path=".")), 1)


class TestCommandsSigningRegisterWhy(_Base):
    def test_config_set_parent_creation(self):
        original = Path.is_dir
        state = {"reported": False}

        def fake_is_dir(self, *a, **k):
            if (not state["reported"]
                    and str(self) == str(Path.cwd())):
                state["reported"] = True
                return False
            return original(self, *a, **k)

        with mock.patch.object(Path, "is_dir", fake_is_dir), \
             mock.patch.object(Path, "home", return_value=self.td):
            rc = commands.cmd_config(self.ns(
                action="set", key="offline", value="true"))
        self.assertEqual(rc, 0)

    def test_completion(self):
        with mock.patch("nupm.completion.render", return_value="SCRIPT"):
            self.assertEqual(commands.cmd_completion(self.ns(shell="bash")), 0)
            self.assertIn("SCRIPT", self.stdout)
        with mock.patch("nupm.completion.render", side_effect=ValueError("bad")):
            self.assertEqual(commands.cmd_completion(self.ns(shell="bogus")), 2)
            self.assertIn("completion: bad", self.stderr)

    def test_signing_commands(self):
        with mock.patch("nupm.signing.crypto_available", return_value=False):
            self.assertEqual(commands.cmd_keygen(self.ns(out=".")), 2)
            self.assertEqual(commands.cmd_sign_index(self.ns(
                registry_dir=".", key="k", publisher="")), 2)

        keypair = argparse.Namespace(
            private_key="PRIV", public_key="PUB", key_id="KID")
        with mock.patch("nupm.signing.crypto_available", return_value=True), \
             mock.patch("nupm.signing.generate_keypair", return_value=keypair):
            rc = commands.cmd_keygen(self.ns(out=str(self.td / "keys")))
        self.assertEqual(rc, 0)
        self.assertTrue((self.td / "keys" / "novium-signing.key").is_file())

        reg_dir = self.td / "reg"
        reg_dir.mkdir()
        (reg_dir / "registry.json").write_text("{}", encoding="utf-8")
        key_file = self.td / "key"
        key_file.write_text("KEY", encoding="utf-8")
        with mock.patch("nupm.signing.crypto_available", return_value=True), \
             mock.patch("nupm.signing.sign_index", return_value={}):
            self.assertEqual(commands.cmd_sign_index(self.ns(
                registry_dir=str(self.td / "missing"),
                key=str(key_file), publisher="")), 1)
            self.assertEqual(commands.cmd_sign_index(self.ns(
                registry_dir=str(reg_dir),
                key=str(self.td / "nokey"), publisher="")), 1)
            rc = commands.cmd_sign_index(self.ns(
                registry_dir=str(reg_dir), key=str(key_file), publisher="me"))
        self.assertEqual(rc, 0)

    def test_trust_commands(self):
        store = mock.Mock()
        store.as_dict.return_value = {"publishers": {}, "keys": {}}
        store.pin_publisher.return_value = "kid"
        store.rotate_publisher.return_value = ("old", "new")
        store.remove_publisher.return_value = True
        with mock.patch("nupm.signing.default_trust_store", return_value=store):
            self.assertEqual(commands.cmd_trust(self.ns(action="list")), 0)
            self.assertEqual(commands.cmd_trust(self.ns(
                action="add", publisher="", key="")), 2)
            self.assertEqual(commands.cmd_trust(self.ns(
                action="add", publisher="p", key="k")), 0)
            self.assertEqual(commands.cmd_trust(self.ns(
                action="rotate", publisher="", key="")), 2)
            with mock.patch.object(store, "rotate_publisher",
                                   side_effect=TrustError("bad")):
                self.assertEqual(commands.cmd_trust(self.ns(
                    action="rotate", publisher="p", key="k")), 1)
            with mock.patch.object(store, "rotate_publisher",
                                   return_value=("k", "k")):
                self.assertEqual(commands.cmd_trust(self.ns(
                    action="rotate", publisher="p", key="k")), 0)
            self.assertEqual(commands.cmd_trust(self.ns(
                action="remove", publisher="")), 2)
            self.assertEqual(commands.cmd_trust(self.ns(
                action="remove", publisher="p")), 0)
            self.assertEqual(commands.cmd_trust(self.ns(action="bogus")), 2)

    def test_register_commands(self):
        source = argparse.Namespace(
            name="n", source="/s", checksum="abcdef123456",
            used_by=[], last_synced=None, kind="local")
        with mock.patch.object(commands, "register_source", return_value=source):
            self.assertEqual(commands.cmd_register_local(self.ns(
                name="n", path="/s")), 0)
            self.assertEqual(commands.cmd_register_cloud(self.ns(
                name="n", url="http://x")), 0)
        with mock.patch.object(commands, "register_source",
                               side_effect=ValueError("bad")):
            self.assertEqual(commands.cmd_register_local(self.ns(
                name="n", path="/s")), 1)
            self.assertEqual(commands.cmd_register_cloud(self.ns(
                name="n", url="u")), 1)

        with mock.patch.object(commands, "list_sources", return_value=[]):
            self.assertEqual(commands.cmd_register(self.ns(action="list")), 0)
        with mock.patch.object(commands, "list_sources", return_value=[source]):
            self.assertEqual(commands.cmd_register(self.ns(action="list")), 0)
        with mock.patch.object(commands, "sync_sources", return_value=0):
            self.assertEqual(commands.cmd_register(self.ns(
                action="sync", json=False)), 0)
        with mock.patch.object(commands, "sync_sources", return_value=0), \
             mock.patch("nupm.commands.time.sleep",
                        side_effect=KeyboardInterrupt):
            self.assertEqual(commands.cmd_register(self.ns(
                action="watch", interval=0, json=False)), 0)
        with mock.patch.object(commands, "remove_source", return_value=True):
            self.assertEqual(commands.cmd_register(self.ns(
                action="remove", name="")), 2)
            self.assertEqual(commands.cmd_register(self.ns(
                action="remove", name="n")), 0)
        with mock.patch.object(commands, "remove_source", return_value=False):
            self.assertEqual(commands.cmd_register(self.ns(
                action="remove", name="n")), 1)
        self.assertEqual(commands.cmd_register(self.ns(action="bogus")), 2)

    def test_why_not(self):
        with mock.patch("nupm.why.explain", return_value="EXPLANATION"), \
             mock.patch("nupm.why.explain_spec", return_value={"ok": True}):
            self.assertEqual(commands.cmd_why_not(self.ns(
                spec="", path=".", registry="", json=False)), 2)
            self.assertEqual(commands.cmd_why_not(self.ns(
                spec="curl@1", path=".", registry="", json=False)), 0)
            self.assertIn("EXPLANATION", self.stdout)
            self.reset()
            self.assertEqual(commands.cmd_why_not(self.ns(
                spec="curl@1", path=".", registry="", json=True)), 0)
            self.assertIn('"ok"', self.stdout)


# ---------------------------------------------------------------------------
# Round 2: remaining cheap branches across commands.py, handlers and helpers
# ---------------------------------------------------------------------------
class TestCommandsRound2(_Base):
    def ci_args(self, **kw):
        base = {"path": ".", "registry": "", "json": True, "offline": True,
                "frozen": True, "no_build": False, "no_test": False,
                "no_sbom": False, "no_audit": False, "no_harden": False,
                "no_workspace": False, "tier": "quick"}
        base.update(kw)
        return self.ns(**base)

    def test_estimate_install_bad_rate(self):
        manifest = mock.Mock()
        manifest.all_dependencies.return_value = [object()]
        with mock.patch("nupm.manifest.NoviumManifest.load", return_value=manifest), \
             mock.patch("nupm.install._load_registry_index", return_value={}), \
             mock.patch("nupm.resolver.DependencyResolver") as resolver, \
             mock.patch.object(commands, "PackageCache") as cache, \
             mock.patch.dict(os.environ, {"NOVIUM_ESTIMATE_RATE_MBPS": "bad"}):
            resolver.return_value.resolve.return_value = argparse.Namespace(nodes=[])
            cache.return_value.has.return_value = False
            rc = commands._estimate_install(self.td, "", False)
        self.assertEqual(rc, 0)

    def test_dir_size_stat_failure(self):
        folder = self.td / "somedir"
        folder.mkdir()
        (folder / "f").write_bytes(b"12345")
        original = Path.stat

        def flaky(self, *a, **k):
            if self.name == "f":
                raise OSError("stat failed")
            return original(self, *a, **k)

        with mock.patch.object(Path, "stat", flaky):
            self.assertEqual(commands._dir_size(folder), 0)

    def test_cache_du_and_share_more_branches(self):
        cache = mock.Mock()
        cache.root = self.td / "cache"
        cache.packages_dir = self.td / "cache" / "packages"
        cache.content.objects_dir = self.td / "cache" / "objects"
        cache.downloads_dir = self.td / "cache" / "downloads"
        pkg_dir = cache.packages_dir / "lang" / "curl" / "1.0.0"
        pkg_dir.mkdir(parents=True)
        (pkg_dir / "f").write_bytes(b"abc")
        (cache.packages_dir / "loose.txt").write_text("x", encoding="utf-8")
        cache.gc.return_value = {"bytes": 10}
        with mock.patch.object(commands, "PackageCache", return_value=cache):
            rc = commands.cmd_cache(self.ns(action="du", json=True, top=10))
        self.assertEqual(rc, 0)

        entry = argparse.Namespace(name="curl", version=SemVer.parse("1.0.0"),
                                   kind="lang")
        missing = argparse.Namespace(name="ghost", version=SemVer.parse("1.0.0"),
                                     kind="lang")
        bad_meta = argparse.Namespace(name="bad", version=SemVer.parse("1.0.0"),
                                      kind="lang")
        lock = mock.Mock()
        lock.packages = {"curl": entry, "ghost": missing, "bad": bad_meta}
        source = self.td / "src"
        source.mkdir()
        (source / ".novium-package.json").write_text(
            json.dumps({"contentHash": "ab" * 32}), encoding="utf-8")
        bad_source = self.td / "bad_src"
        bad_source.mkdir()
        (bad_source / ".novium-package.json").write_text("{bad", encoding="utf-8")
        cache.package_path.side_effect = lambda name, *_a, **_k: {
            "curl": source, "bad": bad_source}.get(name, self.td / "nope")
        cache.content.object_path.return_value = self.td / "nope"
        with mock.patch.object(commands, "PackageCache", return_value=cache), \
             mock.patch.object(commands.Lockfile, "load", return_value=lock), \
             mock.patch("nupm.platform_tag.host_platform", return_value="linux"):
            rc = commands.cmd_cache(self.ns(
                action="share", path=".", out=str(self.td / "b.tar.gz")))
        self.assertEqual(rc, 0)

    def fetch_args(self, **kw):
        base = {"urls": [], "from_file": "", "algo": "sha256", "sha256": "",
                "checksum": "", "background": False, "stdout": False, "out": "",
                "jobs": 4, "timeout": 30.0, "max_bytes": 0, "no_resume": False,
                "json": False}
        base.update(kw)
        return self.ns(**base)

    def test_fetch_error_branches(self):
        rc = commands.cmd_fetch(self.fetch_args(
            from_file=str(self.td / "missing.txt")))
        self.assertEqual(rc, 2)
        self.assertIn("cannot read manifest", self.stderr)

        rc = commands.cmd_fetch(self.fetch_args(
            urls=["http://example.test/x"], background=True, stdout=True))
        self.assertEqual(rc, 2)
        self.assertIn("--stdout cannot be used with --background", self.stderr)

    def test_explain_and_toolchain_missing_tools(self):
        recs = {"detected": [],
                "missing": [{"name": "x", "reason": "r", "hint": "h"}],
                "upgrades": []}
        with mock.patch("nupm.guard.verify_audit", return_value=(True, "ok")), \
             mock.patch("nupm.guard.load_policy",
                        return_value=guard.SecurityPolicy()), \
             mock.patch("nupm.guard.audit_path", return_value=self.td / "a.log"), \
             mock.patch("nupm.software.recommend", return_value=recs):
            rc = commands.cmd_explain(self.ns(path=".", command=[], json=False))
        self.assertEqual(rc, 0)
        self.assertIn("Needs attention: x", self.stdout)
        self.assertIn("Try: h", self.stdout)

        recs = {"detected": [],
                "missing": [{"name": "x", "reason": "r", "hint": "h"}],
                "upgrades": [{"name": "y", "hint": "h2"}]}
        with mock.patch("nupm.software.detect_tools", return_value={}), \
             mock.patch("nupm.software.recommend", return_value=recs):
            rc = commands.cmd_toolchain(self.ns(
                action="recommend", path=".", tool="", extra=[],
                json=False, registry=""))
        self.assertEqual(rc, 0)
        self.assertIn("upgrade y", self.stdout)

    def test_test_falls_back_to_stress_with_member(self):
        with mock.patch.object(commands, "_resolve_workspace_member",
                               return_value=self.td), \
             mock.patch("nupm.smart.declared_task", return_value=None), \
             mock.patch("nupm.commands.cmd_stress", return_value=0) as stress:
            rc = commands.cmd_t(self.ns(
                software="app", tier="quick", only="", extra_args=""))
        self.assertEqual(rc, 0)
        stress.assert_called_once()
        ns = stress.call_args.args[0]
        self.assertIsNone(ns.software)

    def test_ci_stress_stage(self):
        self.manifest()
        (self.td / "Novium Test framework" / "novium_stress").mkdir(parents=True)
        report = mock.Mock()
        report.failed = False
        report.findings = []
        lock = mock.Mock()
        lock.verify_checksums.return_value = []
        lock.verify_content_hash.return_value = []
        lock.packages = {}
        ws = mock.Mock()
        ws.root = self.td
        with mock.patch.object(commands, "execute_install", return_value=0), \
             mock.patch("nupm.actions.do_build", return_value=0), \
             mock.patch("nupm.smart.declared_task", return_value=None), \
             mock.patch("nupm.harden.harden_project", return_value=report), \
             mock.patch.object(commands.Lockfile, "load", return_value=lock), \
             mock.patch("nupm.audit.load_advisories", return_value=[]), \
             mock.patch("nupm.audit.scan", return_value=[]), \
             mock.patch("nupm.sbom.build_sbom", return_value={"components": []}), \
             mock.patch("nupm.commands.cmd_stress", return_value=0) as stress, \
             mock.patch("nupm.workspace.WorkspaceManager", return_value=ws):
            rc = commands.cmd_ci(self.ci_args())
        self.assertEqual(rc, 0)
        stress.assert_called_once()

    def test_env_more_branches(self):
        descriptor = mock.Mock()
        descriptor.to_dict.return_value = {"set": {}}
        descriptor.packages = []
        descriptor.venv = False
        descriptor.prepend = {"PATH": ["a"]}
        mgr = mock.Mock()
        mgr.env_dir = self.td / "env"
        mgr.create.return_value = (descriptor, [])
        with mock.patch("nupm.env.EnvironmentManager", return_value=mgr):
            rc = commands.cmd_env(self.ns(
                action="create",
                extra=["--path=" + str(self.td), "--dry-run"],
                path=".", venv=False, dry_run=False))
            self.assertEqual(rc, 0)
            self.reset()
            rc = commands.cmd_env(self.ns(
                action="create", extra=[], path=".", venv=False, dry_run=False))
            self.assertEqual(rc, 0)
            self.assertIn("prepend PATH", self.stdout)

    def test_trust_list_populated_and_noop_rotate(self):
        store = mock.Mock()
        store.as_dict.return_value = {"publishers": {"p": "kid"}, "keys": {}}
        store.rotate_publisher.return_value = ("kid", "kid")
        with mock.patch("nupm.signing.default_trust_store", return_value=store):
            rc = commands.cmd_trust(self.ns(action="list"))
            self.assertEqual(rc, 0)
            self.assertIn("p -> kid", self.stdout)
            rc = commands.cmd_trust(self.ns(
                action="rotate", publisher="p", key="k"))
            self.assertEqual(rc, 0)
            self.assertIn("no change", self.stdout)


class TestTaskTrustRound2(_Base):
    def test_policy_for_final_fallback(self):
        with mock.patch("nupm.tasktrust.load_trust",
                        return_value={"policy": "bogus"}):
            mode = tasktrust.policy_for(
                self.td, config={}, env={})
        self.assertEqual(mode, "ask")


class TestHandlersRound2(_Base):
    def node(self, kind, source=""):
        return argparse.Namespace(
            name="pkg", version=SemVer.parse("1.0.0"), kind=kind,
            source=source, checksum="abc", options={}, dependencies={})

    def test_base_abstract_bodies(self):
        from nupm.handlers.base import PackageHandler

        class Dummy(PackageHandler):
            @property
            def kind(self):
                return PackageHandler.kind.fget(self)

            def install(self, node, project_dir, cache):
                return PackageHandler.install(self, node, project_dir, cache)

            def post_install(self, project_dir, all_installed):
                return PackageHandler.post_install(self, project_dir, all_installed)

        dummy = Dummy()
        self.assertIsNone(dummy.kind)
        self.assertIsNone(dummy.install(None, self.td, None))
        self.assertIsNone(dummy.post_install(self.td, []))

    def test_handlers_install_file_source(self):
        from nupm.handlers.cabi_handler import CAbiHandler
        from nupm.handlers.crate_handler import CrateHandler
        from nupm.handlers.dataset_handler import DatasetHandler
        from nupm.handlers.hardware_handler import HardwareHandler
        from nupm.handlers.lang_handler import LangHandler
        from nupm.handlers.model_handler import ModelHandler
        from nupm.handlers.python_handler import PythonHandler
        from nupm.handlers.skill_handler import SkillHandler

        source = self.td / "artifact.bin"
        source.write_bytes(b"data")
        cache = mock.Mock()
        cache.get.return_value = None
        for handler in (CAbiHandler(), CrateHandler(), DatasetHandler(),
                        HardwareHandler(), LangHandler(), ModelHandler(),
                        PythonHandler(), SkillHandler()):
            with self.subTest(handler=type(handler).__name__):
                node = self.node(handler.kind, str(source))
                target_dir = handler.install(node, self.td, cache)
                self.assertTrue((target_dir / "artifact.bin").is_file())

    def test_handlers_post_install_continue_branches(self):
        from nupm.handlers.cabi_handler import CAbiHandler
        from nupm.handlers.crate_handler import CrateHandler
        from nupm.handlers.dataset_handler import DatasetHandler
        from nupm.handlers.hardware_handler import HardwareHandler
        from nupm.handlers.lang_handler import LangHandler
        from nupm.handlers.model_handler import ModelHandler
        from nupm.handlers.python_handler import PythonHandler
        from nupm.handlers.skill_handler import SkillHandler

        layout = argparse.Namespace(
            include_dirs=[], library_dirs=[], libraries=[], c_flags=[], symbols=[])
        with mock.patch("nupm.cpp.discover_layout", return_value=layout), \
             mock.patch("nupm.cpp.write_pkgconfig", return_value=self.td / "pc"):
            CAbiHandler().post_install(self.td, [self.node("lang")])
        (self.td / "Cargo.toml").write_text("[package]\n", encoding="utf-8")
        CrateHandler().post_install(self.td, [self.node("lang")])
        DatasetHandler().post_install(self.td, [self.node("lang")])
        HardwareHandler().post_install(self.td, [self.node("lang")])
        LangHandler().post_install(self.td, [self.node("lang")])
        ModelHandler().post_install(self.td, [self.node("lang")])
        PythonHandler().post_install(self.td, [self.node("lang")])
        SkillHandler().post_install(self.td, [self.node("lang")])


class TestSmallModulesRound2(_Base):
    def test_completion_unsupported_and_no_subparsers(self):
        import argparse as _argparse

        from nupm import completion

        parser = _argparse.ArgumentParser()
        self.assertEqual(completion._subparsers(parser), {})
        with self.assertRaises(ValueError):
            completion.render("fish", parser)

    def test_config_helpers(self):
        from nupm import config

        with mock.patch.dict(os.environ, {"NOVIUM_CONFIG": str(self.td / "c.toml")}):
            self.assertEqual(config._candidate_paths()[-1], self.td / "c.toml")
        self.assertTrue(config.config_bool({}, "x", "NOVIUM_UNSET_X",
                                           cli_value="yes"))
        self.assertEqual(
            config.config_int({}, "x", "NOVIUM_UNSET_X", cli_value="bad",
                              default=7), 7)

    def test_locking_posix_and_release_without_handle(self):
        from nupm import locking

        lock = locking.FileLock(self.td / "lock")
        lock.release()  # _fh is None -> early return (line 69)
        fh = open(self.td / "lock2", "a+")  # noqa: SIM115
        self.addCleanup(fh.close)
        lock._fh = fh
        with mock.patch.object(locking.os, "name", "posix"), \
             mock.patch.object(locking, "fcntl", create=True) as fcntl:
            lock._lock()
            lock._unlock()
        self.assertEqual(fcntl.flock.call_count, 2)

    def test_why_augments_cache_and_explains_satisfiable(self):
        from nupm import why

        self.manifest()
        cached = argparse.Namespace(
            name="curl", version=SemVer.parse("1.0.0"), kind="lang",
            path=self.td / "cached", checksum="abc", metadata={})
        result = argparse.Namespace(
            packages=[argparse.Namespace(key="lang:curl", version="1.0.0")])
        with mock.patch("nupm.install._load_registry_index", return_value={}), \
             mock.patch("nupm.cache.PackageCache") as cache, \
             mock.patch("nupm.why.solve", return_value=result):
            cache.return_value.list_packages.return_value = [cached]
            text = why.explain("curl@1.0.0", self.td)
        self.assertIn("Resolution:", text)
        self.assertIn("lang:curl@1.0.0", text)

        with mock.patch("nupm.install._load_registry_index", return_value={}), \
             mock.patch("nupm.cache.PackageCache") as cache, \
             mock.patch("nupm.why.solve", return_value=result):
            cache.return_value.list_packages.side_effect = OSError("no cache")
            why.explain("curl@1.0.0", self.td)

    def test_audit_paths_and_errors(self):
        from nupm import audit

        advisory = self.td / "advisories.json"
        advisory.write_text(json.dumps({"advisories": []}), encoding="utf-8")
        with mock.patch.dict(os.environ, {"NOVIUM_ADVISORIES": str(advisory)}):
            paths = audit._advisory_paths()
        self.assertIn(advisory, paths)

        advisory.write_text(json.dumps({"advisories": "not-a-list"}),
                            encoding="utf-8")
        with self.assertRaises(AuditError):
            audit.load_advisories(str(advisory))  # not a list -> line 82

        advisory.write_text("[1, 2]", encoding="utf-8")
        self.assertIsInstance(audit.load_advisories(str(advisory)), list)

        lock = mock.Mock()
        entry = argparse.Namespace(kind="lang", version=SemVer.parse("1.0.0"))
        lock.packages = {"lang:curl": entry}
        adv = [{"package": "curl", "kind": "model", "affected": ">=0"},
               {"package": "curl", "kind": "lang", "affected": "??bad??"}]
        self.assertEqual(len(audit.scan(lock, adv)), 1)

    def test_runtime_fallback_version_sort(self):
        from nupm import runtime

        key = runtime.runtime_key("a", "1.0.0", "lang")
        runtimes = {
            key: argparse.Namespace(
                name="a", version="1.0.0", kind="lang",
                path=self.td / "a", active=True),
            "lang:b@2.0.0": argparse.Namespace(
                name="b", version="2.0.0", kind="lang",
                path=self.td / "b", active=False),
        }
        with mock.patch.object(runtime, "load_runtimes", return_value=runtimes), \
             mock.patch("nupm.manifest.SemVer.parse",
                        side_effect=ValueError("bad")), \
             mock.patch.object(runtime, "_set_active_runtime") as set_active, \
             mock.patch.object(runtime, "save_runtimes"):
            result = runtime.remove_runtime("a", "1.0.0", "lang")
        self.assertTrue(result)
        set_active.assert_called_once()

    def test_software_ledger_and_upgrade_errors(self):
        from nupm import software

        with mock.patch("nupm.guard.harden_permissions",
                        side_effect=OSError("readonly")):
            software.save_ledger(self.td / "ledger.json", software._empty_ledger())

        packages = {"curl": "1.0.0"}
        with mock.patch("nupm.registry.PackageRegistry") as registry_cls:
            registry_cls.return_value.get_package_versions.side_effect = OSError("no")
            self.assertEqual(
                software._upgrade_suggestions(
                    {"packages": packages}, None), [])
        with mock.patch("nupm.registry.PackageRegistry",
                        side_effect=OSError("no registry")):
            self.assertEqual(
                software._upgrade_suggestions(
                    {"packages": packages}, None), [])


if __name__ == "__main__":
    unittest.main()
