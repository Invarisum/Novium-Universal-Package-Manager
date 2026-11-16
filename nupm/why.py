"""Explain whether a specific package version can be installed in a project.

``nupm why-not <name>@<version>`` reuses the real backtracking solver with the
queried version pinned, so the answer reflects the same constraints the install
engine enforces rather than a separate simplified check.
"""
from __future__ import annotations

from pathlib import Path
from typing import Any

from .install import _load_registry_index, parse_package_spec
from .manifest import DependencySpec, NoviumManifest
from .registry import PackageRegistry
from .solver import SolverError, solve


def explain_spec(spec: str, project_dir: Path | str = ".",
                 registry_url: str = "") -> dict[str, Any]:
    """Return a structured explanation for ``spec`` in ``project_dir``."""
    project = Path(project_dir).resolve()
    name, req, kind = parse_package_spec(spec)
    manifest = NoviumManifest.load(project)

    registry = PackageRegistry(registry_url)
    index = _load_registry_index(registry)

    # Mirror the install engine's cache augmentation so offline packages count.
    try:
        from .cache import PackageCache
        for cached in PackageCache().list_packages():
            bucket = index.setdefault(cached.name, {})
            bucket.setdefault(str(cached.version), {
                "kind": cached.kind,
                "source": str(cached.path),
                "sha256": cached.checksum,
                "dependencies": cached.metadata.get("dependencies", {}),
            })
    except Exception:
        pass

    def lookup(pkg_name: str, pkg_kind: str) -> dict[str, Any]:
        direct = index.get(pkg_name)
        if isinstance(direct, dict) and direct:
            return direct
        prefixed = index.get(f"{pkg_kind}:{pkg_name}")
        return prefixed if isinstance(prefixed, dict) else {}

    roots = list(manifest.all_dependencies())
    version = req.strip().lstrip("=vV") if req and req not in ("*", "latest") else ""
    if version:
        roots = [r for r in roots if r.name != name]
        roots.append(DependencySpec(name=name, requirement=f"={version}",
                                    kind=kind or "lang"))

    try:
        result = solve(roots, lookup, kind_default=kind or "lang")
    except SolverError as exc:
        return {
            "spec": spec,
            "satisfiable": False,
            "reason": str(exc),
            "plan": [],
        }

    return {
        "spec": spec,
        "satisfiable": True,
        "reason": f"'{spec}' is compatible with the current manifest.",
        "plan": [f"{p.key}@{p.version}" for p in result.packages],
    }


def explain(spec: str, project_dir: Path | str = ".",
            registry_url: str = "") -> str:
    """Human-readable form of :func:`explain_spec`."""
    data = explain_spec(spec, project_dir, registry_url)
    lines = [f"nupm why-not: {data['reason']}"]
    if data["satisfiable"]:
        lines.append("Resolution:")
        lines += [f"  - {item}" for item in data["plan"]]
    else:
        lines.append("Try relaxing one of the conflicting constraints, or "
                     "choose a version listed as available.")
    return "\n".join(lines)


__all__ = ["explain", "explain_spec"]


if __name__ == "__main__":  # pragma: no cover - convenience only
    import sys
    print(explain(sys.argv[1] if len(sys.argv) > 1 else ""))
