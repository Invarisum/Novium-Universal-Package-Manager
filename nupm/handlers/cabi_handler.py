"""C/C++ ABI Handler: Manages headers, shared libraries (.dll/.so), and generates .novium-cdeps.json."""

from __future__ import annotations

import json
import os
import shutil
from pathlib import Path
from typing import Any

from ..cache import PackageCache
from ..resolver import ResolvedNode
from ..security import safe_join
from .base import PackageHandler


class CAbiHandler(PackageHandler):
    """Handles native C ABI libraries (headers, DLLs, static archives) and emits compiler link maps."""

    @property
    def kind(self) -> str:
        return "cabi"

    def install(self, node: ResolvedNode, project_dir: Path, cache: PackageCache) -> Path:
        store_dir = safe_join(project_dir, ".novium", "packages", node.name, str(node.version))
        store_dir.mkdir(parents=True, exist_ok=True)

        # Check if already present in global cache
        cached = cache.get(node.name, node.version, self.kind)
        if cached:
            # Copy to local project store
            shutil.copytree(cached.path, store_dir, dirs_exist_ok=True)
        elif node.source:
            # If source is a local path on disk:
            src_path = Path(node.source).resolve()
            if src_path.exists():
                if src_path.is_dir():
                    shutil.copytree(src_path, store_dir, dirs_exist_ok=True)
                elif src_path.is_file():
                    target = store_dir / src_path.name
                    shutil.copy2(src_path, target)

        # Ensure .novium-package.json metadata is in place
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
        """Write .novium-cdeps.json at project root for the Novium compiler and linker."""
        cdeps_path = project_dir / ".novium-cdeps.json"
        include_dirs: list[str] = []
        library_dirs: list[str] = []
        libraries: list[str] = []
        c_flags: list[str] = []
        symbols: list[str] = []

        packages_root = project_dir / ".novium" / "packages"

        for node in all_installed:
            if node.kind != self.kind and "c_dependencies" not in node.options:
                continue

            pkg_dir = packages_root / node.name / str(node.version)
            opts = node.options

            # 1. Include directory
            inc = opts.get("include", "include")
            inc_path = pkg_dir / inc
            if inc_path.is_dir():
                include_dirs.append(str(inc_path.resolve()))
            elif (pkg_dir / "include").is_dir():
                include_dirs.append(str((pkg_dir / "include").resolve()))
            else:
                include_dirs.append(str(pkg_dir.resolve()))

            # 2. Library directory and libraries
            lib_entry = opts.get("library", "")
            if lib_entry:
                candidate_lib = pkg_dir / lib_entry
                if candidate_lib.exists():
                    library_dirs.append(str(candidate_lib.parent.resolve()))
                clean_name = candidate_lib.stem
                if clean_name not in libraries:
                    libraries.append(clean_name)
            else:
                # Search for built libraries inside package directory
                for ext in [".dll", ".so", ".a", ".lib"]:
                    for lib_file in pkg_dir.glob(f"**/*{ext}"):
                        library_dirs.append(str(lib_file.parent.resolve()))
                        clean_name = lib_file.stem
                        if clean_name.startswith("lib"):
                            clean_name = clean_name[3:]
                        if clean_name not in libraries:
                            libraries.append(clean_name)

            # 3. Exported C symbols
            if "symbols" in opts:
                for sym in opts["symbols"]:
                    if sym not in symbols:
                        symbols.append(sym)

        # De-duplicate while preserving order
        include_dirs = list(dict.fromkeys(include_dirs))
        library_dirs = list(dict.fromkeys(library_dirs))
        libraries = list(dict.fromkeys(libraries))

        cdeps_data = {
            "schema_version": "1.0",
            "managed_by": "novium-upm",
            "include_dirs": include_dirs,
            "library_dirs": library_dirs,
            "libraries": libraries,
            "c_flags": c_flags,
            "required_symbols": symbols,
        }

        cdeps_path.parent.mkdir(parents=True, exist_ok=True)
        cdeps_path.write_text(json.dumps(cdeps_data, indent=2) + "\n", encoding="utf-8")
