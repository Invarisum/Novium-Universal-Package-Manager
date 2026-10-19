"""Cross-platform C/C++ package support for NUPM.

When a ``cabi`` package is installed (from a prebuilt archive, a wheel-style
bundle or a from-source CMake/Cargo build) the compiler/linker needs to find
its headers and libraries. This module is the single source of truth for:

* which shared/static library extensions exist on a given OS;
* how to normalise a library filename to its linkage name (``libz.so.1`` ->
  ``z``);
* how to discover the include/library layout of an installed package, honouring
  both explicit ``include``/``library`` options and the conventional
  ``include/`` + ``lib/`` (and header-only) layouts;
* generating a ``pkg-config`` ``.pc`` file so external build systems can
  consume the package without NUPM.

It is stdlib-only and holds no state, so it can be imported from handlers,
commands and tests alike.
"""

from __future__ import annotations

import os
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from .platform_tag import host_os

#: Shared/static library extensions by coarse OS (most specific first).
LIBRARY_EXTENSIONS: dict[str, tuple[str, ...]] = {
    "windows": (".dll", ".lib", ".a"),
    "macos": (".dylib", ".a", ".so"),
    "linux": (".so", ".a"),
}
_OTHER_EXTENSIONS = (".so", ".dylib", ".dll", ".a", ".lib")

#: Union of every known extension — used when *discovering* what a package
#: ships (a cross-platform bundle may contain artefacts for several OSes).
_ALL_EXTENSIONS = (".so", ".dylib", ".dll", ".a", ".lib")

#: Conventional header directories, in priority order.
_INCLUDE_HINTS = ("include", "inc", "headers", "public")

#: Conventional library directories.
_LIBRARY_HINTS = ("lib", "lib64", "bin")

#: Library suffixes that are *not* linkable link targets (import/lib stubs).
_LIB_SUFFIXES = (".dylib", ".so", ".dll", ".lib", ".a")


def library_extensions(os_name: str | None = None) -> tuple[str, ...]:
    """Library extensions used on ``os_name`` (defaults to the host)."""
    return LIBRARY_EXTENSIONS.get(os_name or host_os(), _OTHER_EXTENSIONS)


def normalize_library_name(filename: str) -> str:
    """Return the linkage name for a library file.

    ``libz.so.1.2.3`` -> ``z``, ``z.dll`` -> ``z``, ``libfoo.a`` -> ``foo``.
    """
    name = os.path.basename(str(filename).replace("\\", "/"))
    lowered = name.lower()
    for ext in _LIB_SUFFIXES:
        idx = lowered.find(ext)
        if idx != -1:
            name = name[:idx]
            lowered = name.lower()
            break
    if lowered.startswith("lib") and len(name) > 3:
        name = name[3:]
    return name or os.path.basename(str(filename))


def _looks_like_library(name: str, extensions: tuple[str, ...]) -> bool:
    low = name.lower()
    return any(low.endswith(ext) or f"{ext}." in low for ext in extensions)


def _as_list(value: Any) -> list[Any]:
    if value is None:
        return []
    if isinstance(value, (list, tuple)):
        return list(value)
    return [value]


@dataclass
class CLayout:
    """Discovered include/library layout of an installed C/C++ package."""

    include_dirs: list[str] = field(default_factory=list)
    library_dirs: list[str] = field(default_factory=list)
    libraries: list[str] = field(default_factory=list)
    c_flags: list[str] = field(default_factory=list)
    symbols: list[str] = field(default_factory=list)
    header_only: bool = False

    def as_cdeps(self) -> dict[str, Any]:
        return {
            "include_dirs": self.include_dirs,
            "library_dirs": self.library_dirs,
            "libraries": self.libraries,
            "c_flags": self.c_flags,
            "required_symbols": self.symbols,
            "header_only": self.header_only,
        }


def _add_unique(items: list[str], value: str) -> None:
    if value and value not in items:
        items.append(value)


def _discover_include_dirs(package_dir: Path, options: dict[str, Any],
                           layout: CLayout) -> None:
    inc_opt = str(options.get("include", "") or "")
    if inc_opt:
        inc_path = package_dir / inc_opt
        if inc_path.is_dir():
            _add_unique(layout.include_dirs, str(inc_path.resolve()))
            return
    for hint in (inc_opt, *_INCLUDE_HINTS):
        if hint:
            candidate = package_dir / hint
            if candidate.is_dir():
                _add_unique(layout.include_dirs, str(candidate.resolve()))
    if not layout.include_dirs:
        layout.include_dirs.append(str(package_dir.resolve()))


def _scan_libraries(package_dir: Path, layout: CLayout) -> None:
    for path in sorted(package_dir.rglob("*")):
        if not path.is_file() or not _looks_like_library(path.name, _ALL_EXTENSIONS):
            continue
        _add_unique(layout.library_dirs, str(path.parent.resolve()))
        _add_unique(layout.libraries, normalize_library_name(path.name))


def discover_layout(package_dir: Path, options: dict[str, Any] | None = None) -> CLayout:
    """Discover an installed package's include/library layout.

    Explicit ``include``/``library`` options win (and are honoured even when the
    referenced file is absent, matching NUPM's historical contract); otherwise
    the conventional ``include/`` + ``lib/`` layout is scanned.
    """
    package_dir = Path(package_dir)
    options = options or {}
    layout = CLayout()

    _discover_include_dirs(package_dir, options, layout)

    lib_opt = str(options.get("library", "") or "")
    if lib_opt:
        candidate = package_dir / lib_opt
        if candidate.exists():
            _add_unique(layout.library_dirs, str(candidate.parent.resolve()))
        # The option names the library explicitly, even if the file is not on
        # disk (e.g. provided by the system linker search path).
        _add_unique(layout.libraries, candidate.stem)
    else:
        _scan_libraries(package_dir, layout)

    layout.header_only = bool(options.get("header_only")) or not layout.libraries

    for flag in _as_list(options.get("cflags") or options.get("c_flags")):
        _add_unique(layout.c_flags, str(flag))
    for define in _as_list(options.get("defines")):
        text = str(define)
        _add_unique(layout.c_flags, text if text.startswith("-D") else f"-D{text}")
    for sym in _as_list(options.get("symbols")):
        _add_unique(layout.symbols, str(sym))

    return layout


def render_pkgconfig(name: str, version: str, layout: CLayout,
                     description: str = "") -> str:
    """Render a pkg-config ``.pc`` document for a discovered layout."""
    lines = [
        f"# Generated by novium-upm for {name}",
        f"Name: {name}",
        f"Description: {description or name}",
        f"Version: {version}",
    ]
    cflags = [f"-I{inc}" for inc in layout.include_dirs] + list(layout.c_flags)
    lines.append("Cflags: " + " ".join(cflags) if cflags else "Cflags:")
    libs = [f"-L{d}" for d in layout.library_dirs]
    libs += [f"-l{lib}" for lib in layout.libraries]
    lines.append("Libs: " + " ".join(libs) if libs else "Libs:")
    return "\n".join(lines) + "\n"


def write_pkgconfig(package_dir: Path, name: str, version: str, layout: CLayout,
                    description: str = "") -> Path | None:
    """Write ``<package_dir>/.novium/pkgconfig/<name>.pc``; returns its dir."""
    if not (layout.include_dirs or layout.library_dirs or layout.libraries):
        return None
    out_dir = Path(package_dir) / ".novium" / "pkgconfig"
    out_dir.mkdir(parents=True, exist_ok=True)
    (out_dir / f"{name}.pc").write_text(
        render_pkgconfig(name, version, layout, description), encoding="utf-8")
    return out_dir
