"""Security guard rails for NUPM: policy, paths, permissions, redaction, audit.

These helpers are deliberately small and dependency-free so they can be used
from every layer (install, cache, CLI, installers) without circular imports.

* :func:`load_policy` centralizes the fail-closed switches.
* :func:`safe_resolve` rejects traversal, absolute paths and symlink escapes.
* :func:`harden_permissions` tightens POSIX permissions (best effort on Windows).
* :func:`redact` strips credentials from anything about to be printed/logged.
* :func:`audit` appends a tamper-evident, hash-chained audit record.
"""
from __future__ import annotations

import hashlib
import hmac
import json
import os
import re
import time
from dataclasses import dataclass
from pathlib import Path
from typing import Any

AUDIT_NAME = "audit.log"
GENESIS = "0" * 64

#: Patterns for credentials that must never appear in output or logs.
_SECRET_PATTERNS: tuple[re.Pattern[str], ...] = (
    re.compile(r"(?i)(\b(?:token|password|passwd|secret|api[_-]?key|"
               r"authorization|client[_-]?secret)\b\s*[:=]\s*)"
               r"(['\"]?)([^\s'\"&,;]+)"),
    re.compile(r"(?i)\b(bearer|basic)\s+([A-Za-z0-9._~+/=-]{6,})"),
    re.compile(r"(?i)(https?://)([^/@\s:]+):([^@\s]+)@"),
)


class SecurityError(RuntimeError):
    """Raised when a security guard rejects an operation."""


@dataclass(frozen=True)
class SecurityPolicy:
    require_checksums: bool = False
    require_signatures: bool = False
    offline_only: bool = False
    max_archive_bytes: int = 8 << 30
    audit_enabled: bool = True


def _env_flag(name: str, default: bool) -> bool:
    raw = os.environ.get(name, "").strip().lower()
    if raw in ("1", "true", "yes", "on"):
        return True
    if raw in ("0", "false", "no", "off"):
        return False
    return default


def load_policy(config: dict[str, Any] | None = None) -> SecurityPolicy:
    """Build the active security policy from config + environment overrides."""
    cfg = config or {}
    security_value = cfg.get("security")
    security: dict[str, Any] = dict(security_value) if isinstance(security_value, dict) else {}
    max_raw = os.environ.get("NOVIUM_MAX_DOWNLOAD_BYTES", "").strip()
    try:
        max_bytes = int(max_raw) if max_raw else (
            int(security.get("max_archive_bytes", 8 << 30)))
    except (TypeError, ValueError):
        max_bytes = 8 << 30
    return SecurityPolicy(
        require_checksums=_env_flag("NOVIUM_SEC_REQUIRE_CHECKSUMS",
                                    bool(security.get("require_checksums", False))),
        require_signatures=_env_flag(
            "NOVIUM_SEC_REQUIRE_SIGNATURES",
            _env_flag("NOVIUM_REQUIRE_SIGNATURE",
                      bool(security.get("require_signatures", False)))),
        offline_only=_env_flag("NOVIUM_OFFLINE",
                               bool(security.get("offline_only", False))),
        max_archive_bytes=max_bytes,
        audit_enabled=not _env_flag("NOVIUM_SEC_NO_AUDIT", False),
    )


def redact(text: Any) -> str:
    """Mask tokens, passwords and credentials embedded in URLs."""
    value = str(text)
    # Mask "Bearer <token>" first: otherwise the key/value pattern consumes
    # "Authorization: Bearer" as the pair and leaves the token in the clear.
    value = _SECRET_PATTERNS[1].sub(
        lambda m: f"{m.group(1)} <redacted>", value)
    value = _SECRET_PATTERNS[0].sub(
        lambda m: f"{m.group(1)}{m.group(2)}<redacted>", value)
    value = _SECRET_PATTERNS[2].sub(
        lambda m: f"{m.group(1)}<redacted>@", value)
    return value


def safe_resolve(base: Path | str, candidate: Path | str) -> Path:
    """Resolve ``candidate`` under ``base``, rejecting traversal and symlinks."""
    root = Path(base).resolve()
    raw = str(candidate)
    if not raw or raw.startswith(("/", "\\")):
        raise SecurityError(f"absolute path not allowed: {candidate!r}")
    if len(raw) > 1 and raw[1] == ":" and raw[0].isalpha():
        raise SecurityError(f"drive-qualified path not allowed: {candidate!r}")
    target = (root / raw).resolve()
    try:
        target.relative_to(root)
    except ValueError:
        raise SecurityError(f"path escapes base directory: {candidate!r}") from None
    current = target
    while current != root:
        if current.is_symlink():
            raise SecurityError(f"symlink component in path: {current}")
        if current.parent == current:
            break
        current = current.parent
    return target


def harden_permissions(path: Path | str) -> None:
    """Tighten POSIX permissions on a path; no-op where not meaningful."""
    if os.name == "nt":
        return
    target = Path(path)
    try:
        if target.is_dir():
            os.chmod(target, 0o700)
        elif target.exists():
            os.chmod(target, 0o600)
    except OSError:
        pass


def audit_path() -> Path:
    root = os.environ.get("NOVIUM_HOME", "").strip()
    base = Path(root).expanduser() if root else Path.home() / ".novium"
    return base / AUDIT_NAME


def _canonical(entry: dict[str, Any]) -> str:
    return json.dumps(entry, sort_keys=True, separators=(",", ":"))


def _hash_entry(entry: dict[str, Any]) -> str:
    body = dict(entry)
    body.pop("hash", None)
    return hashlib.sha256(_canonical(body).encode("utf-8")).hexdigest()


def audit(event: str, **fields: Any) -> dict[str, Any]:
    """Append a hash-chained, redacted audit record; returns the record."""
    if not load_policy().audit_enabled:
        return {}
    path = audit_path()
    path.parent.mkdir(parents=True, exist_ok=True)
    from .locking import FileLock

    with FileLock(path.parent / (AUDIT_NAME + ".lock")):
        previous = GENESIS
        if path.is_file():
            try:
                last = [ln for ln in path.read_text(encoding="utf-8").splitlines() if ln.strip()]
                if last:
                    previous = str(json.loads(last[-1]).get("hash", GENESIS))
            except Exception:
                previous = GENESIS
        entry: dict[str, Any] = {
            "ts": time.time(),
            "event": redact(event),
            "data": {key: redact(value) for key, value in fields.items()},
            "prev": previous,
        }
        entry["hash"] = _hash_entry(entry)
        with path.open("a", encoding="utf-8") as handle:
            handle.write(_canonical(entry) + "\n")
        harden_permissions(path)
    return entry


def verify_audit(path: Path | str | None = None) -> tuple[bool, str]:
    """Verify the hash chain; returns ``(ok, detail)``."""
    target = Path(path) if path else audit_path()
    if not target.is_file():
        return True, "no audit log"
    previous = GENESIS
    try:
        for index, line in enumerate(
                ln for ln in target.read_text(encoding="utf-8").splitlines() if ln.strip()):
            entry = json.loads(line)
            if entry.get("prev") != previous:
                return False, f"broken prev link at record {index}"
            expected = _hash_entry(entry)
            if not hmac.compare_digest(str(entry.get("hash", "")), expected):
                return False, f"hash mismatch at record {index}"
            previous = str(entry["hash"])
    except Exception as exc:
        return False, f"unreadable audit log: {redact(exc)}"
    return True, "ok"


def enforce_checksum(data: bytes, expected: str, *, required: bool = False) -> None:
    """Constant-time checksum enforcement with a fail-closed policy switch."""
    if not expected:
        if required or load_policy().require_checksums:
            raise SecurityError("checksum missing but required by security policy")
        return
    actual = hashlib.sha256(data).hexdigest()
    if not hmac.compare_digest(actual.lower(), str(expected).strip().lower()):
        raise SecurityError(
            f"checksum verification failed: expected {expected}, got {actual}")


__all__ = ["AUDIT_NAME", "SecurityError", "SecurityPolicy", "audit",
           "audit_path", "enforce_checksum", "harden_permissions",
           "load_policy", "redact", "safe_resolve", "verify_audit"]
