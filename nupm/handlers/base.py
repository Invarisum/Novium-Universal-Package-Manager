"""Base package handler abstraction for all Novium ecosystem domains."""

from __future__ import annotations

import fnmatch
import shutil
from abc import ABC, abstractmethod
from pathlib import Path

from ..cache import PackageCache
from ..resolver import ResolvedNode

#: Patterns excluded from any tree copied into a package store. VCS metadata,
#: build outputs and other machine-local noise never belongs in an installed
#: package (and .git objects are read-only, which breaks re-installs).
_IGNORE_PATTERNS = [
    ".git", ".eggs", ".venv", "venv", "node_modules", "__pycache__",
    "build", "_build", "dist", ".egg-info", "*.egg-info", ".pytest_cache",
    ".ruff_cache", ".mypy_cache", ".hypothesis", ".novig-deps",
    "target", ".deps", ".compat", ".cache", ".DS_Store",
]


def ignore_filter(patterns: list[str] | None = None):
    """Return a copytree ignore callable matching ``patterns``."""
    pats = patterns if patterns is not None else list(_IGNORE_PATTERNS)

    def _ignore(directory: str, names: list[str]) -> list[str]:
        ignored: list[str] = []
        for name in names:
            for pat in pats:
                if fnmatch.fnmatch(name, pat):
                    ignored.append(name)
                    break
        return ignored

    return _ignore


def copy_tree(src: Path, dst: Path, dirs_exist_ok: bool = False) -> None:
    """Copy ``src`` into ``dst``, dropping VCS/build-noise via ``ignore_filter``."""
    shutil.copytree(src, dst, ignore=ignore_filter(), dirs_exist_ok=dirs_exist_ok)


class PackageHandler(ABC):
    """Abstract handler for specialized domain installation and integration."""

    @property
    @abstractmethod
    def kind(self) -> str:
        """The package domain handled by this handler."""
        pass

    @abstractmethod
    def install(self, node: ResolvedNode, project_dir: Path, cache: PackageCache) -> Path:
        """Extract or copy the package into project store or cache and wire up environment."""
        pass

    @abstractmethod
    def post_install(self, project_dir: Path, all_installed: list[ResolvedNode]) -> None:
        """Post-installation hook (e.g. generating .novium-cdeps.json, updating configs)."""
        pass
