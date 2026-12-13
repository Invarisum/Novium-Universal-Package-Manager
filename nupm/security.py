"""Security utilities for NUPM: Path traversal guards, ZipSlip prevention, and cryptographic validation."""

from __future__ import annotations

import hashlib
import mmap
import tempfile
import zipfile
from pathlib import Path

try:
    from .signing import crypto_available, verify_bytes
except ImportError:
    # Loaded standalone (e.g. via importlib without package context); provide
    # minimal fallbacks so safe_join / safe_extract / verify_checksum still work.
    def crypto_available() -> bool:  # type: ignore[misc,no-redef]
        return False

    def verify_bytes(data: bytes, sig: bytes, pub: bytes) -> bool:  # type: ignore[misc,no-redef]
        return False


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
        raise SecurityError(f"Path traversal detected: {parts} escapes base {base}") from None

    return candidate


def safe_extract(archive_data: bytes, destination: Path,
                 max_files: int = MAX_ARCHIVE_FILES,
                 max_total_bytes: int = MAX_ARCHIVE_TOTAL_BYTES,
                 max_file_bytes: int = MAX_ARCHIVE_FILE_BYTES) -> list[Path]:
    """Extract a ZIP archive from bytes safely (in-memory). For large archives
    prefer :func:`safe_extract_file` which streams from disk without buffering."""
    with tempfile.NamedTemporaryFile(suffix=".zip", delete=False) as tmp:
        tmp.write(archive_data)
        tmp_path = Path(tmp.name)
    try:
        return safe_extract_file(tmp_path, destination,
                                 max_files=max_files,
                                 max_total_bytes=max_total_bytes,
                                 max_file_bytes=max_file_bytes)
    finally:
        tmp_path.unlink(missing_ok=True)


def safe_extract_file(archive_path: Path | str, destination: Path,
                     max_files: int = MAX_ARCHIVE_FILES,
                     max_total_bytes: int = MAX_ARCHIVE_TOTAL_BYTES,
                     max_file_bytes: int = MAX_ARCHIVE_FILE_BYTES) -> list[Path]:
    """Extract a ZIP archive from a file on disk safely, blocking ZipSlip and
    symlink attacks. Never buffers the whole archive in memory — members are
    streamed in 64 KiB chunks, which keeps multi-GB model checkpoints from
    OOMing the installer."""
    src = Path(archive_path)
    dest_root = destination.resolve()
    dest_root.mkdir(parents=True, exist_ok=True)
    extracted_files: list[Path] = []

    try:
        with zipfile.ZipFile(src) as zf:
            members = zf.infolist()
            if len(members) > max_files:
                raise SecurityError(
                    f"Archive has {len(members)} members, over the {max_files} cap "
                    f"(possible zip bomb)")
            total = 0
            for member in members:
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
                raw = member.filename.replace("\\", "/")
                if not raw or raw.startswith("/") or (len(raw) > 1 and raw[1] == ":" and raw[0].isalpha()):
                    raise SecurityError(f"Absolute path in archive forbidden: {member.filename!r}")
                target = safe_join(dest_root, member.filename)

                if member.is_dir():
                    target.mkdir(parents=True, exist_ok=True)
                    continue

                target.parent.mkdir(parents=True, exist_ok=True)
                with zf.open(member) as source, open(target, "wb") as dest:
                    while chunk := source.read(65536):
                        dest.write(chunk)
                extracted_files.append(target)
    except zipfile.BadZipFile as e:
        raise SecurityError(f"Invalid ZIP archive: {e}") from e

    return extracted_files


def safe_extract_tar(archive_path: Path | str, destination: Path) -> list[Path]:
    """Extract a tar archive safely on every supported Python.

    Every member is validated first (no absolute paths, no traversal, no
    links/devices/FIFOs — regular files and directories only), then the
    archive is extracted with the ``data`` filter on Python 3.12+ or by
    streaming members to safe_join'd targets on older interpreters. The
    bare ``extractall()`` default is fully_trusted before 3.14, which
    happily follows symlink members out of the destination (tar slip).
    """
    import tarfile

    src = Path(archive_path)
    dest_root = destination.resolve()
    dest_root.mkdir(parents=True, exist_ok=True)
    extracted: list[Path] = []
    with tarfile.open(src, "r:*") as tar:
        members = tar.getmembers()
        for member in members:
            raw = member.name.replace("\\", "/")
            parts = [p for p in raw.split("/") if p not in ("", ".")]
            if (raw.startswith("/") or ".." in parts or not parts
                    or (len(raw) > 1 and raw[1] == ":" and raw[0].isalpha())):
                raise SecurityError(f"unsafe archive member: {member.name!r}")
            if member.issym() or member.islnk() or member.isdev() or member.isfifo():
                raise SecurityError(
                    f"link/device archive member forbidden: {member.name!r}")
            if not (member.isfile() or member.isdir()):
                raise SecurityError(
                    f"special archive member forbidden: {member.name!r}")
        try:
            tar.extractall(dest_root, filter="data")  # Python >= 3.12
        except TypeError:  # older interpreters have no extraction filters
            for member in members:
                target = safe_join(dest_root, member.name.replace("\\", "/"))
                if member.isdir():
                    target.mkdir(parents=True, exist_ok=True)
                    continue
                target.parent.mkdir(parents=True, exist_ok=True)
                source = tar.extractfile(member)
                if source is None:
                    continue
                with source, open(target, "wb") as out:
                    while chunk := source.read(65536):
                        out.write(chunk)
                extracted.append(target)
        else:
            extracted = [dest_root / m.name for m in members if m.isfile()]
    return extracted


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
    import hmac

    actual = hash_bytes(data, algorithm).lower()
    expected = expected_checksum.strip().lower()
    if not hmac.compare_digest(actual, expected):
        raise SecurityError(
            f"Checksum verification failed ({algorithm})!\n  Expected: {expected}\n  Actual:   {actual}"
        )
    return True


def verify_signature_file(file_path: Path | str,
                          signature_b64: str,
                          public_key_b64: str) -> bool:
    """Verify an Ed25519 signature over a file on disk without buffering it
    entirely in memory.

    Memory-maps the file so the cryptography library can verify against the
    file contents directly — no Python bytes object is allocated for the
    payload. Safe for multi-GB model checkpoints."""
    if not crypto_available():
        raise SecurityError(
            "signature verification requires the optional 'cryptography' package "
            "(pip install 'novium-upm[signing]')")
    import base64

    from cryptography.exceptions import InvalidSignature
    from cryptography.hazmat.primitives.asymmetric import ed25519

    try:
        pub = ed25519.Ed25519PublicKey.from_public_bytes(
            base64.b64decode(public_key_b64))
        sig = base64.b64decode(signature_b64)
    except Exception:
        return False

    path = Path(file_path)
    try:
        if path.stat().st_size == 0:
            # mmap() rejects zero-length files, but an Ed25519 signature over
            # an empty payload is perfectly valid.
            pub.verify(sig, b"")
            return True
        with open(path, "rb") as f, mmap.mmap(f.fileno(), length=0, access=mmap.ACCESS_READ) as mm:
            pub.verify(sig, memoryview(mm))
        return True
    except (InvalidSignature, ValueError, OSError):
        return False
