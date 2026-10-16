"""Host-target detection and platform-tag artifact selection for NUPM.

Real distribution means shipping (or building) the *right* bytes for the host:
an Apple-Silicon laptop, an Intel Linux CI runner and a Windows workstation do
not share binaries. This module is the single source of truth for "what is the
host?" and "which artifact fits it?".

It is intentionally stdlib-only so it can be imported from anywhere (lockfile,
registry, CLI) without creating import cycles.

Artifact model (a dict in a registry entry's ``artifacts`` list)::

    {
      "kind": "binary" | "wheel" | "sdist",   # default inferred from url suffix
      "url":  "https://.../foo-1.0.0-win_amd64.nupkg",
      "sha256": "…",
      "platform": "win_amd64",   # wheel-style platform tag, or "any"
      "python": "cp313",          # optional interpreter tag
      "os": "windows",            # optional coarse match
      "arch": "x86_64"            # optional coarse match
    }
"""

from __future__ import annotations

import platform as _platform
import sys
from dataclasses import dataclass, field
from typing import Any, Optional

#: Platform tag that matches every host (pure-Python / universal binary).
UNIVERSAL_TAG = "any"

#: Coarse artifact kinds, best (most specific) first.
BINARY = "binary"
WHEEL = "wheel"
SDIST = "sdist"

_KIND_RANK = {BINARY: 30, WHEEL: 30, SDIST: 5}

_SOURCE_SUFFIXES = (".tar.gz", ".tgz", ".tar.bz2", ".tar.xz", ".zip.src", ".src.tar.gz")


def host_os() -> str:
    """Coarse, stable OS name: ``windows`` | ``linux`` | ``macos`` | other."""
    p = sys.platform
    if p.startswith("win"):
        return "windows"
    if p == "darwin":
        return "macos"
    if p.startswith("linux"):
        return "linux"
    return p


def host_arch() -> str:
    """Normalized CPU architecture (``x86_64``, ``arm64``, ``i686``, ...)."""
    m = (_platform.machine() or "").lower()
    aliases = {
        "amd64": "x86_64",
        "x64": "x86_64",
        "aarch64": "arm64",
        "arm64": "arm64",
        "x86": "i686",
        "i386": "i686",
        "i486": "i686",
        "i586": "i686",
    }
    return aliases.get(m, m or "unknown")


def python_tag() -> str:
    """CPython interpreter tag such as ``cp313`` (falls back to ``py3``)."""
    impl = "cp" if _platform.python_implementation() == "CPython" else "py"
    info = sys.version_info
    return f"{impl}{info.major}{info.minor}"


def python_abi_tag() -> str:
    """Best-effort ABI tag; ``none`` when we cannot introspect it cheaply."""
    for name in ("PYTHON_ABI_TAG",):
        import os
        val = os.environ.get(name)
        if val:
            return val
    info = sys.version_info
    return f"cp{info.major}{info.minor}"


def host_platform() -> str:
    """``os-arch`` identity used as the lockfile platform marker."""
    return f"{host_os()}-{host_arch()}"


def host_tags() -> set[str]:
    """Wheel-style platform tags that match this host (most specific first is
    not ordered here; ranking is handled in :func:`match_artifact`)."""
    os_name = host_os()
    arch = host_arch()
    tags: set[str] = {UNIVERSAL_TAG}

    if os_name == "windows":
        win_arch = {"x86_64": "win_amd64", "arm64": "win_arm64",
                    "i686": "win32"}.get(arch, f"win_{arch}")
        tags.update({win_arch, "win32", "win_amd64", "win_arm64"})
    elif os_name == "macos":
        if arch == "arm64":
            tags.update({"macosx_11_0_arm64", "macosx_12_0_arm64",
                         "macosx_13_0_arm64", "macosx_14_0_arm64"})
        else:
            tags.update({"macosx_10_9_x86_64", "macosx_10_15_x86_64",
                         "macosx_11_0_x86_64", "macosx_12_0_x86_64"})
    elif os_name == "linux":
        if arch == "x86_64":
            tags.update({
                "manylinux_2_17_x86_64", "manylinux_2_28_x86_64",
                "manylinux2014_x86_64", "manylinux1_x86_64",
                "manylinux2010_x86_64", "musllinux_1_2_x86_64",
                "linux_x86_64",
            })
        elif arch == "arm64":
            tags.update({"manylinux_2_17_aarch64", "manylinux_2_28_aarch64",
                         "manylinux2014_aarch64", "linux_aarch64"})
    return tags


def host_identity() -> dict[str, Any]:
    """Full host descriptor, embedded into lockfiles and ``nupm env`` output."""
    return {
        "os": host_os(),
        "arch": host_arch(),
        "platform": host_platform(),
        "python": python_tag(),
        "tags": sorted(host_tags()),
    }


@dataclass
class ArtifactMatch:
    artifact: dict[str, Any]
    score: int
    reason: str
    source: bool = False  # True when the match is a source distribution


def _kind_of(artifact: dict[str, Any]) -> str:
    kind = str(artifact.get("kind", "")).lower()
    if kind in (BINARY, WHEEL, SDIST):
        return kind
    url = str(artifact.get("url", "")).lower()
    if url.endswith(_SOURCE_SUFFIXES) or url.endswith(".tar.gz"):
        return SDIST
    return BINARY


def _artifact_tags(artifact: dict[str, Any]) -> set[str]:
    tags: set[str] = set()
    plat = artifact.get("platform")
    if isinstance(plat, str) and plat:
        tags.add(plat.lower())
    for t in artifact.get("tags", []) or []:
        if isinstance(t, str) and t:
            tags.add(t.lower())
    return tags


def match_artifact(artifact: dict[str, Any], host: set[str]) -> Optional[ArtifactMatch]:
    """Score a single artifact against the host tag set (``None`` = unusable)."""
    kind = _kind_of(artifact)
    if kind == SDIST:
        return ArtifactMatch(artifact, _KIND_RANK[SDIST] + 1,
                             "source distribution (build from source)", source=True)

    tags = _artifact_tags(artifact)
    # Coarse os/arch fields are also accepted.
    if artifact.get("os") and artifact.get("arch"):
        tags.add(f"{artifact['os']}-{artifact['arch']}".lower())
        if str(artifact.get("os")).lower() == host_os() and \
           str(artifact.get("arch")).lower() == host_arch():
            tags.add(UNIVERSAL_TAG)  # coarse exact match == best

    py = str(artifact.get("python", "")).lower()
    py_ok = (not py) or py in (python_tag(), f"py{sys.version_info.major}",
                               f"py{sys.version_info.major}{sys.version_info.minor}",
                               "py3", "py2.py3")

    matched = tags & host
    if not matched:
        return None
    if not py_ok:
        # Right platform, wrong interpreter — only useful via a rebuild.
        return ArtifactMatch(artifact, _KIND_RANK[kind] - 20,
                             f"interpreter mismatch (artifact {py})", source=False)
    if UNIVERSAL_TAG in tags and len(tags) == 1:
        score = _KIND_RANK[kind] + 10
        why = "universal artifact"
    else:
        score = _KIND_RANK[kind] + 100
        why = f"platform match on {sorted(matched)[0]}"
    return ArtifactMatch(artifact, score, why, source=False)


def select_artifact(
    artifacts: list[dict[str, Any]] | None,
    host: set[str] | None = None,
    allow_source: bool = True,
) -> Optional[ArtifactMatch]:
    """Choose the best artifact for the host.

    Priority: exact platform binary/wheel > universal wheel > source distribution
    (only when ``allow_source``). Returns ``None`` when nothing fits.
    """
    if not artifacts:
        return None
    tags = host if host is not None else host_tags()
    best: Optional[ArtifactMatch] = None
    for art in artifacts:
        if not isinstance(art, dict):
            continue
        m = match_artifact(art, tags)
        if m is None:
            continue
        if m.source and not allow_source:
            continue
        if best is None or m.score > best.score:
            best = m
    return best
