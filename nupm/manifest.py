"""Manifest management for Novium Universal Package Manager (novium.json / nupm.json)."""

from __future__ import annotations

import json
import re
import tempfile
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Optional


MANIFEST_NAMES = ["novium.json", "nupm.json"]

# SemVer or stack-specific release tags (e.g. M4V1 for NoviumMind).
_VERSION_RE = re.compile(
    r"^(?:v)?(\d+)(?:\.(\d+))?(?:\.(\d+))?(?:-([0-9A-Za-z.-]+))?$|^M\d+V\d+$"
)
_NAME_RE = re.compile(r"^[A-Za-z][A-Za-z0-9._-]{0,255}$")


class ManifestError(RuntimeError):
    pass


@dataclass
class SemVer:
    """Semantic versioning (major.minor.patch[-prerelease])."""
    major: int = 0
    minor: int = 0
    patch: int = 0
    prerelease: str = ""

    @classmethod
    def parse(cls, version_str: str) -> SemVer:
        s = str(version_str).strip().lstrip("v")
        m = re.match(r"^(\d+)(?:\.(\d+))?(?:\.(\d+))?(?:-([0-9A-Za-z.-]+))?$", s)
        if not m:
            # Fallback for arbitrary release strings (e.g. M4V1)
            return cls(major=0, minor=0, patch=0, prerelease=s)
        major = int(m.group(1))
        minor = int(m.group(2) or 0)
        patch = int(m.group(3) or 0)
        prerelease = m.group(4) or ""
        return cls(major=major, minor=minor, patch=patch, prerelease=prerelease)

    def __str__(self) -> str:
        base = f"{self.major}.{self.minor}.{self.patch}"
        if self.prerelease:
            return f"{base}-{self.prerelease}"
        return base

    def tuple(self) -> tuple[int, int, int, str]:
        return (self.major, self.minor, self.patch, self.prerelease)

    def cmp(self, other: SemVer) -> int:
        t1 = (self.major, self.minor, self.patch)
        t2 = (other.major, other.minor, other.patch)
        if t1 < t2:
            return -1
        if t1 > t2:
            return 1
        # Pre-releases have lower precedence than normal releases
        if self.prerelease and not other.prerelease:
            return -1
        if not self.prerelease and other.prerelease:
            return 1
        if self.prerelease < other.prerelease:
            return -1
        if self.prerelease > other.prerelease:
            return 1
        return 0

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


@dataclass
class VersionConstraint:
    """Version requirement expression.

    Supports a single constraint (``^1.2.0``, ``~1.2``, ``>=1.0``, ``<=2.0``,
    ``>1.0``, ``<2.0``, ``==1.2.3``, ``!=1.2.3``, ``=1.2.3``, ``*``/``latest``)
    and compound expressions:

    * ``&&`` / ``,`` — conjunction (all must hold): ``>=1.0.0, <2.0.0``
    * ``||`` — disjunction (any may hold): ``^1.0.0 || ^2.0.0``

    Whitespace after an operator is tolerated (``>= 1.0.0``).
    """
    raw: str

    def satisfies(self, version: SemVer) -> bool:
        expr = self.raw.strip()
        if expr in ("", "*", "latest"):
            return True
        for alt in expr.split("||"):
            if self._conjunction(alt, version):
                return True
        return False

    def _conjunction(self, expr: str, version: SemVer) -> bool:
        expr = expr.replace("&&", ",")
        parts = [p.strip() for p in expr.split(",") if p.strip()]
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
    dependencies: dict[str, str] = field(default_factory=dict)             # Novium language modules
    c_dependencies: list[dict[str, Any]] = field(default_factory=list)      # C/C++ ABI libraries & headers
    model_dependencies: list[dict[str, Any]] = field(default_factory=list)  # AI models & weights
    dataset_dependencies: list[dict[str, Any]] = field(default_factory=list)# RAG datasets & vector stores
    python_dependencies: dict[str, str] = field(default_factory=dict)      # Python packages
    crate_dependencies: dict[str, str] = field(default_factory=dict)       # Rust crates
    skill_dependencies: list[dict[str, Any]] = field(default_factory=list)  # Agent tools / MCP skills
    hardware_profiles: list[dict[str, Any]] = field(default_factory=list)   # Emulator profiles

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
            deps.append(DependencySpec(name=name, requirement=str(req), kind="lang"))
        for cdep in self.c_dependencies:
            name = cdep.get("name", "")
            req = cdep.get("version", "*")
            deps.append(DependencySpec(name=name, requirement=str(req), kind="cabi", options=cdep))
        for mdep in self.model_dependencies:
            name = mdep.get("name", "")
            req = mdep.get("version", "*")
            deps.append(DependencySpec(name=name, requirement=str(req), kind="model", options=mdep))
        for ddep in self.dataset_dependencies:
            name = ddep.get("name", "")
            req = ddep.get("version", "*")
            deps.append(DependencySpec(name=name, requirement=str(req), kind="dataset", options=ddep))
        for name, req in self.python_dependencies.items():
            deps.append(DependencySpec(name=name, requirement=str(req), kind="python"))
        for name, req in self.crate_dependencies.items():
            deps.append(DependencySpec(name=name, requirement=str(req), kind="crate"))
        for sdep in self.skill_dependencies:
            name = sdep.get("name", "")
            req = sdep.get("version", "*")
            deps.append(DependencySpec(name=name, requirement=str(req), kind="skill", options=sdep))
        for hdep in self.hardware_profiles:
            name = hdep.get("name", "")
            req = hdep.get("version", "*")
            deps.append(DependencySpec(name=name, requirement=str(req), kind="hardware", options=hdep))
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

        manifest = cls(
            name=name,
            version=str(data.get("version", "0.1.0")),
            edition=str(data.get("edition", "2024")),
            kind=str(data.get("kind", "lang")),
            description=str(data.get("description", "")),
            license=str(data.get("license", "MIT")),
            authors=list(data.get("authors", [])),
            repository=str(data.get("repository", "")),
            dependencies=dict(data.get("dependencies", {})),
            c_dependencies=list(data.get("c_dependencies", [])),
            model_dependencies=list(data.get("model_dependencies", [])),
            dataset_dependencies=list(data.get("dataset_dependencies", [])),
            python_dependencies=dict(data.get("python_dependencies", {})),
            crate_dependencies=dict(data.get("crate_dependencies", {})),
            skill_dependencies=list(data.get("skill_dependencies", [])),
            hardware_profiles=list(data.get("hardware_profiles", [])),
            build=dict(data.get("build", {"target": "native", "profile": "debug"})),
            exports=dict(data.get("exports", {})),
            ecosystem=dict(data.get("ecosystem", {})),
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
            content = p.read_text(encoding="utf-8")
            data = json.loads(content)
        except json.JSONDecodeError as exc:
            raise ManifestError(f"Invalid JSON in manifest {p}: {exc}") from exc
        except OSError as exc:
            raise ManifestError(f"Could not read manifest {p}: {exc}") from exc

        if not isinstance(data, dict):
            raise ManifestError(f"Manifest must be a JSON object, got {type(data).__name__}")
        return cls.from_dict(data)
