"""Novium Emulator Hardware Profile Handler: Manages AI-ISA targets, ASIC/GPU configs, and ROMs."""

from __future__ import annotations

import json
import shutil
from pathlib import Path
from typing import Any

from ..cache import PackageCache
from ..resolver import ResolvedNode
from ..security import safe_join
from .base import PackageHandler


class HardwareHandler(PackageHandler):
    """Handles Novium Emulator hardware profiles, ASIC models, and CoreMark binaries."""

    @property
    def kind(self) -> str:
        return "hardware"

    def install(self, node: ResolvedNode, project_dir: Path, cache: PackageCache) -> Path:
        store_dir = safe_join(project_dir, ".novium", "hardware", node.name, str(node.version))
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
            "target": node.options.get("target", "aism_core"),
            "clock_mhz": node.options.get("clock_mhz", 1000),
            "checksum": node.checksum,
            "options": node.options,
        }
        (store_dir / ".novium-package.json").write_text(json.dumps(meta, indent=2), encoding="utf-8")
        return store_dir

    def post_install(self, project_dir: Path, all_installed: list[ResolvedNode]) -> None:
        """Write .novium/hardware_targets.json for the emulator backend."""
        hw_file = project_dir / ".novium" / "hardware_targets.json"
        targets: dict[str, Any] = {}

        hw_root = project_dir / ".novium" / "hardware"

        for node in all_installed:
            if node.kind != self.kind:
                continue

            pkg_dir = hw_root / node.name / str(node.version)
            targets[node.name] = {
                "version": str(node.version),
                "target": node.options.get("target", "aism_core"),
                "clock_mhz": node.options.get("clock_mhz", 1000),
                "directory": str(pkg_dir.relative_to(project_dir)).replace("\\", "/"),
            }

        hw_file.parent.mkdir(parents=True, exist_ok=True)
        hw_file.write_text(json.dumps({"targets": targets}, indent=2) + "\n", encoding="utf-8")
