"""Queue a joke for the next take: scripts/video/queue-joke.py <index|text>.

Called by scripts/studio.ps1 (the director's console). Writes joke_index
into video-mode.json — the next `nupm joke` / troll line fires exactly that
joke. Text search matches a case-insensitive substring of the pool.
"""
from __future__ import annotations

import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent.parent
sys.path.insert(0, str(ROOT))

from nupm import troll, videomode  # noqa: E402


def main(argv: list[str]) -> int:
    if not argv:
        print("usage: queue-joke.py <index|text|off>")
        return 2
    arg = " ".join(argv).strip()

    videomode.update(enabled=True)

    if arg.lower() == "off":
        videomode.update(joke_index=None)
        print("joke queue cleared (random again)")
        return 0

    if arg.isdigit():
        index = int(arg)
        if 0 <= index < len(troll._TROLL_JOKES):
            videomode.update(joke_index=index)
            print(f"queued [{index}]: {troll._TROLL_JOKES[index][:90]}")
            return 0
        print(f"index {index} out of range (pool has {len(troll._TROLL_JOKES)})")
        return 1

    needle = arg.lower()
    for index, joke in enumerate(troll._TROLL_JOKES):
        if needle in joke.lower():
            videomode.update(joke_index=index)
            print(f"queued [{index}]: {joke[:90]}")
            return 0
    print(f"no joke matches {arg!r}", file=sys.stderr)
    return 1


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
