"""Target-aware artifact selection and the ``why-not`` diagnostic."""
from __future__ import annotations

import json
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from nupm.cli import build_parser
from nupm.install import _node_artifact
from nupm.lockfile import Lockfile
from nupm.manifest import SemVer
from nupm.resolver import ResolvedNode
from nupm.why import explain_spec


def _node() -> ResolvedNode:
    return ResolvedNode(
        name="pkg", version=SemVer.parse("1.0.0"), kind="lang",
        source="", checksum="", dependencies={},
        options={"artifacts": [
            {"url": "n1.tar.gz", "sha256": "a", "target": "novium_n1",
             "kind": "source"},
            {"url": "generic.tar.gz", "sha256": "b", "kind": "source"},
            {"url": "other.tar.gz", "sha256": "c", "target": "other",
             "kind": "source"},
        ]},
    )


class TestTargetSelection(unittest.TestCase):
    def test_target_specific_artifact_wins(self):
        self.assertEqual(_node_artifact(_node(), True, "novium_n1")["url"],
                         "n1.tar.gz")
        self.assertEqual(_node_artifact(_node(), True, "other")["url"],
                         "other.tar.gz")

    def test_unknown_target_falls_back_to_universal(self):
        self.assertEqual(_node_artifact(_node(), True, "unknown")["url"],
                         "generic.tar.gz")

    def test_no_target_uses_host_selection(self):
        self.assertEqual(_node_artifact(_node(), True)["url"], "n1.tar.gz")

    def test_lockfile_target_roundtrip(self):
        lock = Lockfile(target="novium_n1")
        data = lock.to_dict()
        self.assertEqual(data["target"], "novium_n1")
        self.assertEqual(Lockfile.from_dict(data).target, "novium_n1")
        # target is informational and must not change contentHash
        self.assertEqual(lock.compute_content_hash(),
                         Lockfile(target="").compute_content_hash())

    def test_cli_flag(self):
        args = build_parser().parse_args(
            ["install", "--target", "novium_n1", "--dry-run"])
        self.assertEqual(args.target, "novium_n1")


class TestWhyNot(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp(prefix="nupm-why-not-")
        Path(self.tmp, "novium.json").write_text(
            json.dumps({"name": "app", "version": "1.0.0"}), encoding="utf-8")

    def tearDown(self):
        import shutil
        shutil.rmtree(self.tmp, ignore_errors=True)

    def test_missing_package_is_explained(self):
        with mock.patch("nupm.why._load_registry_index", return_value={}), \
             mock.patch("nupm.cache.PackageCache.list_packages", return_value=[]):
            result = explain_spec("does-not-exist@1.0.0", self.tmp)
        self.assertFalse(result["satisfiable"])
        self.assertIn("not found", result["reason"])

    def test_satisfiable_version_is_explained(self):
        index = {"pkg": {"1.0.0": {
            "kind": "lang", "source": "", "sha256": "", "dependencies": {},
        }}}
        with mock.patch("nupm.why._load_registry_index", return_value=index), \
             mock.patch("nupm.cache.PackageCache.list_packages", return_value=[]):
            result = explain_spec("pkg@1.0.0", self.tmp)
        self.assertTrue(result["satisfiable"])
        self.assertIn("lang:pkg@1.0.0", result["plan"])


if __name__ == "__main__":
    unittest.main()
