"""Boredom relief for NUPM: easter eggs, playful jabs and tiny toys.

Everything here is stdlib-only, safe to run in a fresh install, and respects
``--quiet``/``--json``/NO_COLOR through the shared theme. Access it with
``nupm fun <action>`` (``nupm fun`` lists everything).
"""
from __future__ import annotations

import random
import sys
import time
from datetime import datetime

FORTUNES: tuple[str, ...] = (
    "A locked file will open itself - eventually.",
    "Your next install will finish before the coffee gets cold.",
    "The bug you are chasing is two commits behind you.",
    "A fresh PC will forgive you. The registry might not.",
    "Today is a good day to run nupm setup.",
    "The package you need is already in the cache. Probably.",
    "High latency is just your computer thinking deeply.",
    "You will find the missing semicolon where you least expect it.",
    "A typo today is a stack trace tomorrow.",
    "Your next command will be the one that finally works.",
    "The cache remembers what you forgot.",
    "Patience is a lockfile with no conflicts.",
    "A clean build is a rare and beautiful thing.",
    "The answer is in the docs. Somewhere. Under 'advanced'.",
    "Your future self thanks you for that comment.",
    "The bug is hiding in the code you did not review.",
    "Green tests are a state of mind.",
    "You will find the right flag on the third try.",
    "The registry has been waiting for you.",
    "Today, the compiler is feeling generous.",
)
FACTS: tuple[str, ...] = (
    "The first computer bug was a literal moth taped into a logbook in 1947.",
    "A byte can represent 256 values - enough to count to 255 and feel accomplished.",
    "The original 'Hello, world!' was printed in 1972 by Brian Kernighan.",
    "DNS was invented because remembering IP addresses was considered too much work.",
    "There are more possible games of Go than atoms in the observable universe.",
    "The word 'bug' predates computers; Edison used it for technical faults.",
    "A group of penguins in the wild is called a waddle. A group of ravens is a murder.",
    "The first hard disk stored about 5 MB and weighed several tons.",
    "A group of crows is called a murder, and a group of ravens is called a conspiracy.",
    "The @ symbol was chosen for email in 1971 because it was unused on keyboards.",
    "COBOL still runs a large share of the world's financial transactions.",
    "The term 'debugging' was popularized by Grace Hopper's team.",
    "There are more IPv6 addresses than grains of sand on Earth.",
    "The first computer mouse was made of wood in 1964.",
    "A modern smartphone has more computing power than early NASA mainframes.",
    "The word 'algorithm' comes from the mathematician al-Khwarizmi.",
    "SQL is pronounced 'sequel' by some and 'ess-queue-ell' by others. Both are fine.",
    "Honey never spoils; edible honey has been found in ancient tombs.",
)
QUOTES: tuple[tuple[str, str], ...] = (
    ("Talk is cheap. Show me the code.", "Linus Torvalds"),
    ("Programs must be written for people to read.", "Harold Abelson"),
    ("Simplicity is prerequisite for reliability.", "Edsger W. Dijkstra"),
    ("It's not a bug - it's an undocumented feature.", "Anonymous maintainer"),
    ("The best way to predict the future is to invent it.", "Alan Kay"),
    ("Any sufficiently advanced technology is indistinguishable from magic.", "Arthur C. Clarke"),
    ("Premature optimization is the root of all evil.", "Donald Knuth"),
    ("Make it work, make it right, make it fast.", "Kent Beck"),
    ("The only way to go fast is to go well.", "Robert C. Martin"),
    ("Code is like humor. When you have to explain it, it's bad.", "Cory House"),
    ("First, solve the problem. Then, write the code.", "John Johnson"),
    ("Experience is the name everyone gives to their mistakes.", "Oscar Wilde"),
    ("Walking on water and developing software are easy if both are frozen.", "Edward V. Berard"),
)
DAD_JOKES: tuple[str, ...] = (
    "Why do programmers prefer dark mode? Because light attracts bugs.",
    "I would tell you a UDP joke, but you might not get it.",
    "There are 10 kinds of people: those who understand binary and those who don't.",
    "Why did the developer go broke? They used up all their cache.",
    "A byte walks into a bar. 'Sorry,' says the bartender, 'we only serve unsigned integers.'",
    "Why did the developer take up gardening? They wanted to see their roots.",
    "I told my wife she should embrace her mistakes. She gave me a hug.",
    "What do you call a fake stone? A sham-rock.",
    "Why don't skeletons fight each other? They don't have the guts.",
    "I'm reading a book on anti-gravity. I can't put it down.",
    "Why did the scarecrow win an award? Outstanding in his field.",
    "What do you call a bear with no teeth? A gummy bear.",
    "Why did the math book look sad? Too many problems.",
    "I used to hate facial hair, but then it grew on me.",
    "What's brown and sticky? A stick.",
    "Why can't you explain puns to kleptomaniacs? They take things literally.",
    "I have a steering wheel addiction. I just can't control myself.",
    "Did you hear about the restaurant on the moon? Great food, no atmosphere.",
    "Why did the guitar go to therapy? Too many issues with its strings.",
    "What do you call a fish with no eyes? A fsh.",
)
EIGHT_BALL: tuple[str, ...] = (
    "It is certain.", "Without a doubt.", "Yes - definitely.",
    "You may rely on it.", "Ask again later.", "Better not tell you now.",
    "Cannot predict now.", "Concentrate and ask again.", "Don't count on it.",
    "My reply is no.", "Outlook not so good.", "Very doubtful.",
    "Signs point to yes.", "Yes.", "No.", "It is decidedly so.",
    "As I see it, yes.", "My sources say no.",
    "By the authority vested in me by the Cache Goblin: yes.",
)
ASCII_ART: dict[str, str] = {
    "logo": r"""
      +--------------+
      |   *   NUPM   |
      |  install once|
      |  use everywhr|
      +--------------+
""".strip("\n"),
    "cat": r"""
   /\_/\
  ( o.o )
   > ^ <
""".strip("\n"),
    "shrug": r" \_ (o_O) _/ ",
    "ship": r"""
      |>____________
      |____________|
""".strip("\n"),
}
ROASTS: tuple[str, ...] = (
    "{target}, your dependency graph has trust issues - and so do your commit messages.",
    "{target}, you debug by adding print statements and calling it observability.",
    "{target}, your code has more layers than an onion and half the emotional impact.",
    "{target}, even your lockfile gave up and went to live on a farm.",
    "{target}, you named a variable 'data2'. We all saw it. We all judged you.",
    "{target}, your variable names are a cry for help in camelCase.",
    "{target}, you treat git revert like a lifestyle choice.",
    "{target}, your tests pass because they're afraid of you.",
    "{target}, you named a file 'final_v2_REAL'. We see you.",
    "{target}, your build script has more conditions than a soap opera.",
    "{target}, you copy-pasted so much your IDE filed a complaint.",
    "{target}, your commit history reads like a hostage note.",
    "{target}, you debug by staring harder. It hasn't worked yet.",
    "{target}, your code has comments that apologize for itself.",
    "{target}, you use 'temporary' as a unit of time.",
    "{target}, your regex has entered a second career as a curse.",
    "{target}, you merged on a Friday and called it courage.",
)
BLAMES: tuple[str, ...] = (
    "It was {target}. Clearly.",
    "Blame {target}. They were standing near the build at the time.",
    "The audit log says {target}. The audit log never lies.",
    "{target} has been nominated for this incident. Accepting nominations only.",
    "It was {target}. I have a screenshot. Do not ask me to show it.",
    "The audit trail points to {target}, and it has excellent taste.",
    "{target} was in the area. That's enough for me.",
    "Blame {target}. It's faster than understanding the problem.",
    "{target} signed the deployment. Case closed.",
    "A reliable source (me) says {target}.",
    "{target} has been promoted to Root Cause.",
    "The incident report lists {target}. Nobody read past the first line.",
)
EXCUSES: tuple[str, ...] = (
    "It works on my machine, and my machine is the only one that matters.",
    "The network is reliable. The network is reliable. (citation needed)",
    "I was caching. Aggressively.",
    "A compiler error is just a strongly worded suggestion.",
    "It's not technical debt if you call it legacy architecture.",
    "I was waiting for the cache to warm up. It's been three hours.",
    "My local environment has strong opinions.",
    "The bug only reproduces when I'm being watched.",
    "I thought that was a feature flag, not a landmine.",
    "The dependency changed. I didn't. That's on the dependency.",
    "I ran the tests. They ran back. We agreed to disagree.",
    "It's a known issue. I discovered it moments ago.",
    "The build server was feeling under the weather.",
    "I'm fairly sure this worked in a previous life.",
    "That's not drift, that's organic schema evolution.",
    "I was optimizing for developer happiness.",
    "The issue is between the keyboard and the chair, and the chair started it.",
)

ACTIONS: dict[str, tuple[str, str]] = {
    "fortune": ("Easter eggs", "A fortune cookie for the terminal"),
    "fact": ("Easter eggs", "A genuinely interesting fact"),
    "quote": ("Easter eggs", "A quote from a programmer"),
    "dadjoke": ("Easter eggs", "A groan-worthy dad joke"),
    "magic8ball": ("Easter eggs", "Ask the 8-ball a question"),
    "coinflip": ("Easter eggs", "Flip a coin"),
    "ascii": ("Easter eggs", "Print ASCII art (logo, cat, shrug, ship)"),
    "roast": ("Trolls", "A playful roast"),
    "blame": ("Trolls", "Assign blame for the incident"),
    "excuse": ("Trolls", "A ready-made engineer excuse"),
    "timer": ("Toys", "Count down for N seconds"),
    "pomodoro": ("Toys", "A focused work timer in minutes"),
    "countdown": ("Toys", "Print a visible countdown"),
    "clock": ("Toys", "A small ASCII clock"),
    "joke": ("Family", "A troll-pool joke (alias: nupm joke)"),
    "bored": ("Family", "Random offline micro-quest (alias: nupm bored)"),
    "list": ("Info", "List every fun action"),
}


def _quiet() -> bool:
    from . import ux

    return ux.flag("quiet") or ux.flag("json")


def fortune() -> str:
    return random.choice(FORTUNES)


def fact() -> str:
    return random.choice(FACTS)


def quote() -> str:
    text, author = random.choice(QUOTES)
    return f'"{text}"\n  -- {author}'


def dadjoke() -> str:
    return random.choice(DAD_JOKES)


def eight_ball(question: str) -> str:
    if not question.strip():
        return "Ask me a question: nupm fun magic8ball \"will it work?\""
    return f"  Q: {question}\n  A: {random.choice(EIGHT_BALL)}"


def coinflip() -> str:
    return random.choice(("HEADS", "TAILS"))


def ascii_art(which: str = "logo") -> str:
    return ASCII_ART.get(which.strip().lower(), ASCII_ART["logo"])


def roast(target: str = "you") -> str:
    return random.choice(ROASTS).format(target=target or "you")


def blame(target: str = "the compiler") -> str:
    return random.choice(BLAMES).format(target=target or "the compiler")


def excuse() -> str:
    return random.choice(EXCUSES)


def _sleep(seconds: float) -> None:
    """Interruptible sleep used by the timed toys."""
    import contextlib

    with contextlib.suppress(KeyboardInterrupt):
        time.sleep(seconds)


def timer(seconds: int = 10, *, label: str = "Timer") -> int:
    """Elapsed-time countdown to stderr; returns 0 when it completes."""
    from . import theme

    remaining = max(0, min(3600, int(seconds)))
    deadline = time.monotonic() + remaining
    if not _quiet():
        sys.stderr.write(f"  {theme.paint(theme.g().star, 'orange')} {label} started\n")
    while True:
        left = max(0.0, deadline - time.monotonic())
        if left <= 0:
            break
        if not _quiet():
            sys.stderr.write(f"\r  {theme.paint('*', 'cyan')} {left:.0f}s left   ")
            sys.stderr.flush()
        _sleep(min(1.0, left))
    if not _quiet():
        sys.stderr.write(f"\r  {theme.paint(theme.g().check, 'green')} {label} done          \n")
        sys.stderr.flush()
    return 0


def pomodoro(minutes: int = 25) -> int:
    return timer(max(1, int(minutes)) * 60, label="Pomodoro")


def countdown(seconds: int = 5) -> int:
    from . import theme

    for number in range(max(1, int(seconds)), 0, -1):
        if not _quiet():
            print(f"  {theme.paint(theme.g().bullet, 'cyan')} {number}")
        _sleep(1)
    if not _quiet():
        print(f"  {theme.paint(theme.g().check, 'green')} Go!")
    return 0


def joke(value: str = "") -> str:
    """One troll-pool joke (or ``value`` many) as a single text block."""
    from . import troll

    try:
        count = int(value) if str(value).strip() else 1
    except (TypeError, ValueError):
        count = 1
    if count < 1:
        count = 1
    if count > 10_000:
        count = 10_000
    return "\n".join(troll.random_joke() for _ in range(count))


def bored() -> str:
    """One random offline boredom-killer activity."""
    from . import troll

    return random.choice(troll.BORED_ACTIVITIES)


def clock() -> str:
    return datetime.now().strftime("%H:%M:%S  |  %Y-%m-%d")


def list_actions() -> str:
    from . import theme

    rows = [(name, detail) for name, (_group, detail) in ACTIONS.items()]
    return "\n".join(theme.tree(rows))
