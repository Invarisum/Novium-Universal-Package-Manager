"""Rust Crate Handler: Integrates Cargo workspaces and crates (Virtualization engine, AI compiler)."""

from __future__ import annotations

import json
import shutil
from pathlib import Path
from typing import Any

from ..cache import PackageCache
from ..resolver import ResolvedNode
from ..security import safe_join
from .base import PackageHandler


class CrateHandler(PackageHandler):
    """Handles Rust crates and Cargo dependency overrides."""

    @property
    def kind(self) -> str:
        return "crate"

    def install(self, node: ResolvedNode, project_dir: Path, cache: PackageCache) -> Path:
        store_dir = safe_join(project_dir, ".novium", "crates", node.name, str(node.version))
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
        """Generate cargo path patch / vendor suggestions if Cargo.toml is present."""
        cargo_toml = project_dir / "Cargo.toml"
        if not cargo_toml.is_file():
            return

        crates_root = project_dir / ".novium" / "crates"
        patches: list[str] = ["[patch.crates-io]"]
        for node in all_installed:
            if node.kind != self.kind:
                continue
            crate_dir = crates_root / node.name / str(node.version)
            rel_path = str(crate_dir.relative_to(project_dir)).replace("\\", "/")
            patches.append(f'{node.name} = {{ path = "{rel_path}" }}')

        if len(patches) > 1:
            patch_file = project_dir / ".novium" / "Cargo.patch.toml"
            patch_file.parent.mkdir(parents=True, exist_ok=True)
            patch_file.write_text("\n".join(patches) + "\n", encoding="utf-8")
