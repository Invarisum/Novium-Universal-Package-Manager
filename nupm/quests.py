"""Daily quests, streaks and achievements — the habit loop.

A tiny JSON file in the NUPM home directory (``quests.json``) remembers
which commands you ran each day. From that, three things are derived:

- **Daily quests**: three deterministic micro-challenges per calendar day
  (seeded by the date, so everyone — and every run — agrees on today's set).
- **Streak**: consecutive active days, today included.
- **Achievements**: lifetime milestones (first install, 10 jokes, …).

Recording is best-effort: ``cli.main`` calls :func:`record_event` after a
successful, quest-relevant command and swallows every failure, so this
module can never break the command the user actually ran. Unlock toasts
are printed by the caller only in a real interactive terminal.

Set ``NOVIUM_NO_QUESTS=1`` to opt out entirely (nothing is recorded).
"""
from __future__ import annotations

import json
import os
import random
from collections.abc import Iterator
from datetime import date, timedelta
from pathlib import Path
from typing import Any

_STATE_FILE = "quests.json"

#: Tracked commands needed per level. Every recorded command is 1 EXP.
EXP_PER_LEVEL = 20

#: (id, title, action, daily target, suggested command)
QUEST_POOL: tuple[dict[str, Any], ...] = (
    {"id": "preview", "title": "Preview something safely", "action": "preview",
     "target": 1, "command": "nupm i <pkg> --dry-run"},
    {"id": "jokes", "title": "Take 3 jokes like a champ", "action": "joke",
     "target": 3, "command": "nupm joke"},
    {"id": "explorer", "title": "Search the registry twice", "action": "search",
     "target": 2, "command": "nupm search blender"},
    {"id": "medic", "title": "Run a health check", "action": "doctor",
     "target": 1, "command": "nupm doctor"},
    {"id": "historian", "title": "Dig through your history", "action": "log",
     "target": 1, "command": "nupm log"},
    {"id": "coder", "title": "Decode an error code", "action": "code",
     "target": 1, "command": "nupm code 1-04"},
    {"id": "dashboard", "title": "Glance at project status", "action": "status",
     "target": 1, "command": "nupm status"},
    {"id": "installer", "title": "Install a package", "action": "install",
     "target": 1, "command": "nupm i hello-novium"},
    {"id": "bored", "title": "Bored? Not anymore", "action": "bored",
     "target": 1, "command": "nupm bored"},
)

#: (id, name, description, metric key, target)
ACHIEVEMENTS: tuple[tuple[str, str, str, str, int], ...] = (
    ("first-steps", "First Steps", "Run any tracked NUPM command", "total", 1),
    ("warm-up", "Warming Up", "Run 10 commands", "total", 10),
    ("century", "Century", "Run 100 commands", "total", 100),
    ("rising-star", "Rising Star", "Reach level 5", "level", 5),
    ("legend", "Living Legend", "Reach level 10", "level", 10),
    ("rookie", "Package Rookie", "Install 1 package", "install", 1),
    ("regular", "Package Regular", "Install 10 packages", "install", 10),
    ("joker", "Joke Connoisseur", "Hear 10 jokes", "joke", 10),
    ("seeker", "Registry Seeker", "Search 5 times", "search", 5),
    ("time-traveller", "Time Traveller", "Restore a file once", "restore", 1),
    ("decoder", "Code Decoder", "Look up 3 error codes", "code", 3),
    ("week", "Week of Wonders", "Be active on 7 different days", "days", 7),
)

_ACTION_ALIASES = {
    "i": "install",
    "add": "install",
    "install": "install",
    "reinstall": "install",
    "setup": "doctor",
    "error-code": "code",
}


def state_path() -> Path:
    root = os.environ.get("NOVIUM_HOME", "").strip()
    base = Path(root).expanduser() if root else Path.home() / ".novium"
    return base / _STATE_FILE


def read_state() -> dict[str, Any]:
    try:
        data = json.loads(state_path().read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}
    return data if isinstance(data, dict) else {}


def _save(state: dict[str, Any]) -> None:
    path = state_path()
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(json.dumps(state, indent=2, sort_keys=True),
                        encoding="utf-8")
    except OSError:
        pass


def _as_int(value: Any) -> int:
    return value if isinstance(value, int) else 0


def _iter_days(state: dict[str, Any]) -> Iterator[dict[str, Any]]:
    days = state.get("days")
    if not isinstance(days, dict):
        return
    for entry in days.values():
        if isinstance(entry, dict):
            yield entry


def _day_keys(state: dict[str, Any]) -> set[str]:
    days = state.get("days")
    return set(days) if isinstance(days, dict) else set()


def _day_entry(state: dict[str, Any], iso: str) -> dict[str, Any]:
    days = state.get("days")
    if not isinstance(days, dict):
        return {}
    entry = days.get(iso)
    return entry if isinstance(entry, dict) else {}


def _actions_on(state: dict[str, Any], iso: str, action: str) -> int:
    actions = _day_entry(state, iso).get("actions")
    if not isinstance(actions, dict):
        return 0
    return _as_int(actions.get(action, 0))


def _action_total(state: dict[str, Any], action: str) -> int:
    total = 0
    for entry in _iter_days(state):
        actions = entry.get("actions")
        if isinstance(actions, dict):
            total += _as_int(actions.get(action, 0))
    return total


def _metric(state: dict[str, Any], key: str) -> int:
    if key == "total":
        return sum(_as_int(entry.get("commands", 0)) for entry in _iter_days(state))
    if key == "days":
        return len(_day_keys(state))
    if key == "level":
        return _metric(state, "total") // EXP_PER_LEVEL + 1
    return _action_total(state, key)


def level_info(state: dict[str, Any]) -> dict[str, Any]:
    """XP/level derived from lifetime tracked commands (1 command = 1 EXP)."""
    total = _metric(state, "total")
    return {"level": total // EXP_PER_LEVEL + 1,
            "exp": total,
            "exp_in_level": total % EXP_PER_LEVEL,
            "exp_per_level": EXP_PER_LEVEL}


def todays_quests(day: date | None = None) -> list[dict[str, Any]]:
    """The three quests for ``day`` (today by default), deterministically."""
    day = day or date.today()
    return [dict(q) for q in random.Random(day.isoformat()).sample(QUEST_POOL, 3)]


def streak(state: dict[str, Any], today: date | None = None) -> int:
    """Consecutive active days, counting today as active."""
    day = today or date.today()
    active = _day_keys(state)
    active.add(day.isoformat())
    count = 0
    cursor = day
    while cursor.isoformat() in active:
        count += 1
        cursor -= timedelta(days=1)
    return count


def achievements(state: dict[str, Any]) -> list[dict[str, Any]]:
    out = []
    for ach_id, name, desc, key, target in ACHIEVEMENTS:
        progress = _metric(state, key)
        out.append({"id": ach_id, "name": name, "description": desc,
                    "progress": progress, "target": target,
                    "unlocked": progress >= target})
    return out


def _mutable_entry(state: dict[str, Any], iso: str) -> dict[str, Any]:
    days = state.setdefault("days", {})
    if not isinstance(days, dict):
        raise TypeError("quests.days is not a mapping")
    entry = days.setdefault(iso, {})
    if not isinstance(entry, dict):
        raise TypeError("quests day entry is not a mapping")
    actions = entry.setdefault("actions", {})
    entry["commands"] = _as_int(entry.get("commands", 0))
    if not isinstance(actions, dict):
        raise TypeError("quests actions is not a mapping")
    return entry


def record_event(command: str, *, dry_run: bool = False,
                 today: date | None = None) -> list[str]:
    """Record one successful command; return newly-unlocked toast lines."""
    day = today or date.today()
    iso = day.isoformat()
    state = read_state()
    try:
        entry = _mutable_entry(state, iso)
    except (AttributeError, TypeError, ValueError):
        state = {}
        entry = _mutable_entry(state, iso)
    actions = entry["actions"]
    if dry_run:
        actions["preview"] = _as_int(actions.get("preview", 0)) + 1
    else:
        entry["commands"] += 1
        action = _ACTION_ALIASES.get(command, command)
        actions[action] = _as_int(actions.get(action, 0)) + 1
    done = entry.get("quests_done")
    if not isinstance(done, list):
        done = []
        entry["quests_done"] = done
    lines: list[str] = []
    for quest in todays_quests(day):
        if quest["id"] not in done and \
                _actions_on(state, iso, quest["action"]) >= quest["target"]:
            done.append(quest["id"])
            lines.append(f"* Quest complete: {quest['title']} "
                         f"- run `nupm quests`")
    seen = state.get("seen_achievements")
    if not isinstance(seen, list):
        seen = []
        state["seen_achievements"] = seen
    for ach in achievements(state):
        if ach["unlocked"] and ach["id"] not in seen:
            seen.append(ach["id"])
            lines.append(f"* Achievement unlocked: {ach['name']} - "
                         f"{ach['description']}")
    _save(state)
    return lines


def suggest_next(cwd: str | Path | None = None) -> str:
    """The single best next command for the project at ``cwd``."""
    base = Path(cwd) if cwd else Path.cwd()
    manifest = base / "novium.json"
    lock = base / "novium.lock.json"
    if not manifest.exists():
        return "nupm setup --dry-run"
    if not lock.exists():
        return "nupm i"
    if manifest.stat().st_mtime > lock.stat().st_mtime:
        return "nupm status"
    return "nupm quests"


def summary(state: dict[str, Any] | None = None,
            today: date | None = None) -> dict[str, Any]:
    """Everything ``nupm quests`` prints, as one machine-readable dict."""
    if state is None:
        state = read_state()
    day = today or date.today()
    iso = day.isoformat()
    done = _day_entry(state, iso).get("quests_done")
    done_ids = done if isinstance(done, list) else []
    quests = []
    for quest in todays_quests(day):
        quests.append({**quest,
                       "progress": _actions_on(state, iso, quest["action"]),
                       "done": quest["id"] in done_ids})
    achs = achievements(state)
    info = level_info(state)
    return {
        "date": iso,
        "level": info["level"],
        "exp": info["exp"],
        "exp_in_level": info["exp_in_level"],
        "exp_per_level": info["exp_per_level"],
        "streak": streak(state, day),
        "commands_today": _as_int(_day_entry(state, iso).get("commands", 0)),
        "quests": quests,
        "achievements_unlocked": sum(1 for a in achs if a["unlocked"]),
        "achievements_total": len(achs),
        "suggested_next": suggest_next(),
    }


__all__ = ["ACHIEVEMENTS", "EXP_PER_LEVEL", "QUEST_POOL", "achievements",
           "level_info", "read_state", "record_event", "state_path",
           "streak", "suggest_next", "summary", "todays_quests"]
