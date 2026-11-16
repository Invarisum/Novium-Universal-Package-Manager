"""Fuzzy correction suggestions for mistyped or missing package names.

When resolution fails because a package is missing (typo, wrong case, or a
dependency that was never published), this module finds close matches among
the names known to the registry/local cache and can offer to install the
best match automatically.
"""

from __future__ import annotations

import difflib
import sys
from collections.abc import Iterable
from typing import Any


def candidate_names(available_packages: dict[str, dict[str, Any]]) -> list[str]:
    """Unique plain package names from registry keys.

    Registry buckets may be plain names (``math``) or kind-qualified
    (``lang:math``); this strips the kind prefix and de-duplicates so
    suggestions are shown as plain names the user can type.
    """
    names: list[str] = []
    seen: set[str] = set()
    for key in available_packages or {}:
        plain = str(key).split(":", 1)[-1]
        if plain and plain not in seen:
            seen.add(plain)
            names.append(plain)
    return names


def suggest_corrections(misspelled: str, candidates: Iterable[str],
                        n: int = 3, cutoff: float = 0.45) -> list[str]:
    """Return up to ``n`` close matches for ``misspelled`` among ``candidates``.

    Uses difflib's sequence-matcher ratios, so ``maths`` matches ``math``,
    ``numpy`` matches ``numpy`` only if present, etc. Returns an empty list
    when nothing is close enough to be useful.
    """
    if not misspelled:
        return []
    return difflib.get_close_matches(
        misspelled, list(candidates), n=n, cutoff=cutoff)


def prompt_install_correction(misspelled: str, suggestions: list[str],
                              auto_install: bool = False) -> str | None:
    """Ask whether to install the top suggestion instead of failing.

    Returns the chosen package name, or ``None`` when the user declines,
    input is unavailable (non-TTY, EOF, interrupt), or there are no
    suggestions.
    """
    if not suggestions:
        return None
    best = suggestions[0]

    if auto_install:
        print(f"nupm: '{misspelled}' not found; auto-installing closest match "
              f"'{best}' instead (--yes).")
        return best

    if not sys.stdin.isatty():
        print(f"nupm: '{misspelled}' not found. Closest match: '{best}'. "
              f"Try: nupm install {best}   (pass --yes to auto-install)")
        return None

    print(f"Package '{misspelled}' not found. Did you mean '{best}'?")
    try:
        answer = input(f"Install '{best}' instead? [y/N]: ").strip().lower()
    except (EOFError, KeyboardInterrupt):
        print()
        return None
    return best if answer in ("y", "yes") else None
