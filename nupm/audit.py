"""Offline-safe vulnerability advisories for the ``nupm audit`` command.

Advisories are OSV-inspired records matched against locked packages. The
default source is a small *bundled* set so the audit works with no network at
all; extra and override sources are read from a JSON file named by
``--advisories`` or the ``NOVIUM_ADVISORIES`` environment variable.

Record shape (a list, or ``{"advisories": [...]}``)::

    {
      "id": "NOVIUM-2024-0001",
      "package": "libcore",        # plain, kind-unaware name
      "kind": "lang",              # optional; restrict to one package kind
      "affected": "<0.1.1",        # any VersionConstraint expression
      "severity": "high",
      "summary": "…",
      "fixed": "0.1.1",
      "references": ["https://…"]
    }
"""
from __future__ import annotations

import json
import os
from pathlib import Path
from typing import Any

from .lockfile import Lockfile
from .manifest import VersionConstraint

#: Starter set shipped with NUPM so audits are useful with no network access.
#: These are illustrative NUPM-ecosystem records, not real CVEs.
BUNDLED_ADVISORIES: list[dict[str, Any]] = [
    {
        "id": "NOVIUM-2024-0001",
        "package": "libcore",
        "kind": "lang",
        "affected": "<0.1.1",
        "severity": "high",
        "summary": "Heap overflow while parsing malformed core modules.",
        "fixed": "0.1.1",
        "references": ["https://novium.dev/advisories/NOVIUM-2024-0001"],
    },
    {
        "id": "NOVIUM-2024-0002",
        "package": "novium-runtime",
        "kind": "cabi",
        "affected": ">=1.0.0, <1.0.2",
        "severity": "critical",
        "summary": "Sandbox escape via crafted ABI jump table.",
        "fixed": "1.0.2",
        "references": ["https://novium.dev/advisories/NOVIUM-2024-0002"],
    },
]


class AuditError(RuntimeError):
    """Raised when an advisory source cannot be read or parsed."""


def _advisory_paths(explicit: str = "") -> list[Path]:
    paths: list[Path] = []
    if explicit:
        paths.append(Path(explicit))
    env = os.environ.get("NOVIUM_ADVISORIES", "").strip()
    if env and env not in {str(p) for p in paths}:
        paths.append(Path(env))
    return paths


def load_advisories(explicit: str = "") -> list[dict[str, Any]]:
    """Return bundled advisories plus any from ``explicit`` / the env var."""
    entries: list[dict[str, Any]] = [dict(a) for a in BUNDLED_ADVISORIES]
    for path in _advisory_paths(explicit):
        try:
            data = json.loads(path.read_text(encoding="utf-8"))
        except Exception as exc:
            raise AuditError(f"could not read advisories from {path}: {exc}") from exc
        if isinstance(data, dict):
            data = data.get("advisories", [])
        if not isinstance(data, list):
            raise AuditError(f"advisories in {path} must be a JSON list")
        entries.extend(item for item in data if isinstance(item, dict))
    return entries


def scan(lock: Lockfile, advisories: list[dict[str, Any]] | None = None) -> list[dict[str, Any]]:
    """Return findings for every locked package matched by an advisory."""
    if advisories is None:
        advisories = load_advisories()
    findings: list[dict[str, Any]] = []
    for key, entry in sorted(lock.packages.items()):
        base = key.split(":", 1)[-1]
        for adv in advisories:
            if str(adv.get("package", "")).split(":", 1)[-1] != base:
                continue
            kind = adv.get("kind")
            if kind and kind != entry.kind:
                continue
            affected = str(adv.get("affected", "") or "*")
            try:
                constraint = VersionConstraint(affected)
            except Exception:
                # A malformed range must not silently hide a vulnerability.
                constraint = VersionConstraint("*")
            if not constraint.satisfies(entry.version):
                continue
            findings.append({
                "id": str(adv.get("id", "?")),
                "package": base,
                "version": str(entry.version),
                "kind": entry.kind,
                "severity": str(adv.get("severity", "unknown")),
                "summary": str(adv.get("summary", "")),
                "affected": affected,
                "fixed": str(adv.get("fixed", "")),
                "references": list(adv.get("references", []) or []),
            })
    return findings
