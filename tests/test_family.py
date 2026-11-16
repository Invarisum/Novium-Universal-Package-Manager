"""Tests for the ``novium`` family umbrella CLI."""
from __future__ import annotations

import contextlib
import io
import json
import os
import shutil
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from nupm import family
from nupm.workspace import WorkspaceManager


class TestFamilyCLI(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp(prefix="nupm-family-test-")
        self.member = Path(self.tmp) / "tiny"
        self.member.mkdir()
        (self.member / "novium.json").write_text(
            json.dumps({"name": "tiny", "version": "9.9.9", "kind": "lang"}),
            encoding="utf-8",
        )
        (self.member / "novium-upm.py").write_text("print('tiny')\n", encoding="utf-8")
        (Path(self.tmp) / "novium.workspace.json").write_text(
            json.dumps({
                "workspace": "novium-stack",
                "version": "1.0.0",
                "members": {
                    "tiny": {"path": "tiny", "version": "9.9.9",
                             "role": "test member"},
                },
            }),
            encoding="utf-8",
        )
        self.ws = WorkspaceManager(self.tmp)

    def tearDown(self):
        shutil.rmtree(self.tmp, ignore_errors=True)

    def _dry(self, *args):
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            rc = family.main(["--stack", self.tmp, "--dry-run", *args])
        return rc, out.getvalue()

    def test_resolve_member_aliases(self):
        for token in ("tiny", "tiny", str(self.member)):
            resolved = family.resolve_member(token, self.ws)
            self.assertIsNotNone(resolved)
            self.assertEqual(resolved.key, "tiny")

    def test_shorthand_equals_canonical_install(self):
        rc_a, out_a = self._dry("i", "tiny")
        rc_b, out_b = self._dry("tiny", "install")
        self.assertEqual(rc_a, 0)
        self.assertEqual(rc_b, 0)
        self.assertEqual(out_a, out_b)
        self.assertIn("nupm runtime install", out_a)
        self.assertIn("novium-tiny 9.9.9", out_a)

    def test_kind_and_version_are_derived(self):
        argv = family._runtime_argv("install", family.resolve_member("tiny", self.ws),
                                    self.ws, [])
        self.assertEqual(argv[:3], ["runtime", "install", "novium-tiny"])
        self.assertIn("9.9.9", argv)
        self.assertIn("--kind", argv)

    def test_use_and_remove_resolve_member_spec(self):
        member = family.resolve_member("tiny", self.ws)
        self.assertEqual(family._runtime_argv("use", member, self.ws, ["tiny"]),
                         ["runtime", "use", "novium-tiny", "9.9.9", "--kind", "runtime"])
        self.assertEqual(family._runtime_argv("remove", member, self.ws,
                                              ["novium-tiny@9.9.9"]),
                         ["runtime", "remove", "novium-tiny", "9.9.9",
                          "--kind", "runtime"])

    def test_members_action_works_without_member(self):
        rc, out = self._dry("members")
        self.assertEqual(rc, 0)
        self.assertIn("tiny", out)

    def test_action_needing_member_errors_cleanly(self):
        err = io.StringIO()
        with contextlib.redirect_stderr(err):
            rc = family.main(["--stack", self.tmp, "build"])
        self.assertEqual(rc, 2)
        self.assertIn("needs a family member", err.getvalue())

    def test_real_install_use_remove_roundtrip(self):
        runtimes = Path(self.tmp) / "runtimes"
        with mock.patch.dict(os.environ, {"NOVIUM_RUNTIMES_DIR": str(runtimes)}):
            from nupm.runtime import list_runtimes
            with contextlib.redirect_stdout(io.StringIO()):
                rc = family.main(["--stack", self.tmp, "i", "tiny"])
            self.assertEqual(rc, 0)
            self.assertTrue(any(e.name == "novium-tiny" and e.version == "9.9.9"
                                for e in list_runtimes()))

            with contextlib.redirect_stdout(io.StringIO()):
                rc = family.main(["--stack", self.tmp, "runtime", "current"])
            self.assertEqual(rc, 0)

            with contextlib.redirect_stdout(io.StringIO()):
                rc = family.main(["--stack", self.tmp, "runtime", "remove", "tiny"])
            self.assertEqual(rc, 0)
            self.assertFalse(any(e.name == "novium-tiny" and e.version == "9.9.9"
                                 for e in list_runtimes()))


if __name__ == "__main__":
    unittest.main()
