"""AI Model Handler: Manages local GGUF, Safetensors, ONNX checkpoints, tokenizers and runtime links."""

from __future__ import annotations

import json
import shutil
from pathlib import Path
from typing import Any

from ..cache import PackageCache
from ..resolver import ResolvedNode
from ..security import safe_join
from .base import PackageHandler


class ModelHandler(PackageHandler):
    """Handles AI model checkpoints (Gemma, Qwen, llama.cpp, GGUF, Safetensors)."""

    @property
    def kind(self) -> str:
        return "model"

    def install(self, node: ResolvedNode, project_dir: Path, cache: PackageCache) -> Path:
        store_dir = safe_join(project_dir, ".novium", "models", node.name, str(node.version))
        store_dir.mkdir(parents=True, exist_ok=True)

        cached = cache.get(node.name, node.version, self.kind)
        if cached:
            shutil.copytree(cached.path, store_dir, dirs_exist_ok=True)
        elif node.source:
            src_path = Path(node.source).resolve()
            if src_path.exists():
                if src_path.is_dir():
                    shutil.copytree(src_path, store_dir, dirs_exist_ok=True)
                elif src_path.is_file():
                    shutil.copy2(src_path, store_dir / src_path.name)

        meta = {
            "name": node.name,
            "version": str(node.version),
            "kind": self.kind,
            "format": node.options.get("format", "gguf"),
            "quantization": node.options.get("quantization", "q4_k_m"),
            "ctx_len": node.options.get("ctx_len", 4096),
            "checksum": node.checksum,
            "options": node.options,
        }
        (store_dir / ".novium-package.json").write_text(json.dumps(meta, indent=2), encoding="utf-8")
        return store_dir

    def post_install(self, project_dir: Path, all_installed: list[ResolvedNode]) -> None:
        """Write .novium/models.json index for local inference engines (Lifestyle, NoviumMind, llama.cpp)."""
        models_file = project_dir / ".novium" / "models.json"
        models: dict[str, Any] = {}

        models_root = project_dir / ".novium" / "models"

        for node in all_installed:
            if node.kind != self.kind:
                continue

            pkg_dir = models_root / node.name / str(node.version)
            # Find primary weight file (.gguf, .safetensors, .onnx, .bin)
            primary_weights = ""
            for ext in [".gguf", ".safetensors", ".onnx", ".bin"]:
                weights = list(pkg_dir.glob(f"*{ext}"))
                if weights:
                    primary_weights = str(weights[0].relative_to(project_dir)).replace("\\", "/")
                    break

            models[node.name] = {
                "version": str(node.version),
                "format": node.options.get("format", "gguf"),
                "quantization": node.options.get("quantization", "q4_k_m"),
                "ctx_len": node.options.get("ctx_len", 4096),
                "weights_path": primary_weights,
                "directory": str(pkg_dir.relative_to(project_dir)).replace("\\", "/"),
            }

        models_file.parent.mkdir(parents=True, exist_ok=True)
        models_file.write_text(json.dumps({"models": models}, indent=2) + "\n", encoding="utf-8")
