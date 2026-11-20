"""Project scaffolding templates for NUPM (stdlib only).

The module keeps a small registry of ready-to-use project skeletons.  Every
template is a :class:`TemplateInfo` whose ``files`` map relative paths to file
contents.  Contents (and relative paths) may use ``{project_name}``,
``{version}`` and ``{year}`` placeholders; :func:`render` fills them in and
:func:`create_project` writes the result under a directory, using the security
guard rails from :mod:`nupm.guard` to reject path traversal.
"""
from __future__ import annotations

import os
import re
import tempfile
from dataclasses import dataclass
from datetime import date
from pathlib import Path
from typing import Any

from .guard import SecurityError, safe_resolve

DEFAULT_VERSION = "0.1.0"
_DEFAULT_MODULE = "project"


class TemplateError(RuntimeError):
    """Raised for unknown templates, unsafe paths or unsafe writes."""


@dataclass(frozen=True)
class TemplateInfo:
    """Description of one scaffolding template and the files it materializes."""

    name: str
    description: str
    files: dict[str, str]


_LANG_FILES: dict[str, str] = {
    "novium.json": """\
{
  "name": "{project_name}",
  "version": "{version}",
  "edition": "2024",
  "kind": "lang",
  "description": "Novium language project {project_name}.",
  "license": "MIT"
}
""",
    "hello.nvm": """\
# {project_name} {version}
print("Hello from {project_name}!")
""",
    "README.md": """\
# {project_name}

A Novium language project built for the 2024 edition.

## Run

    novium run hello.nvm

Scaffolded by NUPM in {year}.
""",
}

_PYTHON_FILES: dict[str, str] = {
    "novium.json": """\
{
  "name": "{project_name}",
  "version": "{version}",
  "edition": "2024",
  "kind": "python",
  "description": "Python package {project_name} for the Novium stack.",
  "license": "MIT"
}
""",
    "pyproject.toml": """\
[build-system]
requires = ["setuptools>=61"]
build-backend = "setuptools.build_meta"

[project]
name = "{project_name}"
version = "{version}"
description = "Python package {project_name} for the Novium stack."
requires-python = ">=3.10"

[tool.setuptools.packages.find]
include = ["{module}*"]
""",
    "{module}/__init__.py": '''\
"""{project_name} package."""

__version__ = "{version}"


def hello() -> str:
    """Return a friendly greeting."""
    return "Hello from {project_name}!"
''',
    "README.md": """\
# {project_name}

A Python package scaffolded by NUPM in {year}.

## Usage

    from {module} import hello
    print(hello())
""",
}

_CABI_FILES: dict[str, str] = {
    "novium.json": """\
{
  "name": "{project_name}",
  "version": "{version}",
  "edition": "2024",
  "kind": "cabi",
  "description": "C ABI library {project_name} for the Novium stack.",
  "license": "MIT"
}
""",
    "include/{module}.h": """\
#ifndef {include_guard}
#define {include_guard}

#ifdef __cplusplus
extern "C" {
#endif

int {module}_add(int a, int b);

#ifdef __cplusplus
}
#endif

#endif /* {include_guard} */
""",
    "src/{module}.c": """\
#include "{module}.h"

int {module}_add(int a, int b) {
    return a + b;
}
""",
    "CMakeLists.txt": """\
cmake_minimum_required(VERSION 3.16)
project({project_name} VERSION {version} LANGUAGES C)

add_library({module} STATIC src/{module}.c)
target_include_directories({module} PUBLIC include)
""",
    "README.md": """\
# {project_name}

A minimal C ABI library scaffolded by NUPM in {year}.

## Build

    cmake -S . -B build
    cmake --build build
""",
}

_RUST_FILES: dict[str, str] = {
    "novium.json": """\
{
  "name": "{project_name}",
  "version": "{version}",
  "edition": "2024",
  "kind": "crate",
  "description": "Rust crate {project_name} for the Novium stack.",
  "license": "MIT"
}
""",
    "Cargo.toml": """\
[package]
name = "{project_name}"
version = "{version}"
edition = "2021"

[dependencies]
""",
    "src/main.rs": """\
fn main() {
    println!("Hello from {project_name}!");
}
""",
    "README.md": """\
# {project_name}

A Rust crate scaffolded by NUPM in {year}.

## Run

    cargo run
""",
}

_WORKSPACE_FILES: dict[str, str] = {
    "novium.workspace.json": """\
{
  "workspace": "{project_name}",
  "version": "{version}",
  "members": {
    "{module}-core": {
      "path": "{module}-core",
      "version": "{version}",
      "role": "Core member of {project_name}"
    },
    "{module}-cli": {
      "path": "{module}-cli",
      "version": "{version}",
      "role": "Command line member of {project_name}"
    }
  }
}
""",
    "README.md": """\
# {project_name}

A Novium workspace scaffolded by NUPM in {year} with two members:
`{module}-core` and `{module}-cli`.

Members are declared in `novium.workspace.json`; each member carries its own
`novium.json` manifest.
""",
    "{module}-core/novium.json": """\
{
  "name": "{project_name}-core",
  "version": "{version}",
  "edition": "2024",
  "kind": "lang",
  "description": "Core member of the {project_name} workspace.",
  "license": "MIT"
}
""",
    "{module}-cli/novium.json": """\
{
  "name": "{project_name}-cli",
  "version": "{version}",
  "edition": "2024",
  "kind": "lang",
  "description": "CLI member of the {project_name} workspace.",
  "license": "MIT"
}
""",
}

TEMPLATES: dict[str, TemplateInfo] = {
    "lang": TemplateInfo(
        name="lang",
        description="Novium .nvm language project (edition 2024).",
        files=_LANG_FILES,
    ),
    "python": TemplateInfo(
        name="python",
        description="Python package with a novium.json manifest and pyproject.toml.",
        files=_PYTHON_FILES,
    ),
    "cabi": TemplateInfo(
        name="cabi",
        description="C ABI library with public headers, a source file and CMake.",
        files=_CABI_FILES,
    ),
    "rust": TemplateInfo(
        name="rust",
        description="Rust crate with Cargo.toml and a src/main.rs binary.",
        files=_RUST_FILES,
    ),
    "workspace": TemplateInfo(
        name="workspace",
        description="Novium workspace with two member manifests.",
        files=_WORKSPACE_FILES,
    ),
}


def _get_template(name: str) -> TemplateInfo:
    try:
        return TEMPLATES[name]
    except (KeyError, TypeError):
        available = ", ".join(list_templates())
        raise TemplateError(
            f"unknown template {name!r} (available: {available})") from None


def _substitute(text: str, values: dict[str, str]) -> str:
    """Replace ``{key}`` placeholders without touching unrelated braces."""
    for key, value in values.items():
        text = text.replace("{" + key + "}", value)
    return text


def list_templates() -> list[str]:
    """Return the available template names, sorted."""
    return sorted(TEMPLATES)


def describe_template(name: str) -> str:
    """Return a one-line description of a template."""
    info = _get_template(name)
    return f"{info.name}: {info.description}"


def render(template_name: str, project_name: str, **values: Any) -> dict[str, str]:
    """Fill a template's placeholders and return ``relpath -> content``.

    ``version`` and ``year`` default to ``0.1.0`` and the current year; any
    extra keyword arguments are substituted as additional ``{key}`` fields.
    Both file contents and relative paths are rendered, so templates can name
    files after the project.
    """
    info = _get_template(template_name)
    if not isinstance(project_name, str) or not project_name.strip():
        raise TemplateError("project_name must be a non-empty string")

    module = re.sub(r"[^0-9A-Za-z_]", "_", project_name).strip("_") or _DEFAULT_MODULE
    fields: dict[str, str] = {
        "project_name": project_name,
        "version": str(values.get("version", DEFAULT_VERSION)),
        "year": str(values.get("year", date.today().year)),
        "module": module,
        "include_guard": f"NOVIUM_{module.upper()}_H",
    }
    for key, value in values.items():
        if key not in fields:
            fields[key] = str(value)

    return {
        _substitute(rel_path, fields): _substitute(content, fields)
        for rel_path, content in info.files.items()
    }


def _atomic_write(destination: Path, content: str) -> None:
    """Write via a same-directory temp file, then replace atomically."""
    destination.parent.mkdir(parents=True, exist_ok=True)
    tmp_name: str | None = None
    try:
        with tempfile.NamedTemporaryFile(
            mode="w",
            encoding="utf-8",
            dir=destination.parent,
            prefix=".nupm-tmp-",
            suffix=".tmp",
            delete=False,
        ) as handle:
            tmp_name = handle.name
            handle.write(content)
            handle.flush()
            os.fsync(handle.fileno())
        os.replace(tmp_name, destination)
        tmp_name = None
    except OSError as exc:
        raise TemplateError(f"cannot write {destination}: {exc}") from exc
    finally:
        if tmp_name is not None:
            Path(tmp_name).unlink(missing_ok=True)


def create_project(
    template_name: str,
    project_name: str,
    target_dir: Path,
    *,
    force: bool = False,
) -> list[Path]:
    """Render a template into ``target_dir`` and return the written paths.

    Every rendered relative path is validated with
    :func:`nupm.guard.safe_resolve`; traversal, absolute paths and symlink
    escapes are rejected.  Existing files are never overwritten unless
    ``force`` is True.
    """
    rendered = render(template_name, project_name)
    root = Path(target_dir)
    try:
        root.mkdir(parents=True, exist_ok=True)
    except OSError as exc:
        raise TemplateError(f"cannot create target directory {root}: {exc}") from exc

    written: list[Path] = []
    for rel_path, content in rendered.items():
        try:
            destination = safe_resolve(root, rel_path)
        except SecurityError as exc:
            raise TemplateError(f"unsafe template path {rel_path!r}: {exc}") from exc
        if destination.exists():
            if destination.is_dir():
                raise TemplateError(f"cannot replace a directory with a file: {destination}")
            if not force:
                raise TemplateError(f"refusing to overwrite existing file: {destination}")
        _atomic_write(destination, content)
        written.append(destination)
    return written


__all__ = [
    "DEFAULT_VERSION",
    "TEMPLATES",
    "TemplateError",
    "TemplateInfo",
    "create_project",
    "describe_template",
    "list_templates",
    "render",
]
