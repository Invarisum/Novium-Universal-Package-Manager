"""Easter eggs and troll mode for NUPM.

``NOVIUM_TROLL=1`` opts in explicitly; ``NOVIUM_TROLL=0`` always opts out.
In interactive human sessions the jokes are on by default (they are suppressed
for --json, --quiet, non-TTY and agents). Errors and typos become a little
more... character-building.
"""

from __future__ import annotations

import argparse
import os
import random
import sys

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
    "Your build is like a fine wine: it needs time, and nobody understands it.",
    "I'd explain it, but the docs are also confused.",
    "That's not a regression, it's a surprise feature.",
    "The tests are failing. The vibes are immaculate.",
    "You have 47 open tabs and no idea which one has the bug.",
    "It compiled. That's the only promise I can make.",
    "Your cache has seen things.",
    "I ran it locally and it worked. Then I woke up.",
    "The lockfile is the only stable relationship in this repo.",
    "If it builds on Friday, it's a feature.",
    "Your commit message is doing a lot of heavy lifting.",
    "That dependency hasn't been updated since the Obama administration.",
    "We tested in production. Thoroughly.",
    "The bug fixed itself. We're all very uncomfortable.",
    "Your code has a REST API. REST in peace.",
    "I'm not saying it's spaghetti code, but the sauce is impressive.",
    "Two spaces after a period? Bold.",
    "Your branch is so old it has its own weather system.",
    "The resolver considered 10,000 versions and chose chaos.",
    "Nothing is broken. Everything is just 'in progress'.",
    "Your terminal has trust issues.",
    "Git says 'everything up to date'. Git is lying.",
    "That's not technical debt, it's a down payment on future employment.",
    "The CI runner just went on a silent retreat.",
    "I would debug it, but I'm emotionally attached to the bug.",
    "Your package.json is a cry for help in JSON format.",
    "The only thing faster than your build is your excuses.",
    "We shipped it. We'll apologize later.",
    "Your code is like a TV series: too many seasons, nobody knows what's happening.",
    "The compiler and I have an understanding: it yells, I listen.",
    "900 lines later, the bug was a typo. Classic.",
    "Your npm cache is larger than the moon.",
    "Production is just staging with confidence issues.",
    "The docs say 'it just works'. The docs have left the chat.",
    "That feature is so experimental it has a passport.",
    "Your stack trace is more nested than your dependencies.",
    "I fixed one bug and introduced two. Balanced.",
    "The type checker is just a very concerned friend.",
    "Your code review is a group therapy session.",
    "It's not slow, it's thoughtfully paced.",
    "The server is not down, it's meditating.",
    "Your regex now has two problems.",
    "We don't have bugs, we have unplanned learning opportunities.",
    "That's not a hack, it's a workaround with ambition.",
]


#: Short, typo-specific needles. ``{bad}`` / ``{good}`` are substituted below.
_TYPO_JOKES: list[str] = [
    "'{bad}'? Bold of you to trust a keyboard. Try '{good}'.",
    "'{bad}' is not a command. It is a cry for help. Perhaps '{good}'?",
    "'{bad}' is to '{good}' as a raccoon is to a tax accountant.",
    "'{bad}': what you typed when autocomplete went on a coffee break. Did you mean '{good}'?",
    "I see '{bad}'. I assume you meant '{good}'. I will not tell anyone.",
    "'{bad}' would be a great command if commands were made of typos. '{good}' is the real one.",
    "The registry searched for '{bad}' and filed a missing-person report. Try '{good}'.",
    "'{bad}' - even the shell blinked twice. It suggests '{good}'.",
    "'{bad}'? I'd blame autocomplete and suggest '{good}', but let's be honest.",
    "'{bad}' is a bold reinterpretation of '{good}'.",
    "You typed '{bad}'. The universe meant '{good}'.",
    "'{bad}' is not in the dictionary. '{good}' is. Start there.",
    "Even the spell-checker filed a complaint about '{bad}'. Try '{good}'.",
    "'{bad}' would be a great command if '{good}' didn't exist.",
    "The shell heard '{bad}' and quietly suggested '{good}'.",
    "'{bad}' is on my list of things to pretend I didn't see. Try '{good}'.",
    "Typing '{bad}' is one way to learn that '{good}' exists.",
    "I admire the confidence of '{bad}'. I recommend '{good}'.",
]


def troll_enabled() -> bool:
    """Return True when the user has opted into troll mode."""
    return os.environ.get("NOVIUM_TROLL", "").strip().lower() in ("1", "true", "yes", "on")


def active() -> bool:
    """Whether jokes should be shown right now.

    Explicit opt-in wins; explicit opt-out always wins. Otherwise jokes appear
    only in interactive human sessions — never in machine-readable/quiet runs.
    """
    setting = os.environ.get("NOVIUM_TROLL", "").strip().lower()
    if setting in ("0", "false", "no", "off"):
        return False
    if troll_enabled():
        return True
    from . import ux

    if ux.flag("json") or ux.flag("quiet") or ux.flag("non_interactive"):
        return False
    if not ux.in_session():
        # argparse errors are handled before ux.session() is entered.
        argv = sys.argv[1:]
        if any(flag in argv for flag in ("--quiet", "--json", "--non-interactive")):
            return False
        if os.environ.get("NOVIUM_AGENT") or os.environ.get("NOVIUM_QUIET") \
                or os.environ.get("NOVIUM_JSON"):
            return False
    return sys.stdin.isatty() or sys.stderr.isatty()


def random_joke() -> str:
    return random.choice(_TROLL_JOKES)


def typo_joke(bad: str, good: str) -> str:
    """A one-line needle aimed at a misspelled command/flag."""
    return random.choice(_TYPO_JOKES).format(bad=bad, good=good or "something sensible")


def line(joke: str = "") -> str:
    """Render a single dim joke line, or '' when trolls are inactive."""
    if not active():
        return ""
    from . import theme

    return theme.paint(f"  ({joke or random_joke()})", dim=True)


def joke_command(args: argparse.Namespace | None = None) -> int:
    """Print a package-manager-themed joke."""
    print(random_joke())
    return 0


def trollify(message: str) -> str:
    """Optionally append a joke to an error message."""
    if troll_enabled():
        return f"{message}\n  ({random_joke()})"
    return message
