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
from .manifest import ManifestError, SemVer, VersionConstraint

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
_MARKER_OP = re.compile(r"===|==|!=|<=|>=|~=|<|>")
_MARKER_IDENT = re.compile(r"[A-Za-z_][A-Za-z0-9_.]*")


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
    expr = (raw if isinstance(raw, str) else str(raw or "")).strip()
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
        elif atom.startswith("==") and atom[2:].endswith(".*"):
            # PEP 440 prefix matching (``==1.2.*``) has no NUPM operator;
            # expand to the equivalent half-open range.
            core = atom[2:-2]
            parts = core.split(".")
            if core and all(p.isdigit() for p in parts):
                bumped = ".".join([*parts[:-1], str(int(parts[-1]) + 1)])
                atoms.append(f">={core}")
                atoms.append(f"<{bumped}")
                continue
            atom = "==" + core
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


def _impl_version() -> str:
    info = sys.implementation.version
    return f"{info.major}.{info.minor}.{info.micro}"


def _marker_env() -> dict[str, str]:
    """PEP 508 marker variables for the running interpreter (``extra`` empty)."""
    import platform as _platform

    ver = sys.version_info
    return {
        "python_version": f"{ver.major}.{ver.minor}",
        "python_full_version": _platform.python_version(),
        "sys_platform": sys.platform,
        "platform_system": _platform.system(),
        "platform_machine": _platform.machine(),
        "platform_release": _platform.release(),
        "platform_version": _platform.version(),
        "platform_python_implementation": _platform.python_implementation(),
        "implementation_name": sys.implementation.name,
        "implementation_version": _impl_version(),
        "os_name": os.name,
        "extra": "",
    }


def _tokenize_marker(marker: str) -> list[tuple[str, str]] | None:
    tokens: list[tuple[str, str]] = []
    i, n = 0, len(marker)
    while i < n:
        ch = marker[i]
        if ch.isspace():
            i += 1
        elif ch in "()":
            tokens.append((ch, ch))
            i += 1
        elif ch in "'\"":
            end = marker.find(ch, i + 1)
            if end < 0:
                return None
            tokens.append(("str", marker[i + 1:end]))
            i = end + 1
        elif (op := _MARKER_OP.match(marker, i)):
            tokens.append(("op", op.group()))
            i = op.end()
        elif (ident := _MARKER_IDENT.match(marker, i)):
            tokens.append(("ident", ident.group()))
            i = ident.end()
        else:
            return None
    return tokens


def _not3(value: bool | None) -> bool | None:
    return None if value is None else not value


def _and3(a: bool | None, b: bool | None) -> bool | None:
    if a is False or b is False:
        return False
    return None if (a is None or b is None) else True


def _or3(a: bool | None, b: bool | None) -> bool | None:
    if a is True or b is True:
        return True
    return None if (a is None or b is None) else False


def _compatible_release(va: SemVer, vb: SemVer) -> bool:
    return va >= vb and va.major == vb.major


def _compare(op: str, left: str | None, right: str | None) -> bool | None:
    if op in ("in", "not in"):
        if left is None or right is None:
            return None
        contained = left in right
        return contained if op == "in" else not contained
    if left is None or right is None:
        return None
    if op == "===":
        return left == right
    if op == "==":
        return left == right
    if op == "!=":
        return left != right
    va, vb = SemVer.try_parse(left), SemVer.try_parse(right)
    if va is not None and vb is not None:
        if op == "<":
            return va < vb
        if op == "<=":
            return va <= vb
        if op == ">":
            return va > vb
        if op == ">=":
            return va >= vb
        if op == "~=":
            return _compatible_release(va, vb)
    if op in ("<", "<=", ">", ">="):  # non-version fallback: lexicographic
        return {"<": left < right, "<=": left <= right,
                ">": left > right, ">=": left >= right}[op]
    return None


class _MarkerParser:
    """Three-valued (True/False/None) recursive-descent PEP 508 marker parser."""

    def __init__(self, tokens: list[tuple[str, str]], env: dict[str, str]) -> None:
        self.tokens = tokens
        self.pos = 0
        self.env = env

    def parse(self) -> bool | None:
        value = self._or()
        return value if self.pos == len(self.tokens) else None

    def _peek(self) -> tuple[str, str]:
        return self.tokens[self.pos] if self.pos < len(self.tokens) else ("", "")

    def _advance(self) -> tuple[str, str]:
        token = self._peek()
        self.pos += 1
        return token

    def _or(self) -> bool | None:
        value = self._and()
        while self._peek() == ("ident", "or"):
            self._advance()
            value = _or3(value, self._and())
        return value

    def _and(self) -> bool | None:
        value = self._not()
        while self._peek() == ("ident", "and"):
            self._advance()
            value = _and3(value, self._not())
        return value

    def _not(self) -> bool | None:
        if self._peek() == ("ident", "not"):
            self._advance()
            return _not3(self._not())
        return self._atom()

    def _atom(self) -> bool | None:
        if self._peek()[0] == "(":
            self._advance()
            value = self._or()
            if self._peek()[0] != ")":
                return None
            self._advance()
            return value
        return self._comparison()

    def _comparison(self) -> bool | None:
        left = self._operand()
        kind, token = self._peek()
        if kind == "ident" and token in ("in", "not"):
            if token == "not":
                saved = self.pos
                self._advance()
                if self._peek() != ("ident", "in"):
                    self.pos = saved
                    return None
                self._advance()
                return _compare("not in", left, self._operand())
            self._advance()
            return _compare("in", left, self._operand())
        if kind != "op":
            return None
        self._advance()
        return _compare(token, left, self._operand())

    def _operand(self) -> str | None:
        kind, value = self._peek()
        if kind == "str":
            self._advance()
            return value
        if kind == "ident":
            if value in ("and", "or", "not", "in"):
                return None
            self._advance()
            return self.env.get(value)
        return None


def _marker_applies(marker: str) -> bool:
    """Return False only when the marker is confidently false for this host.

    Unknown variables, unparseable markers and indeterminate comparisons keep
    the dependency (the resolver may still drop it); only a definite
    ``False`` excludes it.
    """
    tokens = _tokenize_marker(marker)
    if tokens is None:
        return True
    return _MarkerParser(tokens, _marker_env()).parse() is not False


def _parse_requirement(req: str) -> tuple[str, str] | None:
    """Split a PEP 508 requirement into ``(name, constraint)`` (or ``None``).

    Requirements whose environment marker is confidently false for this host
    (including optional-dependency extras) are dropped.
    """
    body, _, marker = req.partition(";")
    match = _REQUIREMENT_NAME.match(body)
    if not match:
        return None
    name = match.group(1)
    rest = re.sub(r"\[[^\]]*\]", "", body[match.end():]).strip()
    if marker.strip() and not _marker_applies(marker):
        return None
    # Parenthesized constraints (``name (>=1.0,<2)``) are valid PEP 508.
    if rest.startswith("(") and rest.endswith(")"):
        rest = rest[1:-1].strip()
    if not rest or rest[0] not in "<>=!~":
        # Bare names and direct references (``name @ https://...``) carry no
        # expressible version constraint for the resolver.
        return name, "*"
    return name, sanitize_constraint(rest)


def wheel_tags(filename: str) -> dict[str, Any]:
    """Parse a wheel filename into its ``python``/``abi``/``platform`` tags."""
    base = str(filename).replace("\\", "/").rsplit("/", 1)[-1]
    stem = base[:-4] if base.lower().endswith(".whl") else base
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
        return self.translate(doc, version)

    def index(self, name: str, version: str | None = None) -> dict[str, dict[str, Any]]:
        """Return ``{version: entry}`` for one version or every published version."""
        if version is not None:
            return {str(version): self.release(name, version)}
        doc = _fetch_json(self._url(name, None),
                          timeout=self.timeout, max_bytes=self.max_bytes)
        releases = doc.get("releases")
        if not isinstance(releases, dict) or not releases:
            entry = self.translate(doc)
            return {str(entry["version"]): entry}
        return {str(v): self.translate(doc, str(v)) for v in releases}

    @staticmethod
    def translate(doc: dict[str, Any], version: str | None = None) -> dict[str, Any]:
        """Translate a PyPI JSON document into a NUPM registry entry.

        When ``version`` is given (multi-version listing) the file list is taken
        from ``doc["releases"][version]`` rather than ``doc["urls"]`` (latest).
        """
        if not isinstance(doc, dict):
            raise IndexClientError("malformed PyPI document: expected a JSON object")
        raw_info = doc.get("info")
        info: dict[str, Any] = raw_info if isinstance(raw_info, dict) else {}
        ver = str(version if version is not None else info.get("version", ""))
        # Never fall back to doc["urls"] (the latest release) when a specific
        # version was requested: malformed metadata must not pair the requested
        # version label with another release's URLs/checksums.
        files: Any = [] if version is not None else (doc.get("urls") or [])
        if version is not None:
            releases = doc.get("releases")
            per_release = releases.get(str(version)) if isinstance(releases, dict) else None
            if isinstance(per_release, list):
                files = per_release
        if not isinstance(files, list):
            files = []
        raw_reqs = info.get("requires_dist")
        if isinstance(raw_reqs, str):
            raw_reqs = [raw_reqs]
        if not isinstance(raw_reqs, list):
            raw_reqs = []
        dependencies: dict[str, str] = {}
        for req in raw_reqs:
            if not isinstance(req, str):
                continue
            parsed = _parse_requirement(req)
            if parsed:
                dependencies[parsed[0]] = parsed[1]

        artifacts: list[dict[str, Any]] = []
        for file in files:
            if not isinstance(file, dict) or file.get("yanked"):
                continue
            url = str(file.get("url", ""))
            digests = file.get("digests")
            sha = str(digests.get("sha256", "")) if isinstance(digests, dict) else ""
            filename = str(file.get("filename", ""))
            if not url:
                continue
            if filename.lower().endswith(".whl"):
                if wheel_tags(filename):  # ignore unparseable wheel names
                    artifacts.append(_wheel_artifact(url, sha, filename))
            else:
                artifacts.append({"kind": "sdist", "url": url, "sha256": sha})

        sdist = next((a for a in artifacts if a["kind"] == "sdist"), None)
        chosen = sdist or (artifacts[0] if artifacts else {})
        return {
            "version": ver,
            "kind": "python",
            "source": str(chosen.get("url", "")),
            "checksum": str(chosen.get("sha256", "")),
            "dependencies": dependencies,
            "artifacts": artifacts,
            "options": {
                "summary": str(info.get("summary") or ""),
                "license": str(info.get("license") or ""),
                "requires_python": str(info.get("requires_python") or ""),
                "home_page": str(info.get("home_page") or ""),
            },
        }


def _crate_version_key(entry: dict[str, Any]) -> tuple[int, SemVer, str]:
    """Sort key for crate releases: newest SemVer first (unparseable last)."""
    num = str(entry.get("num", ""))
    parsed = SemVer.try_parse(num)
    return (0 if parsed is None else 1, parsed or SemVer(), num)


_KNOWN_CRATE_OSES = ("windows", "linux", "darwin", "macos", "android", "ios",
                     "wasm", "redox", "solaris", "illumos", "freebsd", "netbsd",
                     "openbsd", "dragonfly", "haiku", "emscripten")
_KNOWN_CRATE_ARCHES = ("x86_64", "i686", "i586", "aarch64", "arm", "wasm32",
                       "wasm64", "ppc64", "ppc64le", "s390x", "riscv64",
                       "thumbv7neon", "loongarch64")


def _crate_target_matches(target: Any) -> bool:
    """False only when a crates.io ``target`` triple confidently excludes this host.

    ``cfg(...)`` expressions and unknown shapes keep the dependency (best
    effort): only an explicit OS/arch triple that names a *different* known
    OS or arch drops it.
    """
    if not isinstance(target, str) or not target.strip():
        return True
    text = target.strip().lower()
    if text.startswith("cfg("):
        return True
    from .platform_tag import host_arch, host_os
    os_name = host_os()
    arch = host_arch()
    os_tokens = {"windows": ("windows",), "linux": ("linux",),
                 "macos": ("darwin", "macos")}.get(os_name, (os_name,))
    if any(tok in text for tok in os_tokens):
        os_ok = True
    elif any(tok in text for tok in _KNOWN_CRATE_OSES):
        os_ok = False
    else:
        os_ok = True
    if not os_ok:
        return False
    if arch in ("", "unknown"):
        return True  # arch undetectable: never filter on arch alone
    arch_tokens = ("aarch64", "arm64") if arch == "arm64" else (arch,)
    if any(tok in text for tok in arch_tokens):
        return True
    return not any(tok in text for tok in _KNOWN_CRATE_ARCHES)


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
        versions = doc.get("versions") if isinstance(doc, dict) else None
        if not isinstance(versions, list):
            raise IndexClientError(f"crates.io: malformed crate document for {name!r}")
        return [v for v in versions if isinstance(v, dict) and not v.get("yanked")]

    def _download_url(self, name: str, version: str, entry: dict[str, Any]) -> str:
        path = str(entry.get("dl_path", ""))
        if path:
            if not self.origin:
                return path
            return f"{self.origin}{path}" if path.startswith("/") \
                else f"{self.origin}/{path}"
        return f"{self.base}/crates/{name}/{version}/download"

    def dependencies(self, name: str, version: str) -> dict[str, str]:
        """Return normal dependencies of ``name@version`` (best effort)."""
        try:
            doc = _fetch_json(f"{self.base}/crates/{name}/{version}/dependencies",
                              timeout=self.timeout, max_bytes=self.max_bytes)
        except IndexClientError:
            return {}
        if not isinstance(doc, dict) or not isinstance(doc.get("dependencies"), list):
            return {}
        deps: dict[str, str] = {}
        for dep in doc.get("dependencies") or []:
            if not isinstance(dep, dict):
                continue
            if (dep.get("kind") or "normal") != "normal" or dep.get("optional"):
                continue
            if not _crate_target_matches(dep.get("target")):
                continue
            crate = dep.get("crate_id") or dep.get("crate") or dep.get("name")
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
            chosen = max(versions, key=_crate_version_key)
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
