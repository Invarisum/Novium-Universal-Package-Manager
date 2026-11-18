"""Security & consistency hardening gate for Novium Universal Package Manager v1.0.

`nupm harden` (alias `nupm h`) audits a project folder and fails on
CRITICAL/HIGH findings. Checks:

1. Manifest exists, parses, and passes schema validation.
2. Lockfile exists, checksums are coherent, fingerprint matches manifest.
3. Declared shell commands (build/run/test/sync) are sane: no NUL bytes,
   no embedded newlines, bounded length, no obviously-malicious patterns.
4. Global package cache is not corrupt.
5. Workspace audit findings (CRITICAL/HIGH fail, MED warns).
6. Registry URL scheme is allow-listed (http/https/file only).
"""
from __future__ import annotations

import json
import re
from dataclasses import dataclass, field
from pathlib import Path

from .manifest import ManifestError, NoviumManifest

COMMAND_MAX_LEN = 4096
# Conservative deny-list for manifest-declared commands. We allow `&&`, pipes
# and normal build flags; we flag only clearly-malicious payloads.
_SUSPICIOUS = [
    re.compile(r"\birm\b.+\|\s*iex", re.IGNORECASE),          # PowerShell download-exec
    re.compile(r"\bcurl\b.+\|\s*(ba)?sh\b", re.IGNORECASE),    # pipe-to-shell
    re.compile(r"rm\s+-rf\s+/\s*(\s|$)"),                      # root wipe
    re.compile(r"del\s+/[a-z]*[sq][a-z]*\s+[a-z]:\\?\s*$", re.IGNORECASE),  # drive wipe
    re.compile(r":\(\)\s*\{.*\};\s*:"),                        # fork bomb
]

_ALLOWED_SCHEMES = ("http://", "https://", "file://")

#: Declarative IaC files this gate understands. Absent files are skipped, so
#: the check is a no-op for ordinary user projects.
IAC_FILES = ("pixi.toml", "pyproject.toml", "docker-compose.yml", "Dockerfile")


def _load_toml(path: Path) -> dict:
    try:
        import tomllib  # Python >= 3.11
    except ModuleNotFoundError:  # pragma: no cover - older interpreters
        import tomli as tomllib  # type: ignore
    with path.open("rb") as fh:
        return tomllib.load(fh)


def audit_iac(project_dir: Path) -> list[Finding]:
    """Validate declarative Infrastructure-as-Code files *if present*.

    This gives the project a machine-checkable answer for its IaC without
    requiring the `pixi` binary to be installed: the TOML/YAML is parsed and
    its required structure asserted here, while `docker compose config`
    remains the authoritative Docker check in CI.
    """
    out: list[Finding] = []
    p = Path(project_dir)

    pixi = p / "pixi.toml"
    if pixi.is_file():
        try:
            data = _load_toml(pixi)
        except Exception as exc:
            out.append(Finding("HIGH", "pixi.toml", f"invalid TOML: {exc}"))
        else:
            proj = data.get("project")
            if not isinstance(proj, dict) or not proj.get("name"):
                out.append(Finding("HIGH", "pixi.toml", "[project].name is required"))
            tasks = data.get("tasks")
            if not isinstance(tasks, dict) or not tasks:
                out.append(Finding("MED", "pixi.toml", "[tasks] is empty"))
            else:
                for name, cmd in tasks.items():
                    if not isinstance(cmd, str) or not cmd.strip():
                        out.append(Finding("HIGH", "pixi.toml",
                                           f"task '{name}' must be a non-empty string"))

    pyproj = p / "pyproject.toml"
    if pyproj.is_file():
        try:
            data = _load_toml(pyproj)
        except Exception as exc:
            out.append(Finding("HIGH", "pyproject.toml", f"invalid TOML: {exc}"))
        else:
            if "project" not in data and "build-system" not in data:
                out.append(Finding("MED", "pyproject.toml",
                                   "neither [project] nor [build-system] present"))

    compose = p / "docker-compose.yml"
    if compose.is_file():
        try:
            import yaml
            data = yaml.safe_load(compose.read_text(encoding="utf-8")) or {}
            if not isinstance(data, dict) or not isinstance(data.get("services"), dict):
                out.append(Finding("HIGH", "docker-compose.yml",
                                   "missing top-level 'services' mapping"))
        except ImportError:
            pass  # PyYAML absent; `docker compose config` still guards this in CI.
        except Exception as exc:
            out.append(Finding("HIGH", "docker-compose.yml", f"invalid YAML: {exc}"))

    dockerfile = p / "Dockerfile"
    if dockerfile.is_file():
        text = dockerfile.read_text(encoding="utf-8", errors="replace")
        if not re.search(r"(?im)^\s*FROM\s+\S", text):
            out.append(Finding("HIGH", "Dockerfile", "no FROM instruction"))
    return out


@dataclass
class Finding:
    severity: str  # CRITICAL, HIGH, MED, LOW
    title: str
    details: str


@dataclass
class HardeningReport:
    findings: list[Finding] = field(default_factory=list)
    passes: list[str] = field(default_factory=list)

    def add(self, severity: str, title: str, details: str) -> None:
        self.findings.append(Finding(severity, title, details))

    def ok(self, label: str) -> None:
        self.passes.append(label)

    @property
    def failed(self) -> bool:
        return any(f.severity in ("CRITICAL", "HIGH") for f in self.findings)


def audit_commands(commands: dict[str, str]) -> list[Finding]:
    """Validate manifest-declared shell commands (name -> command string)."""
    out: list[Finding] = []
    for name, cmd in commands.items():
        if not isinstance(cmd, str):
            out.append(Finding("HIGH", f"command '{name}'",
                               f"must be a string, got {type(cmd).__name__}"))
            continue
        if "\x00" in cmd:
            out.append(Finding("HIGH", f"command '{name}'",
                               "contains a NUL byte"))
        if "\n" in cmd or "\r" in cmd:
            out.append(Finding("HIGH", f"command '{name}'",
                               "contains embedded newline (command injection risk)"))
        if len(cmd) > COMMAND_MAX_LEN:
            out.append(Finding("MED", f"command '{name}'",
                               f"length {len(cmd)} exceeds {COMMAND_MAX_LEN}"))
        for pat in _SUSPICIOUS:
            if pat.search(cmd):
                out.append(Finding("HIGH", f"command '{name}'",
                                   f"suspicious payload matches {pat.pattern!r}"))
                break
    return out


def _collect_commands(manifest_dict: dict) -> dict[str, str]:
    cmds: dict[str, str] = {}
    eco = manifest_dict.get("ecosystem", {}) or {}
    nupm = eco.get("nupm", {}) or {}
    for key in ("build", "run", "start", "sync", "install", "stress",
                "test", "lint", "clean", "docs"):
        val = nupm.get(key, "")
        if isinstance(val, str) and val:
            cmds[f"ecosystem.nupm.{key}"] = val
    build_cfg = manifest_dict.get("build", {}) or {}
    if isinstance(build_cfg.get("command"), str) and build_cfg["command"]:
        cmds["build.command"] = build_cfg["command"]
    return cmds


def harden_project(project_dir: Path, registry_url: str = "",
                   workspace_audit: bool = True) -> HardeningReport:
    """Run all hardening checks for project_dir (never raises)."""
    from .lockfile import Lockfile
    from .smart import _lock_path, manifest_fingerprint

    rep = HardeningReport()
    p = Path(project_dir).resolve()

    # 1. Manifest
    try:
        m = NoviumManifest.load(p)
        m.validate()
        rep.ok(f"manifest: {m.name}@{m.version} (kind={m.kind})")
    except ManifestError as exc:
        rep.add("CRITICAL", "manifest", str(exc))
        return rep

    # 2. Lockfile + fingerprint
    lock = Lockfile.load(p)
    if lock is None:
        rep.add("MED", "lockfile", "missing (run `nupm i` to create)")
    else:
        problems = lock.verify_checksums()
        for prob in problems:
            rep.add("HIGH", "lockfile", prob)
        if not problems:
            rep.ok(f"lockfile: {len(lock.packages)} package(s), checksums coherent")
        try:
            lf = _lock_path(p)
            raw = json.loads(lf.read_text(encoding="utf-8")) if lf and lf.is_file() else {}
            locked_fp = str(raw.get("manifestFingerprint", ""))
            if locked_fp and locked_fp != manifest_fingerprint(p):
                rep.add("MED", "lockfile", "fingerprint stale vs manifest (run `nupm i`)")
        except Exception:
            pass

    # 3. Command audit
    try:
        mf = p / "novium.json"
        raw_m = json.loads((mf if mf.is_file() else p / "nupm.json").read_text(encoding="utf-8"))
    except Exception:
        raw_m = {}
    cmds = _collect_commands(raw_m)
    cmd_findings = audit_commands(cmds)
    if cmd_findings:
        rep.findings.extend(cmd_findings)
    else:
        rep.ok(f"commands: {len(cmds)} declared, all sane")

    # 4. Cache integrity
    try:
        from .cache import PackageCache
        result = PackageCache().verify()
        if result["corrupt"]:
            for label in result["corrupt"]:
                rep.add("CRITICAL", "cache", f"corrupt entry: {label}")
        else:
            rep.ok("cache: no corruption")
    except Exception as exc:
        rep.add("MED", "cache", f"verify skipped: {exc}")

    # 5. Workspace audit
    if workspace_audit:
        try:
            from .workspace import WorkspaceManager
            for f in WorkspaceManager(p).audit():
                if f.severity in ("CRITICAL", "HIGH", "MED"):
                    rep.add(f.severity, f"workspace: {f.title}", f.details)
        except Exception:
            pass

    # 6. Registry scheme allow-list (plain local paths have no scheme and are OK)
    import os
    import urllib.parse
    reg = registry_url or os.environ.get("NOVIUM_REGISTRY", "")
    if reg:
        scheme = urllib.parse.urlparse(reg).scheme.lower()
        # len>1: a single-char "scheme" is a Windows drive letter (C:\...).
        bad = scheme and len(scheme) > 1 and scheme not in ("http", "https", "file")
        if bad:
            rep.add("HIGH", "registry", f"scheme not allowed: {reg!r} "
                                        "(use http:// https:// file:// or a local path)")
        else:
            rep.ok(f"registry: {reg}")

    # 7. Infrastructure as Code (validated in-tree when declared)
    iac_findings = audit_iac(p)
    if iac_findings:
        rep.findings.extend(iac_findings)
    else:
        declared = [f for f in IAC_FILES if (p / f).is_file()]
        if declared:
            rep.ok(f"IaC: {', '.join(declared)} valid")

    return rep


def render_report(rep: HardeningReport) -> str:
    lines = ["nupm harden v1.0 — security & consistency gate"]
    for label in rep.passes:
        lines.append(f"  [OK]   {label}")
    for f in rep.findings:
        lines.append(f"  [{f.severity}] {f.title}: {f.details}")
    n_crit = sum(1 for f in rep.findings if f.severity == "CRITICAL")
    n_high = sum(1 for f in rep.findings if f.severity == "HIGH")
    n_med = sum(1 for f in rep.findings if f.severity == "MED")
    verdict = "FAIL" if rep.failed else "PASS"
    lines.append(f"Summary: {n_crit} critical, {n_high} high, {n_med} medium "
                 f"-> {verdict}")
    return "\n".join(lines)

