"""NoviumMind Agent Skill Handler: Manages agent tools, MCP server plugins, and Hermes modules."""

from __future__ import annotations

import json
import shutil
import subprocess
import sys
from pathlib import Path
from typing import Any

from ..cache import PackageCache
from ..resolver import ResolvedNode
from ..security import safe_join
from .base import PackageHandler, copy_tree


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
            copy_tree(cached.path, store_dir, dirs_exist_ok=True)
        elif node.source:
            src_path = Path(node.source).resolve()
            if src_path.exists():
                if src_path.is_dir():
                    copy_tree(src_path, store_dir, dirs_exist_ok=True)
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

    def _activate_installed_skill(self, node: ResolvedNode, project_dir: Path,
                                  pkg_dir: Path) -> None:
        """Run the skill package's declared NUPM activation step, if any.

        A skill package can declare ``ecosystem.nupm.install`` in its
        ``novium.json`` as an argv array with a ``{project}`` placeholder
        (e.g. ``["node", "bin/install.mjs", "--target", "{project}"]``).
        Activation runs the package's own installer against the consuming
        project so agent mirrors/memory land where the agent reads them.
        Failures degrade to a warning: the package itself is already installed.
        """
        manifest = pkg_dir / "novium.json"
        if not manifest.is_file():
            return
        try:
            data = json.loads(manifest.read_text(encoding="utf-8-sig"))
        except (OSError, json.JSONDecodeError):
            return
        spec = ((data.get("ecosystem") or {}).get("nupm") or {}).get("install")
        if isinstance(spec, str):
            spec = spec.split()
        if not isinstance(spec, list) or not spec:
            return
        argv = [str(part).replace("{project}", str(project_dir)) for part in spec]
        if shutil.which(argv[0]) is None:
            print(f"warning: skill '{node.name}' installed but '{argv[0]}' is not on "
                  f"PATH; activate it manually in {project_dir}", file=sys.stderr)
            return
        try:
            res = subprocess.run(argv, cwd=str(pkg_dir), capture_output=True,
                                 text=True, timeout=180)
        except (OSError, subprocess.SubprocessError) as exc:
            print(f"warning: skill '{node.name}' activation failed: {exc}", file=sys.stderr)
            return
        if res.returncode != 0:
            lines = (res.stderr or res.stdout or "").strip().splitlines()
            detail = lines[-1] if lines else f"exit {res.returncode}"
            print(f"warning: skill '{node.name}' activation failed: {detail}",
                  file=sys.stderr)
            return
        print(f"skill '{node.name}' activated in {project_dir}")

    def post_install(self, project_dir: Path, all_installed: list[ResolvedNode]) -> None:
        """Write .novium/mcp_registry.json and activate installed agent skills."""
        mcp_file = project_dir / ".novium" / "mcp_registry.json"
        servers: dict[str, Any] = {}

        skills_root = project_dir / ".novium" / "skills"

        for node in all_installed:
            if node.kind != self.kind:
                continue

            pkg_dir = skills_root / node.name / str(node.version)
            self._activate_installed_skill(node, project_dir, pkg_dir)
            if str(node.options.get("protocol", "mcp")).lower() != "mcp":
                continue  # not an MCP server (e.g. an Agent Skills folder package)
            entry = node.options.get("entry", "tools/main.py")
            servers[node.name] = {
                "version": str(node.version),
                "protocol": node.options.get("protocol", "mcp"),
                "entry_path": str((pkg_dir / entry).relative_to(project_dir)).replace("\\", "/"),
                "env": node.options.get("env", {}),
            }

        mcp_file.parent.mkdir(parents=True, exist_ok=True)
        mcp_file.write_text(json.dumps({"mcpServers": servers}, indent=2) + "\n", encoding="utf-8")
