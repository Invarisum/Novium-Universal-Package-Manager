"""Novium Universal Package Manager (NUPM).

A unified, multi-domain package manager engineered for the entire Novium software stack:
- Novium Programming Language (.nvm, .nvi, .nvw)
- Native C/C++ ABI libraries & headers (Runtime, Emulator, AI Compiler)
- AI Model checkpoints & weights (GGUF, Safetensors, ONNX, Llama.cpp)
- RAG datasets & vector store indexes (Embeddings, FAISS/HNSW, Tokenizers)
- Rust Crates & Virtualization engine modules
- Python wheels & Agent tooling
- NoviumMind Agent skills & MCP plugins
- Novium Emulator hardware profiles & AI-ISA images
"""

from importlib.metadata import PackageNotFoundError
from importlib.metadata import version as _pkg_version

try:
    # Single source of truth: the installed distribution metadata (pyproject).
    __version__: str = _pkg_version("novium-upm")
except PackageNotFoundError:  # running from an unpackaged source checkout
    __version__ = "1.3.0"

__author__ = "Novium Core Engineering"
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
