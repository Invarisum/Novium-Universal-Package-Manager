"""Registry & concurrency hardening (P0): bounded downloads, retries, atomic
publishes, cache locking, and a threaded non-listing server.
"""
import hashlib
import http.server
import json
import os
import socketserver
import tempfile
import threading
import unittest
import urllib.error
import urllib.request
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

from nupm import registry as registry_mod
from nupm.locking import FileLock
from nupm.manifest import NoviumManifest
from nupm.registry import PackageRegistry, RegistryError, RegistryHTTPServer, _make_registry_handler
from nupm.security import SecurityError


class _ByteHandler(http.server.BaseHTTPRequestHandler):
    routes: dict[str, bytes] = {}

    def do_GET(self):  # noqa: N802 - http.server contract
        body = self.routes.get(self.path)
        if body is None:
            self.send_error(404)
            return
        self.send_response(200)
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def log_message(self, *args):  # silence test output
        pass


def _serve_bytes(routes: dict[str, bytes]):
    handler = type("_H", (_ByteHandler,), {"routes": routes})
    srv = socketserver.ThreadingTCPServer(("127.0.0.1", 0), handler)
    srv.daemon_threads = True
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    return srv, f"http://127.0.0.1:{srv.server_address[1]}"


class TestFileLock(unittest.TestCase):
    def test_mutual_exclusion(self):
        with tempfile.TemporaryDirectory() as td:
            lp = Path(td) / "x.lock"
            held = FileLock(lp, timeout=0.3)
            held.acquire()
            try:
                with self.assertRaises(TimeoutError):
                    FileLock(lp, timeout=0.2, poll=0.02).acquire()
            finally:
                held.release()
            # Released -> reacquirable.
            with FileLock(lp, timeout=0.3):
                pass


class TestAtomicPublish(unittest.TestCase):
    def test_concurrent_publish_keeps_index_valid(self):
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            reg_dir = root / "reg"
            reg_dir.mkdir()
            projects = []
            for i in range(6):
                pd = root / f"proj{i}"
                NoviumManifest(name=f"pkg{i}", version="1.0.0").save(pd)
                (pd / "data.txt").write_text("payload", encoding="utf-8")
                projects.append(pd)

            with ThreadPoolExecutor(max_workers=6) as ex:
                list(ex.map(lambda pd: PackageRegistry.publish_local(pd, reg_dir), projects))

            idx = json.loads((reg_dir / "registry.json").read_text(encoding="utf-8"))
            self.assertEqual(set(idx["packages"]), {f"pkg{i}" for i in range(6)})


class TestDownloadBounds(unittest.TestCase):
    def test_download_over_cap_is_rejected(self):
        body = b"x" * 50000
        srv, base = _serve_bytes({"/pkg.nupkg": body})
        try:
            os.environ["NOVIUM_MAX_DOWNLOAD_BYTES"] = "1024"
            with self.assertRaises(RegistryError):
                PackageRegistry().download_package(base + "/pkg.nupkg")
        finally:
            os.environ.pop("NOVIUM_MAX_DOWNLOAD_BYTES", None)
            srv.shutdown()
            srv.server_close()

    def test_download_within_cap_succeeds(self):
        body = b"hello-package-bytes"
        srv, base = _serve_bytes({"/ok.nupkg": body})
        try:
            os.environ["NOVIUM_MAX_DOWNLOAD_BYTES"] = str(len(body) + 10)
            self.assertEqual(PackageRegistry().download_package(base + "/ok.nupkg"), body)
        finally:
            os.environ.pop("NOVIUM_MAX_DOWNLOAD_BYTES", None)
            srv.shutdown()
            srv.server_close()

    def test_index_over_cap_is_rejected(self):
        srv, base = _serve_bytes({"/registry.json": b'{"packages": {}}'})
        old = registry_mod.INDEX_MAX_BYTES
        registry_mod.INDEX_MAX_BYTES = 4
        try:
            with self.assertRaises(RegistryError):
                PackageRegistry(base + "/registry.json").load_index()
        finally:
            registry_mod.INDEX_MAX_BYTES = old
            srv.shutdown()
            srv.server_close()


class TestChecksumOnDownload(unittest.TestCase):
    def test_file_download_verifies_checksum(self):
        with tempfile.TemporaryDirectory() as td:
            p = Path(td) / "a.nupkg"
            p.write_bytes(b"hello")
            good = hashlib.sha256(b"hello").hexdigest()
            reg = PackageRegistry()
            self.assertEqual(reg.download_package(p.as_uri(), good), b"hello")
            with self.assertRaises(SecurityError):
                reg.download_package(p.as_uri(), "0" * 64)


class TestThreadedServer(unittest.TestCase):
    def test_refuses_directory_listing_and_serves_files(self):
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            (root / "registry.json").write_text("{}", encoding="utf-8")
            srv = RegistryHTTPServer(("127.0.0.1", 0), _make_registry_handler(root))
            threading.Thread(target=srv.serve_forever, daemon=True).start()
            port = srv.server_address[1]
            try:
                with self.assertRaises(urllib.error.HTTPError) as ctx:
                    urllib.request.urlopen(f"http://127.0.0.1:{port}/", timeout=5)
                self.assertEqual(ctx.exception.code, 403)
                with urllib.request.urlopen(
                        f"http://127.0.0.1:{port}/registry.json", timeout=5) as resp:
                    self.assertEqual(resp.status, 200)
            finally:
                srv.shutdown()
                srv.server_close()


if __name__ == "__main__":
    unittest.main()
