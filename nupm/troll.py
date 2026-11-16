"""Easter eggs and troll mode for NUPM.

Opt in with ``NOVIUM_TROLL=1`` (or ``NOVIUM_TROLL=0`` to opt out).
When enabled, some error messages become... character-building.
"""

from __future__ import annotations

import argparse
import os
import random

_TROLL_JOKES: list[str] = [
    "It's not a bug, it's an undocumented feature.",
    "Have you tried turning it off and on again?",
    "The package is fine. You are the bug.",
    "npm install --save-procrastination",
    "Dependency hell called. It wants its circle back.",
    "This fine package was brought to you by the letter F and the number 404.",
    "Error: keyboard not attached. Press F1 to continue.",
    "Segmentation fault (core dumped). Just kidding. Or am I?",
    "Go away or I shall taunt you a second time.",
    "The dependency resolver ran away to join the circus.",
    "Error 18: user error. Please replace user and retry.",
    "It works on my machine. Your machine is clearly jealous.",
    "sudo rm -rf / --no-preserve-root  (I would never do that. Probably.)",
    "Your package is in another castle.",
    "404: Common sense not found.",
    "There are only two hard problems in CS: cache invalidation, naming things, and off-by-one errors.",
    "It works on my machine (certified by the union of local state).",
    "I would tell you a UDP joke, but you might not get it.",
    "A SQL query walks into a bar, approaches two tables and asks: 'Mind if I JOIN you?'",
    "Why do programmers prefer dark mode? Because light attracts bugs.",
    "There is no place like 127.0.0.1.",
    "I have a joke about recursion, but you have to see it to understand it.",
    "Why did the developer go broke? They used up all their cache.",
    "A byte walks into a bar and orders a pint. 'Sorry,' says the bartender, 'we only serve unsigned integers.'",
    "Git push --force: because history is just a suggestion.",
    "The compiler is never wrong; it is merely explaining the problem in a language you don't speak.",
    "There are 10 kinds of people: those who understand binary and those who don't.",
    "I'm not lazy, I'm just using lazy evaluation.",
    "This bug is so deep it has its own dependency graph.",
    "SemVer: three numbers and a lifetime of disagreement.",
    "The network is reliable. The network is reliable. The network is reliable. (citation needed)",
    "I wrote 200 lines of code and deleted 199. The commit message: 'refactor'.",
    "It's not technical debt if you call it legacy architecture.",
    "Why did the function get promoted? It had excellent scope.",
]


def troll_enabled() -> bool:
    """Return True when the user has opted into troll mode."""
    return os.environ.get("NOVIUM_TROLL", "").strip().lower() in ("1", "true", "yes", "on")


def random_joke() -> str:
    return random.choice(_TROLL_JOKES)


def joke_command(args: argparse.Namespace | None = None) -> int:
    """Print a package-manager-themed joke."""
    print(random_joke())
    return 0


def trollify(message: str) -> str:
    """Optionally append a joke to an error message."""
    if troll_enabled():
        return f"{message}\n  ({random_joke()})"
    return message
