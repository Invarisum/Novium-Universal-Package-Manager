"""Tests for fetch manifests, cache du, install estimates and quick commands."""
from __future__ import annotations

import contextlib
import hashlib
import io
import json
import os
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from nupm import cli

REPO = Path(__file__).resolve().parent.parent
REGISTRY = REPO / "registry"


class TestFetchManifest(unittest.TestCase):
    def test_manifest_with_per_file_checksums(self):
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            source = root / "src.bin"
            source.write_bytes(b"payload" * 100)
            digest = hashlib.sha256(source.read_bytes()).hexdigest()
            manifest = root / "urls.txt"
            manifest.write_text(f"# comment\n{source.as_uri()} copy.bin {digest}\n",
                                encoding="utf-8")
            target_dir = root / "out"
            target_dir.mkdir()
            out = io.StringIO()
            with contextlib.redirect_stdout(out):
                rc = cli.main(["fetch", "--from", str(manifest),
                               "-o", str(target_dir), "--jobs", "2"])
            self.assertEqual(rc, 0, out.getvalue())
            self.assertEqual((target_dir / "copy.bin").read_bytes(),
                             source.read_bytes())

    def test_manifest_checksum_mismatch_fails(self):
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            source = root / "src.bin"
            source.write_bytes(b"payload")
            manifest = root / "urls.txt"
            manifest.write_text(f"{source.as_uri()} copy.bin {'0' * 64}\n", encoding="utf-8")
            err = io.StringIO()
            with contextlib.redirect_stderr(err):
                rc = cli.main(["fetch", "--from", str(manifest), "-o", str(root / "out")])
            self.assertEqual(rc, 1)
            self.assertIn("FAILED", err.getvalue())

    def test_manifest_json_is_clean(self):
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            source = root / "src.bin"
            source.write_bytes(b"x")
            manifest = root / "urls.txt"
            manifest.write_text(source.as_uri() + "\n", encoding="utf-8")
            out = io.StringIO()
            with contextlib.redirect_stdout(out):
                rc = cli.main(["fetch", "--from", str(manifest), "--json",
                               "-o", str(root / "out-json")])
            self.assertEqual(rc, 0)
            data = json.loads(out.getvalue())
            self.assertTrue(data[0]["ok"])


class TestCacheDiskUsage(unittest.TestCase):
    def test_du_json(self):
        with tempfile.TemporaryDirectory() as td:
            env = mock.patch.dict(os.environ, {"NOVIUM_CACHE_DIR": td})
            env.start()
            self.addCleanup(env.stop)
            out = io.StringIO()
            with contextlib.redirect_stdout(out):
                rc = cli.main(["cache", "du", "--json"])
            self.assertEqual(rc, 0)
            data = json.loads(out.getvalue())
            for key in ("root", "total_bytes", "packages_bytes", "objects_bytes",
                        "downloads_bytes", "reclaimable_bytes", "largest"):
                self.assertIn(key, data)


class TestEstimateAndQuickCommands(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.project = Path(self.tmp.name) / "proj"
        self.project.mkdir()
        (self.project / "novium.json").write_text(json.dumps({
            "name": "demo", "version": "1.0.0", "kind": "lang",
            "dependencies": {"hello-novium": "^1.0.0"},
        }), encoding="utf-8")
        old_cwd = os.getcwd()
        os.chdir(self.project)
        self.env = mock.patch.dict(
            os.environ, {"NOVIUM_CACHE_DIR": str(Path(self.tmp.name) / "cache")})
        self.env.start()
        # LIFO: chdir back before the temp directory is removed.
        self.addCleanup(self.tmp.cleanup)
        self.addCleanup(self.env.stop)
        self.addCleanup(os.chdir, old_cwd)

    def test_estimate_json(self):
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            rc = cli.main(["--registry", str(REGISTRY), "i", "--estimate", "--json"])
        self.assertEqual(rc, 0)
        data = json.loads(out.getvalue())
        self.assertEqual(len(data["packages"]), 1)
        self.assertIn("estimate", data)

    def test_doctor_fix_flag(self):
        with mock.patch("nupm.commands.cmd_fix", return_value=0) as fix:
            out = io.StringIO()
            with contextlib.redirect_stdout(out):
                rc = cli.main(["doctor", "--fix"])
        self.assertEqual(rc, 0)
        self.assertTrue(fix.called)
        self.assertTrue(fix.call_args.args[0].yes)

    def test_shell_prompt(self):
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            rc = cli.main(["shell", "prompt", "--path", str(self.project)])
        self.assertEqual(rc, 0)
        text = out.getvalue().strip()
        self.assertIn("demo", text)
        self.assertIn("deps:", text)
        self.assertIn("tools:", text)

    def test_outdated_digest(self):
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            rc = cli.main(["--registry", str(REGISTRY), "outdated", "--digest"])
        self.assertEqual(rc, 0)
        self.assertIn("update(s) available", out.getvalue())


class TestNewHelpers(unittest.TestCase):
    def test_prompt_themes(self):
        from nupm.shell import render_prompt

        self.assertEqual(render_prompt("demo", "none", "stale", "ok", "minimal"), "demo!")
        self.assertEqual(render_prompt("demo", "none", "ok", "ok", "minimal"), "demo")
        self.assertIn("deps=stale", render_prompt("demo", "x", "stale", "ok", "compact"))
        self.assertIn("rt:", render_prompt("demo", "x", "ok", "ok", "plain"))
        with mock.patch.dict(os.environ, {"NO_COLOR": "1"}):
            plain = render_prompt("demo", "x", "ok", "ok", "color")
        self.assertNotIn("\033[", plain)

    def test_explain_command_deep_dive(self):
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            rc = cli.main(["explain", "install", "--json"])
        self.assertEqual(rc, 0)
        data = json.loads(out.getvalue())
        self.assertEqual(data["command"]["command"], "install")
        self.assertIn("deps_reason", data["command"])

    def test_fetch_background_queues_job(self):
        with tempfile.TemporaryDirectory() as td:
            source = Path(td) / "f.bin"
            source.write_bytes(b"x")
            with mock.patch("nupm.jobs.create_job", return_value="job-123") as create:
                out = io.StringIO()
                with contextlib.redirect_stdout(out):
                    rc = cli.main(["fetch", source.as_uri(), "--background"])
            self.assertEqual(rc, 0)
            self.assertIn("job-123", out.getvalue())
            self.assertEqual(create.call_args.args[0], "fetch")

    def test_cache_share_bundle(self):
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            project = root / "proj"
            project.mkdir()
            (project / "novium.json").write_text(json.dumps({
                "name": "demo", "version": "1.0.0", "kind": "lang",
                "dependencies": {"hello-novium": "^1.0.0"},
            }), encoding="utf-8")
            env = mock.patch.dict(
                os.environ, {"NOVIUM_CACHE_DIR": str(root / "cache")})
            env.start()
            self.addCleanup(env.stop)
            old = os.getcwd()
            os.chdir(project)
            try:
                with contextlib.redirect_stdout(io.StringIO()):
                    cli.main(["--registry", str(REGISTRY), "install"])
                bundle = root / "share.tar.gz"
                out = io.StringIO()
                with contextlib.redirect_stdout(out):
                    rc = cli.main(["cache", "share", "--path", str(project),
                                   "--out", str(bundle)])
                self.assertEqual(rc, 0, out.getvalue())
                self.assertTrue(bundle.is_file())
                self.assertIn("shared bundle", out.getvalue())
            finally:
                os.chdir(old)  # leave the temp tree before TemporaryDirectory cleans it


class TestShareCLI(unittest.TestCase):
    def test_list_and_pull_through_cli(self):
        from nupm import share

        with tempfile.TemporaryDirectory() as td:
            root = Path(td) / "shared"
            root.mkdir()
            (root / "hello.txt").write_text("lan hello", encoding="utf-8")
            server, thread, port = share._start_background(root, host="127.0.0.1", port=0)
            try:
                peer = f"127.0.0.1:{port}"
                out = io.StringIO()
                with contextlib.redirect_stdout(out):
                    rc = cli.main(["share", "list", peer, "--json"])
                self.assertEqual(rc, 0)
                self.assertEqual(json.loads(out.getvalue())[0]["name"], "hello.txt")

                dest = Path(td) / "downloaded"
                dest.mkdir()
                out = io.StringIO()
                with contextlib.redirect_stdout(out):
                    rc = cli.main(["share", "pull", peer, "hello.txt", "--out", str(dest)])
                self.assertEqual(rc, 0)
                self.assertEqual((dest / "hello.txt").read_text(encoding="utf-8"),
                                 "lan hello")
            finally:
                server.shutdown()
                server.server_close()
                thread.join(timeout=5)


class TestBackendAndTaskCLI(unittest.TestCase):
    def test_install_via_backend_dry_run(self):
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            rc = cli.main(["i", "requests", "--via", "pip", "--dry-run"])
        self.assertEqual(rc, 0)
        self.assertIn("pip", out.getvalue())

    def test_search_via_backend(self):
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            rc = cli.main(["search", "numpy", "--via", "pip", "--dry-run"])
        self.assertEqual(rc, 0)
        self.assertIn("pip", out.getvalue())

    def test_task_trust_cli(self):
        with tempfile.TemporaryDirectory() as td:
            proj = Path(td) / "proj"
            proj.mkdir()
            (proj / "novium.json").write_text(
                json.dumps({"name": "demo", "version": "1.0.0", "kind": "lang"}),
                encoding="utf-8")
            out = io.StringIO()
            with contextlib.redirect_stdout(out):
                rc = cli.main(["task", "trust", "--path", str(proj)])
            self.assertEqual(rc, 0)
            self.assertIn("Task policy", out.getvalue())
            out = io.StringIO()
            with contextlib.redirect_stdout(out):
                rc = cli.main(["task", "allow", "python --version", "--path", str(proj)])
            self.assertEqual(rc, 0)
            self.assertIn("allowed", out.getvalue())


class TestV13Commands(unittest.TestCase):
    def test_new_scaffolds_project(self):
        with tempfile.TemporaryDirectory() as td:
            out = io.StringIO()
            with contextlib.redirect_stdout(out):
                rc = cli.main(["new", "python", "demo", "--path", td])
            self.assertEqual(rc, 0)
            self.assertTrue((Path(td) / "demo" / "novium.json").is_file())

    def test_new_list_templates(self):
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            rc = cli.main(["new", "list"])
        self.assertEqual(rc, 0)
        self.assertIn("workspace", out.getvalue())

    def test_plugin_list_json(self):
        with tempfile.TemporaryDirectory() as td:
            with mock.patch.dict(os.environ, {"NOVIUM_HOME": td}):
                out = io.StringIO()
                with contextlib.redirect_stdout(out):
                    rc = cli.main(["plugin", "list", "--json"])
            self.assertEqual(rc, 0)
            self.assertIn("plugins", json.loads(out.getvalue()))

    def test_workspace_link(self):
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            (root / "novium.workspace.json").write_text(json.dumps({
                "workspace": "test", "members": {"a": {"path": "a"}},
            }), encoding="utf-8")
            member = root / "a"
            member.mkdir()
            (member / "novium.json").write_text(json.dumps({
                "name": "a", "version": "1.0.0", "kind": "lang"}), encoding="utf-8")
            out = io.StringIO()
            with contextlib.redirect_stdout(out):
                rc = cli.main(["workspace", "link", "--path", str(root)])
            self.assertEqual(rc, 0)
            self.assertIn("a@1.0.0", out.getvalue())


if __name__ == "__main__":
    unittest.main()
