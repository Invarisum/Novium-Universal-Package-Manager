"""Offline vulnerability advisories surfaced through `nupm audit`."""
import contextlib
import io
import json
import os
import tempfile
import unittest
from pathlib import Path

from nupm.audit import AuditError, load_advisories, scan
from nupm.cli import main
from nupm.lockfile import LockEntry, Lockfile
from nupm.manifest import NoviumManifest, SemVer


def _run(argv, cwd: Path) -> tuple[int, str]:
    buf = io.StringIO()
    old = os.getcwd()
    os.chdir(cwd)
    try:
        with contextlib.redirect_stdout(buf), contextlib.redirect_stderr(buf):
            rc = main(argv)
    finally:
        os.chdir(old)
    return rc, buf.getvalue()


def _project(td: Path, version: str = "0.1.0") -> Path:
    NoviumManifest(name="app", version="0.1.0").save(td)
    lock = Lockfile(packages={
        "libcore": LockEntry("libcore", SemVer.parse(version), "lang",
                             "file://libcore.nupkg", "a" * 64),
    })
    lock.save(td)
    return td


class TestAdvisoryScan(unittest.TestCase):
    def setUp(self):
        self._td = tempfile.TemporaryDirectory()
        self.td = Path(self._td.name)
        _project(self.td)

    def tearDown(self):
        self._td.cleanup()

    def test_bundled_advisory_matches(self):
        findings = scan(Lockfile.load(self.td))
        ids = {f["id"] for f in findings}
        self.assertIn("NOVIUM-2024-0001", ids)

    def test_clean_version_has_no_findings(self):
        _project(self.td, version="9.9.9")  # overwrite lockfile
        self.assertEqual(scan(Lockfile.load(self.td)), [])

    def test_malformed_source_raises(self):
        bad = self.td / "bad.json"
        bad.write_text("{not json", encoding="utf-8")
        with self.assertRaises(AuditError):
            load_advisories(str(bad))


class TestAuditCommand(unittest.TestCase):
    def setUp(self):
        self._td = tempfile.TemporaryDirectory()
        self.td = Path(self._td.name)
        _project(self.td)
        self._old = os.environ.pop("NOVIUM_ADVISORIES", None)

    def tearDown(self):
        if self._old is not None:
            os.environ["NOVIUM_ADVISORIES"] = self._old
        self._td.cleanup()

    def test_audit_flags_vulnerability(self):
        rc, out = _run(["audit"], self.td)
        self.assertEqual(rc, 1)
        self.assertIn("NOVIUM-2024-0001", out)

    def test_audit_no_vuln_skips_scan(self):
        rc, out = _run(["audit", "--no-vuln"], self.td)
        self.assertIn("vulnerabilities: none known.", out)
        self.assertNotIn("NOVIUM-2024-0001", out)

    def test_audit_json(self):
        rc, out = _run(["audit", "--json"], self.td)
        self.assertEqual(rc, 1)
        payload = json.loads(out)
        self.assertEqual(payload["vulnerabilities"][0]["package"], "libcore")

    def test_custom_advisory_file(self):
        src = self.td / "extra.json"
        src.write_text(json.dumps({"advisories": [{
            "id": "CUSTOM-1", "package": "libcore", "affected": ">=0.1.0",
            "severity": "low", "summary": "custom", "fixed": "0.2.0",
        }]}), encoding="utf-8")
        rc, out = _run(["audit", "--advisories", str(src)], self.td)
        self.assertEqual(rc, 1)
        self.assertIn("CUSTOM-1", out)

    def test_malformed_advisory_file_reports_problem(self):
        bad = self.td / "bad.json"
        bad.write_text("{not json", encoding="utf-8")
        rc, out = _run(["audit", "--advisories", str(bad)], self.td)
        self.assertEqual(rc, 1)
        self.assertIn("advisories:", out)


if __name__ == "__main__":
    unittest.main()
