"""Base package handler abstraction for all Novium ecosystem domains."""

from __future__ import annotations

from abc import ABC, abstractmethod
from pathlib import Path
from typing import Any

from ..cache import PackageCache
from ..resolver import ResolvedNode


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
