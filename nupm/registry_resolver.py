"""Registry-aware dependency resolver for NUPM.

Resolves dependencies against a remote registry (or local directory registry)
and produces a deterministic lockfile. Combines the package registry client,
the backtracking solver, and the lockfile writer into a single workflow.

Usage:

    from nupm.registry_resolver import resolve_and_lock

    result = resolve_and_lock(
        registry_url="https://registry.novium-lang.dev",
        requirements={"nmath": "^1.0.0", "net": "~2.0.0"},
    )
    result.lockfile.save()  # writes novium.lock.json
"""

from __future__ import annotations

from pathlib import Path
from typing import Any

from .lockfile import LockEntry, Lockfile
from .manifest import DependencySpec
from .registry import PackageRegistry
from .solver import SolveResult, solve


class RegistryResolver:
    """Resolve dependencies against a Novium package registry.

    Combines the registry client (for fetching package metadata) with the
    backtracking solver (for dependency resolution) to produce a deterministic
    lockfile.
    """

    def __init__(
        self,
        registry_url: str,
        trust_store: Any | None = None,
        require_signature: bool = False,
        headers: dict[str, str] | None = None,
    ):
        self.registry_url = registry_url
        self.trust_store = trust_store
        self.require_signature = require_signature
        self.headers = headers or {}
        self.registry = PackageRegistry(
            registry_url=registry_url,
            trust_store=trust_store,
            require_signature=require_signature,
            headers=headers,
        )
        self._index_cache: dict[str, Any] | None = None

    def _index(self) -> dict[str, Any]:
        """Load and cache the registry index."""
        if self._index_cache is None:
            # Construct the full index URL from the registry base URL
            base = self.registry_url
            if not base:
                self._index_cache = {"packages": {}}
                return self._index_cache
            index_url = base if base.endswith("/index.json") else base.rstrip("/") + "/index.json"
            registry = PackageRegistry(
                registry_url=index_url,
                trust_store=self.trust_store,
                require_signature=self.require_signature,
                headers=self.headers,
            )
            self._index_cache = registry.load_index()
        return self._index_cache

    def _lookup(
        self, name: str, kind: str = "lang"
    ) -> dict[str, Any]:
        """Look up all versions of a package from the registry.

        Returns a dict mapping version strings to metadata dicts, suitable
        for the solver's lookup function.
        """
        index = self._index()
        packages = index.get("packages", {})
        versions = packages.get(name, {})

        # Build a lookup dict: version_str -> {name, version, kind, source, sha256, ...}
        result: dict[str, Any] = {}
        for ver_str, entry in versions.items():
            result[ver_str] = {
                "name": name,
                "version": ver_str,
                "kind": entry.get("kind", kind),
                "source": entry.get("url", ""),
                "sha256": entry.get("sha256", ""),
                "dependencies": entry.get("dependencies", {}),
                "options": entry.get("options", {}),
            }
        return result

    def resolve(
        self,
        requirements: dict[str, str],
        kind: str = "lang",
    ) -> SolveResult:
        """Resolve a set of requirements against the registry.

        Args:
            requirements: Dict of package name -> version constraint (e.g.
                {"nmath": "^1.0.0", "net": "~2.0.0"}).
            kind: Package kind (lang, cabi, model, etc.).

        Returns:
            A SolveResult from the solver.

        Raises:
            SolverError: If the requirements are unsatisfiable.
            RegistryError: If the registry cannot be reached.
        """

        def lookup(name: str, kind_param: str) -> dict[str, Any]:
            return self._lookup(name, kind_param)

        roots = [
            DependencySpec(name=name, requirement=req, kind=kind)
            for name, req in requirements.items()
        ]

        return solve(roots=roots, lookup=lookup, kind_default=kind)

    def resolve_and_lock(
        self,
        requirements: dict[str, str],
        kind: str = "lang",
        output_path: Path | str | None = None,
    ) -> Lockfile:
        """Resolve dependencies and write a lockfile.

        Args:
            requirements: Dict of package name -> version constraint.
            kind: Package kind.
            output_path: Path to write the lockfile (defaults to
                novium.lock.json in the current directory).

        Returns:
            The Lockfile object.
        """
        result = self.resolve(requirements, kind=kind)

        lockfile = Lockfile(
            packages={
                solved.name: LockEntry(
                    name=solved.name,
                    version=solved.version,
                    kind=solved.kind,
                    source=solved.source,
                    checksum=solved.checksum,
                    dependencies=dict(solved.dependencies),
                    options=dict(solved.options),
                )
                for solved in result.packages
            },
        )

        if output_path is None:
            output_path = Path.cwd() / "novium.lock.json"

        lockfile.save(Path(output_path))
        return lockfile


def resolve_and_lock(
    registry_url: str,
    requirements: dict[str, str],
    kind: str = "lang",
    output_path: Path | str | None = None,
    trust_store: Any | None = None,
    require_signature: bool = False,
) -> Lockfile:
    """Convenience function: resolve dependencies and write a lockfile.

    Args:
        registry_url: URL of the Novium package registry.
        requirements: Dict of package name -> version constraint.
        kind: Package kind.
        output_path: Path to write the lockfile.
        trust_store: Optional trust store for signature verification.
        require_signature: If True, require signed packages.

    Returns:
        The Lockfile object.

    Example:

        lockfile = resolve_and_lock(
            "https://registry.novium-lang.dev",
            {"nmath": "^1.0.0", "net": "~2.0.0"},
        )
        print(lockfile.to_json())
    """
    resolver = RegistryResolver(
        registry_url=registry_url,
        trust_store=trust_store,
        require_signature=require_signature,
    )
    return resolver.resolve_and_lock(
        requirements=requirements,
        kind=kind,
        output_path=output_path,
    )


def verify_lockfile(
    lockfile_path: Path | str,
    registry_url: str,
    trust_store: Any | None = None,
    require_signature: bool = False,
) -> tuple[bool, list[str]]:
    """Verify a lockfile against the registry.

    Checks that every package in the lockfile still exists in the registry
    with the same version and checksum.

    Returns:
        (all_ok, list_of_problems)
    """
    lockfile = Lockfile.load(lockfile_path)
    if lockfile is None:
        return False, [f"Lockfile not found or invalid: {lockfile_path}"]

    registry = PackageRegistry(
        registry_url=registry_url,
        trust_store=trust_store,
        require_signature=require_signature,
    )
    index = registry.load_index()
    packages = index.get("packages", {})

    problems: list[str] = []
    all_ok = True

    for name, entry in lockfile.packages.items():
        pkg_versions = packages.get(name, {})
        version_str = str(entry.version)
        if version_str not in pkg_versions:
            problems.append(f"{name}@{version_str}: not found in registry")
            all_ok = False
            continue

        registry_entry = pkg_versions[version_str]
        if registry_entry.get("sha256") != entry.checksum:
            problems.append(
                f"{name}@{version_str}: checksum mismatch "
                f"(lockfile: {entry.checksum}, registry: {registry_entry.get('sha256')})"
            )
            all_ok = False

    return all_ok, problems
