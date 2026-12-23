"""Novium Universal Package Manager (NUPM).

A unified, multi-domain package manager engineered for the entire Novium software stack:
- Novium Programming Language (.nom, .nom, .nom)
- Native C/C++ ABI libraries & headers (Runtime, Emulator, AI Compiler)
- AI Model checkpoints & weights (GGUF, Safetensors, ONNX, Llama.cpp)
- RAG datasets & vector store indexes (Embeddings, FAISS/HNSW, Tokenizers)
- Rust Crates & Virtualization engine modules
- Python wheels & Agent tooling
- NoviumMind Agent skills & MCP plugins
- Novium Emulator hardware profiles & AI-ISA images
"""

import os
import re

_FALLBACK_VERSION = "1.4-l2"


def _normalize_version(value: str) -> str:
    """Map the PEP 440 local transport form (``1.4+l2``) to display form (``1.4-l2``)."""
    return re.sub(r"\+l(\d+)$", r"-l\1", value)


def _source_version() -> str:
    """Read the version from a source checkout without importing metadata.

    ``importlib.metadata`` costs ~70 ms and drags in editable-install finders;
    for source checkouts the adjacent pyproject.toml is the same source of
    truth and can be read in well under a millisecond.
    """
    root = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
    # Frozen (PyInstaller) builds collect the package at the bundle root
    # while pyproject.toml ships under payload/ — check both locations so
    # the reported version tracks the shipped pyproject, not whatever
    # stale dist metadata the build environment happened to have.
    for candidate in (os.path.join(root, "pyproject.toml"),
                      os.path.join(root, "payload", "pyproject.toml")):
        try:
            with open(candidate, encoding="utf-8") as handle:
                for line in handle:
                    line = line.strip()
                    if line.startswith("version") and "=" in line:
                        value = line.split("=", 1)[1].strip().strip("\"'")
                        if value:
                            # PEP 440 requires a local version (``1.4+l2``) for
                            # the latest channel; the CLI displays ``1.4-l2``.
                            return _normalize_version(value)
        except (OSError, UnicodeError):
            continue
    return ""


_local = _source_version()
if _local:
    __version__: str = _local
else:  # installed wheel: distribution metadata is authoritative
    try:
        from importlib.metadata import PackageNotFoundError
        from importlib.metadata import version as _pkg_version

        __version__ = _normalize_version(_pkg_version("novium-upm"))
    except PackageNotFoundError:
        __version__ = _FALLBACK_VERSION

__author__ = "Invarisum-Novium systems division"
__all__ = [
    "DependencyResolver",
    "DependencySpec",
    "LockEntry",
    "Lockfile",
    "NoviumManifest",
    "PackageCache",
    "PackageError",
    "PackageRegistry",
    "WorkspaceManager",
    "__version__",
]

class PackageError(Exception):
    """Base error for all Novium Universal Package Manager operations."""
    pass

#: Heavy submodules are loaded on first attribute access, not at import time.
#: This keeps `nupm --version` fast (the CLI imports this package before any
# command module). Public names stay identical thanks to PEP 562.
_LAZY = {
    "PackageCache": (".cache", "PackageCache"),
    "LockEntry": (".lockfile", "LockEntry"),
    "Lockfile": (".lockfile", "Lockfile"),
    "DependencySpec": (".manifest", "DependencySpec"),
    "NoviumManifest": (".manifest", "NoviumManifest"),
    "PackageRegistry": (".registry", "PackageRegistry"),
    "DependencyResolver": (".resolver", "DependencyResolver"),
    "WorkspaceManager": (".workspace", "WorkspaceManager"),
}


def __getattr__(name: str):
    target = _LAZY.get(name)
    if target is None:
        raise AttributeError(f"module {__name__!r} has no attribute {name!r}")
    from importlib import import_module

    value = getattr(import_module(target[0], __name__), target[1])
    globals()[name] = value
    return value


def __dir__():
    return sorted(set(globals()) | set(_LAZY))
