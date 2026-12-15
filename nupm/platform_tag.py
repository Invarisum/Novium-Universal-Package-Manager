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

import os
import platform as _platform
import sys
from dataclasses import dataclass
from typing import Any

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
    """Interpreter tag such as ``cp313`` (``pp310`` on PyPy, ``py3`` otherwise)."""
    impl = _platform.python_implementation()
    if impl == "CPython":
        prefix = "cp"
    elif impl == "PyPy":
        prefix = "pp"
    else:
        prefix = "py"
    info = sys.version_info
    return f"{prefix}{info.major}{info.minor}"


def python_abi_tag() -> str:
    """Best-effort ABI tag; ``none`` when we cannot introspect it cheaply."""
    for name in ("PYTHON_ABI_TAG",):
        val = os.environ.get(name)
        if val:
            return val
    info = sys.version_info
    prefix = {"CPython": "cp", "PyPy": "pp"}.get(
        _platform.python_implementation(), "py")
    return f"{prefix}{info.major}{info.minor}"


def linux_libc() -> str:
    """Linux C library family: ``glibc`` (default) or ``musl`` (Alpine)."""
    override = os.environ.get("NOVIUM_LIBC", "").strip().lower()
    if override in ("glibc", "musl"):
        return override
    if host_os() != "linux":
        return "unknown"
    if os.path.exists("/etc/alpine-release"):
        return "musl"
    name = (_platform.libc_ver()[0] or "").lower()
    if "musl" in name:
        return "musl"
    return "glibc"


def macos_version() -> tuple[int, int]:
    """Host macOS version as ``(major, minor)``; ``(0, 0)`` when unknown."""
    nums: list[int] = []
    for part in (_platform.mac_ver()[0] or "").split("."):
        if part.isdigit():
            nums.append(int(part))
        if len(nums) == 2:
            break
    while len(nums) < 2:
        nums.append(0)
    return nums[0], nums[1]


def host_platform() -> str:
    """``os-arch`` identity used as the lockfile platform marker."""
    base = f"{host_os()}-{host_arch()}"
    if host_os() == "linux":
        return f"{base}-{linux_libc()}"
    return base


def _windows_tags(arch: str) -> set[str]:
    """Only claim tags for the actual host architecture.

    Older versions returned every Windows tag, which let a wrong-architecture
    binary win purely by list order when all tags scored equally.
    """
    win_arch = {"x86_64": "win_amd64", "arm64": "win_arm64",
                "i686": "win32"}.get(arch, f"win_{arch}")
    return {win_arch}


def _macos_tags(arch: str) -> set[str]:
    if arch == "arm64":
        versioned: tuple[str, ...] = ("11_0", "12_0", "13_0", "14_0", "15_0", "26_0")
    else:
        versioned = ("10_9", "10_12", "10_15", "11_0", "12_0", "13_0", "14_0",
                     "15_0", "26_0")
    tags = {f"macosx_{v}_{arch}" for v in versioned}
    # Universal wheels (``macosx_11_0_universal2`` etc.) run on both Apple
    # Silicon and Intel Macs; without these tags a universal2 wheel would
    # never be selected on macOS even though it is the common case.
    tags.update(f"macosx_{v}_universal2" for v in versioned)
    major, minor = macos_version()
    if major:
        tags.add(f"macosx_{major}_{minor}_{arch}")
        tags.add(f"macosx_{major}_{minor}_universal2")
    return tags


def _linux_tags(arch: str) -> set[str]:
    tags = {f"linux_{arch}"}
    floors = ((2, 5), (2, 12), (2, 17), (2, 24), (2, 28), (2, 31), (2, 34), (2, 39))
    for major, minor in floors:
        tags.add(f"manylinux_{major}_{minor}_{arch}")
    if arch in ("x86_64", "i686"):
        tags.add(f"manylinux1_{arch}")
    if arch in ("x86_64", "i686", "aarch64", "ppc64le", "s390x"):
        tags.add(f"manylinux2010_{arch}")
        tags.add(f"manylinux2014_{arch}")
    tags.update({f"musllinux_1_1_{arch}", f"musllinux_1_2_{arch}"})
    return tags


def host_tags() -> set[str]:
    """Wheel-style platform tags that match this host (unordered; ranking is
    handled in :func:`match_artifact`)."""
    os_name = host_os()
    arch = host_arch()
    tags: set[str] = {UNIVERSAL_TAG}

    if os_name == "windows":
        tags.update(_windows_tags(arch))
    elif os_name == "macos":
        tags.update(_macos_tags(arch))
    elif os_name == "linux":
        tags.update(_linux_tags(arch))
        # PEP 599/600 wheels use "aarch64" while host_arch() normalizes to
        # "arm64"; emit both so standard ARM64 Linux wheels are selectable.
        if arch == "arm64":
            tags.update(_linux_tags("aarch64"))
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


def match_artifact(artifact: dict[str, Any], host: set[str]) -> ArtifactMatch | None:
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
) -> ArtifactMatch | None:
    """Choose the best artifact for the host.

    Priority: exact platform binary/wheel > universal wheel > source distribution
    (only when ``allow_source``). Returns ``None`` when nothing fits.
    """
    if not artifacts:
        return None
    tags = host if host is not None else host_tags()
    best: ArtifactMatch | None = None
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
