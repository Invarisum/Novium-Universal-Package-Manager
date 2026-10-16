import ctypes
import json
import tempfile
import unittest
from pathlib import Path

from nupm.bridge.c_abi import (
    NOVIUM_PKG_ERR_INVALID_ARG,
    NOVIUM_PKG_ERR_NOT_FOUND,
    NOVIUM_PKG_OK,
    novium_pkg_info,
    novium_pkg_list,
    novium_pkg_publish,
    novium_pkg_search,
    pkg_info,
    pkg_list,
    pkg_publish,
    pkg_search,
)
from nupm.manifest import NoviumManifest


class TestCAbi(unittest.TestCase):
    def test_pkg_list_and_search_empty(self):
        # Even with empty cache, pkg_list returns valid JSON array string
        res = pkg_list()
        self.assertIsInstance(res, str)
        parsed = json.loads(res)
        self.assertIsInstance(parsed, list)

        # Search
        hits = pkg_search("nonexistent-package-xyz")
        self.assertEqual(json.loads(hits), [])

    def test_pkg_info_not_found(self):
        info = pkg_info("definitely-not-here")
        self.assertEqual(info, "")

    def test_c_buffer_pkg_list(self):
        buf = ctypes.create_string_buffer(4096)
        rc = novium_pkg_list(buf, len(buf))
        self.assertEqual(rc, NOVIUM_PKG_OK)
        val = buf.value.decode("utf-8")
        parsed = json.loads(val)
        self.assertIsInstance(parsed, list)

    def test_c_buffer_overflow_protection(self):
        tiny_buf = ctypes.create_string_buffer(2)
        rc = novium_pkg_list(tiny_buf, len(tiny_buf))
        self.assertEqual(rc, NOVIUM_PKG_ERR_INVALID_ARG)

    def test_c_buffer_pkg_search(self):
        buf = ctypes.create_string_buffer(4096)
        rc = novium_pkg_search(b"core", buf, len(buf))
        self.assertEqual(rc, NOVIUM_PKG_OK)
        val = buf.value.decode("utf-8")
        parsed = json.loads(val)
        self.assertIsInstance(parsed, list)

    def test_c_buffer_pkg_info_not_found(self):
        buf = ctypes.create_string_buffer(4096)
        rc = novium_pkg_info(b"nonexistent-pkg", buf, len(buf))
        self.assertEqual(rc, NOVIUM_PKG_ERR_NOT_FOUND)

    def test_pkg_publish_and_retrieve(self):
        with tempfile.TemporaryDirectory() as td:
            p_dir = Path(td) / "my_pkg"
            p_dir.mkdir()
            m = NoviumManifest(name="test-cabi-pkg", version="1.0.0", description="Test C ABI package")
            m.save(p_dir)
            (p_dir / "index.nvm").write_text("// sample bytecode", encoding="utf-8")

            reg_dir = Path(td) / "registry"
            rc = pkg_publish(p_dir, version="1.0.0", registry_dir=reg_dir)
            self.assertEqual(rc, NOVIUM_PKG_OK)
            self.assertTrue((reg_dir / "registry.json").is_file())


if __name__ == "__main__":
    unittest.main()
