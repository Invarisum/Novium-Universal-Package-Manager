"""Offline tests for the PyPI / crates.io index clients (``nupm.indexes``)."""
import hashlib
import http.server
import json
import os
import socketserver
import sys
import tempfile
import threading
import unittest
from pathlib import Path
from unittest import mock

from nupm.cli import main
from nupm.indexes import (
    CratesIndex,
    IndexClientError,
    PyPIIndex,
    _marker_applies,
    _parse_requirement,
    _wheel_artifact,
    sanitize_constraint,
    sanitize_crate_constraint,
    wheel_tags,
)

PYPI_DOC = {
    "info": {
        "name": "demo",
        "version": "1.2.3",
        "requires_dist": [
            "requests>=2.0,<3",
            'tomli; sys_platform == "fictional-os"',
            'pytest; extra == "test"',
            "numpy~=1.4",
            'importlib-metadata; python_version >= "3"',
        ],
        "summary": "Demo",
        "license": "MIT",
        "requires_python": ">=3.9",
        "home_page": "",
    },
    "urls": [
        {"filename": "demo-1.2.3-py3-none-any.whl",
         "url": "https://files.example/demo.whl",
         "digests": {"sha256": "a" * 64}, "yanked": False},
        {"filename": "demo-1.2.3-cp313-cp313-manylinux_2_17_x86_64.whl",
         "url": "https://files.example/demo_ml.whl",
         "digests": {"sha256": "b" * 64}, "yanked": False},
        {"filename": "demo-1.2.3.tar.gz",
         "url": "https://files.example/demo.tar.gz",
         "digests": {"sha256": "c" * 64}, "yanked": False},
    ],
    "releases": {
        "1.2.3": [
            {"filename": "demo-1.2.3-py3-none-any.whl",
             "url": "https://files.example/demo.whl",
             "digests": {"sha256": "a" * 64}, "yanked": False},
            {"filename": "demo-1.2.3.tar.gz",
             "url": "https://files.example/demo.tar.gz",
             "digests": {"sha256": "c" * 64}, "yanked": False},
        ],
        "1.2.2": [
            {"filename": "demo-1.2.2-py3-none-any.whl",
             "url": "https://files.example/demo_122.whl",
             "digests": {"sha256": "1" * 64}, "yanked": False},
        ],
    },
}

CRATES_DOC = {
    "crate": {"id": "demo", "newest_version": "1.2.3"},
    "versions": [
        {"num": "1.2.3", "dl_path": "/api/v1/crates/demo/1.2.3/download",
         "checksum": "d" * 64, "yanked": False},
        {"num": "1.2.2", "dl_path": "/api/v1/crates/demo/1.2.2/download",
         "checksum": "e" * 64, "yanked": False},
        {"num": "1.0.0", "dl_path": "/api/v1/crates/demo/1.0.0/download",
         "checksum": "f" * 64, "yanked": True},
    ],
}

CRATES_DEPS = {
    "dependencies": [
        {"crate_id": "serde", "req": "^1.0", "kind": "normal", "optional": False},
        {"crate_id": "tokio", "req": "0.8", "kind": "normal", "optional": False},
        {"crate_id": "rand", "req": "0.8", "kind": "dev", "optional": False},
        {"crate_id": "log", "req": ">=0.4", "kind": "normal", "optional": True},
    ]
}


class _Handler(http.server.BaseHTTPRequestHandler):
    routes: dict[str, bytes] = {}

    def do_GET(self):  # noqa: N802 - http.server contract
        body = type(self).routes.get(self.path)
        if body is None:
            self.send_error(404)
            return
        self.send_response(200)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def log_message(self, *args):
        pass


class _Server(socketserver.ThreadingTCPServer):
    allow_reuse_address = True
    daemon_threads = True


class _HttpFixture:
    def __init__(self, routes: dict[str, bytes]):
        handler = type("_H", (_Handler,), {"routes": routes})
        self.server = _Server(("127.0.0.1", 0), handler)
        self.thread = threading.Thread(target=self.server.serve_forever, daemon=True)
        self.thread.start()
        self.base = f"http://127.0.0.1:{self.server.server_address[1]}"

    def close(self):
        self.server.shutdown()
        self.server.server_close()
        self.thread.join(timeout=5)


def _routes() -> dict[str, bytes]:
    return {
        "/pypi/demo/json": json.dumps(PYPI_DOC).encode(),
        "/pypi/demo/1.2.3/json": json.dumps(PYPI_DOC).encode(),
        "/api/v1/crates/demo": json.dumps(CRATES_DOC).encode(),
        "/api/v1/crates/demo/1.2.3/dependencies": json.dumps(CRATES_DEPS).encode(),
    }


class TestSanitizeConstraint(unittest.TestCase):
    def test_compatible_release(self):
        self.assertEqual(sanitize_constraint("~=1.4"), "~1.4")

    def test_range(self):
        self.assertEqual(sanitize_constraint(">=2.0,<3"), ">=2.0,<3")

    def test_arbitrary_equality(self):
        self.assertEqual(sanitize_constraint("===1.0"), "==1.0")

    def test_empty_is_any(self):
        self.assertEqual(sanitize_constraint(""), "*")
        self.assertEqual(sanitize_constraint("*"), "*")

    def test_garbage_degrades_to_any(self):
        self.assertEqual(sanitize_constraint("not-a-version"), "*")


class TestCrateConstraint(unittest.TestCase):
    def test_bare_version_is_caret(self):
        self.assertEqual(sanitize_crate_constraint("0.8"), "^0.8")
        self.assertEqual(sanitize_crate_constraint("1.2.3"), "^1.2.3")

    def test_major_wildcard(self):
        self.assertEqual(sanitize_crate_constraint("1.*"), "^1")
        self.assertEqual(sanitize_crate_constraint("1.2.*"), "~1.2")

    def test_operators_pass_through(self):
        self.assertEqual(sanitize_crate_constraint(">=1.0,<2"), ">=1.0,<2")
        self.assertEqual(sanitize_crate_constraint("=1.2.3"), "=1.2.3")
        self.assertEqual(sanitize_crate_constraint("~0.4"), "~0.4")
        self.assertEqual(sanitize_crate_constraint("^1.0"), "^1.0")

    def test_any_and_garbage(self):
        self.assertEqual(sanitize_crate_constraint("*"), "*")
        self.assertEqual(sanitize_crate_constraint(""), "*")
        self.assertEqual(sanitize_crate_constraint("not-a-version"), "*")


class TestWheelArtifact(unittest.TestCase):
    def test_universal_wheel_prefers_host_interpreter(self):
        artifact = _wheel_artifact("u", "", "demo-1.2.3-py2.py3-none-any.whl")
        self.assertEqual(artifact["python"], "py3")
        self.assertEqual(artifact["platform"], "any")

    def test_cp_tag_preserved(self):
        artifact = _wheel_artifact("w", "", "demo-1.2.3-cp313-cp313-win_amd64.whl")
        self.assertEqual(artifact["python"], "cp313")
        self.assertEqual(artifact["platform"], "win_amd64")

    def test_foreign_interpreter_kept(self):
        artifact = _wheel_artifact("w", "", "demo-1.2.3-py2-none-any.whl")
        self.assertEqual(artifact["python"], "py2")

    def test_malformed_has_no_python(self):
        artifact = _wheel_artifact("w", "", "notawheel.whl")
        self.assertNotIn("python", artifact)
        self.assertEqual(artifact["platform"], "any")


class TestMarkers(unittest.TestCase):
    def test_always_true(self):
        self.assertTrue(_marker_applies('python_version >= "3"'))

    def test_definitely_false(self):
        self.assertFalse(_marker_applies('sys_platform == "fictional-os"'))

    def test_extra_is_false_by_default(self):
        self.assertFalse(_marker_applies('extra == "test"'))

    def test_boolean_and_or_not(self):
        self.assertTrue(_marker_applies(
            'python_version >= "3" and sys_platform != "fictional-os"'))
        self.assertTrue(_marker_applies(
            'sys_platform == "fictional-os" or python_version >= "3"'))
        self.assertFalse(_marker_applies('not python_version >= "3"'))

    def test_in_operator(self):
        # ``in`` is a substring test against the running interpreter version.
        current = f"{sys.version_info.major}.{sys.version_info.minor}"
        self.assertTrue(_marker_applies(f'python_version in "{current} 9.9"'))
        self.assertFalse(_marker_applies('python_version in "9.8 9.9"'))

    def test_unknown_keeps_dependency(self):
        self.assertTrue(_marker_applies('some_unknown_var == "x"'))

    def test_unparseable_keeps_dependency(self):
        self.assertTrue(_marker_applies("this is ( not a marker"))

    def test_parse_requirement_drops_false_marker(self):
        self.assertIsNone(_parse_requirement('foo; sys_platform == "nope"'))

    def test_parse_requirement_keeps_true_marker(self):
        self.assertEqual(
            _parse_requirement('foo>=1.0; python_version >= "3"'), ("foo", ">=1.0"))


class TestWheelTags(unittest.TestCase):
    def test_pure_python(self):
        tags = wheel_tags("foo-1.0-py3-none-any.whl")
        self.assertEqual(tags["pythons"], ["py3"])
        self.assertEqual(tags["platforms"], ["any"])

    def test_compressed_platform(self):
        tags = wheel_tags(
            "foo-1.0-cp313-cp313-manylinux_2_17_x86_64.manylinux2014_x86_64.whl")
        self.assertIn("manylinux_2_17_x86_64", tags["platforms"])
        self.assertIn("manylinux2014_x86_64", tags["platforms"])

    def test_build_tag(self):
        tags = wheel_tags("foo-1.0-1-py3-none-any.whl")
        self.assertEqual(tags["platforms"], ["any"])

    def test_malformed(self):
        self.assertEqual(wheel_tags("notawheel.whl"), {})


class TestPyPITranslate(unittest.TestCase):
    def test_translate(self):
        entry = PyPIIndex.translate(PYPI_DOC)
        self.assertEqual(entry["kind"], "python")
        self.assertEqual(entry["version"], "1.2.3")
        self.assertTrue(entry["source"].endswith("demo.tar.gz"))
        self.assertEqual(entry["checksum"], "c" * 64)
        self.assertEqual(entry["dependencies"]["requests"], ">=2.0,<3")
        self.assertEqual(entry["dependencies"]["importlib-metadata"], "*")
        self.assertEqual(entry["dependencies"]["numpy"], "~1.4")
        self.assertNotIn("tomli", entry["dependencies"])   # false marker
        self.assertNotIn("pytest", entry["dependencies"])  # extras are skipped
        kinds = sorted(a["kind"] for a in entry["artifacts"])
        self.assertEqual(kinds, ["sdist", "wheel", "wheel"])


    def test_malformed_wheel_is_skipped(self):
        doc = {
            "info": {"version": "1.0"},
            "urls": [
                {"filename": "bogus.whl", "url": "https://f/b.whl",
                 "digests": {"sha256": "0" * 64}, "yanked": False},
                {"filename": "demo-1.0.tar.gz", "url": "https://f/d.tar.gz",
                 "digests": {"sha256": "1" * 64}, "yanked": False},
            ],
        }
        artifacts = PyPIIndex.translate(doc)["artifacts"]
        self.assertEqual([a["kind"] for a in artifacts], ["sdist"])


class TestPyPIClient(unittest.TestCase):
    def setUp(self):
        self.fixture = _HttpFixture(_routes())
        self.addCleanup(self.fixture.close)

    def test_release_latest(self):
        with mock.patch.dict(os.environ,
                             {"NOVIUM_PYPI_URL": self.fixture.base + "/pypi"}):
            entry = PyPIIndex().release("demo")
        self.assertEqual(entry["version"], "1.2.3")
        self.assertEqual(entry["kind"], "python")

    def test_explicit_base_and_version(self):
        client = PyPIIndex(self.fixture.base + "/pypi")
        self.assertEqual(client.release("demo", "1.2.3")["version"], "1.2.3")
        index = client.index("demo")
        self.assertEqual(set(index), {"1.2.3", "1.2.2"})
        self.assertTrue(index["1.2.2"]["source"].endswith("demo_122.whl"))

    def test_index_single_version(self):
        index = PyPIIndex(self.fixture.base + "/pypi").index("demo", "1.2.3")
        self.assertEqual(set(index), {"1.2.3"})

    def test_missing_package_raises(self):
        client = PyPIIndex(self.fixture.base + "/pypi")
        with self.assertRaises(IndexClientError):
            client.release("nope")

    def test_invalid_json_raises(self):
        fixture = _HttpFixture({"/pypi/bad/json": b"not json"})
        self.addCleanup(fixture.close)
        with self.assertRaises(IndexClientError):
            PyPIIndex(fixture.base + "/pypi").release("bad")


class TestCratesClient(unittest.TestCase):
    def setUp(self):
        self.fixture = _HttpFixture(_routes())
        self.addCleanup(self.fixture.close)
        self.client = CratesIndex(self.fixture.base + "/api/v1")

    def test_release_latest_with_dependencies(self):
        self.assertEqual(
            self.client.origin, self.fixture.base)
        entry = self.client.release("demo")
        self.assertEqual(entry["kind"], "crate")
        self.assertEqual(entry["version"], "1.2.3")
        self.assertEqual(entry["source"],
                         self.fixture.base
                         + "/api/v1/crates/demo/1.2.3/download")
        self.assertEqual(entry["checksum"], "d" * 64)
        self.assertEqual(entry["dependencies"],
                         {"serde": "^1.0", "tokio": "^0.8"})

    def test_release_specific_version_no_deps(self):
        entry = self.client.release("demo", "1.2.2", with_dependencies=False)
        self.assertEqual(entry["version"], "1.2.2")
        self.assertEqual(entry["dependencies"], {})

    def test_release_unknown_version(self):
        with self.assertRaises(IndexClientError):
            self.client.release("demo", "9.9.9")

    def test_index_skips_yanked(self):
        index = self.client.index("demo")
        self.assertEqual(set(index), {"1.2.3", "1.2.2"})

    def test_dependencies_endpoint_failure_is_tolerated(self):
        fixture = _HttpFixture(
            {"/api/v1/crates/demo": json.dumps(CRATES_DOC).encode()})
        self.addCleanup(fixture.close)
        entry = CratesIndex(fixture.base + "/api/v1").release("demo")
        self.assertEqual(entry["dependencies"], {})

    def test_env_override(self):
        with mock.patch.dict(os.environ,
                             {"NOVIUM_CRATES_URL": self.fixture.base + "/api/v1"}):
            self.assertEqual(CratesIndex().release("demo")["version"], "1.2.3")

    def test_latest_is_semver_max_not_api_order(self):
        doc = {"versions": [
            {"num": "1.9.0", "checksum": "x" * 64, "yanked": False},
            {"num": "1.10.0", "checksum": "y" * 64, "yanked": False},
            {"num": "1.10.0-rc.1", "checksum": "z" * 64, "yanked": False},
        ]}
        fixture = _HttpFixture({"/api/v1/crates/demo": json.dumps(doc).encode()})
        self.addCleanup(fixture.close)
        entry = CratesIndex(fixture.base + "/api/v1").release(
            "demo", with_dependencies=False)
        self.assertEqual(entry["version"], "1.10.0")


class TestIndexCli(unittest.TestCase):
    def setUp(self):
        self.fixture = _HttpFixture(_routes())
        self.addCleanup(self.fixture.close)

    def _run(self, argv):
        import contextlib
        import io
        buf = io.StringIO()
        with contextlib.redirect_stdout(buf), contextlib.redirect_stderr(buf):
            rc = main(argv)
        return rc, buf.getvalue()

    def test_pypi_json(self):
        with mock.patch.dict(os.environ,
                             {"NOVIUM_PYPI_URL": self.fixture.base + "/pypi"}):
            rc, out = self._run(["index", "pypi", "demo", "--json"])
        self.assertEqual(rc, 0)
        payload = json.loads(out)
        self.assertEqual(payload["kind"], "python")

    def test_crates_human(self):
        with mock.patch.dict(os.environ,
                             {"NOVIUM_CRATES_URL": self.fixture.base + "/api/v1"}):
            rc, out = self._run(["index", "crates", "demo"])
        self.assertEqual(rc, 0)
        self.assertIn("crate", out)
        self.assertIn("serde", out)

    def test_failure_exit_code(self):
        with mock.patch.dict(os.environ,
                             {"NOVIUM_PYPI_URL": self.fixture.base + "/pypi"}):
            rc, _out = self._run(["index", "pypi", "missing-pkg"])
        self.assertEqual(rc, 1)

    def test_pypi_all_json(self):
        with mock.patch.dict(os.environ,
                             {"NOVIUM_PYPI_URL": self.fixture.base + "/pypi"}):
            rc, out = self._run(["index", "pypi", "demo", "--all", "--json"])
        self.assertEqual(rc, 0)
        payload = json.loads(out)
        self.assertEqual(set(payload), {"1.2.3", "1.2.2"})

    def test_crates_all_human(self):
        with mock.patch.dict(os.environ,
                             {"NOVIUM_CRATES_URL": self.fixture.base + "/api/v1"}):
            rc, out = self._run(["index", "crates", "demo", "--all"])
        self.assertEqual(rc, 0)
        self.assertIn("version(s)", out)
        self.assertIn("1.2.3", out)


class TestRegistryDelegation(unittest.TestCase):
    def test_unsupported_scheme(self):
        from nupm.registry import PackageRegistry, RegistryError
        with self.assertRaises(RegistryError):
            PackageRegistry().download_package("ftp://example/pkg.nupkg")

    def test_local_roundtrip(self):
        from nupm.registry import PackageRegistry
        with tempfile.TemporaryDirectory() as td:
            p = Path(td) / "a.bin"
            p.write_bytes(b"payload")
            sha = hashlib.sha256(b"payload").hexdigest()
            self.assertEqual(
                PackageRegistry().download_package(p.as_uri(), sha), b"payload")


if __name__ == "__main__":
    unittest.main()
