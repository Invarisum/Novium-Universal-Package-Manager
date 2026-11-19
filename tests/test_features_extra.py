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


if __name__ == "__main__":
    unittest.main()
