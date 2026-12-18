"""C ABI Python binding bridge implementing the novium_pkg_* API."""

from __future__ import annotations

import ctypes
import json
from pathlib import Path
from typing import Any

from ..cache import PackageCache
from ..registry import PackageRegistry
from . import abi_codes as _generated

# Status codes and exported functions are generated from novium_pkg_abi.h
# (single source of truth, see scripts/gen_c_abi.py). They are re-declared
# here as explicit module attributes so the FFI contract is verifiable in
# this file itself (novium_pkg_abi.h <-> c_abi.py drift checks read these).
NOVIUM_PKG_OK = _generated.NOVIUM_PKG_OK
NOVIUM_PKG_ERR_GENERIC = _generated.NOVIUM_PKG_ERR_GENERIC
NOVIUM_PKG_ERR_NOT_FOUND = _generated.NOVIUM_PKG_ERR_NOT_FOUND
NOVIUM_PKG_ERR_CONFLICT = _generated.NOVIUM_PKG_ERR_CONFLICT
NOVIUM_PKG_ERR_CHECKSUM = _generated.NOVIUM_PKG_ERR_CHECKSUM
NOVIUM_PKG_ERR_SECURITY = _generated.NOVIUM_PKG_ERR_SECURITY
NOVIUM_PKG_ERR_INVALID_ARG = _generated.NOVIUM_PKG_ERR_INVALID_ARG
ABI_FUNCTIONS = _generated.ABI_FUNCTIONS
__all__ = [
    "ABI_FUNCTIONS",
    "NOVIUM_PKG_ERR_CHECKSUM",
    "NOVIUM_PKG_ERR_CONFLICT",
    "NOVIUM_PKG_ERR_GENERIC",
    "NOVIUM_PKG_ERR_INVALID_ARG",
    "NOVIUM_PKG_ERR_NOT_FOUND",
    "NOVIUM_PKG_ERR_SECURITY",
    "NOVIUM_PKG_OK",
]


def pkg_install(name: str, version_req: str | None = None, project_dir: str | Path | None = None) -> int:
    """Install a package and resolve dependencies."""
    try:
        from ..cli import execute_install
        p_dir = Path(project_dir or Path.cwd()).resolve()
        spec = f"{name}@{version_req}" if version_req and version_req != "*" else name
        rc = execute_install(p_dir, package_spec=spec)
        return NOVIUM_PKG_OK if rc == 0 else NOVIUM_PKG_ERR_GENERIC
    except Exception:
        return NOVIUM_PKG_ERR_GENERIC


def pkg_list() -> str:
    """List installed/cached packages as a JSON string."""
    cache = PackageCache()
    pkgs = cache.list_packages()
    data = [
        {
            "name": p.name,
            "version": str(p.version),
            "kind": p.kind,
            "path": str(p.path).replace("\\", "/"),
            "checksum": p.checksum,
        }
        for p in pkgs
    ]
    return json.dumps(data)


def pkg_search(query: str) -> str:
    """Search packages in local cache/registry matching query keyword."""
    cache = PackageCache()
    pkgs = cache.list_packages()
    q = query.lower()
    hits = [
        {
            "name": p.name,
            "version": str(p.version),
            "kind": p.kind,
            "description": p.metadata.get("description", ""),
        }
        for p in pkgs
        if q in p.name.lower() or q in p.metadata.get("description", "").lower()
    ]
    return json.dumps(hits)


def pkg_info(name: str) -> str:
    """Retrieve detailed metadata for a package."""
    cache = PackageCache()
    pkgs = cache.list_packages()
    matches = [p for p in pkgs if p.name == name]
    if not matches:
        return ""
    latest = sorted(matches, key=lambda x: x.version, reverse=True)[0]
    return json.dumps(latest.metadata)


def pkg_publish(
    project_dir: str | Path | None = None,
    version: str | None = None,
    registry_dir: str | Path | None = None,
) -> int:
    """Pack and publish a package to a local registry or cache."""
    try:
        p_dir = Path(project_dir or Path.cwd()).resolve()
        reg_path = Path(registry_dir).resolve() if registry_dir else PackageCache.default_cache_root() / "local-registry"
        PackageRegistry.publish_local(p_dir, reg_path, version_override=version)
        return NOVIUM_PKG_OK
    except Exception:
        return NOVIUM_PKG_ERR_GENERIC


# ---------------------------------------------------------------------------
# Direct C ABI Buffer Implementations (matching novium_pkg_abi.h signatures)
# ---------------------------------------------------------------------------

def _copy_to_c_buffer(text: str, out_json: Any, cap: int) -> int:
    """Write null-terminated UTF-8 string into C buffer."""
    if out_json is None or cap <= 0:
        return NOVIUM_PKG_ERR_INVALID_ARG
    encoded = text.encode("utf-8")
    if len(encoded) >= cap:
        return NOVIUM_PKG_ERR_INVALID_ARG

    if isinstance(out_json, int):
        # Raw integer pointer address
        ctypes.memmove(out_json, encoded, len(encoded))
        ctypes.memset(out_json + len(encoded), 0, 1)
    elif hasattr(out_json, "value"):  # ctypes.create_string_buffer
        out_json.value = encoded
    else:
        ctypes.memmove(out_json, encoded, len(encoded))
        if hasattr(out_json, "raw"):
            out_json.raw[len(encoded)] = 0
    return NOVIUM_PKG_OK


def _decode_c_string(ptr: Any) -> str:
    """Convert C char* pointer or python string to str."""
    if ptr is None:
        return ""
    if isinstance(ptr, bytes):
        return ptr.decode("utf-8", errors="replace")
    if isinstance(ptr, str):
        return ptr
    if hasattr(ptr, "value"):
        v = ptr.value
        return v.decode("utf-8", errors="replace") if isinstance(v, bytes) else str(v)
    return str(ptr)


def novium_pkg_install(name_ptr: Any, version_req_ptr: Any, project_dir_ptr: Any) -> int:
    name = _decode_c_string(name_ptr)
    if not name:
        return NOVIUM_PKG_ERR_INVALID_ARG
    ver = _decode_c_string(version_req_ptr) or "*"
    proj = _decode_c_string(project_dir_ptr) or "."
    return pkg_install(name, ver, proj)


def novium_pkg_list(out_json: Any, cap: int) -> int:
    data = pkg_list()
    return _copy_to_c_buffer(data, out_json, cap)


def novium_pkg_search(query_ptr: Any, out_json: Any, cap: int) -> int:
    query = _decode_c_string(query_ptr)
    data = pkg_search(query)
    return _copy_to_c_buffer(data, out_json, cap)


def novium_pkg_info(name_ptr: Any, out_json: Any, cap: int) -> int:
    name = _decode_c_string(name_ptr)
    if not name:
        return NOVIUM_PKG_ERR_INVALID_ARG
    data = pkg_info(name)
    if not data:
        return NOVIUM_PKG_ERR_NOT_FOUND
    return _copy_to_c_buffer(data, out_json, cap)


def novium_pkg_publish(project_dir_ptr: Any, version_ptr: Any) -> int:
    proj = _decode_c_string(project_dir_ptr) or "."
    ver = _decode_c_string(version_ptr) or None
    return pkg_publish(proj, ver)


def pkg_verify(project_dir: str | Path | None = None) -> int:
    """Verify lockfile coherence + installed packages (for the C ABI)."""
    from ..lockfile import Lockfile

    p_dir = Path(project_dir or Path.cwd()).resolve()
    lock = Lockfile.load(p_dir)
    if lock is None:
        return NOVIUM_PKG_ERR_NOT_FOUND
    if lock.verify_checksums():
        return NOVIUM_PKG_ERR_CHECKSUM
    return NOVIUM_PKG_OK


def novium_pkg_verify(project_dir_ptr: Any) -> int:
    proj = _decode_c_string(project_dir_ptr) or "."
    return pkg_verify(proj)
