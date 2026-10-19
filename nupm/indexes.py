"""Upstream ecosystem index clients (PyPI, crates.io) for NUPM.

These translate a third-party package's published metadata into NUPM's
registry-entry shape (:mod:`nupm.registry` / :mod:`nupm.solver`), so the same
resolver, artifact selection and installer can consume Python and Rust packages
alongside native ``.nupkg`` entries::

    entry = {
        "version": "1.2.3",
        "kind": "python",                 # or "crate"
        "source": "https://.../x.tar.gz", # default fetch (sdist / crate tarball)
        "checksum": "<sha256>",
        "dependencies": {"requests": ">=2.0,<3"},
        "artifacts": [                    # wheels / platform binaries (optional)
            {"kind": "wheel", "url": "...", "sha256": "...",
             "platform": "manylinux_2_17_x86_64", "tags": [...], "python": "cp313"},
        ],
    }

Both clients are stdlib-only, honour ``NOVIUM_MAX_DOWNLOAD_BYTES`` for size
caps, and can be pointed at an offline mirror via ``NOVIUM_PYPI_URL`` /
``NOVIUM_CRATES_URL`` (or an explicit ``base_url=``).
"""

from __future__ import annotations

import json
import os
import re
import sys
import urllib.parse
from typing import Any

from .downloader import DEFAULT_TIMEOUT, read_bytes
from .downloader import DownloadError as _DownloadError
from .manifest import ManifestError, VersionConstraint

__all__ = [
    "CratesIndex",
    "IndexClientError",
    "PyPIIndex",
    "sanitize_constraint",
    "sanitize_crate_constraint",
    "wheel_tags",
]

DEFAULT_PYPI_URL = "https://pypi.org/pypi"
DEFAULT_CRATES_URL = "https://crates.io/api/v1"
DEFAULT_INDEX_MAX_BYTES = 16 << 20  # 16 MiB metadata document

_REQUIREMENT_NAME = re.compile(r"^\s*([A-Za-z0-9][A-Za-z0-9._-]*)")
_EXTRA_MARKER = "extra"


class IndexClientError(RuntimeError):
    """Metadata could not be fetched or understood from an upstream index."""


def _fetch_json(url: str, *, timeout: float, max_bytes: int) -> Any:
    try:
        raw = read_bytes(url, timeout=timeout, max_bytes=max_bytes,
                         headers={"Accept": "application/json"})
    except _DownloadError as exc:
        raise IndexClientError(str(exc)) from exc
    try:
        return json.loads(raw.decode("utf-8"))
    except (UnicodeDecodeError, json.JSONDecodeError) as exc:
        raise IndexClientError(f"invalid JSON from {url}: {exc}") from exc


def sanitize_constraint(raw: str) -> str:
    """Best-effort translation of a PEP 440 / cargo requirement to NUPM syntax.

    ``~=`` (PEP 440 compatible-release) maps to NUPM's ``~``, ``===`` to ``==``;
    anything NUPM's :class:`VersionConstraint` rejects degrades to ``*`` rather
    than exploding a whole resolution.
    """
    expr = (raw or "").strip()
    if not expr or expr == "*":
        return "*"
    atoms: list[str] = []
    for atom in expr.replace(" ", "").split(","):
        if not atom:
            continue
        if atom.startswith("~="):
            atom = "~" + atom[2:]
        elif atom.startswith("==="):
            atom = "==" + atom[3:]
        atoms.append(atom)
    combined = ",".join(atoms) or "*"
    try:
        VersionConstraint(combined)
    except ManifestError:
        return "*"
    return combined


def _crate_atom(atom: str) -> str:
    """Translate one cargo version atom to NUPM syntax (caret by default)."""
    if atom in ("", "*"):
        return "*"
    if atom.startswith("^"):
        return atom
    if atom.endswith(".*"):
        core = atom[:-2]
        # ``1.*`` -> any 1.x (``^1``); ``1.2.*`` -> any 1.2.x (``~1.2``).
        return ("^" + core) if "." not in core else ("~" + core)
    if atom.startswith("=="):
        return "=" + atom[2:]
    if atom[0] in "=<>!":
        return atom
    if atom.startswith("~"):
        return atom
    # A bare cargo requirement (``0.8``, ``1.2.3``) means the compatible range.
    return "^" + atom


def sanitize_crate_constraint(raw: str) -> str:
    """Translate a cargo version requirement to NUPM syntax.

    Unlike PEP 440, cargo treats a bare version as a *caret* requirement
    (``0.8`` means ``>=0.8.0, <0.9.0``) and ``1.2.*`` as ``>=1.2.0, <1.3.0``.
    Anything NUPM's :class:`VersionConstraint` rejects degrades to ``*``.
    """
    expr = (raw or "").strip()
    if not expr or expr == "*":
        return "*"
    atoms = [_crate_atom(a) for a in expr.replace(" ", "").split(",") if a]
    combined = ",".join(atoms) or "*"
    try:
        VersionConstraint(combined)
    except ManifestError:
        return "*"
    return combined


def _parse_requirement(req: str) -> tuple[str, str] | None:
    """Split a PEP 508 requirement into ``(name, constraint)`` (or ``None``)."""
    body, _, marker = req.partition(";")
    if _EXTRA_MARKER in marker:
        return None  # optional-dependency extras are not part of the base install
    match = _REQUIREMENT_NAME.match(body)
    if not match:
        return None
    name = match.group(1)
    rest = re.sub(r"\[[^\]]*\]", "", body[match.end():]).strip()
    if not rest or rest[0] not in "<>=!~":
        return name, "*"
    return name, sanitize_constraint(rest)


def wheel_tags(filename: str) -> dict[str, Any]:
    """Parse a wheel filename into its ``python``/``abi``/``platform`` tags."""
    stem = filename[:-4] if filename.lower().endswith(".whl") else filename
    parts = stem.split("-")
    if len(parts) < 5:
        return {}
    platform, abi, python = parts[-1], parts[-2], parts[-3]
    return {
        "platforms": [t for t in platform.split(".") if t],
        "abi": abi,
        "pythons": [t for t in python.split(".") if t],
    }


def _preferred_python(pythons: list[str]) -> str:
    """Pick the single interpreter tag to expose to artifact matching.

    Multi-tag wheels (``py2.py3``) must not be labelled with an interpreter the
    running host cannot use, so prefer a tag for the current interpreter family.
    """
    if not pythons:
        return ""
    major = sys.version_info.major
    for candidate in (f"py{major}{sys.version_info.minor}", f"py{major}"):
        if candidate in pythons:
            return candidate
    for tag in pythons:
        if tag.startswith(f"py{major}") or tag.startswith(f"cp{major}"):
            return tag
    return pythons[0]


def _wheel_artifact(url: str, sha256: str, filename: str) -> dict[str, Any]:
    info = wheel_tags(filename)
    platforms = info.get("platforms") or []
    pythons = info.get("pythons") or []
    artifact: dict[str, Any] = {
        "kind": "wheel",
        "url": url,
        "sha256": sha256,
        "platform": platforms[0].lower() if platforms else "any",
        "tags": [p.lower() for p in platforms],
    }
    python = _preferred_python(pythons)
    if python:
        artifact["python"] = python
    return artifact


class PyPIIndex:
    """Client for the PyPI JSON API (``/pypi/<name>[/<version>]/json``)."""

    def __init__(self, base_url: str | None = None, *,
                 timeout: float = DEFAULT_TIMEOUT,
                 max_bytes: int = DEFAULT_INDEX_MAX_BYTES):
        base = base_url or os.environ.get("NOVIUM_PYPI_URL") or DEFAULT_PYPI_URL
        self.base = base.rstrip("/")
        self.timeout = timeout
        self.max_bytes = max_bytes

    def _url(self, name: str, version: str | None) -> str:
        if version:
            return f"{self.base}/{name}/{version}/json"
        return f"{self.base}/{name}/json"

    def release(self, name: str, version: str | None = None) -> dict[str, Any]:
        """Return a NUPM-shaped entry for one PyPI release."""
        doc = _fetch_json(self._url(name, version),
                          timeout=self.timeout, max_bytes=self.max_bytes)
        return self.translate(doc)

    def index(self, name: str, version: str | None = None) -> dict[str, dict[str, Any]]:
        entry = self.release(name, version)
        return {str(entry["version"]): entry}

    @staticmethod
    def translate(doc: dict[str, Any]) -> dict[str, Any]:
        """Translate a PyPI JSON document into a NUPM registry entry."""
        info = doc.get("info") or {}
        version = str(info.get("version", ""))
        dependencies: dict[str, str] = {}
        for req in info.get("requires_dist") or []:
            parsed = _parse_requirement(str(req))
            if parsed:
                dependencies[parsed[0]] = parsed[1]

        artifacts: list[dict[str, Any]] = []
        for file in doc.get("urls") or []:
            if not isinstance(file, dict) or file.get("yanked"):
                continue
            url = str(file.get("url", ""))
            sha = str((file.get("digests") or {}).get("sha256", ""))
            filename = str(file.get("filename", ""))
            if not url:
                continue
            if filename.lower().endswith(".whl"):
                artifacts.append(_wheel_artifact(url, sha, filename))
            else:
                artifacts.append({"kind": "sdist", "url": url, "sha256": sha})

        sdist = next((a for a in artifacts if a["kind"] == "sdist"), None)
        chosen = sdist or (artifacts[0] if artifacts else {})
        return {
            "version": version,
            "kind": "python",
            "source": str(chosen.get("url", "")),
            "checksum": str(chosen.get("sha256", "")),
            "dependencies": dependencies,
            "artifacts": artifacts,
            "options": {
                "summary": info.get("summary") or "",
                "license": info.get("license") or "",
                "requires_python": info.get("requires_python") or "",
                "home_page": info.get("home_page") or "",
            },
        }


class CratesIndex:
    """Client for the crates.io API (``/crates/<name>``)."""

    def __init__(self, base_url: str | None = None, *,
                 timeout: float = DEFAULT_TIMEOUT,
                 max_bytes: int = DEFAULT_INDEX_MAX_BYTES):
        base = base_url or os.environ.get("NOVIUM_CRATES_URL") or DEFAULT_CRATES_URL
        self.base = base.rstrip("/")
        parsed = urllib.parse.urlparse(self.base)
        self.origin = f"{parsed.scheme}://{parsed.netloc}" if parsed.netloc else ""
        self.timeout = timeout
        self.max_bytes = max_bytes

    def _versions(self, name: str) -> list[dict[str, Any]]:
        doc = _fetch_json(f"{self.base}/crates/{name}",
                          timeout=self.timeout, max_bytes=self.max_bytes)
        versions = doc.get("versions")
        if not isinstance(versions, list):
            raise IndexClientError(f"crates.io: malformed crate document for {name!r}")
        return [v for v in versions if isinstance(v, dict) and not v.get("yanked")]

    def _download_url(self, name: str, version: str, entry: dict[str, Any]) -> str:
        path = str(entry.get("dl_path", ""))
        if path:
            return f"{self.origin}{path}" if self.origin else path
        return f"{self.base}/crates/{name}/{version}/download"

    def dependencies(self, name: str, version: str) -> dict[str, str]:
        """Return normal dependencies of ``name@version`` (best effort)."""
        try:
            doc = _fetch_json(f"{self.base}/crates/{name}/{version}/dependencies",
                              timeout=self.timeout, max_bytes=self.max_bytes)
        except IndexClientError:
            return {}
        deps: dict[str, str] = {}
        for dep in doc.get("dependencies") or []:
            if not isinstance(dep, dict):
                continue
            if dep.get("kind", "normal") != "normal" or dep.get("optional"):
                continue
            crate = dep.get("crate_id")
            if crate:
                deps[str(crate)] = sanitize_crate_constraint(str(dep.get("req", "*")))
        return deps

    def release(self, name: str, version: str | None = None, *,
                with_dependencies: bool = True) -> dict[str, Any]:
        """Return a NUPM-shaped entry for one crates.io release."""
        versions = self._versions(name)
        if not versions:
            raise IndexClientError(f"crates.io: no releases for {name!r}")
        if version:
            chosen = next((v for v in versions if str(v.get("num")) == version), None)
            if chosen is None:
                raise IndexClientError(f"crates.io: {name!r} has no version {version!r}")
        else:
            chosen = versions[0]
        num = str(chosen.get("num", ""))
        deps = self.dependencies(name, num) if with_dependencies else {}
        return {
            "version": num,
            "kind": "crate",
            "source": self._download_url(name, num, chosen),
            "checksum": str(chosen.get("checksum", "")),
            "dependencies": deps,
        }

    def index(self, name: str, version: str | None = None, *,
              with_dependencies: bool = False) -> dict[str, dict[str, Any]]:
        """Return ``{version: entry}`` for every (non-yanked) release."""
        if version is not None:
            entry = self.release(name, version, with_dependencies=with_dependencies)
            return {str(entry["version"]): entry}
        out: dict[str, dict[str, Any]] = {}
        for raw in self._versions(name):
            num = str(raw.get("num", ""))
            if not num:
                continue
            out[num] = {
                "version": num,
                "kind": "crate",
                "source": self._download_url(name, num, raw),
                "checksum": str(raw.get("checksum", "")),
                "dependencies": {},
            }
        return out
