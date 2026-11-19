"""Workspace orchestrator, multi-project dependency linker, and health auditor for Novium."""

from __future__ import annotations

import contextlib
import json
import re
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from .builders import BuildResult, ProjectBuilder
from .manifest import NoviumManifest

# Stress suite key (novium_stress) for each workspace member declared in novium.workspace.json.
_STRESS_SUITE_BY_MEMBER: dict[str, str] = {
    "language": "language",
    "runtime": "runtime",
    "emulator": "emulator",
    "aicompiler": "aicompiler",
    "virt": "virt",
    "rag": "rag",
    "ingester": "ingester",
    "mind": "mind",
    "lifestyle": "lifestyle",
    "upm": "pkgmanager",
    "test-framework": "testframework",
    "eda": "eda",
}


@dataclass
class WorkspaceMember:
    key: str
    path: Path
    manifest: NoviumManifest | None = None
    role: str = ""
    provides: list[str] = field(default_factory=list)
    depends_on: list[str] = field(default_factory=list)
    #: Optional members may be absent on a given checkout without failing the gate.
    optional: bool = False


@dataclass
class AuditFinding:
    severity: str  # CRITICAL, HIGH, MED, LOW, INFO
    title: str
    details: str
    location: str = ""


class WorkspaceManager:
    """Manages the full multi-project Novium software stack workspace."""

    def __init__(self, workspace_root: Path | str | None = None):
        self.root = self._find_workspace_root(workspace_root)
        self.config_path = self.root / "novium.workspace.json"
        self.config: dict[str, Any] = {}
        self.members: dict[str, WorkspaceMember] = {}
        self._load()

    @staticmethod
    def _find_workspace_root(start_dir: Path | str | None = None) -> Path:
        cand = Path(start_dir or Path.cwd()).resolve()
        for p in [cand, *cand.parents]:
            if (p / "novium.workspace.json").is_file():
                return p
        return cand

    def _load(self) -> None:
        if self.config_path.is_file():
            try:
                self.config = json.loads(self.config_path.read_text(encoding="utf-8"))
            except Exception:
                self.config = {}

        # Discover declared members
        raw_members = self.config.get("members", {})
        if not isinstance(raw_members, dict):
            raw_members = {}
        for key, info in raw_members.items():
            if not isinstance(info, dict):
                continue  # tolerate malformed member entries
            rel_path = info.get("path", key)
            p = (self.root / rel_path).resolve()
            m_obj = None
            if p.is_dir():
                with contextlib.suppress(Exception):
                    m_obj = NoviumManifest.load(p)

            self.members[key] = WorkspaceMember(
                key=key,
                path=p,
                manifest=m_obj,
                role=info.get("role", ""),
                provides=info.get("provides", []),
                depends_on=info.get("dependsOn", []) or info.get("depends_on", []),
                optional=bool(info.get("optional", False)),
            )

        registered_paths = {mem.path.resolve() for mem in self.members.values()}

        # Also auto-discover any folder in workspace root that has novium.json or CMakeLists
        for d in self.root.iterdir():
            if not d.is_dir() or d.name.startswith("."):
                continue
            try:
                resolved = d.resolve()
            except OSError:
                continue
            if resolved in registered_paths:
                continue
            if (d / "novium.json").is_file() or (d / "CMakeLists.txt").is_file() or (d / "Cargo.toml").is_file():
                try:
                    m = NoviumManifest.load(d)
                except Exception:
                    m = None
                key = d.name.lower().replace(" ", "_")
                self.members[key] = WorkspaceMember(key=key, path=d, manifest=m, role="discovered")
                registered_paths.add(resolved)

    def audit(self) -> list[AuditFinding]:
        """Perform full contract, version drift, and integrity audit across the workspace."""
        findings: list[AuditFinding] = []

        # 1. Check novium.workspace.json presence
        if not self.config_path.is_file():
            findings.append(AuditFinding(
                severity="HIGH",
                title="Missing novium.workspace.json",
                details="Workspace configuration file novium.workspace.json was not found.",
                location=str(self.root),
            ))

        # 2. Check README.md declared version synchronization
        readme_file = self.root / "README.md"
        if readme_file.is_file():
            text = readme_file.read_text(encoding="utf-8", errors="replace")
            # Extract pinned versions in README
            pinned = dict(re.findall(r"`(Runtime|Emulator|Language|GHE|NoviumMind)`\s+([0-9][^\s`]*)", text))
            key_map = {
                "runtime": "Runtime",
                "emulator": "Emulator",
                "language": "Language",
                "lifestyle": "GHE",
                "mind": "NoviumMind",
            }
            raw_members = self.config.get("members", {})
            if not isinstance(raw_members, dict):
                raw_members = {}
            for m_key, r_label in key_map.items():
                member_info = raw_members.get(m_key, {})
                declared = member_info.get("version") if isinstance(member_info, dict) else None
                stated = pinned.get(r_label)
                if declared and stated and str(declared) != str(stated):
                    findings.append(AuditFinding(
                        severity="MED",
                        title=f"Version drift in {r_label}",
                        details=f"README pins '{stated}', while novium.workspace.json declares '{declared}'.",
                        location="README.md / novium.workspace.json",
                    ))

        # 3. Check C ABI headers existence
        runtime_h = self.root / "Novium Runtime" / "include" / "novium_runtime_abi.h"
        if not runtime_h.is_file():
            findings.append(AuditFinding(
                severity="CRITICAL",
                title="Missing Runtime C ABI Header",
                details="novium_runtime_abi.h is the single source of truth for the stack and must exist.",
                location=str(runtime_h),
            ))

        emulator_h = self.root / "Novium Emulator" / "include" / "aiasm" / "aism.h"
        if not emulator_h.is_file():
            findings.append(AuditFinding(
                severity="HIGH",
                title="Missing Emulator AI-ISA Header",
                details="aism.h emulator ABI header was not found.",
                location=str(emulator_h),
            ))

        # 4. Check member presence, novium.json, and stress/nupm integration hooks
        for key, mem in self.members.items():
            if not mem.path.is_dir():
                findings.append(AuditFinding(
                    severity="INFO" if mem.optional else "HIGH",
                    title=(f"Optional member not present: {key}" if mem.optional
                           else f"Member directory missing: {key}"),
                    details=f"Declared path {mem.path} does not exist.",
                    location=str(self.config_path),
                ))
                continue

            manifest_path = mem.path / "novium.json"
            if not manifest_path.is_file():
                findings.append(AuditFinding(
                    severity="INFO" if mem.role == "discovered" else "MED",
                    title=f"Missing novium.json for {key}",
                    details="Every stack member must ship a novium.json manifest (run `nupm init` in the project).",
                    location=str(mem.path),
                ))
            elif mem.manifest is None:
                findings.append(AuditFinding(
                    severity="MED",
                    title=f"Invalid novium.json for {key}",
                    details="Manifest failed schema validation; see `nupm manifest` or NoviumManifest.validate().",
                    location=str(manifest_path),
                ))
            else:
                eco = mem.manifest.ecosystem or {}
                if not eco.get("stress"):
                    findings.append(AuditFinding(
                        severity="LOW",
                        title=f"No stress hook in {key} manifest",
                        details="Add ecosystem.stress with suite/command/report so STRESS_REPORT.md can be regenerated per project.",
                        location=str(manifest_path),
                    ))
                if key not in ("upm", "test-framework") and not eco.get("nupm"):
                    findings.append(AuditFinding(
                        severity="INFO",
                        title=f"No nupm hook in {key} manifest",
                        details="Add ecosystem.nupm with build/sync hints for workspace orchestration.",
                        location=str(manifest_path),
                    ))

            stress_report = mem.path / "STRESS_REPORT.md"
            if _STRESS_SUITE_BY_MEMBER.get(key) and not stress_report.is_file():
                findings.append(AuditFinding(
                    severity="INFO",
                    title=f"Missing STRESS_REPORT.md for {key}",
                    details="Run `python -m novium_stress --export-project-docs` after a campaign to materialize per-project reports.",
                    location=str(mem.path),
                ))

        tf = self.root / "Novium Test framework"
        if not tf.is_dir():
            findings.append(AuditFinding(
                severity="HIGH",
                title="Stress framework directory missing",
                details="Novium Test framework/ must exist for stack-wide quality gates.",
                location=str(tf),
            ))

        upm = self.root / "Novium Universal Package Manager"
        if not (upm / "novium-upm.py").is_file():
            findings.append(AuditFinding(
                severity="HIGH",
                title="Universal package manager entrypoint missing",
                details="Expected Novium Universal Package Manager/novium-upm.py (nupm CLI).",
                location=str(upm),
            ))

        return findings

    def sync(self) -> dict[str, Any]:
        """Cross-link workspace members and generate unified .novium-cdeps.json across stack."""
        rt_include = (self.root / "Novium Runtime" / "include").resolve()
        rt_build = (self.root / "Novium Runtime" / "build").resolve()
        emu_include = (self.root / "Novium Emulator" / "include").resolve()
        emu_build = (self.root / "Novium Emulator" / "build").resolve()

        includes = [str(rt_include), str(emu_include)]
        lib_dirs = [str(rt_build), str(emu_build)]
        libs = ["novium_runtime", "aism_emulator"]

        cdeps = {
            "schema_version": "1.0",
            "managed_by": "novium-upm",
            "workspace": str(self.root),
            "include_dirs": [i for i in includes if Path(i).exists()],
            "library_dirs": [lib for lib in lib_dirs if Path(lib).exists()],
            "libraries": libs,
        }

        # Write to every member that consumes native headers plus the root,
        # so each folder's stress + package integration reads the same roots.
        wrote: list[str] = []
        dests = {self.root}
        for mem in self.members.values():
            try:
                if mem.path.is_dir():
                    dests.add(mem.path.resolve())
            except OSError:
                continue
        for dest_dir in sorted(dests):
            try:
                target = dest_dir / ".novium-cdeps.json"
                target.write_text(json.dumps(cdeps, indent=2) + "\n", encoding="utf-8")
                wrote.append(str(target))
            except OSError:
                continue

        # Bootstrap PYTHONPATH for stress runner and other tools (editable nupm optional).
        upm_dir = self.root / "Novium Universal Package Manager"
        tf_dir = self.root / "Novium Test framework"
        py_paths: list[str] = []
        if upm_dir.is_dir():
            py_paths.append(str(upm_dir.resolve()))
        if tf_dir.is_dir():
            py_paths.append(str(tf_dir.resolve()))
        for extra in ("NoviumMind/noivum-mind main", "Novium Lifestyle/Gemma-Health-Edge--main",
                      "Novium RAG dataset compiler", "Novium dataset ingester"):
            cand = (self.root / extra).resolve()
            if cand.is_dir() and str(cand) not in py_paths:
                py_paths.append(str(cand))
        stack_novium = self.root / ".novium"
        stack_novium.mkdir(parents=True, exist_ok=True)
        (stack_novium / "python-path.txt").write_text(
            "\n".join(py_paths) + ("\n" if py_paths else ""),
            encoding="utf-8",
        )

        return {
            "status": "synchronized",
            "members": len(self.members),
            "linked_includes": cdeps["include_dirs"],
            "linked_libraries": cdeps["library_dirs"],
            "cdeps_written": wrote,
        }

    def build_all(self, profile: str = "release") -> dict[str, BuildResult]:
        """Build workspace components in proper dependency order."""
        order = ["runtime", "emulator", "language", "aicompiler", "virt"]
        results: dict[str, BuildResult] = {}

        for key in order:
            mem = self.members.get(key)
            if not mem or not mem.path.is_dir():
                continue
            res = ProjectBuilder.build(mem.path, profile=profile)
            results[key] = res

        return results

    def member_graph(self) -> dict[str, list[str]]:
        """Member-level dependency edges (member key -> member keys it needs).

        Edges come from two sources: a member manifest depending on a package
        that another member *provides* (or whose ``name`` matches), and an
        explicit ``dependsOn`` list in ``novium.workspace.json``.
        """
        provider: dict[str, str] = {}
        for key, mem in self.members.items():
            provider.setdefault(key.lower(), key)
            if mem.manifest:
                provider.setdefault(str(mem.manifest.name).lower(), key)
            for provided in (mem.provides or []):
                provider[str(provided).lower()] = key

        edges: dict[str, list[str]] = {}
        for key, mem in self.members.items():
            deps: set[str] = set()
            if mem.manifest:
                for spec in mem.manifest.all_dependencies():
                    tgt = provider.get(str(spec.name).lower())
                    if tgt and tgt != key:
                        deps.add(tgt)
            for declared in (mem.depends_on or []):
                name = str(declared)
                tgt = provider.get(name.lower()) or (name if name in self.members else None)
                if tgt and tgt != key:
                    deps.add(tgt)
            edges[key] = sorted(deps)
        return edges

    def build_selected(self, keys: list[str],
                       profile: str = "release") -> dict[str, BuildResult]:
        """Build a specific subset of members (no fixed ordering)."""
        results: dict[str, BuildResult] = {}
        for key in keys:
            mem = self.members.get(key)
            if not mem or not mem.path.is_dir():
                continue
            results[key] = ProjectBuilder.build(mem.path, profile=profile)
        return results

    def topo_order(self) -> list[str]:
        """Members in dependency order (dependencies before dependents)."""
        edges = self.member_graph()
        order: list[str] = []
        visited: set[str] = set()
        temp: set[str] = set()

        def visit(node: str) -> None:
            if node in visited or node not in edges:
                return
            if node in temp:  # cycle: break it deterministically
                return
            temp.add(node)
            for dep in sorted(edges.get(node, [])):
                visit(dep)
            temp.discard(node)
            visited.add(node)
            order.append(node)

        for key in sorted(edges):
            visit(key)
        return order

    def _render_graph(self, edges: dict[str, list[str]], fmt: str) -> str:
        if fmt == "json":
            return json.dumps({"members": edges}, indent=2, sort_keys=True)
        if fmt == "mermaid":
            lines = ["graph LR"]
            for node in sorted(edges):
                lines.append(f"  {node}[{node}]")
            for node in sorted(edges):
                for dep in edges[node]:
                    lines.append(f"  {node} --> {dep}")
            return "\n".join(lines) + "\n"
        # dot (default)
        lines = ["digraph novium_workspace {"]
        lines.append('  rankdir=LR;')
        for node in sorted(edges):
            lines.append(f'  "{node}";')
        for node in sorted(edges):
            for dep in edges[node]:
                lines.append(f'  "{node}" -> "{dep}";')
        lines.append("}")
        return "\n".join(lines) + "\n"
