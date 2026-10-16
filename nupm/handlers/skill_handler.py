"""NoviumMind Agent Skill Handler: Manages agent tools, MCP server plugins, and Hermes modules."""

from __future__ import annotations

import json
import shutil
from pathlib import Path
from typing import Any

from ..cache import PackageCache
from ..resolver import ResolvedNode
from ..security import safe_join
from .base import PackageHandler


class SkillHandler(PackageHandler):
    """Handles NoviumMind agent skills, tool modules, and MCP plugins."""

    @property
    def kind(self) -> str:
        return "skill"

    def install(self, node: ResolvedNode, project_dir: Path, cache: PackageCache) -> Path:
        store_dir = safe_join(project_dir, ".novium", "skills", node.name, str(node.version))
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
            "protocol": node.options.get("protocol", "mcp"),
            "entry": node.options.get("entry", "tools/main.py"),
            "checksum": node.checksum,
            "options": node.options,
        }
        (store_dir / ".novium-package.json").write_text(json.dumps(meta, indent=2), encoding="utf-8")
        return store_dir

    def post_install(self, project_dir: Path, all_installed: list[ResolvedNode]) -> None:
        """Write .novium/mcp_registry.json for NoviumMind agent dispatch."""
        mcp_file = project_dir / ".novium" / "mcp_registry.json"
        servers: dict[str, Any] = {}

        skills_root = project_dir / ".novium" / "skills"

        for node in all_installed:
            if node.kind != self.kind:
                continue

            pkg_dir = skills_root / node.name / str(node.version)
            entry = node.options.get("entry", "tools/main.py")
            servers[node.name] = {
                "version": str(node.version),
                "protocol": node.options.get("protocol", "mcp"),
                "entry_path": str((pkg_dir / entry).relative_to(project_dir)).replace("\\", "/"),
                "env": node.options.get("env", {}),
            }

        mcp_file.parent.mkdir(parents=True, exist_ok=True)
        mcp_file.write_text(json.dumps({"mcpServers": servers}, indent=2) + "\n", encoding="utf-8")
