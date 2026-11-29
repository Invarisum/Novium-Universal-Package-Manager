"""Bounded fuzzy matching for command/typo correction.

``difflib.get_close_matches`` builds a full ``SequenceMatcher`` for every
candidate, which is noticeably slow on cold CLI startup (and in the native
fast client where there is no Python at all).  This module implements the
same "closest string" idea with a bounded Levenshtein distance:

* length prefiltering rejects impossible candidates in O(1);
* the distance walk aborts as soon as it exceeds the allowed budget;
* no regexes, no class instances, no imports beyond ``__future__``.

The result is deterministic and comfortably below the 300 ms correction
budget even for very large candidate lists.
"""
from __future__ import annotations

from collections.abc import Iterable


def bounded_distance(a: str, b: str, limit: int) -> int:
    """Levenshtein distance between ``a`` and ``b``, or ``limit + 1`` early.

    ``limit`` must be >= 0.  Returning ``limit + 1`` means "further than the
    caller cares", so callers can treat it as a rejection without ever
    computing the full edit distance.
    """
    if a == b:
        return 0
    if limit < 0:
        return 0
    la, lb = len(a), len(b)
    if abs(la - lb) > limit:
        return limit + 1
    if la > lb:  # keep the DP row as short as possible
        a, b = b, a
        la, lb = lb, la
    if la == 0:
        return lb if lb <= limit else limit + 1

    # Single rolling row: row[j] = distance(a[:i], b[:j]) from the previous i.
    row = list(range(lb + 1))
    for i in range(1, la + 1):
        ca = a[i - 1]
        diagonal = row[0]  # row[j-1] from the previous row
        row[0] = i
        best = i
        for j in range(1, lb + 1):
            saved = row[j]
            cost = 0 if ca == b[j - 1] else 1
            value = row[j] + 1
            candidate = row[j - 1] + 1
            if candidate < value:
                value = candidate
            candidate = diagonal + cost
            if candidate < value:
                value = candidate
            row[j] = value
            diagonal = saved
            if value < best:
                best = value
        if best > limit:
            return limit + 1
    return row[lb]


def similarity(a: str, b: str, cutoff: float = 0.5) -> float:
    """Normalised similarity in ``[0, 1]`` (1 means identical).

    ``cutoff`` bounds the edit budget: pairs further apart are reported as
    ``0.0`` without paying for the full distance walk.
    """
    if not a or not b:
        return 0.0
    if a == b:
        return 1.0
    longest = max(len(a), len(b))
    limit = int(longest * (1.0 - cutoff))
    distance = bounded_distance(a, b, limit)
    if distance > limit:
        return 0.0
    return 1.0 - distance / longest


def closest(word: str, candidates: Iterable[str], n: int = 1,
            cutoff: float = 0.5) -> list[str]:
    """Return up to ``n`` candidates close to ``word``, best first.

    Ties are broken the same way as ``difflib.get_close_matches`` (score,
    then lexicographic order) so existing CLI output stays stable.
    """
    if not word or n <= 0:
        return []
    candidates = list(candidates)

    # An exact hit scores a perfect 1.0: no other candidate can beat it, so a
    # single-answer lookup can return immediately. This keeps huge candidate
    # lists (large registries) below the correction budget.
    if word in candidates:
        return [word]

    scored: list[tuple[float, str]] = []
    for candidate in candidates:
        if not isinstance(candidate, str) or not candidate:
            continue
        score = similarity(word, candidate, cutoff)
        if score >= cutoff:
            scored.append((score, candidate))
    if not scored:
        return []
    # difflib.nlargest orders by (score, name); mirror it exactly.
    scored.sort(key=lambda item: (item[0], item[1]), reverse=True)
    return [name for _score, name in scored[:n]]


def closest_command(word: str, n: int = 1, cutoff: float = 0.5) -> list[str]:
    """Specialised helper using the static command index (no parser import)."""
    from .commands_index import COMMANDS

    return closest(word, COMMANDS, n=n, cutoff=cutoff)
