"""Security utilities for NUPM: Path traversal guards, ZipSlip prevention, and cryptographic validation."""

from __future__ import annotations

import hashlib
import os
import tempfile
import zipfile
from pathlib import Path


class SecurityError(RuntimeError):
    """Raised when an operation violates security policies."""
    pass


#: Hard caps for archive extraction (zip-bomb defense).
MAX_ARCHIVE_FILES = 10000
MAX_ARCHIVE_TOTAL_BYTES = 1 << 30  # 1 GiB decompressed
MAX_ARCHIVE_FILE_BYTES = 256 << 20  # 256 MiB single member


def safe_join(base: Path, *parts: str | Path) -> Path:
    """Join path parts under a root base directory, strictly preventing path traversal outside base."""
    root = base.resolve()
    # Normalize parts to avoid raw backslash/slash exploits
    normalized_parts: list[str] = []
    for part in parts:
        s = str(part).replace("\\", "/")
        # Reject suspicious drive letter attempts on Windows
        if len(s) > 1 and s[1] == ":" and s[0].isalpha():
            raise SecurityError(f"Absolute path or drive letter not allowed in safe_join: {part}")
        if s.startswith("/"):
            s = s.lstrip("/")
        # Reject NUL bytes and `..` segments early with a clear message
        if "\x00" in s:
            raise SecurityError(f"NUL byte in path component: {part!r}")
        normalized_parts.append(s)

    candidate = root.joinpath(*normalized_parts).resolve()
    try:
        candidate.relative_to(root)
    except ValueError:
        raise SecurityError(f"Path traversal detected: {parts} escapes base {base}")

    return candidate


def safe_extract(archive_data: bytes, destination: Path,
                 max_files: int = MAX_ARCHIVE_FILES,
                 max_total_bytes: int = MAX_ARCHIVE_TOTAL_BYTES,
                 max_file_bytes: int = MAX_ARCHIVE_FILE_BYTES) -> list[Path]:
    """Extract a ZIP archive in memory safely, blocking ZipSlip and symlink attacks."""
    dest_root = destination.resolve()
    dest_root.mkdir(parents=True, exist_ok=True)
    extracted_files: list[Path] = []

    with tempfile.NamedTemporaryFile(suffix=".zip", delete=False) as tmp:
        tmp.write(archive_data)
        tmp_path = Path(tmp.name)

    try:
        with zipfile.ZipFile(tmp_path) as zf:
            members = zf.infolist()
            if len(members) > max_files:
                raise SecurityError(
                    f"Archive has {len(members)} members, over the {max_files} cap "
                    f"(possible zip bomb)")
            total = 0
            for member in members:
                # Disallow symlinks or special devices in archive
                mode = member.external_attr >> 16
                if mode & 0o120000 == 0o120000:
                    raise SecurityError(f"Symlinks in package archives are forbidden: {member.filename}")
                if member.file_size > max_file_bytes:
                    raise SecurityError(
                        f"Archive member {member.filename!r} is {member.file_size} bytes, "
                        f"over the {max_file_bytes} cap")
                total += member.file_size
                if total > max_total_bytes:
                    raise SecurityError(
                        f"Archive decompresses past {max_total_bytes} bytes "
                        f"(possible zip bomb)")

            for member in members:
                # Absolute names and drive letters never reach safe_join.
                raw = member.filename.replace("\\", "/")
                if not raw or raw.startswith("/") or (len(raw) > 1 and raw[1] == ":" and raw[0].isalpha()):
                    raise SecurityError(f"Absolute path in archive forbidden: {member.filename!r}")
                target = safe_join(dest_root, member.filename)

                if member.is_dir():
                    target.mkdir(parents=True, exist_ok=True)
                    continue

                target.parent.mkdir(parents=True, exist_ok=True)
                with zf.open(member) as source, open(target, "wb") as dest:
                    dest.write(source.read())
                extracted_files.append(target)
    except zipfile.BadZipFile as e:
        raise SecurityError(f"Invalid ZIP archive: {e}") from e
    finally:
        tmp_path.unlink(missing_ok=True)

    return extracted_files


def hash_bytes(data: bytes, algorithm: str = "sha256") -> str:
    """Compute cryptographic hash of a bytes buffer."""
    h = hashlib.new(algorithm)
    h.update(data)
    return h.hexdigest()


def hash_file(path: Path, algorithm: str = "sha256") -> str:
    """Compute cryptographic hash of a file on disk."""
    h = hashlib.new(algorithm)
    with open(path, "rb") as f:
        while chunk := f.read(65536):
            h.update(chunk)
    return h.hexdigest()


def verify_checksum(data: bytes, expected_checksum: str, algorithm: str = "sha256") -> bool:
    """Verify that bytes match expected hash."""
    actual = hash_bytes(data, algorithm).lower()
    expected = expected_checksum.strip().lower()
    if actual != expected:
        raise SecurityError(
            f"Checksum verification failed ({algorithm})!\n  Expected: {expected}\n  Actual:   {actual}"
        )
    return True
