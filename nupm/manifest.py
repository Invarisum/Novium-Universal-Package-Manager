"""Manifest management for Novium Universal Package Manager (novium.json / nupm.json)."""

from __future__ import annotations

import json
import re
import tempfile
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

MANIFEST_NAMES = ["novium.json", "nupm.json"]

# SemVer or stack-specific release tags (e.g. M4V1 for NoviumMind).
# Prerelease may be dashed SemVer style (-rc.1) or PEP 440 style (rc25, b1).
_PRE_RELEASE = r"(?:-([0-9A-Za-z.-]+)|\.?((?:alpha|beta|rc|dev|a|b|post)(?:\.?[0-9A-Za-z.-]*)?))"
#: ``-l{N}`` (e.g. ``-l2``) marks a "latest" channel release: ``l`` means latest,
#: no patch semantic is ever used. ``N`` is the latest-channel revision.
_LATEST_RE = re.compile(r"^l(\d+)$")
_VERSION_RE = re.compile(
    r"^(?:v)?(\d+)(?:\.(\d+))?(?:\.(\d+))?" + _PRE_RELEASE + r"?$|^M\d+V\d+$"
)
_NAME_RE = re.compile(r"^[A-Za-z][A-Za-z0-9._-]{0,255}$")

#: Strict grammar for a single version token (no build metadata, optional `v`).
_CORE_RE = re.compile(r"^(\d+)(?:\.(\d+))?(?:\.(\d+))?" + _PRE_RELEASE + r"?$")
#: Stack release tags such as ``M4V1`` (NoviumMind) — accepted as opaque versions.
_TAG_RE = re.compile(r"^M\d+V\d+$")
#: One constraint atom: optional operator, then a version token.
_ATOM_RE = re.compile(r"^(?P<op>!=|==|>=|<=|=|>|<|\^|~)?\s*(?P<ver>[^\s].*)$")


class ManifestError(RuntimeError):
    pass


def _normalize_pep440_pre(value: str) -> str:
    """Normalize a PEP 440 prerelease (``rc25``/``b1``) to dotted SemVer
    form (``rc.25``/``b.1``) so numeric ordering compares correctly."""
    m = re.match(r"^(alpha|beta|rc|dev|a|b|post)\.?(\d+)$", value)
    if m:
        return f"{m.group(1)}.{m.group(2)}"
    return value


def _prerelease_key(value: str) -> list[tuple[int, int, str]]:
    """SemVer 2.0.0 precedence key: numeric ids rank below alphanumeric ones."""
    key: list[tuple[int, int, str]] = []
    for ident in value.split("."):
        if ident.isdigit():
            key.append((0, int(ident), ""))
        else:
            key.append((1, 0, ident))
    return key


def _cmp_prerelease(a: str, b: str) -> int:
    ka, kb = _prerelease_key(a), _prerelease_key(b)
    for x, y in zip(ka, kb, strict=False):
        if x != y:
            return -1 if x < y else 1
    if len(ka) == len(kb):
        return 0
    return -1 if len(ka) < len(kb) else 1


@dataclass
class SemVer:
    """Semantic version (major.minor[-patch][-l{N}]).

    Strictly parsed and **hashable**. ``-l{N}`` (e.g. ``-l2``) marks a "latest"
    channel release: ``l`` means latest and no patch semantic is ever used.
    Prerelease precedence follows SemVer 2.0.0 (numeric identifiers compare
    numerically and rank below alphanumeric ones). Stack tags like ``M4V1`` are
    accepted as opaque prereleases.
    """
    major: int = 0
    minor: int = 0
    patch: int = 0
    prerelease: str = ""
    latest: int = 0  # -l{N}: latest-channel revision (0 = not a latest release)

    @classmethod
    def parse(cls, version_str: str) -> SemVer:
        s = str(version_str).strip()
        if len(s) > 1 and s[0] in "vV" and s[1].isdigit():
            s = s[1:]
        if _TAG_RE.match(s):
            return cls(major=0, minor=0, patch=0, prerelease=s)
        m = _CORE_RE.match(s)
        if not m:
            raise ManifestError(f"Invalid version string: {version_str!r}")
        prerelease = m.group(4) or ""
        if m.group(5):
            prerelease = _normalize_pep440_pre(m.group(5))
        # -l{N} latest-channel marker: ``l`` means latest, no patch semantic.
        latest = 0
        lm = _LATEST_RE.match(prerelease)
        if lm:
            latest = int(lm.group(1))
            prerelease = ""
        return cls(
            major=int(m.group(1)),
            minor=int(m.group(2) or 0),
            patch=int(m.group(3) or 0),
            prerelease=prerelease,
            latest=latest,
        )

    @classmethod
    def try_parse(cls, version_str: str) -> SemVer | None:
        """Lenient parse for untrusted catalogs: returns None instead of raising."""
        try:
            return cls.parse(version_str)
        except ManifestError:
            return None

    def __str__(self) -> str:
        if self.latest:
            return f"{self.major}.{self.minor}-l{self.latest}"
        base = f"{self.major}.{self.minor}.{self.patch}"
        if self.prerelease:
            return f"{base}-{self.prerelease}"
        return base

    def tuple(self) -> tuple[int, int, int, str, int]:
        return (self.major, self.minor, self.patch, self.prerelease, self.latest)

    def cmp(self, other: SemVer) -> int:
        t1 = (self.major, self.minor)
        t2 = (other.major, other.minor)
        if t1 < t2:
            return -1
        if t1 > t2:
            return 1
        # Same major.minor: -l{N} "latest" channel outranks a specific patch.
        self_latest = self.latest > 0
        other_latest = other.latest > 0
        if self_latest and other_latest:
            if self.latest != other.latest:
                return -1 if self.latest < other.latest else 1
            return 0
        if self_latest:
            return 1
        if other_latest:
            return -1
        # Neither is a latest release: compare patch then prerelease.
        if self.patch != other.patch:
            return -1 if self.patch < other.patch else 1
        if not self.prerelease and not other.prerelease:
            return 0
        # A pre-release has lower precedence than the associated release.
        if not self.prerelease:
            return 1
        if not other.prerelease:
            return -1
        return _cmp_prerelease(self.prerelease, other.prerelease)

    def __lt__(self, other: SemVer) -> bool:
        return self.cmp(other) < 0

    def __le__(self, other: SemVer) -> bool:
        return self.cmp(other) <= 0

    def __gt__(self, other: SemVer) -> bool:
        return self.cmp(other) > 0

    def __ge__(self, other: SemVer) -> bool:
        return self.cmp(other) >= 0

    def __eq__(self, other: object) -> bool:
        if not isinstance(other, SemVer):
            return False
        return self.cmp(other) == 0

    def __hash__(self) -> int:
        return hash((self.major, self.minor, self.patch, self.prerelease, self.latest))


@dataclass
class VersionConstraint:
    """Version requirement expression.

    Supports a single constraint (``^1.2.0``, ``~1.2``, ``>=1.0``, ``<=2.0``,
    ``>1.0``, ``<2.0``, ``==1.2.3``, ``!=1.2.3``, ``=1.2.3``, ``*``/``latest``)
    and compound expressions:

    * ``&&`` / ``,`` — conjunction (all must hold): ``>=1.0.0, <2.0.0``
    * ``||`` — disjunction (any may hold): ``^1.0.0 || ^2.0.0``

    Whitespace after an operator is tolerated (``>= 1.0.0``). Malformed atoms
    and unsupported space-separated conjunctions (``>=1.0.0 <2.0.0``) are
    **rejected loudly** at construction rather than silently over-matching.
    """
    raw: str

    def __post_init__(self) -> None:
        expr = str(self.raw).strip()
        if expr in ("", "*", "latest"):
            return
        for alt in expr.split("||"):
            parts = self._split_and(alt)
            if not parts:
                raise ManifestError(f"Empty clause in version constraint: {self.raw!r}")
            for part in parts:
                self._validate_atom(part)

    @staticmethod
    def _split_and(expr: str) -> list[str]:
        return [p.strip() for p in expr.replace("&&", ",").split(",") if p.strip()]

    @staticmethod
    def _validate_atom(atom: str) -> None:
        m = _ATOM_RE.match(atom)
        if not m:
            raise ManifestError(f"Invalid version constraint atom: {atom!r}")
        ver = m.group("ver").strip()
        if not (_CORE_RE.match(ver) or _TAG_RE.match(ver)):
            raise ManifestError(
                f"Invalid version in constraint {atom!r}: {ver!r} "
                "(use ',' or '&&' to combine constraints, e.g. '>=1.0.0, <2.0.0')"
            )

    def satisfies(self, version: SemVer) -> bool:
        expr = self.raw.strip()
        if expr in ("", "*", "latest"):
            return True
        return any(self._conjunction(alt, version) for alt in expr.split("||"))

    def _conjunction(self, expr: str, version: SemVer) -> bool:
        parts = self._split_and(expr)
        if not parts:
            return True
        return all(self._atom(p, version) for p in parts)

    @staticmethod
    def _atom(req: str, version: SemVer) -> bool:
        req = req.strip()
        if req in ("", "*", "latest"):
            return True
        if req.startswith("!="):
            return version != SemVer.parse(req[2:])
        if req.startswith("=="):
            return version == SemVer.parse(req[2:])
        if req.startswith(">="):
            return version >= SemVer.parse(req[2:])
        if req.startswith("<="):
            return version <= SemVer.parse(req[2:])
        if req.startswith("="):
            return version == SemVer.parse(req[1:])
        if req.startswith(">"):
            return version > SemVer.parse(req[1:])
        if req.startswith("<"):
            return version < SemVer.parse(req[1:])
        if req.startswith("^"):
            base = SemVer.parse(req[1:])
            if base.major > 0:
                return version.major == base.major and version >= base
            if base.minor > 0:
                return version.major == 0 and version.minor == base.minor and version >= base
            return version == base
        if req.startswith("~"):
            base = SemVer.parse(req[1:])
            return version.major == base.major and version.minor == base.minor and version >= base
        return version == SemVer.parse(req)


@dataclass
class DependencySpec:
    """Specifies a dependency across any ecosystem domain."""
    name: str
    requirement: str
    kind: str = "lang"  # lang, cabi, model, dataset, crate, python, skill, hardware
    source: str = ""    # Optional URL or local path
    options: dict[str, Any] = field(default_factory=dict)

    def to_dict(self) -> dict[str, Any]:
        d = {"name": self.name, "version": self.requirement, "kind": self.kind}
        if self.source:
            d["source"] = self.source
        if self.options:
            d.update(self.options)
        return d


@dataclass
class NoviumManifest:
    """Full Novium Universal Package Manifest."""
    name: str
    version: str = "0.1.0"
    edition: str = "2024"
    kind: str = "lang"  # lang, cabi, model, dataset, crate, python, skill, hardware, workspace
    description: str = ""
    license: str = "MIT"
    authors: list[str] = field(default_factory=list)
    repository: str = ""

    # Universal dependency domains
    dependencies: dict[str, Any] = field(default_factory=dict)             # Novium language modules
    c_dependencies: list[dict[str, Any]] = field(default_factory=list)      # C/C++ ABI libraries & headers
    model_dependencies: list[dict[str, Any]] = field(default_factory=list)  # AI models & weights
    dataset_dependencies: list[dict[str, Any]] = field(default_factory=list)# RAG datasets & vector stores
    python_dependencies: dict[str, Any] = field(default_factory=dict)      # Python packages
    crate_dependencies: dict[str, Any] = field(default_factory=dict)       # Rust crates
    skill_dependencies: list[dict[str, Any]] = field(default_factory=list)  # Agent tools / MCP skills
    hardware_profiles: list[dict[str, Any]] = field(default_factory=list)   # Emulator profiles

    # Profile tracking: which profile each installed package came from
    profile_dependencies: dict[str, str] = field(default_factory=dict)      # name -> profile name
    profiles: dict[str, list[str]] = field(default_factory=dict)             # user-defined profiles

    # Build and export settings
    build: dict[str, Any] = field(default_factory=lambda: {"target": "native", "profile": "debug"})
    exports: dict[str, Any] = field(default_factory=dict)
    ecosystem: dict[str, Any] = field(default_factory=dict)

    @property
    def semver(self) -> SemVer:
        return SemVer.parse(self.version)

    def all_dependencies(self) -> list[DependencySpec]:
        """Aggregate all dependency types into unified DependencySpec items."""
        deps: list[DependencySpec] = []
        for name, req in self.dependencies.items():
            if isinstance(req, dict):
                source = req.get("source", "")
                req_str = str(req.get("version", "*"))
            else:
                source = ""
                req_str = str(req)
            deps.append(DependencySpec(name=name, requirement=req_str,
                                       kind="lang", source=source))
        for cdep in self.c_dependencies:
            name = cdep.get("name", "")
            req = cdep.get("version", "*")
            deps.append(DependencySpec(name=name, requirement=str(req),
                                       kind="cabi", source=cdep.get("source", ""),
                                       options=cdep))
        for mdep in self.model_dependencies:
            name = mdep.get("name", "")
            req = mdep.get("version", "*")
            deps.append(DependencySpec(name=name, requirement=str(req),
                                       kind="model", source=mdep.get("source", ""),
                                       options=mdep))
        for ddep in self.dataset_dependencies:
            name = ddep.get("name", "")
            req = ddep.get("version", "*")
            deps.append(DependencySpec(name=name, requirement=str(req),
                                       kind="dataset", source=ddep.get("source", ""),
                                       options=ddep))
        for name, req in self.python_dependencies.items():
            if isinstance(req, dict):
                source = req.get("source", "")
                req_str = str(req.get("version", "*"))
            else:
                source = ""
                req_str = str(req)
            deps.append(DependencySpec(name=name, requirement=req_str,
                                       kind="python", source=source))
        for name, req in self.crate_dependencies.items():
            if isinstance(req, dict):
                source = req.get("source", "")
                req_str = str(req.get("version", "*"))
            else:
                source = ""
                req_str = str(req)
            deps.append(DependencySpec(name=name, requirement=req_str,
                                       kind="crate", source=source))
        for sdep in self.skill_dependencies:
            name = sdep.get("name", "")
            req = sdep.get("version", "*")
            deps.append(DependencySpec(name=name, requirement=str(req),
                                       kind="skill", source=sdep.get("source", ""),
                                       options=sdep))
        for hdep in self.hardware_profiles:
            name = hdep.get("name", "")
            req = hdep.get("version", "*")
            deps.append(DependencySpec(name=name, requirement=str(req),
                                       kind="hardware", source=hdep.get("source", ""),
                                       options=hdep))
        return deps

    def to_dict(self) -> dict[str, Any]:
        """Serialize manifest to standard JSON-compatible dict."""
        out: dict[str, Any] = {
            "name": self.name,
            "version": str(self.version),
            "edition": self.edition,
        }
        if self.kind != "lang":
            out["kind"] = self.kind
        if self.description:
            out["description"] = self.description
        if self.license:
            out["license"] = self.license
        if self.authors:
            out["authors"] = self.authors
        if self.repository:
            out["repository"] = self.repository

        if self.dependencies:
            out["dependencies"] = self.dependencies
        if self.c_dependencies:
            out["c_dependencies"] = self.c_dependencies
        if self.model_dependencies:
            out["model_dependencies"] = self.model_dependencies
        if self.dataset_dependencies:
            out["dataset_dependencies"] = self.dataset_dependencies
        if self.python_dependencies:
            out["python_dependencies"] = self.python_dependencies
        if self.crate_dependencies:
            out["crate_dependencies"] = self.crate_dependencies
        if self.skill_dependencies:
            out["skill_dependencies"] = self.skill_dependencies
        if self.hardware_profiles:
            out["hardware_profiles"] = self.hardware_profiles

        if self.profile_dependencies:
            out["profile_dependencies"] = self.profile_dependencies
        if self.profiles:
            out["profiles"] = self.profiles

        if self.build:
            out["build"] = self.build
        if self.exports:
            out["exports"] = self.exports
        if self.ecosystem:
            out["ecosystem"] = self.ecosystem
        return out

    def to_json(self, indent: int = 2) -> str:
        return json.dumps(self.to_dict(), indent=indent, sort_keys=False) + "\n"

    def save(self, directory: Path | None = None) -> Path:
        """Atomically save manifest to novium.json in given directory."""
        target_dir = directory or Path.cwd()
        target_file = target_dir / "novium.json"
        from .filelog import snapshot

        snapshot(target_file, command="manifest.save")
        target_file.parent.mkdir(parents=True, exist_ok=True)

        with tempfile.NamedTemporaryFile("w", encoding="utf-8", dir=target_file.parent, delete=False) as tf:
            tf.write(self.to_json())
            temp_path = Path(tf.name)
        temp_path.replace(target_file)
        return target_file

    def validate(self) -> None:
        """Reject manifests that violate the workspace schema."""
        if not self.name or not isinstance(self.name, str):
            raise ManifestError("Manifest must contain a non-empty string 'name'")
        if "\x00" in self.name or ".." in self.name or "/" in self.name or "\\" in self.name:
            raise ManifestError(f"Invalid package name: {self.name!r}")
        if not _NAME_RE.match(self.name):
            raise ManifestError(f"Invalid package name: {self.name!r}")
        ver = str(self.version).strip()
        if not ver:
            raise ManifestError("Manifest must contain a non-empty 'version'")
        if not _VERSION_RE.match(ver):
            raise ManifestError(f"Invalid version string: {ver!r}")

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> NoviumManifest:
        name = data.get("name")
        if not name or not isinstance(name, str):
            raise ManifestError("Manifest must contain a non-empty string 'name'")
        if "version" not in data:
            raise ManifestError("Manifest must contain 'version'")

        def _dict(key: str, default: dict[str, Any] | None = None) -> dict[str, Any]:
            value = data.get(key, {} if default is None else default)
            if value is None:
                value = {} if default is None else default
            if not isinstance(value, dict):
                raise ManifestError(f"Manifest field '{key}' must be an object")
            return dict(value)

        def _list(key: str) -> list[Any]:
            value = data.get(key, [])
            if value is None:
                return []
            if not isinstance(value, (list, tuple)):
                raise ManifestError(f"Manifest field '{key}' must be an array")
            return list(value)

        manifest = cls(
            name=name,
            version=str(data.get("version", "0.1.0")),
            edition=str(data.get("edition", "2024")),
            kind=str(data.get("kind", "lang")),
            description=str(data.get("description", "")),
            license=str(data.get("license", "Apache-2.0")),
            authors=_list("authors"),
            repository=str(data.get("repository", "")),
            dependencies=_dict("dependencies"),
            c_dependencies=_list("c_dependencies"),
            model_dependencies=_list("model_dependencies"),
            dataset_dependencies=_list("dataset_dependencies"),
            python_dependencies=_dict("python_dependencies"),
            crate_dependencies=_dict("crate_dependencies"),
            skill_dependencies=_list("skill_dependencies"),
            hardware_profiles=_list("hardware_profiles"),
            profile_dependencies=_dict("profile_dependencies"),
            profiles=_dict("profiles"),
            build=_dict("build", {"target": "native", "profile": "debug"}),
            exports=_dict("exports"),
            ecosystem=_dict("ecosystem"),
        )
        manifest.validate()
        return manifest

    @classmethod
    def load(cls, file_or_dir: Path | str) -> NoviumManifest:
        p = Path(file_or_dir).resolve()
        if p.is_dir():
            for cand in MANIFEST_NAMES:
                candidate = p / cand
                if candidate.is_file():
                    p = candidate
                    break
            else:
                raise ManifestError(f"No manifest found in {p}. Run `nupm init` first.")

        if not p.is_file():
            raise ManifestError(f"Manifest file not found: {p}")

        try:
            # utf-8-sig: Windows editors (Notepad, PowerShell 5.1 `Set-Content
            # -Encoding UTF8`) prepend a BOM; strip it instead of failing JSON.
            content = p.read_text(encoding="utf-8-sig")
            data = json.loads(content)
        except json.JSONDecodeError as exc:
            raise ManifestError(f"Invalid JSON in manifest {p}: {exc}") from exc
        except OSError as exc:
            raise ManifestError(f"Could not read manifest {p}: {exc}") from exc

        if not isinstance(data, dict):
            raise ManifestError(f"Manifest must be a JSON object, got {type(data).__name__}")
        return cls.from_dict(data)
