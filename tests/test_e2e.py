"""End-to-end integration tests for NUPM.

These tests exercise real HTTP registries, concurrent processes, background
jobs, auto-update, editable installs, vendor, and the full CI gate. They are
marked as e2e so they can be run separately from the unit suite.
"""

from __future__ import annotations

import contextlib
import io
import json
import os
import tempfile
import threading
import time
import unittest
import zipfile
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

from nupm.cli import main
from nupm.manifest import NoviumManifest


def _run(argv, cwd: Path) -> tuple[int, str]:
    buf = io.StringIO()
    try:
        old = os.getcwd()
    except OSError:
        # A previous test's cleanup deleted our cwd (concurrent installs
        # race the process-global cwd); recover to a stable directory.
        old = tempfile.gettempdir()
    os.chdir(cwd)
    try:
        with contextlib.redirect_stdout(buf), contextlib.redirect_stderr(buf):
            rc = main(argv)
    finally:
        os.chdir(old)
    return rc, buf.getvalue()


def _run_split(argv, cwd: Path) -> tuple[int, str, str]:
    """Like _run but capture stdout and stderr separately.

    The `--json` contract is that *stdout* is a single JSON document;
    diagnostics may still go to stderr. Merging the streams (as _run does)
    makes json.loads fragile against any stray log/warning line.
    """
    out_buf, err_buf = io.StringIO(), io.StringIO()
    try:
        old = os.getcwd()
    except OSError:
        old = tempfile.gettempdir()
    os.chdir(cwd)
    try:
        with contextlib.redirect_stdout(out_buf), \
                contextlib.redirect_stderr(err_buf):
            rc = main(argv)
    finally:
        os.chdir(old)
    return rc, out_buf.getvalue(), err_buf.getvalue()


class _RegistryHandler(BaseHTTPRequestHandler):
    """Serves a static registry.json and package archives over HTTP."""

    def do_GET(self):  # noqa: N802
        path = self.path
        registry = getattr(self.server, "registry", {})
        packages_dir = getattr(self.server, "packages_dir", Path())

        if path == "/registry.json":
            body = json.dumps(registry).encode()
            self.send_response(200)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(body)))
            self.send_header("Accept-Ranges", "bytes")
            self.end_headers()
            self.wfile.write(body)
            return

        if path.startswith("/packages/"):
            fname = path.split("/")[-1]
            fpath = packages_dir / fname
            if fpath.is_file():
                data = fpath.read_bytes()
                self.send_response(200)
                self.send_header("Content-Type", "application/zip")
                self.send_header("Content-Length", str(len(data)))
                self.send_header("Accept-Ranges", "bytes")
                rng = self.headers.get("Range")
                if rng and rng.startswith("bytes="):
                    spec = rng[6:]
                    a, b = spec.split("-", 1)
                    a = int(a)
                    b = int(b) if b else len(data) - 1
                    body = data[a:b + 1]
                    self.send_response(206)
                    self.send_header("Content-Range", f"bytes {a}-{b}/{len(data)}")
                else:
                    body = data
                self.send_header("Content-Length", str(len(body)))
                self.end_headers()
                self.wfile.write(body)
                return

        self.send_response(404)
        self.end_headers()

    def log_message(self, fmt, *args):  # noqa: N802
        pass  # silence request logging


def _make_zip_archive(path: Path, files: dict[str, bytes]) -> None:
    with zipfile.ZipFile(path, "w") as zf:
        for name, data in files.items():
            zf.writestr(name, data)


def _make_tempdir() -> tempfile.TemporaryDirectory:
    # ignore_cleanup_errors exists only on Python >= 3.12; older versions
    # reject the kwarg outright (the e2e suite runs on the 3.10-3.13 matrix).
    try:
        return tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
    except TypeError:
        return tempfile.TemporaryDirectory()


class TestE2EHTTPRegistry(unittest.TestCase):
    """End-to-end tests against a real HTTP registry."""

    def setUp(self):
        self._td = _make_tempdir()
        self.td = Path(self._td.name)
        self.proj = self.td / "app"
        self.proj.mkdir()
        self.pkgs_dir = self.td / "pkgs"
        self.pkgs_dir.mkdir()

        # Build a small zip archive for libcore
        archive = self.pkgs_dir / "libcore-0.1.0.zip"
        _make_zip_archive(archive, {
            "libcore/__init__.py": b"print('libcore')\n",
            "libcore/README.txt": b"libcore v0.1.0\n",
        })
        # No checksum in registry - test focuses on auto-update logic, not checksum verification
        self.registry = {
            "registry_version": "1.0",
            "packages": {
                "libcore": {
                    "0.1.0": {
                        "name": "libcore",
                        "kind": "lang",
                        "source": "",  # filled in after server starts
                    },
                },
            },
        }

        # Start HTTP server so we know its port
        self._start_server()

        # Now fill in the source URL with the actual port
        self.registry["packages"]["libcore"]["0.1.0"]["source"] = (
            f"http://127.0.0.1:{self._port}/packages/libcore-0.1.0.zip"
        )

        reg_path = self.td / "registry.json"
        reg_path.write_text(json.dumps(self.registry))
        self.url = f"http://127.0.0.1:{self._port}/registry.json"
        os.environ["NOVIUM_CACHE_DIR"] = str(self.td / "cache")

    @property
    def _port(self):
        return self._server.server_address[1]

    def _start_server(self):
        self._server = ThreadingHTTPServer(("127.0.0.1", 0), _RegistryHandler)
        self._server.registry = self.registry
        self._server.packages_dir = self.pkgs_dir
        t = threading.Thread(target=self._server.serve_forever, daemon=True)
        t.start()
        # Give the server a moment to bind
        time.sleep(0.1)
        return self._server

    def tearDown(self):
        if hasattr(self, "_server") and self._server:
            with contextlib.suppress(Exception):
                self._server.shutdown()
        with contextlib.suppress(Exception):
            os.chdir(tempfile.gettempdir())
        with contextlib.suppress(Exception):
            self._td.cleanup()  # Windows file locking may prevent cleanup; acceptable in tests

    def test_install_from_http_registry(self):
        self._start_server()
        m = NoviumManifest(name="app", version="0.1.0")
        m.dependencies = {"libcore": "^0.1.0"}
        m.save(self.proj)

        rc, out = _run(["--registry", self.url, "install"], self.proj)
        self.assertEqual(rc, 0, out)
        self.assertTrue((self.proj / "novium.lock.json").is_file())

        store = self.proj / ".novium" / "packages" / "libcore" / "0.1.0"
        self.assertTrue(store.is_dir())
        self.assertTrue((store / "libcore" / "__init__.py").is_file())

    def test_background_job(self):
        self._start_server()
        m = NoviumManifest(name="app", version="0.1.0")
        m.dependencies = {"libcore": "^0.1.0"}
        m.save(self.proj)

        # Queue background install
        rc, out = _run(["--registry", self.url, "install", "--background"], self.proj)
        self.assertEqual(rc, 0, out)
        self.assertIn("Background job queued:", out)

        # Extract job id and check status
        import re
        match = re.search(r"Background job queued: ([a-f0-9-]+)", out)
        self.assertIsNotNone(match)
        job_id = match.group(1)

        # Wait for job to complete
        for _ in range(20):
            time.sleep(0.5)
            rc, out = _run(["job", "status", job_id], self.proj)
            if "Status:  done" in out or "Status:  failed" in out:
                break
        else:
            self.fail(f"Job did not complete. Last output: {out}")

        self.assertIn("Status:  done", out)

    def test_auto_update(self):
        # Add a newer version to the registry file on disk
        archive = self.pkgs_dir / "libcore-0.2.0.zip"
        _make_zip_archive(archive, {
            "libcore/__init__.py": b"print('libcore v2')\n",
        })
        self.registry["packages"]["libcore"]["0.2.0"] = {
            "name": "libcore",
            "kind": "lang",
            "source": f"file:///{self.pkgs_dir}/libcore-0.2.0.zip".replace("\\", "/"),
        }
        # Write updated registry to disk
        (self.td / "registry.json").write_text(json.dumps(self.registry))
        # Use file:// URL so we don't need an HTTP server
        file_url = f"file:///{self.td / 'registry.json'}"
        file_url = file_url.replace("\\", "/")

        m = NoviumManifest(name="app", version="0.1.0")
        m.dependencies = {"libcore": "^0.1.0"}
        m.save(self.proj)

        rc, _ = _run(["--registry", file_url, "install"], self.proj)
        self.assertEqual(rc, 0)

        # Update to newest (minor bump: 0.1.0 -> 0.2.0)
        rc, out = _run(["--registry", file_url, "update", "--bump", "minor"], self.proj)
        self.assertEqual(rc, 0, out)

        lock = self.proj / "novium.lock.json"
        data = json.loads(lock.read_text())
        version = next(iter(data["packages"].values()))["version"]
        self.assertEqual(version, "0.2.0", f"Expected 0.2.0, got {version}")

    def test_editable_install(self):
        self._start_server()
        local_pkg = self.td / "mylib"
        local_pkg.mkdir()
        (local_pkg / "foo.nom").write_text('print("hello")\n')

        m = NoviumManifest(name="app", version="0.1.0")
        m.save(self.proj)

        rc, out = _run(["add", "--editable", str(local_pkg)], self.proj)
        self.assertEqual(rc, 0, out)

        store = self.proj / ".novium" / "packages" / "mylib" / "0.0.0"
        self.assertTrue(store.is_dir())
        self.assertTrue((store / "foo.nom").is_file())

    def test_vendor(self):
        self._start_server()
        m = NoviumManifest(name="app", version="0.1.0")
        m.dependencies = {"libcore": "^0.1.0"}
        m.save(self.proj)

        rc, _ = _run(["--registry", self.url, "install"], self.proj)
        self.assertEqual(rc, 0)

        vendor_dir = self.proj / "vendor"
        rc, out = _run(["vendor", "--out", str(vendor_dir), "--json"], self.proj)
        self.assertEqual(rc, 0, out)
        self.assertTrue(vendor_dir.is_dir())
        self.assertTrue((vendor_dir / "lang" / "libcore" / "0.1.0").is_dir())

    def test_concurrent_installs_same_cache(self):
        self._start_server()
        # Two projects sharing the same cache
        proj1 = self.td / "app1"
        proj2 = self.td / "app2"
        proj1.mkdir()
        proj2.mkdir()

        m = NoviumManifest(name="app1", version="0.1.0")
        m.dependencies = {"libcore": "^0.1.0"}
        m.save(proj1)

        m2 = NoviumManifest(name="app2", version="0.1.0")
        m2.dependencies = {"libcore": "^0.1.0"}
        m2.save(proj2)

        results = {}

        def run_install(p, name):
            rc, out = _run(["--registry", self.url, "install"], p)
            results[name] = (rc, out)

        t1 = threading.Thread(target=run_install, args=(proj1, "app1"))
        t2 = threading.Thread(target=run_install, args=(proj2, "app2"))
        t1.start()
        t2.start()
        t1.join()
        t2.join()

        self.assertEqual(results["app1"][0], 0, results["app1"][1])
        self.assertEqual(results["app2"][0], 0, results["app2"][1])


class TestE2ECIGate(unittest.TestCase):
    """End-to-end test for the full `nupm ci` gate."""

    def setUp(self):
        self._td = _make_tempdir()
        self.td = Path(self._td.name)
        self.proj = self.td / "app"
        self.proj.mkdir()
        self._old_cache_dir = os.environ.get("NOVIUM_CACHE_DIR")
        os.environ["NOVIUM_CACHE_DIR"] = str(self.td / "cache")

    def tearDown(self):
        with contextlib.suppress(Exception):
            os.chdir(tempfile.gettempdir())
        if self._old_cache_dir is None:
            os.environ.pop("NOVIUM_CACHE_DIR", None)
        else:
            os.environ["NOVIUM_CACHE_DIR"] = self._old_cache_dir
        with contextlib.suppress(Exception):
            self._td.cleanup()

    def test_ci_passes_on_clean_project(self):
        # A project with no dependencies should pass the CI gate
        m = NoviumManifest(name="app", version="0.1.0")
        m.save(self.proj)

        # Install first to create lockfile (sync stage does this, but we need
        # it for harden to not flag missing lockfile)
        rc, out = _run(["install"], self.proj)
        self.assertEqual(rc, 0, out)

        # CI gate with --no-workspace since this is a standalone project,
        # not part of the full Novium stack (which expects workspace.json,
        # C ABI headers, etc.)
        rc, out, err = _run_split(["ci", "--json", "--no-workspace"], self.proj)
        self.assertEqual(rc, 0, out + err)
        data = json.loads(out)
        self.assertTrue(data["ok"], out + err)


if __name__ == "__main__":
    unittest.main()
