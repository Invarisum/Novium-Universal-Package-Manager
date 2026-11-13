"""Easter eggs and troll mode for NUPM.

Opt in with ``NOVIUM_TROLL=1`` (or ``NOVIUM_TROLL=0`` to opt out).
When enabled, some error messages become... character-building.
"""

from __future__ import annotations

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
