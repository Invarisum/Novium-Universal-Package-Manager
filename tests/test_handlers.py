import json
import tempfile
import unittest
from pathlib import Path

from nupm.cache import PackageCache
from nupm.handlers import get_handler
from nupm.manifest import SemVer
from nupm.resolver import ResolvedNode


class TestHandlers(unittest.TestCase):
    def test_cabi_handler_post_install(self):
        with tempfile.TemporaryDirectory() as td:
            project_dir = Path(td)
            cache = PackageCache(custom_root=project_dir / "cache")

            node = ResolvedNode(
                name="libnovium_runtime",
                version=SemVer(1, 0, 0),
                kind="cabi",
                source="",
                checksum="abc",
                dependencies={},
                options={"include": "include", "library": "build/libnovium_runtime.dll", "symbols": ["novium_runtime_init"]},
            )

            handler = get_handler("cabi")
            handler.install(node, project_dir, cache)
            handler.post_install(project_dir, [node])

            cdeps_file = project_dir / ".novium-cdeps.json"
            self.assertTrue(cdeps_file.is_file())
            cdeps = json.loads(cdeps_file.read_text(encoding="utf-8"))
            self.assertIn("libnovium_runtime", cdeps.get("libraries", []))
            self.assertIn("novium_runtime_init", cdeps.get("required_symbols", []))

    def test_lang_handler_post_install(self):
        with tempfile.TemporaryDirectory() as td:
            project_dir = Path(td)
            cache = PackageCache(custom_root=project_dir / "cache")

            node = ResolvedNode(
                name="std-math",
                version=SemVer(0, 2, 0),
                kind="lang",
                source="",
                checksum="math1",
                dependencies={},
                options={},
            )

            handler = get_handler("lang")
            handler.install(node, project_dir, cache)
            handler.post_install(project_dir, [node])

            modules_file = project_dir / ".novium" / "modules.json"
            self.assertTrue(modules_file.is_file())
            data = json.loads(modules_file.read_text(encoding="utf-8"))
            self.assertIn("std-math", data.get("modules", {}))

    def test_model_handler_post_install(self):
        with tempfile.TemporaryDirectory() as td:
            project_dir = Path(td)
            cache = PackageCache(custom_root=project_dir / "cache")

            node = ResolvedNode(
                name="gemma-2b-health-edge",
                version=SemVer(2, 6, 0),
                kind="model",
                source="",
                checksum="model_sha",
                dependencies={},
                options={"format": "gguf", "quantization": "q4_k_m", "ctx_len": 4096},
            )

            handler = get_handler("model")
            dest = handler.install(node, project_dir, cache)
            # Create a mock weight file
            (dest / "model.gguf").write_bytes(b"GGUF_MOCK_BYTES")
            handler.post_install(project_dir, [node])

            models_file = project_dir / ".novium" / "models.json"
            self.assertTrue(models_file.is_file())
            data = json.loads(models_file.read_text(encoding="utf-8"))
            self.assertIn("gemma-2b-health-edge", data.get("models", {}))
            entry = data["models"]["gemma-2b-health-edge"]
            self.assertEqual(entry["format"], "gguf")
            self.assertEqual(entry["quantization"], "q4_k_m")
            self.assertTrue(entry["weights_path"].endswith("model.gguf"))

    def test_dataset_handler_post_install(self):
        with tempfile.TemporaryDirectory() as td:
            project_dir = Path(td)
            cache = PackageCache(custom_root=project_dir / "cache")

            node = ResolvedNode(
                name="novium-rag-medical",
                version=SemVer(1, 0, 0),
                kind="dataset",
                source="",
                checksum="ds_sha",
                dependencies={},
                options={"chunks": 25000, "dim": 768, "metric": "cosine"},
            )

            handler = get_handler("dataset")
            handler.install(node, project_dir, cache)
            handler.post_install(project_dir, [node])

            ds_file = project_dir / ".novium" / "datasets.json"
            self.assertTrue(ds_file.is_file())
            data = json.loads(ds_file.read_text(encoding="utf-8"))
            self.assertIn("novium-rag-medical", data.get("datasets", {}))
            entry = data["datasets"]["novium-rag-medical"]
            self.assertEqual(entry["chunks"], 25000)
            self.assertEqual(entry["dim"], 768)
            self.assertEqual(entry["metric"], "cosine")

    def test_skill_handler_post_install(self):
        with tempfile.TemporaryDirectory() as td:
            project_dir = Path(td)
            cache = PackageCache(custom_root=project_dir / "cache")

            node = ResolvedNode(
                name="hermes-agent-skills",
                version=SemVer(1, 2, 0),
                kind="skill",
                source="",
                checksum="skill_sha",
                dependencies={},
                options={"protocol": "mcp", "entry": "tools/hermes.py"},
            )

            handler = get_handler("skill")
            dest = handler.install(node, project_dir, cache)
            (dest / "tools").mkdir(parents=True, exist_ok=True)
            (dest / "tools" / "hermes.py").write_text("# hermes tool", encoding="utf-8")
            handler.post_install(project_dir, [node])

            mcp_file = project_dir / ".novium" / "mcp_registry.json"
            self.assertTrue(mcp_file.is_file())
            data = json.loads(mcp_file.read_text(encoding="utf-8"))
            self.assertIn("hermes-agent-skills", data.get("mcpServers", {}))
            entry = data["mcpServers"]["hermes-agent-skills"]
            self.assertEqual(entry["protocol"], "mcp")
            self.assertTrue(entry["entry_path"].endswith("tools/hermes.py"))

    def test_hardware_handler_post_install(self):
        with tempfile.TemporaryDirectory() as td:
            project_dir = Path(td)
            cache = PackageCache(custom_root=project_dir / "cache")

            node = ResolvedNode(
                name="novium-aism-npu",
                version=SemVer(1, 0, 0),
                kind="hardware",
                source="",
                checksum="hw_sha",
                dependencies={},
                options={"target": "aism_asic", "clock_mhz": 1200},
            )

            handler = get_handler("hardware")
            handler.install(node, project_dir, cache)
            handler.post_install(project_dir, [node])

            hw_file = project_dir / ".novium" / "hardware_targets.json"
            self.assertTrue(hw_file.is_file())
            data = json.loads(hw_file.read_text(encoding="utf-8"))
            self.assertIn("novium-aism-npu", data.get("targets", {}))
            entry = data["targets"]["novium-aism-npu"]
            self.assertEqual(entry["target"], "aism_asic")
            self.assertEqual(entry["clock_mhz"], 1200)

    def test_crate_handler_post_install(self):
        with tempfile.TemporaryDirectory() as td:
            project_dir = Path(td)
            # Create a mock Cargo.toml
            (project_dir / "Cargo.toml").write_text('[package]\nname = "my-virt-app"\n', encoding="utf-8")
            cache = PackageCache(custom_root=project_dir / "cache")

            node = ResolvedNode(
                name="novium-virt-rdma",
                version=SemVer(0, 1, 0),
                kind="crate",
                source="",
                checksum="crate_sha",
                dependencies={},
                options={},
            )

            handler = get_handler("crate")
            handler.install(node, project_dir, cache)
            handler.post_install(project_dir, [node])

            patch_file = project_dir / ".novium" / "Cargo.patch.toml"
            self.assertTrue(patch_file.is_file())
            content = patch_file.read_text(encoding="utf-8")
            self.assertIn("[patch.crates-io]", content)
            self.assertIn("novium-virt-rdma", content)

    def test_python_handler_post_install(self):
        with tempfile.TemporaryDirectory() as td:
            project_dir = Path(td)
            cache = PackageCache(custom_root=project_dir / "cache")

            node = ResolvedNode(
                name="novium-mind-core",
                version=SemVer(1, 0, 0),
                kind="python",
                source="",
                checksum="py_sha",
                dependencies={},
                options={},
            )

            handler = get_handler("python")
            handler.install(node, project_dir, cache)
            handler.post_install(project_dir, [node])

            req_file = project_dir / ".novium" / "requirements.lock.txt"
            self.assertTrue(req_file.is_file())
            content = req_file.read_text(encoding="utf-8")
            self.assertIn("novium-mind-core==1.0.0", content)


class TestHandlerInstallBranches(unittest.TestCase):
    """Exercise the cache-hit and on-disk-source branches of every handler's
    ``install`` (the seeded lifecycle tests only cover the empty-source path)."""

    @staticmethod
    def _node(kind: str, source: str) -> ResolvedNode:
        return ResolvedNode(
            name=f"pkg-{kind}", version=SemVer(1, 0, 0), kind=kind,
            source=source, checksum="c", dependencies={}, options={})

    def _kinds(self):
        from nupm.handlers import registered_handlers
        return sorted(registered_handlers())

    def test_install_copies_from_source_dir(self):
        for kind in self._kinds():
            with self.subTest(kind=kind), tempfile.TemporaryDirectory() as td:
                base = Path(td)
                proj = base / "proj"
                proj.mkdir()
                src = base / "src"
                src.mkdir()
                (src / "payload.txt").write_text("hello", encoding="utf-8")
                cache = PackageCache(custom_root=base / "cache")
                dest = get_handler(kind).install(
                    self._node(kind, str(src)), proj, cache)
                self.assertTrue(dest.is_dir())

    def test_install_uses_cache_hit(self):
        for kind in self._kinds():
            with self.subTest(kind=kind), tempfile.TemporaryDirectory() as td:
                base = Path(td)
                proj = base / "proj"
                proj.mkdir()
                src = base / "src"
                src.mkdir()
                (src / "payload.txt").write_text("hi", encoding="utf-8")
                cache = PackageCache(custom_root=base / "cache")
                cache.store_directory(f"pkg-{kind}", "1.0.0", src, kind=kind)
                dest = get_handler(kind).install(
                    self._node(kind, ""), proj, cache)
                self.assertTrue(dest.is_dir())


if __name__ == "__main__":
    unittest.main()
