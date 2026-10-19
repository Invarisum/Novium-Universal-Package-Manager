"""Content-addressed store + hardlink materialization (dedup across projects)."""
import io
import tempfile
import unittest
import unittest.mock
import zipfile
from pathlib import Path

from nupm.cache import PackageCache


def _zip(files: dict[str, str]) -> bytes:
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as zf:
        for name, data in files.items():
            zf.writestr(name, data)
    return buf.getvalue()


class TestContentAddressedStore(unittest.TestCase):
    def setUp(self):
        self._td = tempfile.TemporaryDirectory()
        self.td = Path(self._td.name)
        self.cache = PackageCache(custom_root=self.td / "cache")
        self.archive = _zip({"pkg/mod.txt": "hello"})

    def tearDown(self):
        self._td.cleanup()

    def test_identical_trees_share_one_object(self):
        a = self.cache.store_archive("a", "1.0.0", self.archive)
        b = self.cache.store_archive("b", "1.0.0", self.archive)
        self.assertEqual(a.metadata["contentHash"], b.metadata["contentHash"])
        self.assertTrue(self.cache.content.has(a.metadata["contentHash"]))
        self.assertEqual(len(self.cache.content.iter_objects()), 1)
        self.assertEqual((a.path / "pkg" / "mod.txt").read_text(encoding="utf-8"), "hello")

    def test_store_and_verify_report_ok(self):
        a = self.cache.store_archive("a", "1.0.0", self.archive)
        result = self.cache.verify()
        self.assertEqual(result["corrupt"], [])
        self.assertIn("lang:a@1.0.0", result["ok"])
        self.assertEqual(self.cache.verify_objects()["corrupt"], [])

    def test_verify_detects_tampering(self):
        a = self.cache.store_archive("a", "1.0.0", self.archive)
        (a.path / "pkg" / "mod.txt").write_text("evil", encoding="utf-8")
        result = self.cache.verify()
        self.assertTrue(any("content hash mismatch" in c for c in result["corrupt"]))

    def test_hardlink_shares_inode(self):
        a = self.cache.store_archive("a", "1.0.0", self.archive)
        obj = self.cache.content.object_path(a.metadata["contentHash"])
        store_file = a.path / "pkg" / "mod.txt"
        object_file = obj / "pkg" / "mod.txt"
        self.assertEqual(store_file.read_text(encoding="utf-8"), "hello")
        if store_file.stat().st_ino and object_file.stat().st_ino:
            self.assertEqual(store_file.stat().st_ino, object_file.stat().st_ino)

    def test_falls_back_to_copy_when_link_unavailable(self):
        with unittest.mock.patch("nupm.cas.os.link", side_effect=OSError("cross-device")):
            a = self.cache.store_archive("a", "1.0.0", self.archive)
        self.assertEqual((a.path / "pkg" / "mod.txt").read_text(encoding="utf-8"), "hello")

    def test_directory_and_archive_dedup(self):
        src = self.td / "src"
        (src / "pkg").mkdir(parents=True)
        (src / "pkg" / "mod.txt").write_text("hello", encoding="utf-8")
        self.cache.store_directory("d", "1.0.0", src)
        self.cache.store_archive("a", "1.0.0", self.archive)
        self.assertEqual(len(self.cache.content.iter_objects()), 1)

    def test_clean_removes_objects(self):
        self.cache.store_archive("a", "1.0.0", self.archive)
        self.assertTrue(self.cache.content.iter_objects())
        self.cache.clean()
        self.assertEqual(self.cache.content.iter_objects(), [])

    def _orphan(self, name: str, body: str) -> str:
        src = self.td / name
        (src / "pkg").mkdir(parents=True)
        (src / "pkg" / "f.txt").write_text(body, encoding="utf-8")
        return self.cache.content.put_tree(src)

    def test_gc_prunes_unreferenced_keeps_referenced(self):
        cached = self.cache.store_archive("a", "1.0.0", self.archive)
        kept = cached.metadata["contentHash"]
        orphan = self._orphan("orphan", "orphan-body")
        self.assertEqual(len(self.cache.content.iter_objects()), 2)

        result = self.cache.gc()
        self.assertEqual(result["removed"], 1)
        self.assertEqual(result["kept"], 1)
        self.assertTrue(self.cache.content.has(kept))
        self.assertFalse(self.cache.content.has(orphan))

    def test_gc_dry_run_keeps_everything(self):
        self.cache.store_archive("a", "1.0.0", self.archive)
        orphan = self._orphan("orphan", "orphan-body")
        result = self.cache.gc(dry_run=True)
        self.assertTrue(result["dryRun"])
        self.assertEqual(result["removed"], 1)
        self.assertTrue(self.cache.content.has(orphan))

    def test_gc_clears_incomplete_tmp_objects(self):
        tmp = self.cache.content.objects_dir / "ab" / ".tmp-deadbeef"
        tmp.mkdir(parents=True)
        (tmp / "partial").write_text("x", encoding="utf-8")
        result = self.cache.gc()
        self.assertEqual(result["tmp_removed"], 1)
        self.assertFalse(tmp.exists())

    def test_cache_objects_cli(self):
        import os
        old = os.environ.get("NOVIUM_CACHE_DIR")
        os.environ["NOVIUM_CACHE_DIR"] = str(self.td / "cli-cache")
        try:
            from nupm.cli import main
            self.cache = PackageCache()  # honour the redirected root
            self.cache.store_archive("a", "1.0.0", self.archive)
            self.assertEqual(main(["cache", "objects"]), 0)
            self.assertEqual(main(["cache", "verify"]), 0)
        finally:
            if old is None:
                os.environ.pop("NOVIUM_CACHE_DIR", None)
            else:
                os.environ["NOVIUM_CACHE_DIR"] = old


if __name__ == "__main__":
    unittest.main()
