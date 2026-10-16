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

__version__ = "1.1.0"
__author__ = "Novium Core Engineering"
__all__ = [
    "__version__",
    "PackageError",
    "NoviumManifest",
    "DependencySpec",
    "Lockfile",
    "LockEntry",
    "DependencyResolver",
    "PackageCache",
    "PackageRegistry",
    "WorkspaceManager",
]

class PackageError(Exception):
    """Base error for all Novium Universal Package Manager operations."""
    pass

from .manifest import NoviumManifest, DependencySpec
from .lockfile import Lockfile, LockEntry
from .resolver import DependencyResolver
from .cache import PackageCache
from .registry import PackageRegistry
from .workspace import WorkspaceManager
