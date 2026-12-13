"""Input-validation & archive-safety tests (beta hardening).

Covers the hostile-input surfaces: manifest name/version grammar, tar/zip
extraction (traversal, absolute paths, symlink/device members), engine
extraction, and shell-argument quoting.
"""
from __future__ import annotations

import io
import os
import tarfile
import tempfile
import unittest
import zipfile
from pathlib import Path
from unittest import mock

from nupm.manifest import ManifestError, NoviumManifest
from nupm.security import SecurityError, safe_extract_tar
from nupm.smart import quote_args


def _make_tar(path: Path, entries) -> Path:
    """entries: list of (name, data|None, kind) kind in file|dir|sym|chr."""
    with tarfile.open(path, "w:gz") as tf:
        for name, data, kind in entries:
            if kind == "dir":
                info = tarfile.TarInfo(name)
                info.type = tarfile.DIRTYPE
                info.mode = 0o755
                tf.addfile(info)
            elif kind == "sym":
                info = tarfile.TarInfo(name)
                info.type = tarfile.SYMTYPE
                info.linkname = data
                tf.addfile(info)
            elif kind == "chr":
                info = tarfile.TarInfo(name)
                info.type = tarfile.CHRTYPE
                info.devmajor = 1
                info.devminor = 3
                tf.addfile(info)
            else:
                payload = (data or b"").encode() if isinstance(data, str) else (data or b"")
                info = tarfile.TarInfo(name)
                info.size = len(payload)
                info.mode = 0o644
                tf.addfile(info, io.BytesIO(payload))
    return path


class TestSafeExtractTar(unittest.TestCase):
    def setUp(self):
        self.td = tempfile.TemporaryDirectory()
        self.addCleanup(self.td.cleanup)
        self.root = Path(self.td.name)

    def test_good_archive_extracts(self):
        arc = _make_tar(self.root / "good.tar.gz", [
            ("pkg/", None, "dir"),
            ("pkg/hello.txt", "hello", "file"),
            ("top.txt", "x", "file"),
        ])
        out = self.root / "out"
        safe_extract_tar(arc, out)
        self.assertEqual((out / "pkg/hello.txt").read_text(), "hello")
        self.assertEqual((out / "top.txt").read_text(), "x")

    def test_traversal_member_rejected(self):
        arc = _make_tar(self.root / "evil.tar.gz",
                        [("../evil.txt", "pwned", "file")])
        with self.assertRaises(SecurityError):
            safe_extract_tar(arc, self.root / "out")
        self.assertFalse((self.root / "evil.txt").exists())

    def test_absolute_member_rejected(self):
        arc = _make_tar(self.root / "abs.tar.gz",
                        [("/etc/nupm-evil", "x", "file")])
        with self.assertRaises(SecurityError):
            safe_extract_tar(arc, self.root / "out")

    def test_symlink_member_rejected(self):
        arc = _make_tar(self.root / "sym.tar.gz", [
            ("link", "/etc", "sym"),
            ("link/passwd-copy", "x", "file"),
        ])
        with self.assertRaises(SecurityError):
            safe_extract_tar(arc, self.root / "out")

    def test_device_member_rejected(self):
        arc = _make_tar(self.root / "dev.tar.gz",
                        [("devnull", None, "chr")])
        with self.assertRaises(SecurityError):
            safe_extract_tar(arc, self.root / "out")

    def test_fallback_extraction_without_filter_support(self):
        # Python < 3.12 has no tarfile extraction filters: simulate by
        # making extractall raise TypeError, forcing the manual loop.
        arc = _make_tar(self.root / "old.tar.gz", [
            ("pkg/", None, "dir"),
            ("pkg/a.txt", "alpha", "file"),
            ("b.txt", "beta", "file"),
        ])
        out = self.root / "out"

        def _no_filter(self, path, **kwargs):
            raise TypeError("no filter support")

        with mock.patch.object(tarfile.TarFile, "extractall", _no_filter):
            safe_extract_tar(arc, out)
        self.assertEqual((out / "pkg/a.txt").read_text(), "alpha")
        self.assertEqual((out / "b.txt").read_text(), "beta")


class TestEngineExtract(unittest.TestCase):
    def setUp(self):
        self.td = tempfile.TemporaryDirectory()
        self.addCleanup(self.td.cleanup)
        self.root = Path(self.td.name)

    def test_zip_traversal_rejected(self):
        from nupm.engine import extract

        arc = self.root / "evil.zip"
        with zipfile.ZipFile(arc, "w") as zf:
            zf.writestr("../evil.txt", "pwned")
        with self.assertRaises(ValueError):
            extract(arc, self.root / "out", kind="zip")
        self.assertFalse((self.root / "evil.txt").exists())

    def test_zip_symlink_rejected(self):
        from nupm.engine import extract

        arc = self.root / "sym.zip"
        with zipfile.ZipFile(arc, "w") as zf:
            info = zipfile.ZipInfo("link")
            info.external_attr = 0o120777 << 16
            zf.writestr(info, "/etc")
        with self.assertRaises(ValueError):
            extract(arc, self.root / "out", kind="zip")

    def test_tar_symlink_rejected_as_value_error(self):
        from nupm.engine import extract

        arc = _make_tar(self.root / "sym.tar.gz", [("link", "/etc", "sym")])
        with self.assertRaises(ValueError):
            extract(arc, self.root / "out", kind="tar")

    def test_good_zip_extracts(self):
        from nupm.engine import extract

        arc = self.root / "good.zip"
        with zipfile.ZipFile(arc, "w") as zf:
            zf.writestr("tool/bin.txt", "ok")
        extract(arc, self.root / "out", kind="zip")
        self.assertEqual((self.root / "out/tool/bin.txt").read_text(), "ok")


class TestManifestValidation(unittest.TestCase):
    def test_valid_minimal(self):
        m = NoviumManifest.from_dict({"name": "demo-lib", "version": "1.0.0"})
        self.assertEqual(m.name, "demo-lib")

    def test_pep440_versions_accepted(self):
        for v in ("1.4.0rc26", "1.4.0b1", "1.0.dev1", "2.0beta3", "v1.2.3"):
            NoviumManifest.from_dict({"name": "demo", "version": v})

    def test_traversal_names_rejected(self):
        for bad in ("../evil", "a/b", "a\\b", "..", "a/../b", ""):
            with self.assertRaises(ManifestError, msg=bad):
                NoviumManifest.from_dict({"name": bad, "version": "1.0.0"})

    def test_bad_names_rejected(self):
        for bad in ("1abc", "-lead", ".hidden", "has space", "semi;colon"):
            with self.assertRaises(ManifestError, msg=bad):
                NoviumManifest.from_dict({"name": bad, "version": "1.0.0"})

    def test_bad_versions_rejected(self):
        for bad in ("1.2.x", ">=1.0", "../1.0", "1.0; rm", "", "not-a-version!"):
            with self.assertRaises(ManifestError, msg=bad):
                NoviumManifest.from_dict({"name": "demo", "version": bad})


class TestQuoteArgs(unittest.TestCase):
    def test_plain_args_quoted(self):
        self.assertEqual(quote_args(["run", "fast"]), '"run" "fast"')

    def test_nul_and_newline_rejected(self):
        for bad in ("a\x00b", "a\nb", "a\rb"):
            with self.assertRaises(ValueError, msg=repr(bad)):
                quote_args([bad])

    @unittest.skipUnless(os.name == "nt", "cmd.exe expansion is Windows-only")
    def test_cmd_expansion_chars_rejected_on_windows(self):
        for bad in ("%PATH%", "a!b!"):
            with self.assertRaises(ValueError, msg=bad):
                quote_args([bad])


class TestBetaNotice(unittest.TestCase):
    def _notice(self, version, flag_json=False):
        import io as _io
        from contextlib import redirect_stderr
        from unittest import mock

        import nupm
        from nupm import commands as _commands

        err = _io.StringIO()
        with mock.patch.object(nupm, "__version__", version), \
             mock.patch("nupm.ux.flag", lambda name: bool(flag_json) and name == "json"), \
             redirect_stderr(err):
            _commands._beta_notice()
        return err.getvalue()

    def test_prerelease_prints_notice(self):
        out = self._notice("1.4.0rc26")
        self.assertIn("beta build", out)
        self.assertIn("KNOWN-ISSUES", out)

    def test_stable_is_silent(self):
        self.assertEqual(self._notice("1.4.0"), "")

    def test_json_mode_suppresses(self):
        self.assertEqual(self._notice("1.4.0rc26", flag_json=True), "")


class TestElevationMessages(unittest.TestCase):
    def test_declined_uac_guidance(self):
        from nupm.onboard import _elevation_failure_message

        msg = _elevation_failure_message(5, "install Git", ("git", "install"))
        self.assertIn("declined", msg)
        self.assertIn("elevated terminal", msg)

    def test_other_failure_guidance(self):
        from nupm.onboard import _elevation_failure_message

        msg = _elevation_failure_message(2, "", ("nope.exe",))
        self.assertIn("ShellExecuteW returned 2", msg)
        self.assertIn("executable not found", msg)


if __name__ == "__main__":
    unittest.main()
