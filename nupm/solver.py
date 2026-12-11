"""Backtracking (conflict-correct) dependency solver for NUPM.

Version 1.0 shipped a greedy resolver: it walked requirements once, picked the
newest satisfying version for each package, and raised ``ResolverError`` the
instant a later requirement contradicted an earlier choice — even when an older
combination satisfied *every* requirement. That is a correctness bug for any
non-trivial graph.

This module implements depth-first search over candidate versions with
chronological backtracking. It:

* prefers the newest satisfying version at each decision point, so graphs that
  the greedy resolver already solved produce the *same* resolution;
* backtracks to an earlier decision when a deeper requirement conflicts, so
  satisfiable graphs the greedy resolver *rejected* now resolve;
* tracks the full accumulated constraint set per package and, on failure,
  raises a human-readable explanation of the unsatisfiable requirement set.

The solver is deliberately decoupled from the rest of NUPM: it exchanges only
plain data (``SolvedPackage``) and never imports ``resolver``/``cache``, which
keeps the dependency graph acyclic and makes it trivially unit-testable.
"""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass, field
from typing import Any

from .manifest import DependencySpec, SemVer, VersionConstraint

#: Package domains understood by the stack (mirrors ``manifest``).
KINDS = ("lang", "cabi", "model", "dataset", "crate", "python", "skill", "hardware")

#: Safety valve: bail out rather than run forever on a pathological graph.
DEFAULT_MAX_STEPS = 200_000


class SolverError(RuntimeError):
    """Raised when the requirement set is genuinely unsatisfiable."""


def node_key(kind: str, name: str) -> str:
    """Canonical kind-aware identity: ``<lowercase-kind>:<name>``.

    Names are kept verbatim: registries may treat case as significant.
    """
    return f"{(kind or 'lang').lower()}:{name}"


#: ``lookup(name, kind) -> {version_str: metadata_dict}``
LookupFn = Callable[[str, str], dict[str, Any]]


@dataclass
class SolvedPackage:
    """A single resolved package prior to handler-level adaptation."""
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
class SolveResult:
    """Topologically ordered resolution plus provenance notes."""
    packages: list[SolvedPackage]
    chosen_by_key: dict[str, SemVer]
    notes: list[str] = field(default_factory=list)


@dataclass
class _Conflict:
    key: str
    requirement: str
    source: str
    reason: str  # "not_found" | "no_version" | "conflict"

    @property
    def rank(self) -> int:
        # Fundamental problems (missing package) are reported ahead of a
        # transient version clash, which is the more actionable message.
        return {"not_found": 0, "no_version": 1, "conflict": 2}[self.reason]


def _normalize_dep_ref(ref: str, parent_kind: str) -> tuple[str, str]:
    """Split an optional ``kind:name`` dependency reference into (kind, name)."""
    if ":" in ref:
        maybe_kind, _, rest = ref.partition(":")
        if maybe_kind.lower() in KINDS and rest:
            return maybe_kind.lower(), rest
    return parent_kind, ref


def _peek_kind(versions: dict[str, Any], fallback: str) -> str:
    """Determine the authoritative kind of a package from any registry entry."""
    if isinstance(versions, dict):
        for meta in versions.values():
            if isinstance(meta, dict) and meta.get("kind"):
                return str(meta["kind"]).lower()
    return fallback


def _available_str(versions: dict[str, Any]) -> str:
    if not isinstance(versions, dict) or not versions:
        return "[]"
    return "[" + ", ".join(sorted(str(v) for v in versions)) + "]"


def _explain(conflicts: list[_Conflict], lookup: LookupFn) -> str:
    """Turn the recorded conflicts into an actionable, human-readable error."""
    if not conflicts:
        return ("Dependency resolution failed: no version combination satisfies "
                "the declared requirements.")

    worst = min(conflicts, key=lambda c: c.rank)

    if worst.reason == "not_found":
        return (f"Package '{worst.key}' not found in any registry or local cache "
                f"(required by {worst.source}, requirement '{worst.requirement}').")

    if worst.reason == "no_version":
        name = worst.key.split(":", 1)[-1]
        kind = worst.key.split(":", 1)[0]
        avail = _available_str(lookup(name, kind))
        return (f"No available version of '{worst.key}' satisfies requirement "
                f"'{worst.requirement}' (required by {worst.source}). "
                f"Available: {avail}")

    # conflict: an already-chosen version contradicts a later constraint.
    conflict_reqs = sorted({f"'{c.requirement}' (from {c.source})" for c in conflicts
                            if c.key == worst.key})
    name = worst.key.split(":", 1)[-1]
    kind = worst.key.split(":", 1)[0]
    avail = _available_str(lookup(name, kind))
    return (f"Version conflict for package '{worst.key}': no single version satisfies "
            f"all declared requirements - {'; '.join(conflict_reqs)}. "
            f"Available versions: {avail}. "
            f"Try relaxing one of the conflicting constraints in novium.json.")


class _SearchAborted(Exception):
    """Internal signal that the search-step budget was exhausted."""


def solve(
    roots: list[DependencySpec],
    lookup: LookupFn,
    kind_default: str = "lang",
    max_steps: int = DEFAULT_MAX_STEPS,
) -> SolveResult:
    """Resolve ``roots`` into a consistent, topologically ordered plan.

    ``lookup(name, kind)`` returns ``{version_str: metadata}``; metadata may
    carry ``kind``, ``source``/``url``, ``checksum``/``sha256`` and
    ``dependencies`` (a ``{name: requirement}`` map).
    """
    conflicts: list[_Conflict] = []
    steps = 0

    def make_req(spec: DependencySpec, parent_kind: str, source_label: str):
        kind = (spec.kind or kind_default).lower()
        versions = lookup(spec.name, kind)
        canonical = _peek_kind(versions, kind) if versions else kind
        key = node_key(canonical, spec.name)
        return (key, canonical, spec, source_label, versions)

    def add_constraint(constraints: dict[str, list[str]], key: str, req: str):
        new = {k: list(v) for k, v in constraints.items()}
        new.setdefault(key, []).append(req)
        return new

    def resolve_from(
        assign: dict[str, SolvedPackage],
        constraints: dict[str, list[str]],
        queue: list[tuple[str, str, DependencySpec, str, dict[str, Any]]],
    ) -> dict[str, SolvedPackage] | None:
        nonlocal steps
        steps += 1
        if steps > max_steps:
            raise _SearchAborted()
        if not queue:
            return dict(assign)

        key, kind, spec, source_label, versions = queue[0]
        rest = queue[1:]
        req = spec.requirement or "*"
        constraint = VersionConstraint(req)

        # Already chosen? It only has to satisfy the new requirement.
        if key in assign:
            if constraint.satisfies(assign[key].version):
                return resolve_from(assign, add_constraint(constraints, key, req), rest)
            conflicts.append(_Conflict(key, req, source_label, "conflict"))
            return None

        # Build the candidate set (newest-first preference preserved below).
        prior = constraints.get(key, [])
        candidates: list[tuple[SemVer, dict[str, Any]]] = []
        if versions:
            for v_str, meta in versions.items():
                if not isinstance(v_str, str):
                    continue
                try:
                    ver = SemVer.parse(v_str)
                except Exception:
                    continue
                if constraint.satisfies(ver) and all(
                    VersionConstraint(c).satisfies(ver) for c in prior
                ):
                    candidates.append((ver, meta if isinstance(meta, dict) else {}))
        elif spec.source or spec.options:
            # Local/unregistered source: synthesize a single pinned candidate.
            ver = SemVer.try_parse(req) or SemVer(1, 0, 0)
            candidates.append((ver, {}))
        else:
            conflicts.append(_Conflict(key, req, source_label, "not_found"))
            return None

        if not candidates:
            conflicts.append(_Conflict(key, req, source_label, "no_version"))
            return None

        candidates.sort(key=lambda t: t[0], reverse=True)

        for ver, entry in candidates:
            opts: dict[str, Any] = dict(entry)
            for k, v in spec.options.items():
                opts.setdefault(k, v)
            node = SolvedPackage(
                name=spec.name,
                version=ver,
                kind=str(entry.get("kind", kind)).lower() or kind,
                source=str(entry.get("source", entry.get("url", spec.source or ""))),
                checksum=str(entry.get("checksum", entry.get("sha256",
                            spec.options.get("sha256", "")))),
                dependencies=dict(entry.get("dependencies", {})),
                options=opts,
            )
            new_assign = dict(assign)
            new_assign[key] = node
            new_constraints = add_constraint(constraints, key, req)

            dep_items = []
            for sub_name, sub_req in node.dependencies.items():
                dep_kind, actual = _normalize_dep_ref(sub_name, node.kind)
                dep_spec = DependencySpec(name=actual, requirement=str(sub_req),
                                          kind=dep_kind)
                dep_items.append(make_req(dep_spec, dep_kind, f"{key}@{ver}"))

            result = resolve_from(new_assign, new_constraints, dep_items + rest)
            if result is not None:
                return result

        return None

    roots_queue = [make_req(spec, (spec.kind or kind_default).lower(), "root")
                   for spec in roots]

    try:
        assignment = resolve_from({}, {}, roots_queue)
    except _SearchAborted:
        raise SolverError(
            f"Dependency resolution exceeded {max_steps} search steps without a "
            f"solution - the requirement graph is likely unsatisfiable or pathological.") from None

    if assignment is None:
        raise SolverError(_explain(conflicts, lookup))

    # Provenance notes: packages constrained by more than one requirement.
    notes: list[str] = []
    for key, reqs in constraints_used(assignment).items():
        distinct = sorted(set(reqs))
        if len(distinct) > 1:
            node = assignment[key]
            notes.append(f"{key}: kept {node.version} (satisfies {', '.join(distinct)})")

    ordered = _topo_order(assignment)
    chosen_by_key = {k: n.version for k, n in assignment.items()}
    return SolveResult(packages=ordered, chosen_by_key=chosen_by_key, notes=notes)


def constraints_used(assignment: dict[str, SolvedPackage]) -> dict[str, list[str]]:
    """Reconstruct the requirements that touch each chosen package.

    Used only for provenance notes; a package is "constrained" by each distinct
    dependency requirement that points at it (plus its own root requirement is
    not tracked here).
    """
    used: dict[str, list[str]] = {}
    for node in assignment.values():
        for sub_name, sub_req in node.dependencies.items():
            dep_kind, actual = _normalize_dep_ref(sub_name, node.kind)
            used.setdefault(node_key(dep_kind, actual), []).append(str(sub_req))
    return used


def _topo_order(assignment: dict[str, SolvedPackage]) -> list[SolvedPackage]:
    """Topologically order the assignment; raise on cycles (as v1.0 did)."""
    graph: dict[str, set[str]] = {k: set() for k in assignment}
    for key, node in assignment.items():
        for sub_name in node.dependencies:
            dep_kind, actual = _normalize_dep_ref(sub_name, node.kind)
            target = node_key(dep_kind, actual)
            # Only fall back to a name match when the dependency did not specify
            # a kind; otherwise `cabi:b` could silently link to `lang:b`.
            if target not in assignment and ":" not in sub_name:
                for cand_key, cand in assignment.items():
                    if cand.name == actual:
                        target = cand_key
                        break
            if target in assignment:
                graph[key].add(target)

    ordered: list[SolvedPackage] = []
    visited: set[str] = set()

    def visit(n: str, path: list[str]) -> None:
        if n in path:
            cycle_str = " -> ".join([*path, n])
            raise SolverError(
                f"Circular dependency detected in package graph: {cycle_str}")
        if n not in visited and n in assignment:
            path.append(n)
            for dep in sorted(graph.get(n, set())):
                visit(dep, path)
            path.pop()
            visited.add(n)
            ordered.append(assignment[n])

    for name in sorted(assignment.keys()):
        if name not in visited:
            visit(name, [])

    return ordered
