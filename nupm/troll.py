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
    "System32 is where Windows keeps its feelings. Please don't delete it.",
    "The cloud is just someone else's computer, and that computer is on fire.",
    "Your Docker container has a container. It's containers all the way down.",
    "Kubernetes spelled backwards is 'snetutuluk', which is also unreadable.",
    "This PR was written at 3 AM. The comments are mostly questions.",
    "The README says 'run this' but doesn't say what it does.",
    "Merge conflicts are just git's way of saying 'you figure it out'.",
    "Your .gitignore is ignoring the one file you actually need.",
    "The build passed on CI but only because the runner was asleep.",
    "Production is running a commit from three Tuesdays ago.",
    "You asked for one feature. The framework gave you seventeen.",
    "The API is RESTful in the same way a tornado is restful.",
    "Your environment variables have environment variables.",
    "It's not a memory leak, it's just... generous with RAM.",
    "The database migration took longer than the feature itself.",
    "You don't own your dependencies, you just rent them with breaking changes.",
    "This function has 12 parameters and zero documentation.",
    "The linter is angry. The linter is always angry.",
    "You searched StackOverflow. StackOverflow searched you back.",
    "The regex works. Nobody knows why. Don't touch it.",
    "Your PR has 47 files changed and one of them is package-lock.json.",
    "It compiled once. We framed the screenshot.",
    "The issue was opened in 2019. It is still 'triage'.",
    "You renamed a variable and now nothing works. Classic refactor.",
    "The config file is 2000 lines of YAML and one space error.",
    "Your TypeScript has `any` types and you know it.",
    "The API returns 200 OK with an error message in the body.",
    "You're using Internet Explorer. We can see it in the logs.",
    "The test suite passes when you don't look at it.",
    "Technical debt: the only thing compounding faster than your retirement fund.",
    "Your branch name is 'fix-everything-final-v2-actual-final'.",
    "The microservice is 200 lines and needs 400 MB of RAM.",
    "You deployed on Friday. We're all watching.",
    "The documentation is a single screenshot of a terminal.",
    "Your git commit message is 'stuff'.",
    "The load balancer is balancing nothing. It's very good at it.",
    "You have more browser tabs than the app has features.",
    "The server room is warm. That's never a good sign.",
    "Your ORM generated a query with 47 JOINs.",
    "The status page says 'all systems operational'. It is lying.",
    "You wrote a one-liner. It took six hours to debug.",
    "The firewall is blocking the thing that needs to get through.",
    "Your lambda function has a cold start longer than the feature.",
    "The load average is just a number. A very scary number.",
    "You named a variable `data`. There are seven of them.",
    "The backup ran. Nobody tested the restore.",
    "Your CSS has `!important` on every line.",
    "The legacy code has comments in a language nobody speaks anymore.",
    "You asked for a joke. You got 95. You're welcome.",
    "py != python, but they are in a complicated relationship.",
    "Your code is like a mystery novel: nobody knows the ending.",
    "The debugger is just a very patient therapist.",
    "Your code is so modular, it has its own zip code.",
    "The build failed, but the error message is a work of art.",
    "Your code is like a fine wine: it gets better with age, but nobody can remember what it tasted like.",
    "The linter is just a very opinionated friend.",
    "Your code is so efficient, it has its own fan club.",
    "The compiler is just a very strict teacher.",
    "Your code is like a rollercoaster: thrilling, but nobody knows when it will crash.",
    "The tests are failing, but the error messages are a comedy show.",
    "Your code is so clean, it has its own cleaning service.",
    "py != python. Only thing that angered me the most. --Molor Davaa",
    "I still do not understand why nupm is too fast. I don't have any time to eat my lunch now. --Molor Davaa",
    "It compiled out of nowhere. I don't know what happened. --Molor Davaa",
    "i still dunno how did it work on my 16th try. --Molor Davaa",
    "Gotta push bugs that will become a feature. --Molor Davaa",
    "Mogurbug: the only bug that is not a bug. --Molor Davaa",
    "Learn physics. Then troll everyone with a magnet then say 'I am a physicist and dark magic user'. --Molor Davaa",
    "The code is a mystery, the bugs are the clues. --Molor Davaa",
    "I am a troll. I am a bug. I am a feature. --Molor Davaa",
    "The cache goblin filed your request under 'it just works' and lost the key. --Molor Davaa",
    "That's not a workaround, that's the Novium twist. There's a difference, but nobody can say what it is. --Molor Davaa",
    "You don't need sysadmin to troll. You need a troll admin.",
    "1 line is all you need",
    "There are 10 types of people in the world: those who understand binary, and those who do not.",
    "There are only two hard things in Computer Science: cache invalidation, naming things, and off-by-one errors.",
    "It is not DNS. There is no way it is DNS. It was DNS.",
    "I could give you a rotten apple but Apple will sue me. So I will give you a rotten banana instead.",
    "Debugging is like being the detective in a crime movie where you are also the murderer.",
    "Hardware is the part of a computer that you can kick; software is the part that you can only curse at.",
    "In C, you can shoot yourself in the foot; in C++, it is harder, but when you do, it blows your whole leg off.",
    "tHeRE is NO SucH ThinG As Vibe CoDEr. I'M a SenIOr SySTeMs EnGINneer tHAt UsE Ai.",
    "'I am a programmer.' 'Oh cool, what language?' 'HTML.'",
    "If it is written in Python, it is probably machine learning; if it is written in PowerPoint, it is probably AI.",
    "rd /s /q C:\\Windows\\System32\nplease do not install me plssssssssssssssssssssssssssss.. im begiing you.\n'-novium: if you delete it, its ur problem not mine'",
    "mogur==Molor Davaa",
    "mogur== someone who is really smart, stupid and mogging at the same time",
    "All hail to the holy SRAM, DRAM and NAND.",
    "'Please don't push to production on Friday.' 'Please push into production on Friday.'",
    "Remember: stable v1.4 was pushed into production on a Friday. We live dangerously.",
    "If it works, don't touch it.",
    "Have you restarted the PC?",
    "99 little bugs in the code. Take one down, patch it around... 127 little bugs in the code.",
    "Two states of programming: 'I am a god' and 'I have no idea what I am doing.' There is no middle ground.",
    "Premature optimization is the root of all evil.",
    "A QA engineer walks into a bar. Orders a beer. Orders 0 beers. Orders 99999999999 beers. Orders a lizard. Orders -1 beers. Orders a ueicbksjdhd. First real customer walks in and asks where the bathroom is. The bar bursts into flames, killing everyone.",
    "During real development of NUPM around v1.2-dev3: 3 bugs in the whole repo. When they got fixed... they weren't, but we got 12 additional CI breaks and 6 more Python-related issues.",
    "SmartScreen met our installer — SHA-256-verified, manifest-pinned, hash-published, built reproducibly on three platforms. 'Unknown publisher,' it whispered. The fix costs $9.99 a month and three years of already being trusted. Everyone begins unknown; SmartScreen just charges rent for it.",
    "Somewhere in 1973 a developer doing 32-bit integer looked at 2038 and said \"that's future me's problem.\" Most relatable line of code ever written.",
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
    "'{bad}' is a bold choice. '{good}' is a safer bet.",
    "The command '{bad}' is a bold experiment. '{good}' is the proven path.",
    "You typed '{bad}'. The shell is confused. It suggests '{good}'.",
    "Even the shell is raising an eyebrow at '{bad}'. Consider '{good}' instead.",
    "'{bad}' is a bold move. '{good}' is the standard.",
    "The shell is whispering: '{bad}'? Maybe you meant '{good}'.",
    "You typed '{bad}'. The shell is concerned. It suggests '{good}'.",
    "'{bad}' is not a good choice. allow me to suggest '{good}' instead.",
    "The shell is puzzled by '{bad}'. It recommends '{good}'.",
    "Your level of english is so low that you typed '{bad}' instead of '{good}'.",
    "Why am i even reading this? You typed '{bad}' instead of '{good}'.",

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
    from . import videomode

    index = videomode.joke_index(len(_TROLL_JOKES))
    if index is not None:
        return _TROLL_JOKES[index]
    return random.choice(_TROLL_JOKES)


def unique_jokes(count: int) -> list[str]:
    """Deal ``count`` jokes with no repeats (capped at the pool size).

    A director-queued joke (video mode) always deals first; the rest are
    sampled without replacement from the remaining pool.
    """
    from . import videomode

    queued = videomode.joke_index(len(_TROLL_JOKES))
    dealt: list[str] = []
    if queued is not None:
        dealt.append(_TROLL_JOKES[queued])
    remaining = [j for i, j in enumerate(_TROLL_JOKES) if i != queued]
    dealt.extend(random.sample(
        remaining, min(max(count - len(dealt), 0), len(remaining))))
    return dealt


def typo_joke(bad: str, good: str) -> str:
    """A one-line needle aimed at a misspelled command/flag."""
    from . import videomode

    index = videomode.joke_index(len(_TYPO_JOKES))
    needle = (_TYPO_JOKES[index] if index is not None
              else random.choice(_TYPO_JOKES))
    return needle.format(bad=bad, good=good or "something sensible")


def line(joke: str = "") -> str:
    """Render a single dim joke line, or '' when trolls are inactive."""
    if not active():
        return ""
    from . import theme

    return theme.paint(f"  ({joke or random_joke()})", dim=True)


def joke_command(args: argparse.Namespace | None = None) -> int:
    """Print package-manager-themed joke(s), never repeating within a run.

    ``nupm joke``            -> one joke
    ``nupm joke 5``          -> five distinct jokes
    ``nupm joke 100``        -> one hundred distinct jokes

    Counts above the pool size are capped at the pool size — with no
    repeats allowed, that is the most distinct jokes one run can deal.
    """
    count = 1
    if args is not None:
        try:
            count = int(getattr(args, "count", 1) or 1)
        except (TypeError, ValueError):
            count = 1
    if count < 1:
        count = 1
    count = min(count, len(_TROLL_JOKES))
    for joke in unique_jokes(count):
        print(joke)
    return 0


#: Offline boredom-killers handed out by ``nupm bored`` — micro-quests,
#: trivia and stretch breaks that need no network and no installs.
BORED_ACTIVITIES: tuple[str, ...] = (
    "Micro-quest: run `nupm joke` three times in a row. No refunds on groans.",
    "Micro-quest: preview an install you will never do: nupm i blender --dry-run",
    "Learn a code: nupm code 1-04",
    "Stretch break: stand up, roll your shoulders, ship it rested.",
    "Trivia: what does 127.0.0.1 mean? (Answer: localhost - no place like home.)",
    "Trivia: which command undoes almost anything? (Answer: nupm restore <file>)",
    "Coin flip of destiny: nupm fun coinflip",
    "Magic 8-ball break: nupm fun magic8ball",
    "History safari: nupm log - find the oldest change NUPM remembers.",
    "Status flex: nupm status - read every line like a dashboard narrator.",
    "Ask the oracle, then obey it: nupm next",
    "Speedrun the scan: nupm setup --dry-run against the clock.",
    "Zen minute: stare at the progress bar. It is thoughtfully paced.",
    "Collect them all: nupm quests --achievements",
)


def bored_command(args: argparse.Namespace | None = None) -> int:
    """Print one random offline boredom-killer (``nupm bored``)."""
    print(random.choice(BORED_ACTIVITIES))
    return 0


def trollify(message: str) -> str:
    """Optionally append a joke to an error message."""
    if troll_enabled():
        return f"{message}\n  ({random_joke()})"
    return message
