"""RAG Dataset Handler: Manages datasets, vector embeddings, and retrieval corpora for Novium RAG compiler."""

from __future__ import annotations

import json
import shutil
from pathlib import Path
from typing import Any

from ..cache import PackageCache
from ..resolver import ResolvedNode
from ..security import safe_join
from .base import PackageHandler


class DatasetHandler(PackageHandler):
    """Handles datasets, vector store indices, and embedding caches."""

    @property
    def kind(self) -> str:
        return "dataset"

    def install(self, node: ResolvedNode, project_dir: Path, cache: PackageCache) -> Path:
        store_dir = safe_join(project_dir, ".novium", "datasets", node.name, str(node.version))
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
            "chunks": node.options.get("chunks", 0),
            "dim": node.options.get("dim", 768),
            "metric": node.options.get("metric", "cosine"),
            "checksum": node.checksum,
            "options": node.options,
        }
        (store_dir / ".novium-package.json").write_text(json.dumps(meta, indent=2), encoding="utf-8")
        return store_dir

    def post_install(self, project_dir: Path, all_installed: list[ResolvedNode]) -> None:
        """Write .novium/datasets.json index for the RAG engine and ingester."""
        datasets_file = project_dir / ".novium" / "datasets.json"
        datasets: dict[str, Any] = {}

        datasets_root = project_dir / ".novium" / "datasets"

        for node in all_installed:
            if node.kind != self.kind:
                continue

            pkg_dir = datasets_root / node.name / str(node.version)
            datasets[node.name] = {
                "version": str(node.version),
                "chunks": node.options.get("chunks", 0),
                "dim": node.options.get("dim", 768),
                "metric": node.options.get("metric", "cosine"),
                "directory": str(pkg_dir.relative_to(project_dir)).replace("\\", "/"),
            }

        datasets_file.parent.mkdir(parents=True, exist_ok=True)
        datasets_file.write_text(json.dumps({"datasets": datasets}, indent=2) + "\n", encoding="utf-8")
