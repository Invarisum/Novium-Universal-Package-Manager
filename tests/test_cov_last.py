"""Final coverage gaps: defensive branches across core modules."""
from __future__ import annotations

import argparse
import importlib
import json
import tarfile
import tempfile
import unittest
from pathlib import Path
from unittest import mock

import nupm
from nupm import cli, cpp, selfupdate, signing, workspace
from nupm.guard import SecurityError
from nupm.manifest import ManifestError, NoviumManifest


class TestFinalCoverage(unittest.TestCase):
    def test_version_fallback_without_distribution_metadata(self):
        from importlib.metadata import PackageNotFoundError

        with mock.patch("importlib.metadata.version",
                        side_effect=PackageNotFoundError):
            importlib.reload(nupm)
            self.assertEqual(nupm.__version__, nupm._FALLBACK_VERSION)
        importlib.reload(nupm)

    def test_suggest_command_without_subparsers(self):
        self.assertIsNone(cli._suggest_command("instal", argparse.ArgumentParser()))

    def test_error_hint_branches(self):
        self.assertIn("doctor", cli._error_hint(SecurityError("bad sig"), "install"))
        self.assertIn("init", cli._error_hint(ManifestError("bad"), "manifest"))
        self.assertIn("init", cli._error_hint(FileNotFoundError("x"), "install"))
        self.assertIn("doctor", cli._error_hint(RuntimeError("x"), "b"))
        self.assertIn("help", cli._error_hint(RuntimeError("x"), "list"))

    def test_cli_explain_and_verbose_exception(self):
        import contextlib
        import io

        buf = io.StringIO()
        with contextlib.redirect_stdout(buf), contextlib.redirect_stderr(buf):
            rc = cli.main(["--explain", "joke"])
        self.assertEqual(rc, 0)
        self.assertIn("audit:", buf.getvalue())

        with mock.patch("nupm.cli.joke_command", side_effect=RuntimeError("boom")):
            buf = io.StringIO()
            with contextlib.redirect_stdout(buf), contextlib.redirect_stderr(buf):
                rc = cli.main(["--verbose", "joke"])
        self.assertEqual(rc, 1)
        self.assertIn("Traceback", buf.getvalue())

    def test_cpp_helpers(self):
        self.assertEqual(cpp._as_list("x"), ["x"])
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            lib = root / "lib" / "libx.so"
            lib.parent.mkdir(parents=True)
            lib.write_bytes(b"x")
            layout = cpp.discover_layout(root, {"library": "lib/libx.so"})
            self.assertIn("lib", " ".join(layout.libraries))

    def test_selfupdate_tar_filter_fallback(self):
        artifact = Path("p.tgz")
        archive = mock.MagicMock()
        archive.__enter__ = mock.Mock(return_value=archive)
        archive.__exit__ = mock.Mock(return_value=False)
        archive.extractall.side_effect = [TypeError("old python"), None]
        with mock.patch.object(tarfile, "open", return_value=archive), \
             mock.patch("tempfile.mkdtemp", return_value=str(Path("stage"))), \
             mock.patch.object(Path, "iterdir", return_value=[]), \
             mock.patch.object(Path, "is_file", return_value=True), \
             mock.patch("subprocess.run", return_value=mock.Mock(returncode=0)):
            rc = selfupdate._install_artifact(artifact, "2")
        self.assertEqual(rc, 0)
        self.assertEqual(archive.extractall.call_count, 2)

    def test_manifest_type_guards(self):
        for field in ("build", "dependencies", "python_dependencies", "profiles"):
            data = {"name": "x", "version": "1.0.0", field: "not-an-object"}
            with self.assertRaises(ManifestError):
                NoviumManifest.from_dict(data)

    def test_trust_store_non_object(self):
        with tempfile.TemporaryDirectory() as td:
            path = Path(td) / "trust.json"
            path.write_text("[]", encoding="utf-8")
            with self.assertRaises(signing.TrustError):
                signing.TrustStore(path)

    def test_workspace_malformed_member_entry(self):
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            (root / "novium.workspace.json").write_text(json.dumps({
                "workspace": "test", "members": {"runtime": "not-a-dict"},
            }), encoding="utf-8")
            findings = workspace.WorkspaceManager(root).audit()
            self.assertIsInstance(findings, list)


if __name__ == "__main__":
    unittest.main()
