"""Package profiles: named groups of packages for common use cases.

Profiles let you install a curated set of packages with a single flag,
e.g. ``nupm install --dev`` or ``nupm install --usual``. Packages installed
via a profile are recorded in ``novium.json`` so they persist across
reinstalls and ``nupm repair`` — they do not disappear or stop working.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any


@dataclass
class ProfilePackage:
    """A single package within a profile."""

    name: str
    kind: str = "lang"
    requirement: str = "*"
    source: str = ""
    description: str = ""


#: Developer toolchain profile: compilers, build systems, package managers,
#: and SDKs for software development.
#: Includes python, msys, rust, ninja, cmake, ctest, go, flutter, uv, etc.
DEV_PACKAGES: list[ProfilePackage] = [
    ProfilePackage(name="python", kind="python", requirement="*",
                   description="Python interpreter and pip"),
    ProfilePackage(name="rust", kind="lang", requirement="*",
                   description="Rust toolchain (rustup, cargo)"),
    ProfilePackage(name="go", kind="lang", requirement="*",
                   description="Go compiler and toolchain"),
    ProfilePackage(name="cmake", kind="lang", requirement="*",
                   description="CMake build system generator"),
    ProfilePackage(name="ninja", kind="lang", requirement="*",
                   description="Ninja build system"),
    ProfilePackage(name="ctest", kind="lang", requirement="*",
                   description="CTest test driver (ships with CMake)"),
    ProfilePackage(name="msys", kind="lang", requirement="*",
                   description="MSYS2 environment (Windows)"),
    ProfilePackage(name="flutter", kind="lang", requirement="*",
                   description="Flutter SDK"),
    ProfilePackage(name="uv", kind="lang", requirement="*",
                   description="uv — fast Python package installer/resolver"),
    ProfilePackage(name="node", kind="lang", requirement="*",
                   description="Node.js runtime and npm"),
    ProfilePackage(name="git", kind="lang", requirement="*",
                   description="Git version control"),
    ProfilePackage(name="docker", kind="lang", requirement="*",
                   description="Docker CLI"),
]


#: "Usual" profile: everyday applications for normal users.
USUAL_PACKAGES: list[ProfilePackage] = [
    ProfilePackage(name="chrome", kind="lang", requirement="*",
                   description="Google Chrome web browser"),
    ProfilePackage(name="firefox", kind="lang", requirement="*",
                   description="Mozilla Firefox web browser"),
    ProfilePackage(name="vscode", kind="lang", requirement="*",
                   description="Visual Studio Code editor"),
    ProfilePackage(name="vlc", kind="lang", requirement="*",
                   description="VLC media player"),
    ProfilePackage(name="discord", kind="lang", requirement="*",
                   description="Discord chat client"),
    ProfilePackage(name="spotify", kind="lang", requirement="*",
                   description="Spotify music player"),
    ProfilePackage(name="zoom", kind="lang", requirement="*",
                   description="Zoom video conferencing"),
    ProfilePackage(name="obsidian", kind="lang", requirement="*",
                   description="Obsidian knowledge base"),
    ProfilePackage(name="notepad-plus-plus", kind="lang", requirement="*",
                   description="Notepad++ text editor (Windows)"),
]


PROFILES: dict[str, list[ProfilePackage]] = {
    "dev": DEV_PACKAGES,
    "usual": USUAL_PACKAGES,
}


def profile_names() -> list[str]:
    """Return sorted profile names."""
    return sorted(PROFILES)


def get_profile(name: str) -> list[ProfilePackage]:
    """Return the package list for a profile, or empty list if unknown."""
    return PROFILES.get(name, [])
