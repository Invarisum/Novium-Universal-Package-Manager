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
    __version__ = "1.0.0"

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

from .cache import PackageCache
from .lockfile import LockEntry, Lockfile
from .manifest import DependencySpec, NoviumManifest
from .registry import PackageRegistry
from .resolver import DependencyResolver
from .workspace import WorkspaceManager
