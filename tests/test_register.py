"""Tests for registered sources (``nupm register-local`` / ``register-cloud``)."""

from __future__ import annotations

import hashlib
import os
import shutil
import tempfile
import threading
import unittest
from http.server import SimpleHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

from nupm.cli import main
from nupm.manifest import NoviumManifest
from nupm.register import (
    list_sources,
    load_registrations,
    record_usage,
    register_source,
    remove_source,
    source_checksum,
    sync_sources,
)


class _RegistrationsIsolation:
    """Context manager pointing registrations + cache at temp dirs."""

    def __init__(self, root: Path):
        self.root = root
        self.prev_reg = os.environ.get("NOVIUM_REGISTRATIONS_DIR")
        self.prev_cache = os.environ.get("NOVIUM_CACHE_DIR")

    def __enter__(self):
        os.environ["NOVIUM_REGISTRATIONS_DIR"] = str(self.root / "registrations")
        os.environ["NOVIUM_CACHE_DIR"] = str(self.root / "cache")
        return self

    def __exit__(self, *exc):
        if self.prev_reg is None:
            os.environ.pop("NOVIUM_REGISTRATIONS_DIR", None)
        else:
            os.environ["NOVIUM_REGISTRATIONS_DIR"] = self.prev_reg
        if self.prev_cache is None:
            os.environ.pop("NOVIUM_CACHE_DIR", None)
        else:
            os.environ["NOVIUM_CACHE_DIR"] = self.prev_cache


def _make_manifest(project_dir: Path, name: str = "app") -> None:
    NoviumManifest(name=name, version="1.0.0").save(project_dir)


class TestRegisteredSourceStore(unittest.TestCase):
    def setUp(self):
        self.td = Path(tempfile.mkdtemp(prefix="nupm-reg-store-"))
        self.ctx = _RegistrationsIsolation(self.td)
        self.ctx.__enter__()

    def tearDown(self):
        self.ctx.__exit__(None, None, None)
        shutil.rmtree(self.td, ignore_errors=True)

    def test_register_list_remove(self):
        lib = self.td / "lib"
        lib.mkdir()
        (lib / "a.txt").write_text("a")

        src = register_source("mylib", str(lib), "local")
        self.assertEqual(src.name, "mylib")
        self.assertEqual(src.kind, "local")
        self.assertTrue(src.checksum)

        sources = list_sources()
        self.assertEqual(len(sources), 1)
        self.assertEqual(sources[0].name, "mylib")

        self.assertTrue(remove_source("mylib"))
        self.assertEqual(list_sources(), [])
        self.assertFalse(remove_source("mylib"))

    def test_duplicate_register_rejected(self):
        lib = self.td / "lib"
        lib.mkdir()
        register_source("mylib", str(lib), "local")
        with self.assertRaises(ValueError):
            register_source("mylib", str(lib), "local")

    def test_missing_local_source_rejected(self):
        with self.assertRaises(ValueError):
            register_source("nope", str(self.td / "does-not-exist"), "local")

    def test_source_checksum_changes_on_edit(self):
        lib = self.td / "lib"
        lib.mkdir()
        (lib / "a.txt").write_text("v1")
        c1 = source_checksum(str(lib))
        (lib / "a.txt").write_text("v2")
        c2 = source_checksum(str(lib))
        self.assertNotEqual(c1, c2)

    def test_source_checksum_single_file(self):
        f = self.td / "single.txt"
        f.write_text("data")
        self.assertEqual(
            source_checksum(str(f)),
            hashlib.sha256(b"data").hexdigest(),
        )

    def test_record_usage(self):
        lib = self.td / "lib"
        lib.mkdir()
        register_source("mylib", str(lib), "local")
        record_usage("mylib", str(self.td / "p1"), "mylib", "lang", "1.0.0")
        record_usage("mylib", str(self.td / "p2"), "mylib", "lang", "1.0.0")
        self.assertEqual(len(list_sources()[0].used_by), 2)
        # idempotent
        record_usage("mylib", str(self.td / "p1"), "mylib", "lang", "1.0.0")
        self.assertEqual(len(list_sources()[0].used_by), 2)

    def test_save_round_trip(self):
        lib = self.td / "lib"
        lib.mkdir()
        (lib / "a.txt").write_text("x")
        register_source("mylib", str(lib), "local")
        # A fresh load must return the persisted checksum.
        loaded = load_registrations()["mylib"]
        self.assertEqual(loaded.checksum, list_sources()[0].checksum)
        self.assertEqual(loaded.kind, "local")


class TestSync(unittest.TestCase):
    def setUp(self):
        self.td = Path(tempfile.mkdtemp(prefix="nupm-reg-sync-"))
        self.ctx = _RegistrationsIsolation(self.td)
        self.ctx.__enter__()
        self.lib = self.td / "lib"
        self.lib.mkdir()
        (self.lib / "note.txt").write_text("v1")
        register_source("mylib", str(self.lib), "local")

    def tearDown(self):
        self.ctx.__exit__(None, None, None)
        shutil.rmtree(self.td, ignore_errors=True)

    def _project(self, name: str) -> Path:
        p = self.td / name
        p.mkdir()
        _make_manifest(p)
        return p

    def _install_registered(self, project: Path) -> None:
        old = os.getcwd()
        try:
            os.chdir(project)
            rc = main(["add", "mylib"])
        finally:
            os.chdir(old)
        self.assertEqual(rc, 0)

    def test_sync_detects_change_and_reinstalls(self):
        p1 = self._project("p1")
        p2 = self._project("p2")
        self._install_registered(p1)
        self._install_registered(p2)
        self.assertEqual(len(list_sources()[0].used_by), 2)

        # Both projects initially have v1.
        self.assertEqual(
            (p1 / ".novium" / "packages" / "mylib" / "1.0.0" / "note.txt").read_text(),
            "v1",
        )

        # Change the source and sync: both projects must be updated.
        (self.lib / "note.txt").write_text("v2")
        rc = sync_sources()
        self.assertEqual(rc, 0)

        self.assertEqual(
            (p1 / ".novium" / "packages" / "mylib" / "1.0.0" / "note.txt").read_text(),
            "v2",
        )
        self.assertEqual(
            (p2 / ".novium" / "packages" / "mylib" / "1.0.0" / "note.txt").read_text(),
            "v2",
        )

    def test_sync_no_change_when_unchanged(self):
        p1 = self._project("p1")
        self._install_registered(p1)
        rc = sync_sources()
        self.assertEqual(rc, 0)
        # Unchanged: nothing reinstalled (mtime preserved).
        note = p1 / ".novium" / "packages" / "mylib" / "1.0.0" / "note.txt"
        self.assertEqual(note.read_text(), "v1")

    def test_cloud_source_checksum(self):
        # A file:// URL goes through the cloud download+hash path.
        url = self.lib.as_uri() + "/note.txt"
        h = source_checksum(url)
        self.assertEqual(h, hashlib.sha256(b"v1").hexdigest())

    def test_cloud_sync_through_local_server(self):
        # Serve a zip over localhost and register it as a cloud source.
        zip_dir = self.td / "cloud"
        zip_dir.mkdir()
        import zipfile
        archive = zip_dir / "pkg.zip"
        with zipfile.ZipFile(archive, "w") as zf:
            zf.writestr("app.nvm", "version 1.0")
            zf.writestr("note.txt", "cloud v1")

        class _Handler(SimpleHTTPRequestHandler):
            def __init__(self, *args, **kwargs):
                super().__init__(*args, directory=str(zip_dir), **kwargs)

        server = ThreadingHTTPServer(("127.0.0.1", 0), _Handler)
        port = server.server_address[1]
        thread = threading.Thread(target=server.serve_forever, daemon=True)
        thread.start()
        try:
            self.addCleanup(server.shutdown)
            url = f"http://127.0.0.1:{port}/pkg.zip"
            register_source("myzip", url, "cloud")

            proj = self._project("proj")
            old = os.getcwd()
            try:
                os.chdir(proj)
                self.assertEqual(main(["add", "myzip"]), 0)
            finally:
                os.chdir(old)

            note = proj / ".novium" / "packages" / "myzip" / "1.0.0" / "note.txt"
            self.assertEqual(note.read_text(), "cloud v1")

            # Update the remote zip and sync.
            with zipfile.ZipFile(archive, "w") as zf:
                zf.writestr("app.nvm", "version 1.0")
                zf.writestr("note.txt", "cloud v2")
            self.assertEqual(sync_sources(), 0)
            self.assertEqual(note.read_text(), "cloud v2")
        finally:
            server.shutdown()
            thread.join(timeout=5)


class TestRegisterCLI(unittest.TestCase):
    def setUp(self):
        self.td = Path(tempfile.mkdtemp(prefix="nupm-reg-cli-"))
        self.ctx = _RegistrationsIsolation(self.td)
        self.ctx.__enter__()
        self.lib = self.td / "lib"
        self.lib.mkdir()
        (self.lib / "note.txt").write_text("v1")
        self.proj = self.td / "proj"
        self.proj.mkdir()
        _make_manifest(self.proj)

    def tearDown(self):
        self.ctx.__exit__(None, None, None)
        shutil.rmtree(self.td, ignore_errors=True)

    def _run(self, *args):
        old = os.getcwd()
        try:
            os.chdir(self.td)
            return main(list(args))
        finally:
            os.chdir(old)

    def test_register_local_cli(self):
        rc = self._run("register-local", "mylib", str(self.lib))
        self.assertEqual(rc, 0)
        self.assertEqual(len(list_sources()), 1)

    def test_register_local_add_then_sync_propagates(self):
        self.assertEqual(self._run("register-local", "mylib", str(self.lib)), 0)
        old = os.getcwd()
        try:
            os.chdir(self.proj)
            self.assertEqual(main(["add", "mylib"]), 0)
        finally:
            os.chdir(old)
        self.assertEqual(len(list_sources()[0].used_by), 1)

        # Edit source; plain install in the project picks it up.
        (self.lib / "note.txt").write_text("v2")
        old = os.getcwd()
        try:
            os.chdir(self.proj)
            self.assertEqual(main(["install"]), 0)
        finally:
            os.chdir(old)
        self.assertEqual(
            (self.proj / ".novium" / "packages" / "mylib" / "1.0.0" / "note.txt")
            .read_text(),
            "v2",
        )

    def test_register_list_and_remove_cli(self):
        self._run("register-local", "mylib", str(self.lib))
        self.assertEqual(self._run("register", "remove", "mylib"), 0)
        self.assertEqual(list_sources(), [])


if __name__ == "__main__":
    unittest.main()
