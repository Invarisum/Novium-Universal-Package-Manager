"""Topological and SemVer dependency resolver for NUPM across all stack domains.

Since v1.0 the resolution itself is delegated to :mod:`nupm.solver`, which
performs depth-first search with chronological backtracking. This module keeps
the long-standing public surface (``DependencyResolver``, ``ResolvedNode``,
``ResolutionPlan``, ``ResolverError``, ``node_key``) so callers and tests are
unaffected, and adapts the solver's plain-data result into NUPM's node model.

Keys are kind-aware (``kind:name``) so e.g. ``lang:core`` and ``cabi:core``
can coexist; plain-name lookups keep working for single-domain graphs.
"""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass, field
from typing import Any

from .manifest import DependencySpec, SemVer
from .solver import SolvedPackage, SolverError, SolveResult, node_key, solve


class ResolverError(RuntimeError):
    pass


@dataclass
class ResolvedNode:
    name: str
    version: SemVer
    kind: str
    source: str
    checksum: str
    dependencies: dict[str, str] = field(default_factory=dict)
    options: dict[str, Any] = field(default_factory=dict)

    @property
    def key(self) -> str:
        return node_key(self.kind, self.name)


@dataclass
class ResolutionPlan:
    nodes: list[ResolvedNode]
    chosen: dict[str, SemVer] = field(default_factory=dict)
    #: kind-aware map: "kind:name" -> version (authoritative when kinds collide)
    chosen_by_key: dict[str, SemVer] = field(default_factory=dict)
    #: human-readable provenance notes (multiple constraints on one package)
    notes: list[str] = field(default_factory=list)

    def by_name(self, name: str) -> ResolvedNode | None:
        for n in self.nodes:
            if n.name == name:
                return n
        return None

    def by_key(self, kind: str, name: str) -> ResolvedNode | None:
        want = node_key(kind, name)
        for n in self.nodes:
            if n.key == want:
                return n
        return None


def _node_from_solved(sol: SolvedPackage) -> ResolvedNode:
    return ResolvedNode(
        name=sol.name,
        version=sol.version,
        kind=sol.kind,
        source=sol.source,
        checksum=sol.checksum,
        dependencies=dict(sol.dependencies),
        options=dict(sol.options),
    )


class DependencyResolver:
    """Multi-domain dependency resolver backed by a backtracking solver."""

    def __init__(self, package_provider: Callable[[str, str], dict[str, Any]] | None = None):
        """package_provider: callable(name, kind) -> {version_str: metadata}."""
        self.package_provider = package_provider

    def _lookup(self, available_packages: dict[str, dict[str, Any]] | None):
        def lookup(name: str, kind: str) -> dict[str, Any]:
            if available_packages:
                # Check name directly first — it has all versions. Kind-qualified
                # keys like 'lang:libcore' may only have a subset (e.g. from
                # cache augmentation which adds only installed versions).
                raw = available_packages.get(name)
                if isinstance(raw, dict) and raw:
                    s0 = next(iter(raw.values()), None)
                    if isinstance(s0, dict) and (
                        "source" in s0 or "checksum" in s0
                        or "sha256" in s0 or "url" in s0
                        or "kind" in s0 or "dependencies" in s0
                    ):
                        return raw
                for bucket in (node_key(kind, name), f"{name}:{kind}"):
                    hit = available_packages.get(bucket)
                    if isinstance(hit, dict) and hit:
                        sample = next(iter(hit.values()), None)
                        if isinstance(sample, dict) and (
                            "source" in sample or "checksum" in sample
                            or "sha256" in sample or "url" in sample
                            or "kind" in sample or "dependencies" in sample
                        ):
                            return hit
                # Friendly-name fallback: registry ids are Publisher.Package
                # (e.g. BlenderFoundation.Blender), so a bare `nupm install
                # blender` matches on the basename, case-insensitively.
                wanted = name.lower()
                candidates = [key for key in available_packages
                              if key.lower().endswith("." + wanted)
                              or key.split(":", 1)[-1].lower() == wanted]
                if len(candidates) == 1:
                    hit = available_packages[candidates[0]]
                    if isinstance(hit, dict) and hit:
                        return hit
            if self.package_provider:
                try:
                    got = self.package_provider(name, kind)
                except Exception:
                    got = {}
                if isinstance(got, dict):
                    return got
            return {}

        return lookup

    def resolve(
        self,
        all_specs: list[DependencySpec],
        available_packages: dict[str, dict[str, Any]] | None = None,
    ) -> ResolutionPlan:
        """Resolve a set of root dependencies into a topological install plan.

        Delegates to the backtracking solver so that satisfiable graphs the
        v1.0 greedy resolver rejected now resolve, while the newest-version
        preference keeps previously working resolutions identical.
        """
        try:
            result: SolveResult = solve(all_specs, self._lookup(available_packages))
        except SolverError as exc:
            raise ResolverError(str(exc)) from exc

        nodes = [_node_from_solved(s) for s in result.packages]
        plain: dict[str, SemVer] = {}
        for n in nodes:
            plain.setdefault(n.name, n.version)

        return ResolutionPlan(
            nodes=nodes,
            chosen=plain,
            chosen_by_key=dict(result.chosen_by_key),
            notes=list(result.notes),
        )
