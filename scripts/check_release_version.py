#!/usr/bin/env python3
"""Validate a release tag against the pyproject version (PEP 440 aware).

Writes ``tag`` and ``version`` to GITHUB_OUTPUT when present. Used by the
release workflow so tag forms like ``v1.4-rc2`` and pyproject's ``1.4.0rc2``
compare equal without hardcoding any version.
"""
from __future__ import annotations

import os
import re
import sys
from pathlib import Path

_VERSION_RE = re.compile(
    r"(\d+)\.(\d+)(?:\.(\d+))?(?:[-_.+]?(rc|a|b|dev|l)(\d+))?"
)


def canonical(value: str) -> str:
    """Normalise a tag or PEP 440 version to ``major.minor.patch[preN]``."""
    match = _VERSION_RE.fullmatch(value.strip().lstrip("v"))
    if not match:
        raise ValueError(f"cannot parse a version from {value!r}")
    major, minor, patch, pre, number = match.groups()
    if pre == "l":
        return f"{major}.{minor}-l{number or '0'}"
    return f"{major}.{minor}.{patch or '0'}" + (f"{pre}{number}" if pre else "")


def main(argv: list[str] | None = None) -> int:
    args = list(argv if argv is not None else sys.argv[1:])
    if len(args) != 2:
        print("usage: check_release_version.py TAG PYPROJECT_VERSION", file=sys.stderr)
        return 2
    tag, py_version = args
    try:
        tag_key, py_key = canonical(tag), canonical(py_version)
    except ValueError as exc:
        print(f"nupm: {exc}", file=sys.stderr)
        return 2
    if tag_key != py_key:
        print(f"tag {tag} does not match pyproject version {py_version}", file=sys.stderr)
        return 1
    output = os.environ.get("GITHUB_OUTPUT", "")
    if output:
        with Path(output).open("a", encoding="utf-8") as handle:
            handle.write(f"tag={tag}\n")
            handle.write(f"version={py_version}\n")
    print(f"release tag {tag} matches pyproject version {py_version}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
