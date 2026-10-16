"""Novium Language Handler: Handles .nvm bytecode/source, .nvi interpreter, and .nvw web modules."""

from __future__ import annotations

import json
import shutil
from pathlib import Path
from typing import Any

from ..cache import PackageCache
from ..resolver import ResolvedNode
from ..security import safe_join
from .base import PackageHandler


class LangHandler(PackageHandler):
    """Handles Novium language packages (.nvm, .nvi, .nvw) and updates the module registry."""

    @property
    def kind(self) -> str:
        return "lang"

    def install(self, node: ResolvedNode, project_dir: Path, cache: PackageCache) -> Path:
        store_dir = safe_join(project_dir, ".novium", "packages", node.name, str(node.version))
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
            "checksum": node.checksum,
            "options": node.options,
        }
        (store_dir / ".novium-package.json").write_text(json.dumps(meta, indent=2), encoding="utf-8")
        return store_dir

    def post_install(self, project_dir: Path, all_installed: list[ResolvedNode]) -> None:
        """Generate .novium/modules.json for the Novium runtime module loader."""
        modules_file = project_dir / ".novium" / "modules.json"
        modules: dict[str, Any] = {}

        packages_root = project_dir / ".novium" / "packages"

        for node in all_installed:
            if node.kind != self.kind:
                continue

            pkg_dir = packages_root / node.name / str(node.version)
            # Discover .nvm, .nvi, .nvw entry points
            entry_points: list[str] = []
            for ext in [".nvm", ".nvi", ".nvw"]:
                for f in pkg_dir.glob(f"*{ext}"):
                    entry_points.append(str(f.relative_to(project_dir)).replace("\\", "/"))

            modules[node.name] = {
                "version": str(node.version),
                "path": str(pkg_dir.relative_to(project_dir)).replace("\\", "/"),
                "entries": entry_points,
                "dependencies": node.dependencies,
            }

        modules_file.parent.mkdir(parents=True, exist_ok=True)
        modules_file.write_text(json.dumps({"modules": modules}, indent=2) + "\n", encoding="utf-8")
