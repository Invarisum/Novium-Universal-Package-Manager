"""Offline tests for the cross-platform downloader (``nupm.downloader``).

No network is used: local ``file://`` sources plus an in-process HTTP server
(with optional ``Range`` support) exercise the real transport code paths.
"""
import contextlib
import hashlib
import http.server
import io
import json
import socketserver
import tempfile
import threading
import unittest
import urllib.error
import urllib.request
from pathlib import Path
from unittest import mock

from nupm.cli import main
from nupm.downloader import (
    ChecksumMismatch,
    DownloadError,
    _write_chunk,
    download,
    download_many,
    download_to_stream,
    guess_filename,
)

PAYLOAD = bytes(range(256)) * 40  # 10240 bytes
SHA = hashlib.sha256(PAYLOAD).hexdigest()


class _FakeStdout:
    def __init__(self):
        self.buffer = io.BytesIO()
        self.text = ""

    def write(self, s):
        self.text += s
        return len(s)

    def flush(self):
        return None


class _RangeHandler(http.server.BaseHTTPRequestHandler):
    payload = b""
    honor_range = True
    etag = '"v1"'
    last_modified = "Wed, 21 Oct 2015 07:28:00 GMT"
    mode = "ok"
    hits = 0

    def log_message(self, *args):  # silence test server
        pass

    def _validators(self):
        self.send_header("ETag", type(self).etag)
        self.send_header("Last-Modified", type(self).last_modified)

    def do_GET(self):  # noqa: N802 (http.server API)
        cls = type(self)
        cls.hits += 1
        if cls.mode == "notfound" or self.path.endswith("/missing"):
            self.send_error(404, "Not Found")
            return
        if cls.mode == "servererror" or self.path.endswith("/flaky"):
            self.send_error(503, "Service Unavailable")
            return
        data = cls.payload
        rng = self.headers.get("Range")
        if_range = self.headers.get("If-Range")
        if cls.mode == "range416" and rng:
            self.send_error(416, "Range Not Satisfiable")
            return
        fresh = if_range is None or if_range == cls.etag
        if rng and cls.honor_range and fresh and rng.startswith("bytes="):
            start = int(rng.split("=", 1)[1].split("-", 1)[0])
            if start >= len(data):
                self.send_error(416, "Range Not Satisfiable")
                return
            body = data[start:]
            self.send_response(206)
            self._validators()
            self.send_header("Content-Range",
                             f"bytes {start}-{len(data) - 1}/{len(data)}")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)
        else:
            self.send_response(200)
            self._validators()
            self.send_header("Content-Length", str(len(data)))
            self.end_headers()
            self.wfile.write(data)


class _Server(socketserver.ThreadingTCPServer):
    allow_reuse_address = True
    daemon_threads = True


@contextlib.contextmanager
def _http(payload=PAYLOAD, honor_range=True, etag='"v1"', mode="ok"):
    handler = type("_H", (_RangeHandler,),
                   {"payload": payload, "honor_range": honor_range,
                    "etag": etag, "mode": mode, "hits": 0})
    server = _Server(("127.0.0.1", 0), handler)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    try:
        yield f"http://127.0.0.1:{server.server_address[1]}"
    finally:
        server.shutdown()
        server.server_close()
        thread.join(timeout=5)


class TestWriteChunk(unittest.TestCase):
    def test_disk_error_is_fatal(self):
        class _FullDisk:
            def write(self, _data):
                raise OSError(28, "No space left on device")

        with self.assertRaises(DownloadError):
            _write_chunk(_FullDisk(), b"chunk", Path("pkg.part"))


class TestGuessFilename(unittest.TestCase):
    def test_basename(self):
        self.assertEqual(guess_filename("https://x.example/a/b/pkg.zip"), "pkg.zip")

    def test_query_is_ignored(self):
        self.assertEqual(guess_filename("https://x/p.whl?token=1"), "p.whl")

    def test_empty_path_falls_back(self):
        self.assertEqual(guess_filename("https://x.example/"), "x.example")

    def test_path_separators_sanitized(self):
        self.assertNotIn("/", guess_filename("file:///a/b%2Fc.tar.gz"))


class TestLocalDownload(unittest.TestCase):
    def test_download_and_digest(self):
        with tempfile.TemporaryDirectory() as td:
            src = Path(td) / "in.bin"
            src.write_bytes(PAYLOAD)
            dest = Path(td) / "out.bin"
            res = download(src.as_uri(), dest, expected_hash=SHA)
            self.assertEqual(dest.read_bytes(), PAYLOAD)
            self.assertEqual(res.size, len(PAYLOAD))
            self.assertEqual(res.digest, SHA)
            self.assertEqual(res.resumed_from, 0)
            self.assertFalse((Path(td) / "out.bin.part").exists())

    def test_bare_path_source(self):
        with tempfile.TemporaryDirectory() as td:
            src = Path(td) / "in.bin"
            src.write_bytes(b"hello")
            res = download(str(src), Path(td) / "out.bin")
            self.assertEqual(res.size, 5)

    def test_missing_source(self):
        with tempfile.TemporaryDirectory() as td, self.assertRaises(DownloadError):
            download(str(Path(td) / "nope.bin"), Path(td) / "o.bin")

    def test_checksum_mismatch_is_atomic(self):
        with tempfile.TemporaryDirectory() as td:
            src = Path(td) / "in.bin"
            src.write_bytes(b"data")
            dest = Path(td) / "out.bin"
            with self.assertRaises(ChecksumMismatch):
                download(src.as_uri(), dest, expected_hash="0" * 64)
            self.assertFalse(dest.exists())
            self.assertFalse((Path(td) / "out.bin.part").exists())

    def test_size_cap(self):
        with tempfile.TemporaryDirectory() as td:
            src = Path(td) / "in.bin"
            src.write_bytes(b"x" * 100)
            with self.assertRaises(DownloadError):
                download(src.as_uri(), Path(td) / "o.bin", max_bytes=10)

    def test_expected_size_mismatch(self):
        with tempfile.TemporaryDirectory() as td:
            src = Path(td) / "in.bin"
            src.write_bytes(b"abc")
            with self.assertRaises(DownloadError):
                download(src.as_uri(), Path(td) / "o.bin", expected_size=999)

    def test_unsupported_scheme(self):
        with self.assertRaises(DownloadError):
            download("ftp://example/x", "out.bin")

    def test_progress_callback(self):
        with tempfile.TemporaryDirectory() as td:
            src = Path(td) / "in.bin"
            src.write_bytes(PAYLOAD)
            seen: list[tuple[int, int | None]] = []
            download(src.as_uri(), Path(td) / "o.bin",
                     progress=lambda d, t: seen.append((d, t)))
            self.assertTrue(seen)
            self.assertEqual(seen[-1][0], len(PAYLOAD))


class TestHttpDownload(unittest.TestCase):
    def _seed_partial(self, td, base, nbytes, *, etag='"v1"', url=None):
        part = Path(td) / "out.bin.part"
        part.write_bytes(PAYLOAD[:nbytes])
        meta = part.with_name(part.name + ".meta")
        meta.write_text(json.dumps(
            {"url": url if url is not None else f"{base}/pkg.bin",
             "etag": etag, "lastModified": None}), encoding="utf-8")
        return part

    def test_full_download(self):
        with tempfile.TemporaryDirectory() as td, _http() as base:
            dest = Path(td) / "out.bin"
            res = download(f"{base}/pkg.bin", dest, expected_hash=SHA)
            self.assertEqual(dest.read_bytes(), PAYLOAD)
            self.assertEqual(res.digest, SHA)
            self.assertFalse((Path(td) / "out.bin.part.meta").exists())

    def test_resume_uses_range(self):
        with tempfile.TemporaryDirectory() as td, _http() as base:
            dest = Path(td) / "out.bin"
            part = self._seed_partial(td, base, 100)
            res = download(f"{base}/pkg.bin", dest, expected_hash=SHA)
            self.assertEqual(res.resumed_from, 100)
            self.assertEqual(dest.read_bytes(), PAYLOAD)
            self.assertFalse(part.exists())
            self.assertFalse((Path(td) / "out.bin.part.meta").exists())

    def test_resume_without_validator_restarts(self):
        with tempfile.TemporaryDirectory() as td, _http() as base:
            dest = Path(td) / "out.bin"
            part = Path(td) / "out.bin.part"
            part.write_bytes(PAYLOAD[:100])  # no sidecar validators
            res = download(f"{base}/pkg.bin", dest, expected_hash=SHA)
            self.assertEqual(res.resumed_from, 0)
            self.assertEqual(dest.read_bytes(), PAYLOAD)

    def test_resume_url_mismatch_restarts(self):
        with tempfile.TemporaryDirectory() as td, _http() as base:
            dest = Path(td) / "out.bin"
            self._seed_partial(td, base, 100, url="http://other/pkg.bin")
            res = download(f"{base}/pkg.bin", dest, expected_hash=SHA)
            self.assertEqual(res.resumed_from, 0)
            self.assertEqual(dest.read_bytes(), PAYLOAD)

    def test_resume_detects_changed_etag(self):
        with tempfile.TemporaryDirectory() as td, _http(etag='"v2"') as base:
            dest = Path(td) / "out.bin"
            self._seed_partial(td, base, 100, etag='"v1"')
            res = download(f"{base}/pkg.bin", dest, expected_hash=SHA)
            self.assertEqual(res.resumed_from, 0)
            self.assertEqual(dest.read_bytes(), PAYLOAD)
            self.assertEqual(res.digest, SHA)

    def test_range_ignored_restarts(self):
        with tempfile.TemporaryDirectory() as td, _http(honor_range=False) as base:
            dest = Path(td) / "out.bin"
            self._seed_partial(td, base, 100)
            res = download(f"{base}/pkg.bin", dest, expected_hash=SHA)
            self.assertEqual(res.resumed_from, 0)
            self.assertEqual(dest.read_bytes(), PAYLOAD)

    def test_range_416_restarts(self):
        with tempfile.TemporaryDirectory() as td, _http(mode="range416") as base:
            dest = Path(td) / "out.bin"
            self._seed_partial(td, base, 100)
            with mock.patch("nupm.downloader.time.sleep"):
                res = download(f"{base}/pkg.bin", dest, expected_hash=SHA)
            self.assertEqual(res.resumed_from, 0)
            self.assertEqual(dest.read_bytes(), PAYLOAD)

    def test_no_resume_flag(self):
        with tempfile.TemporaryDirectory() as td, _http() as base:
            dest = Path(td) / "out.bin"
            self._seed_partial(td, base, 100)
            res = download(f"{base}/pkg.bin", dest, resume=False)
            self.assertEqual(res.resumed_from, 0)
            self.assertEqual(dest.read_bytes(), PAYLOAD)

    def test_http_size_cap_removes_partial(self):
        with tempfile.TemporaryDirectory() as td, _http() as base:
            dest = Path(td) / "out.bin"
            with self.assertRaises(DownloadError):
                download(f"{base}/pkg.bin", dest, max_bytes=100)
            self.assertFalse((Path(td) / "out.bin.part").exists())
            self.assertFalse((Path(td) / "out.bin.part.meta").exists())

    def test_not_found_is_fatal_single_attempt(self):
        with tempfile.TemporaryDirectory() as td, _http(mode="notfound") as base:
            dest = Path(td) / "out.bin"
            real = urllib.request.urlopen
            calls = {"n": 0}

            def counting(*args, **kwargs):
                calls["n"] += 1
                return real(*args, **kwargs)

            with mock.patch("nupm.downloader.urllib.request.urlopen",
                            side_effect=counting), \
                    mock.patch("nupm.downloader.time.sleep"), \
                    self.assertRaises(DownloadError):
                download(f"{base}/pkg.bin", dest, retries=3)
            self.assertEqual(calls["n"], 1)

    def test_server_error_is_retried(self):
        with tempfile.TemporaryDirectory() as td, _http(mode="servererror") as base:
            dest = Path(td) / "out.bin"
            real = urllib.request.urlopen
            calls = {"n": 0}

            def counting(*args, **kwargs):
                calls["n"] += 1
                return real(*args, **kwargs)

            with mock.patch("nupm.downloader.urllib.request.urlopen",
                            side_effect=counting), \
                    mock.patch("nupm.downloader.time.sleep"), \
                    self.assertRaises(DownloadError):
                download(f"{base}/pkg.bin", dest, retries=2)
            self.assertEqual(calls["n"], 2)

    def test_retry_recovers_from_transient_error(self):
        real = urllib.request.urlopen
        calls = {"n": 0}

        def flaky(*args, **kwargs):
            calls["n"] += 1
            if calls["n"] == 1:
                raise urllib.error.URLError("transient")
            return real(*args, **kwargs)

        with tempfile.TemporaryDirectory() as td, _http() as base:
            dest = Path(td) / "out.bin"
            with mock.patch("nupm.downloader.urllib.request.urlopen",
                            side_effect=flaky), \
                    mock.patch("nupm.downloader.time.sleep"):
                res = download(f"{base}/pkg.bin", dest, retries=3)
            self.assertEqual(dest.read_bytes(), PAYLOAD)
            self.assertEqual(calls["n"], 2)
            self.assertGreaterEqual(res.size, len(PAYLOAD))

    def test_retry_exhausted_raises(self):
        with tempfile.TemporaryDirectory() as td, _http() as base:
            dest = Path(td) / "out.bin"
            with mock.patch("nupm.downloader.urllib.request.urlopen",
                            side_effect=urllib.error.URLError("down")), \
                    mock.patch("nupm.downloader.time.sleep"), self.assertRaises(DownloadError):
                download(f"{base}/pkg.bin", dest, retries=2)


class TestStreamAndBatch(unittest.TestCase):
    def test_stream_to_buffer(self):
        with tempfile.TemporaryDirectory() as td:
            src = Path(td) / "in.bin"
            src.write_bytes(PAYLOAD)
            buf = io.BytesIO()
            n = download_to_stream(src.as_uri(), buf, max_bytes=1 << 20)
            self.assertEqual(n, len(PAYLOAD))
            self.assertEqual(buf.getvalue(), PAYLOAD)

    def test_stream_http(self):
        with _http() as base:
            buf = io.BytesIO()
            n = download_to_stream(f"{base}/x", buf)
            self.assertEqual(n, len(PAYLOAD))

    def test_stream_missing_local(self):
        with self.assertRaises(DownloadError):
            download_to_stream("file:///definitely/not/here.bin", io.BytesIO())

    def test_stream_verified_ok(self):
        with tempfile.TemporaryDirectory() as td:
            src = Path(td) / "in.bin"
            src.write_bytes(PAYLOAD)
            buf = io.BytesIO()
            n = download_to_stream(src.as_uri(), buf, expected_hash=SHA)
            self.assertEqual(n, len(PAYLOAD))
            self.assertEqual(buf.getvalue(), PAYLOAD)

    def test_stream_verified_mismatch_emits_nothing(self):
        with tempfile.TemporaryDirectory() as td:
            src = Path(td) / "in.bin"
            src.write_bytes(PAYLOAD)
            buf = io.BytesIO()
            with self.assertRaises(ChecksumMismatch):
                download_to_stream(src.as_uri(), buf, expected_hash="0" * 64)
            self.assertEqual(buf.getvalue(), b"")

    def test_stream_verified_http(self):
        with _http() as base:
            buf = io.BytesIO()
            n = download_to_stream(f"{base}/pkg.bin", buf, expected_hash=SHA)
            self.assertEqual(n, len(PAYLOAD))
            self.assertEqual(buf.getvalue(), PAYLOAD)

    def test_stream_verified_sha512(self):
        with tempfile.TemporaryDirectory() as td:
            src = Path(td) / "in.bin"
            src.write_bytes(PAYLOAD)
            digest = hashlib.sha512(PAYLOAD).hexdigest()
            buf = io.BytesIO()
            download_to_stream(src.as_uri(), buf, expected_hash=digest,
                               algorithm="sha512")
            self.assertEqual(buf.getvalue(), PAYLOAD)

    def test_download_many_mixed(self):
        with tempfile.TemporaryDirectory() as td:
            good = Path(td) / "good.bin"
            good.write_bytes(b"ok")
            out = Path(td) / "out"
            out.mkdir()
            results = download_many([
                (good.as_uri(), out / "a.bin"),
                ("file:///missing.bin", out / "b.bin"),
            ], jobs=2)
            outcomes = list(results.values())
            self.assertEqual(sum(isinstance(o, Exception) for o in outcomes), 1)
            self.assertTrue((out / "a.bin").exists())


class TestResultSerialization(unittest.TestCase):
    def test_to_dict_shape(self):
        with tempfile.TemporaryDirectory() as td:
            src = Path(td) / "in.bin"
            src.write_bytes(b"abc")
            res = download(src.as_uri(), Path(td) / "out.bin")
            payload = json.loads(json.dumps(res.to_dict()))
            self.assertEqual(payload["size"], 3)
            self.assertIn("sha256", payload)
            self.assertEqual(payload["resumedFrom"], 0)


class TestFetchCli(unittest.TestCase):
    def _run(self, argv):
        buf = io.StringIO()
        with contextlib.redirect_stdout(buf), contextlib.redirect_stderr(buf):
            rc = main(argv)
        return rc, buf.getvalue()

    def test_fetch_local_to_file(self):
        with tempfile.TemporaryDirectory() as td:
            src = Path(td) / "in.bin"
            src.write_bytes(PAYLOAD)
            dest = Path(td) / "out.bin"
            rc, out = self._run(["fetch", src.as_uri(), "-o", str(dest),
                                 "--sha256", SHA])
            self.assertEqual(rc, 0)
            self.assertEqual(dest.read_bytes(), PAYLOAD)
            self.assertIn("out.bin", out)

    def test_fetch_bad_checksum_fails(self):
        with tempfile.TemporaryDirectory() as td:
            src = Path(td) / "in.bin"
            src.write_bytes(b"data")
            dest = Path(td) / "out.bin"
            rc, _out = self._run(["fetch", src.as_uri(), "-o", str(dest),
                                  "--sha256", "0" * 64])
            self.assertEqual(rc, 1)
            self.assertFalse(dest.exists())

    def test_fetch_json(self):
        with tempfile.TemporaryDirectory() as td:
            src = Path(td) / "in.bin"
            src.write_bytes(b"xyz")
            rc, out = self._run(["fetch", src.as_uri(), "-o", td, "--json"])
            self.assertEqual(rc, 0)
            payload = json.loads(out)
            self.assertTrue(payload[0]["ok"])

    def test_fetch_dir_target_multiple_urls(self):
        with tempfile.TemporaryDirectory() as td:
            a = Path(td) / "a.bin"
            b = Path(td) / "b.bin"
            a.write_bytes(b"a")
            b.write_bytes(b"b")
            out_dir = Path(td) / "downloads"
            rc, _out = self._run(["fetch", a.as_uri(), b.as_uri(),
                                  "-o", str(out_dir), "--jobs", "2"])
            self.assertEqual(rc, 0)
            self.assertTrue((out_dir / "a.bin").is_file())
            self.assertTrue((out_dir / "b.bin").is_file())

    def test_fetch_checksum_with_multiple_urls_rejected(self):
        rc, _out = self._run(["fetch", "http://a/x", "http://b/y",
                              "--checksum", "0" * 64])
        self.assertEqual(rc, 2)

    def test_fetch_stdout(self):
        with tempfile.TemporaryDirectory() as td:
            src = Path(td) / "in.bin"
            src.write_bytes(PAYLOAD)
            fake = _FakeStdout()
            with mock.patch("sys.stdout", fake), \
                    contextlib.redirect_stderr(io.StringIO()):
                rc = main(["fetch", src.as_uri(), "--stdout"])
            self.assertEqual(rc, 0)
            self.assertEqual(fake.buffer.getvalue(), PAYLOAD)

    def test_fetch_stdout_verifies_checksum(self):
        with tempfile.TemporaryDirectory() as td:
            src = Path(td) / "in.bin"
            src.write_bytes(PAYLOAD)
            fake = _FakeStdout()
            with mock.patch("sys.stdout", fake), \
                    contextlib.redirect_stderr(io.StringIO()):
                rc = main(["fetch", src.as_uri(), "--stdout", "--sha256", SHA])
            self.assertEqual(rc, 0)
            self.assertEqual(fake.buffer.getvalue(), PAYLOAD)

    def test_fetch_stdout_bad_checksum_emits_nothing(self):
        with tempfile.TemporaryDirectory() as td:
            src = Path(td) / "in.bin"
            src.write_bytes(PAYLOAD)
            fake = _FakeStdout()
            with mock.patch("sys.stdout", fake), \
                    contextlib.redirect_stderr(io.StringIO()):
                rc = main(["fetch", src.as_uri(), "--stdout", "--sha256", "0" * 64])
            self.assertEqual(rc, 1)
            self.assertEqual(fake.buffer.getvalue(), b"")

    def test_fetch_stdout_multiple_rejected(self):
        rc, _out = self._run(["fetch", "http://a/x", "http://b/y", "--stdout"])
        self.assertEqual(rc, 2)


class TestReadBytes(unittest.TestCase):
    def test_local(self):
        from nupm.downloader import read_bytes
        with tempfile.TemporaryDirectory() as td:
            src = Path(td) / "in.bin"
            src.write_bytes(PAYLOAD)
            self.assertEqual(read_bytes(src.as_uri()), PAYLOAD)

    def test_local_over_cap(self):
        from nupm.downloader import read_bytes
        with tempfile.TemporaryDirectory() as td:
            src = Path(td) / "in.bin"
            src.write_bytes(b"x" * 50)
            with self.assertRaises(DownloadError):
                read_bytes(src.as_uri(), max_bytes=10)

    def test_http(self):
        from nupm.downloader import read_bytes
        with _http() as base:
            self.assertEqual(read_bytes(f"{base}/pkg.bin"), PAYLOAD)

    def test_http_over_cap(self):
        from nupm.downloader import read_bytes
        with _http() as base, self.assertRaises(DownloadError):
            read_bytes(f"{base}/pkg.bin", max_bytes=10)

    def test_http_404_is_fatal(self):
        from nupm.downloader import read_bytes
        with _http(mode="notfound") as base, mock.patch("nupm.downloader.time.sleep"), \
                    self.assertRaises(DownloadError):
            read_bytes(f"{base}/pkg.bin", retries=3)

    def test_missing_local(self):
        from nupm.downloader import read_bytes
        with self.assertRaises(DownloadError):
            read_bytes("file:///definitely/not/here.bin")

    def test_unsupported_scheme(self):
        from nupm.downloader import read_bytes
        with self.assertRaises(DownloadError):
            read_bytes("ftp://example/x")


class TestNativeTlsFallback(unittest.TestCase):
    def test_platform_and_command_paths(self):
        from types import SimpleNamespace

        from nupm import downloader

        with tempfile.TemporaryDirectory() as td:
            dest = Path(td) / "artifact.bin"
            with mock.patch.object(downloader.sys, "platform", "linux"):
                self.assertFalse(downloader._native_tls_fallback("https://x/f", dest, 1.0))

            calls = []

            def fake_run(command, **kwargs):
                calls.append(command)
                return SimpleNamespace(returncode=0)

            with (mock.patch.object(downloader.sys, "platform", "win32"),
                  mock.patch.object(downloader.shutil, "which",
                                    lambda name: "curl.exe" if "curl" in name else None),
                  mock.patch.object(downloader.subprocess, "run", fake_run)):
                # No file was written: the fallback reports failure.
                self.assertFalse(downloader._native_tls_fallback("https://x/f", dest, 1.0))
                dest.write_bytes(b"payload")
                self.assertTrue(downloader._native_tls_fallback("https://x/f's", dest, 1.0))

            with (mock.patch.object(downloader.sys, "platform", "win32"),
                  mock.patch.object(downloader.shutil, "which",
                                    lambda name: "powershell" if "powershell" in name else None),
                  mock.patch.object(downloader.subprocess, "run",
                                    side_effect=OSError("cannot spawn"))):
                self.assertFalse(downloader._native_tls_fallback("https://x/f", dest, 1.0))
            self.assertTrue(calls)


if __name__ == "__main__":
    unittest.main()
