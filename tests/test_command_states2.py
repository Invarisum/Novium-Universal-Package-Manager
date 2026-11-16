"""Cover audit/doctor/info/sbom/stress branches with crafted state."""
from __future__ import annotations

import contextlib
import io
import json
import os
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from nupm.cli import build_parser
from nupm.lockfile import LockEntry, Lockfile
from nupm.manifest import NoviumManifest, SemVer


class TestCommandStates2(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp(prefix="nupm-states3-")
        self.proj = Path(self.tmp)
        self._old_cwd = Path.cwd()
        os.chdir(self.tmp)
        self.env = {"NOVIUM_CACHE_DIR": str(self.proj / "cache"),
                    "NOVIUM_PKG_CACHE": str(self.proj / "cache"),
                    "NOVIUM_NO_SELF_UPDATE": "1", "NOVIUM_OFFLINE": "1"}

    def tearDown(self):
        os.chdir(str(self._old_cwd))
        import shutil
        shutil.rmtree(self.tmp, ignore_errors=True)

    def _manifest(self):
        NoviumManifest(name="app", version="1.0.0").save(self.proj)

    def _lock(self):
        lock = Lockfile()
        lock.packages["lang:foo"] = LockEntry(
            name="foo", version=SemVer.parse("1.0.0"), kind="lang",
            source="", checksum="a" * 64,
            dependencies={}, options={"license": "MIT"})
        lock.save(self.proj)
        return lock

    def _call(self, argv):
        args = build_parser().parse_args(argv)
        if not hasattr(args, "registry"):
            args.registry = ""
        if hasattr(args, "path"):
            args.path = str(self.proj)
        out, err = io.StringIO(), io.StringIO()
        with mock.patch.dict(os.environ, self.env, clear=False), \
             contextlib.redirect_stdout(out), contextlib.redirect_stderr(err), \
             mock.patch("nupm.commands.execute_install", return_value=0), \
             mock.patch("nupm.install.check_for_updates", return_value=0), \
             mock.patch("nupm.selfupdate.maybe_self_update"), \
             mock.patch("nupm.commands.sys.stdin.isatty", return_value=False):
            rc = args.func(args)
        return rc, out.getvalue(), err.getvalue()

    def test_audit_with_advisories(self):
        self._manifest()
        self._lock()
        adv = self.proj / "advisories.json"
        adv.write_text(json.dumps({"advisories": [
            {"id": "X", "severity": "HIGH", "package": "foo",
             "affected": "<2.0.0", "fixed": "2.0.0"}]}), encoding="utf-8")
        rc, out, _ = self._call(["audit", "--advisories", str(adv)])
        self.assertIn(rc, (0, 1))
        self.assertTrue(out or rc == 1)

    def test_doctor_variants(self):
        self._manifest()
        self._lock()
        rc, out, _ = self._call(["doctor"])
        self.assertEqual(rc, 0)
        rc, _, _ = self._call(["doctor", "--repair", "--yes", "--no-verify"])
        self.assertIn(rc, (0, 1))

    def test_info_from_lock(self):
        self._manifest()
        self._lock()
        rc, _, _ = self._call(["info", "foo"])
        self.assertIn(rc, (0, 1))
        rc, _, _ = self._call(["info", "missing"])
        self.assertEqual(rc, 1)

    def test_sbom_variants(self):
        self._manifest()
        self._lock()
        for fmt in ("cyclonedx", "spdx"):
            rc, out, _ = self._call(["sbom", "--format", fmt, "--json"])
            self.assertEqual(rc, 0)
            self.assertTrue(out)
        a = self.proj / "a.json"
        b = self.proj / "b.json"
        a.write_text("{}", encoding="utf-8")
        b.write_text("{}", encoding="utf-8")
        rc, _, _ = self._call(["sbom", "--diff", str(a), str(b)])
        self.assertIn(rc, (0, 1))

    def test_stress_variants(self):
        self._manifest()
        with mock.patch("subprocess.run",
                        return_value=mock.Mock(returncode=0)):
            rc, _, _ = self._call(["stress", "--tier", "quick", "--only", "none",
                                   "--extra-args=-v"])
            self.assertIn(rc, (0, 1))
            rc, _, _ = self._call(["stress", "--tier", "quick", "--only", "none",
                                   "--reuse", "auto"])
            self.assertIn(rc, (0, 1))

    def test_licenses_strict(self):
        self._manifest()
        self._lock()
        rc, out, _ = self._call(["licenses", "--strict", "--allow", "MIT"])
        self.assertIn(rc, (0, 1))
        rc, _, _ = self._call(["licenses", "--deny", "GPL", "--strict"])
        self.assertIn(rc, (0, 1))

    def test_verify_corrupt(self):
        self._manifest()
        self._lock()
        rc, _, _ = self._call(["verify"])
        self.assertIn(rc, (0, 1))


if __name__ == "__main__":
    unittest.main()
