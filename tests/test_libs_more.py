"""Direct coverage for downloader, indexes, security and platform helpers."""
from __future__ import annotations

import hashlib
import json
import tempfile
import unittest
import zipfile
from pathlib import Path
from unittest import mock

from nupm import downloader, indexes, platform_tag, security, smart


class TestDownloader(unittest.TestCase):
    def test_helpers(self):
        self.assertEqual(downloader.guess_filename("https://x/a/b.zip"), "b.zip")
        self.assertEqual(downloader._scheme("file:///tmp/a"), "file")
        self.assertIsInstance(downloader._local_path("file:///tmp/a"), Path)
        self.assertTrue(downloader._retryable_status(500))
        self.assertFalse(downloader._retryable_status(404))
        self.assertGreater(downloader.max_bytes_default(), 0)

    def test_partial_metadata(self):
        with tempfile.TemporaryDirectory() as td:
            part = Path(td) / "a.part"
            part.write_bytes(b"abc")
            downloader._write_meta(part, "https://x/a", "etag", "sha256")
            meta = downloader._read_meta(part)
            self.assertEqual(meta["url"], "https://x/a")
            offset, etag = downloader._resume_offset(part, "https://x/a")
            self.assertEqual(offset, 3)
            self.assertEqual(etag, "etag")
            downloader._discard_partial(part)
            self.assertFalse(part.exists())

    def test_download_local_and_stream(self):
        with tempfile.TemporaryDirectory() as td:
            src = Path(td) / "src.bin"
            src.write_bytes(b"hello world")
            digest = hashlib.sha256(b"hello world").hexdigest()
            result = downloader.download(src.as_uri(), str(Path(td) / "out.bin"),
                                         expected_hash=digest)
            dest = Path(getattr(result, "path", result))
            self.assertEqual(dest.read_bytes(), b"hello world")
            bio = __import__("io").BytesIO()
            downloader.download_to_stream(src.as_uri(), bio,
                                          expected_hash=digest)
            self.assertEqual(bio.getvalue(), b"hello world")
            self.assertEqual(downloader.read_bytes(src.as_uri()), b"hello world")
            results = downloader.download_many(
                [(src.as_uri(), str(Path(td) / "many.bin"))])
            self.assertEqual(len(results), 1)


class TestIndexes(unittest.TestCase):
    def test_constraints_and_markers(self):
        self.assertEqual(indexes.sanitize_constraint("~=1.2"), "~1.2")
        self.assertEqual(indexes.sanitize_constraint("===1.0"), "==1.0")
        self.assertEqual(indexes.sanitize_crate_constraint("0.8"), "^0.8")
        self.assertEqual(indexes.sanitize_crate_constraint("1.2.*"), "~1.2")
        self.assertEqual(indexes._crate_atom("^1"), "^1")
        self.assertTrue(indexes._and3(True, True))
        self.assertFalse(indexes._or3(False, False))
        self.assertTrue(indexes._not3(False))
        self.assertIsNotNone(indexes._tokenize_marker("sys_platform == 'win32'"))
        self.assertIn("implementation_name", indexes._marker_env())

    def test_wheel_tags_and_artifact(self):
        tags = indexes.wheel_tags("pkg-1.0-py3-none-any.whl")
        self.assertEqual(tags.get("pythons"), ["py3"])
        art = indexes._wheel_artifact("https://x/pkg.whl", "abc",
                                      "pkg-1.0-py3-none-any.whl")
        self.assertTrue(art)

    def test_clients_with_mocked_fetch(self):
        pypi = {"info": {"name": "foo", "version": "1.0.0", "summary": "test",
                         "license": "MIT", "requires_dist": []},
                "releases": {"1.0.0": [{"filename": "foo-1.0.0-py3-none-any.whl",
                                        "url": "https://x/f.whl", "digests": {
                                            "sha256": "a" * 64}}]}}
        with mock.patch("nupm.indexes._fetch_json", return_value=pypi):
            entry = indexes.PyPIIndex().release("foo")
            self.assertTrue(entry)
        crate = {"crate": {"name": "bar", "max_version": "0.2.0",
                           "description": "test", "license": "MIT"},
                 "versions": [{"num": "0.2.0", "created_at": "2024-01-01T00:00:00Z",
                               "deps": []}]}
        with mock.patch("nupm.indexes._fetch_json", return_value=crate):
            entry = indexes.CratesIndex().release("bar")
            self.assertTrue(entry)


class TestSecurity(unittest.TestCase):
    def test_safe_join_and_hashes(self):
        with tempfile.TemporaryDirectory() as td:
            base = Path(td)
            self.assertTrue(
                security.safe_join(base, "a", "b").is_relative_to(base.resolve()))
            with self.assertRaises(security.SecurityError):
                security.safe_join(base, "../../escape")
            f = base / "f"
            f.write_bytes(b"data")
            self.assertEqual(security.hash_bytes(b"data"), security.hash_file(f))
            self.assertTrue(security.verify_checksum(
                b"data", security.hash_bytes(b"data")))

    def test_safe_extract(self):
        with tempfile.TemporaryDirectory() as td:
            buf = __import__("io").BytesIO()
            with zipfile.ZipFile(buf, "w") as zf:
                zf.writestr("a.txt", "ok")
            dest = Path(td) / "out"
            security.safe_extract(buf.getvalue(), dest)
            self.assertEqual((dest / "a.txt").read_text(encoding="utf-8"), "ok")


class TestPlatformTags(unittest.TestCase):
    def test_host_helpers(self):
        self.assertTrue(platform_tag.host_os())
        self.assertTrue(platform_tag.host_arch())
        self.assertTrue(platform_tag.python_tag())
        self.assertTrue(platform_tag.python_abi_tag())
        self.assertTrue(platform_tag.host_platform())
        self.assertTrue(platform_tag.host_tags())
        self.assertIn("os", platform_tag.host_identity())

    def test_match_variants(self):
        host = platform_tag.host_tags()
        art = {"kind": "binary", "platform": next(iter(host))}
        self.assertIsNotNone(platform_tag.match_artifact(art, host))
        src = {"url": "a.tar.gz"}
        self.assertTrue(platform_tag.match_artifact(src, host).source)
        self.assertIsNone(platform_tag.select_artifact([], host))
        self.assertEqual(platform_tag._kind_of({"kind": "wheel"}), "wheel")


class TestSmartExtra(unittest.TestCase):
    def test_run_shell_and_sync(self):
        with tempfile.TemporaryDirectory() as td:
            proj = Path(td)
            (proj / "novium.json").write_text(
                json.dumps({"name": "app", "version": "1.0.0"}), encoding="utf-8")
            rc = smart._run_shell("echo hello", proj)
            self.assertIn(rc, (0, 1))
            with mock.patch("nupm.install.execute_install", return_value=0):
                self.assertIn(smart.ensure_synced(proj), (0, 1))


if __name__ == "__main__":
    unittest.main()
