"""Package profiles: named groups of packages for common use cases.

Profiles let you install a curated set of packages with a single flag,
e.g. ``nupm install --dev`` or ``nupm install --usual``. Packages installed
via a profile are recorded in ``novium.json`` (tagged with the profile name)
so they persist across reinstalls and ``nupm repair`` — they do not disappear
or stop working.

Profiles support:
  * built-in profiles (``dev``, ``usual``)
  * per-project custom profiles declared in ``novium.json`` under ``profiles``
  * global custom profiles in ``~/.novium/profiles.json``
  * platform filtering so Windows-only packages (e.g. msys) are skipped elsewhere
  * version pinning so profile packages don't silently drift to breaking releases
"""

from __future__ import annotations

import json
import os
import sys
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any


#: Known host platforms used for package filtering.
PLATFORM_WINDOWS = "windows"
PLATFORM_MACOS = "macos"
PLATFORM_LINUX = "linux"


def get_host_platform() -> str:
    """Return the current host platform as one of windows/macos/linux."""
    if sys.platform.startswith("win"):
        return PLATFORM_WINDOWS
    if sys.platform.startswith("darwin"):
        return PLATFORM_MACOS
    return PLATFORM_LINUX


@dataclass
class ProfilePackage:
    """A single package within a profile."""

    name: str
    kind: str = "lang"
    requirement: str = "*"
    source: str = ""
    description: str = ""
    platform: list[str] | None = None  # None = all platforms
    pinned: bool = False


def _pkg(
    name: str,
    *,
    kind: str = "lang",
    requirement: str = "*",
    source: str = "",
    description: str = "",
    platform: list[str] | None = None,
    pinned: bool = False,
) -> ProfilePackage:
    return ProfilePackage(
        name=name,
        kind=kind,
        requirement=requirement,
        source=source,
        description=description,
        platform=platform,
        pinned=pinned,
    )


#: Developer toolchain profile: compilers, build systems, package managers,
#: and SDKs for software development.
#: Includes python, msys, rust, ninja, cmake, ctest, go, flutter, uv, etc.
DEV_PACKAGES: list[ProfilePackage] = [
    _pkg("python", kind="python", requirement="*",
         description="Python interpreter and pip"),
    _pkg("rust", kind="lang", requirement="*",
         description="Rust toolchain (rustup, cargo)"),
    _pkg("go", kind="lang", requirement="*",
         description="Go compiler and toolchain"),
    _pkg("cmake", kind="lang", requirement="*",
         description="CMake build system generator"),
    _pkg("ninja", kind="lang", requirement="*",
         description="Ninja build system"),
    _pkg("ctest", kind="lang", requirement="*",
         description="CTest test driver (ships with CMake)"),
    _pkg("msys", kind="lang", requirement="*",
         description="MSYS2 environment (Windows)",
         platform=[PLATFORM_WINDOWS]),
    _pkg("flutter", kind="lang", requirement="*",
         description="Flutter SDK"),
    _pkg("uv", kind="lang", requirement="*",
         description="uv — fast Python package installer/resolver"),
    _pkg("node", kind="lang", requirement="*",
         description="Node.js runtime and npm"),
    _pkg("git", kind="lang", requirement="*",
         description="Git version control"),
    _pkg("docker", kind="lang", requirement="*",
         description="Docker CLI"),
]


#: "Usual" profile: everyday applications for normal users.
USUAL_PACKAGES: list[ProfilePackage] = [
    _pkg("chrome", kind="lang", requirement="*",
         description="Google Chrome web browser"),
    _pkg("firefox", kind="lang", requirement="*",
         description="Mozilla Firefox web browser"),
    _pkg("vscode", kind="lang", requirement="*",
         description="Visual Studio Code editor"),
    _pkg("vlc", kind="lang", requirement="*",
         description="VLC media player"),
    _pkg("discord", kind="lang", requirement="*",
         description="Discord chat client"),
    _pkg("spotify", kind="lang", requirement="*",
         description="Spotify music player"),
    _pkg("zoom", kind="lang", requirement="*",
         description="Zoom video conferencing"),
    _pkg("obsidian", kind="lang", requirement="*",
         description="Obsidian knowledge base"),
    _pkg("notepad-plus-plus", kind="lang", requirement="*",
         description="Notepad++ text editor (Windows)",
         platform=[PLATFORM_WINDOWS]),
]


#: Built-in profiles keyed by name.
BUILTIN_PROFILES: dict[str, list[ProfilePackage]] = {
    "dev": DEV_PACKAGES,
    "usual": USUAL_PACKAGES,
}


#: Global custom-profiles file (shared across all projects).
GLOBAL_PROFILES_FILE = Path.home() / ".novium" / "profiles.json"


def profile_names() -> list[str]:
    """Return sorted names of all available profiles (built-in + custom)."""
    names = set(BUILTIN_PROFILES)
    names.update(_load_custom_profile_names())
    names.update(_load_global_profile_names())
    return sorted(names)


def _load_custom_profile_names() -> set[str]:
    """Profile names declared in the current project's novium.json."""
    try:
        from .manifest import NoviumManifest
        m = NoviumManifest.load(Path.cwd())
        return set((m.profiles or {}).keys())
    except Exception:
        return set()


def _load_global_profile_names() -> set[str]:
    """Profile names from the global profiles file."""
    try:
        if GLOBAL_PROFILES_FILE.is_file():
            data = json.loads(GLOBAL_PROFILES_FILE.read_text(encoding="utf-8"))
            return set((data or {}).keys())
    except Exception:
        pass
    return set()


def get_profile(name: str) -> list[ProfilePackage]:
    """Return the package list for a profile, or empty list if unknown.

    Resolution order: built-in, project custom (novium.json), global custom
    (~/.novium/profiles.json).
    """
    pkgs = BUILTIN_PROFILES.get(name)
    if pkgs is not None:
        return pkgs

    pkgs = _load_custom_profile(name)
    if pkgs is not None:
        return pkgs

    pkgs = _load_global_profile(name)
    if pkgs is not None:
        return pkgs

    return []


def _load_custom_profile(name: str) -> list[ProfilePackage] | None:
    """Load a custom profile from the current project's novium.json."""
    try:
        from .manifest import NoviumManifest
        m = NoviumManifest.load(Path.cwd())
        specs = (m.profiles or {}).get(name)
        if not specs:
            return None
        return [_parse_spec(s) for s in specs]
    except Exception:
        return None


def _load_global_profile(name: str) -> list[ProfilePackage] | None:
    """Load a custom profile from the global profiles file."""
    try:
        if not GLOBAL_PROFILES_FILE.is_file():
            return None
        data = json.loads(GLOBAL_PROFILES_FILE.read_text(encoding="utf-8")) or {}
        specs = data.get(name)
        if not specs:
            return None
        return [_parse_spec(s) for s in specs]
    except Exception:
        return None


def _parse_spec(spec: str | dict[str, Any]) -> ProfilePackage:
    """Parse a profile package spec string or dict into a ProfilePackage.

    String form: ``name[@requirement]``  e.g. ``python@^3.11`` or ``rust``
    Dict form:  ``{"name": "python", "requirement": "^3.11", "platform": ["windows"]}``
    """
    if isinstance(spec, dict):
        return ProfilePackage(
            name=str(spec.get("name", "")),
            kind=str(spec.get("kind", "lang")),
            requirement=str(spec.get("requirement", "*")),
            source=str(spec.get("source", "")),
            description=str(spec.get("description", "")),
            platform=spec.get("platform"),
            pinned=bool(spec.get("pinned", False)),
        )
    if not isinstance(spec, str):
        return ProfilePackage(name=str(spec))

    name, separator, requirement = spec.strip().partition("@")
    if not name:
        return ProfilePackage(name=spec)
    return ProfilePackage(
        name=name,
        requirement=requirement if separator else "*",
    )


def filter_for_platform(
    packages: list[ProfilePackage], platform: str | None = None
) -> list[ProfilePackage]:
    """Return packages compatible with ``platform`` (defaults to host)."""
    if platform is None:
        platform = get_host_platform()
    result: list[ProfilePackage] = []
    for pkg in packages:
        if pkg.platform is None or platform in pkg.platform:
            result.append(pkg)
    return result


def format_profile_table(packages: list[ProfilePackage], platform: str | None = None) -> str:
    """Format a profile's packages as a human-readable table."""
    if platform is None:
        platform = get_host_platform()
    lines: list[str] = []
    for pkg in packages:
        skipped = pkg.platform is not None and platform not in pkg.platform
        marker = "  [skipped on this platform]" if skipped else ""
        req = f"@{pkg.requirement}" if pkg.requirement and pkg.requirement != "*" else ""
        pin = " (pinned)" if pkg.pinned else ""
        lines.append(f"  - {pkg.name}{req}{pin}  ({pkg.kind})  {pkg.description}{marker}")
    return "\n".join(lines) if lines else "  (no packages)"
