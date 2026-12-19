"""Daily quests, streaks, achievements and the `nupm next` suggestion."""
from __future__ import annotations

import json
from datetime import date, timedelta
from types import SimpleNamespace

import pytest

from nupm import cli, quests, troll


@pytest.fixture()
def home(tmp_path, monkeypatch):
    monkeypatch.setenv("NOVIUM_HOME", str(tmp_path))
    return tmp_path


@pytest.fixture()
def quests_on(monkeypatch):
    monkeypatch.delenv("NOVIUM_NO_QUESTS", raising=False)


def _today() -> date:
    return date.today()


def _iso(day: date) -> str:
    return day.isoformat()


# --------------------------------------------------------------------------- #
# state file handling
# --------------------------------------------------------------------------- #

def test_state_path_env_and_default(home, monkeypatch):
    assert quests.state_path() == home / "quests.json"
    monkeypatch.delenv("NOVIUM_HOME")
    assert quests.state_path() == quests.Path.home() / ".novium" / "quests.json"


def test_read_state_missing_corrupt_and_non_dict(home):
    assert quests.read_state() == {}
    quests.state_path().write_text("{not json", encoding="utf-8")
    assert quests.read_state() == {}
    quests.state_path().write_text("[1, 2]", encoding="utf-8")
    assert quests.read_state() == {}


def test_save_failure_is_swallowed(home, monkeypatch):
    def boom(self, *a, **k):
        raise OSError("read-only")

    monkeypatch.setattr(quests.Path, "write_text", boom)
    lines = quests.record_event("joke", today=_today())
    assert any("First Steps" in ln for ln in lines)


# --------------------------------------------------------------------------- #
# quests / streak / achievements derivation
# --------------------------------------------------------------------------- #

def test_todays_quests_deterministic_subset():
    first = quests.todays_quests(_today())
    second = quests.todays_quests(_today())
    assert first == second and len(first) == 3
    pool_ids = {q["id"] for q in quests.QUEST_POOL}
    assert {q["id"] for q in first} <= pool_ids


def test_streak_counts_consecutive_days_including_today():
    today = _today()
    state = {"days": {_iso(today - timedelta(days=2)): {},
                      _iso(today - timedelta(days=1)): {}}}
    assert quests.streak(state, today) == 3
    assert quests.streak({}, today) == 1
    gapped = {"days": {_iso(today - timedelta(days=4)): {}}}
    assert quests.streak(gapped, today) == 1
    assert quests.streak({"days": []}, today) == 1


def test_achievements_metrics_and_corrupt_state():
    today = _today()
    state = {"days": {
        _iso(today): {"commands": 7,
                      "actions": {"install": 1, "joke": 10, "search": 5}},
        _iso(today - timedelta(days=1)): {"commands": 3,
                                          "actions": {"code": 3}},
        "bad-entry": [1, 2],
        "bad-actions": {"commands": "x", "actions": []},
    }}
    by_id = {a["id"]: a for a in quests.achievements(state)}
    assert by_id["warm-up"]["unlocked"] and by_id["warm-up"]["progress"] == 10
    assert by_id["rookie"]["unlocked"] and not by_id["regular"]["unlocked"]
    assert by_id["joker"]["unlocked"] and by_id["seeker"]["unlocked"]
    assert by_id["decoder"]["unlocked"]
    assert by_id["week"]["progress"] == 4  # bad-* keys still count as days
    locked = quests.achievements({"days": []})
    # Level achievements report progress 1 (everyone starts at level 1).
    assert all(not a["unlocked"] for a in locked)
    assert {a["id"]: a["progress"] for a in locked}["legend"] == 1


# --------------------------------------------------------------------------- #
# recording
# --------------------------------------------------------------------------- #

def test_record_event_unlocks_once_and_completes_quest(home):
    today = _today()
    first = quests.record_event("joke", today=today)
    assert any("First Steps" in ln for ln in first)
    second = quests.record_event("joke", today=today)
    assert not any("First Steps" in ln for ln in second)
    state = quests.read_state()
    entry = state["days"][_iso(today)]
    assert entry["commands"] == 2 and entry["actions"]["joke"] == 2
    lines = []
    for _ in range(3):
        lines += quests.record_event("joke", today=today)
    # Whatever today's set is, the joke quest (if dealt) completes exactly
    # once; without it in today's set no quest line for jokes may appear.
    dealt = {q["id"] for q in quests.todays_quests(today)}
    joke_lines = [ln for ln in lines if "jokes like a champ" in ln]
    assert len(joke_lines) == (1 if "jokes" in dealt else 0)


def test_record_event_aliases_and_dry_run_preview(home):
    today = _today()
    quests.record_event("i", today=today)
    quests.record_event("error-code", today=today)
    quests.record_event("setup", today=today)
    entry = quests.read_state()["days"][_iso(today)]
    assert entry["actions"]["install"] == 1
    assert entry["actions"]["code"] == 1
    assert entry["actions"]["doctor"] == 1
    before = entry["commands"]
    quests.record_event("install", dry_run=True, today=today)
    after = quests.read_state()["days"][_iso(today)]
    assert after["commands"] == before
    assert after["actions"]["preview"] == 1


def test_record_event_survives_corrupt_shapes(home):
    today = _today()
    for shape in ({"days": []},
                  {"days": {_iso(today): [1, 2]}},
                  {"days": {_iso(today): {"actions": []}}},
                  {"seen_achievements": {"x": 1},
                   "days": {_iso(today): {"quests_done": {"x": 1}}}}):
        quests.state_path().write_text(json.dumps(shape), encoding="utf-8")
        lines = quests.record_event("joke", today=today)
        assert any("First Steps" in ln for ln in lines)
        entry = quests.read_state()["days"][_iso(today)]
        assert entry["actions"]["joke"] == 1


def test_level_info_boundaries():
    def state(exp):
        return {"days": {"d": {"commands": exp, "actions": {}}}}

    assert quests.level_info(state(0)) == {
        "level": 1, "exp": 0, "exp_in_level": 0, "exp_per_level": 20}
    assert quests.level_info(state(19))["level"] == 1
    assert quests.level_info(state(20))["level"] == 2
    assert quests.level_info(state(47))["exp_in_level"] == 7
    by_id = {a["id"]: a for a in quests.achievements(state(180))}
    assert by_id["legend"]["progress"] == 10 and by_id["legend"]["unlocked"]
    assert by_id["rising-star"]["unlocked"]


def test_suggest_next_four_branches(tmp_path):
    assert quests.suggest_next(tmp_path) == "nupm setup --dry-run"
    (tmp_path / "novium.json").write_text("{}", encoding="utf-8")
    assert quests.suggest_next(tmp_path) == "nupm i"
    (tmp_path / "novium.lock.json").write_text("{}", encoding="utf-8")
    assert quests.suggest_next(tmp_path) == "nupm quests"
    import os
    future = (tmp_path / "novium.lock.json").stat().st_mtime + 100
    os.utime(tmp_path / "novium.json", (future, future))
    assert quests.suggest_next(tmp_path) == "nupm status"


def test_summary_from_explicit_state_and_disk(home):
    today = _today()
    quests.record_event("joke", today=today)
    data = quests.summary(today=today)
    assert data["date"] == _iso(today) and data["streak"] == 1
    assert data["commands_today"] == 1
    assert (data["level"], data["exp"], data["exp_in_level"]) == (1, 1, 1)
    assert data["exp_per_level"] == quests.EXP_PER_LEVEL == 20
    assert len(data["quests"]) == 3 and data["achievements_total"] == 12
    explicit = quests.summary(state={}, today=today)
    assert explicit["commands_today"] == 0


# --------------------------------------------------------------------------- #
# cli hook branches
# --------------------------------------------------------------------------- #

def test_hook_records_successful_tracked_command(home, quests_on):
    cli._record_quest_event(SimpleNamespace(command="joke", dry_run=False), 0)
    state = quests.read_state()
    assert state["days"][_iso(_today())]["actions"]["joke"] == 1


def test_hook_skips_failure_optout_and_untracked(home, quests_on, monkeypatch):
    cli._record_quest_event(SimpleNamespace(command="joke", dry_run=False), 1)
    cli._record_quest_event(SimpleNamespace(command="help", dry_run=False), 0)
    monkeypatch.setenv("NOVIUM_NO_QUESTS", "1")
    cli._record_quest_event(SimpleNamespace(command="joke", dry_run=False), 0)
    assert not quests.state_path().exists()


def test_hook_swallows_recorder_errors(home, quests_on, monkeypatch):
    def boom(*a, **k):
        raise RuntimeError("disk on fire")

    monkeypatch.setattr(quests, "record_event", boom)
    cli._record_quest_event(SimpleNamespace(command="joke", dry_run=False), 0)


# --------------------------------------------------------------------------- #
# end-to-end commands
# --------------------------------------------------------------------------- #

def test_main_quests_plain_json_achievements_and_dry_run(
        home, quests_on, capsys, monkeypatch):
    quests.record_event("joke", today=_today())
    assert cli.main(["quests"]) == 0
    out = capsys.readouterr().out
    assert "Today's quests" in out and "Suggested next:" in out
    assert "Level 1 - 1 EXP total" in out and "1/20 EXP to level 2" in out

    assert cli.main(["quests", "--json"]) == 0
    payload = json.loads(capsys.readouterr().out)
    assert payload["streak"] == 1 and len(payload["quests"]) == 3

    assert cli.main(["quests", "--achievements"]) == 0
    out = capsys.readouterr().out
    assert "First Steps" in out and "Century" in out

    assert cli.main(["quests", "--dry-run"]) == 0
    assert "[dry-run]" in capsys.readouterr().out


def test_main_quests_marks_completed_quest(home, quests_on, capsys, monkeypatch):
    fixed = [{"id": "jokes", "title": "Take 3 jokes like a champ",
              "action": "joke", "target": 3, "command": "nupm joke"}]
    monkeypatch.setattr(quests, "todays_quests", lambda day=None: fixed)
    for _ in range(3):
        quests.record_event("joke", today=_today())
    assert cli.main(["quests"]) == 0
    out = capsys.readouterr().out
    assert "[x] Take 3 jokes like a champ" in out


def test_main_next_and_dry_run(home, quests_on, capsys, tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    assert cli.main(["next"]) == 0
    assert capsys.readouterr().out.strip() == "nupm setup --dry-run"
    assert cli.main(["next", "--dry-run"]) == 0
    assert "[dry-run]" in capsys.readouterr().out


def test_main_joke_records_and_toasts_when_interactive(
        home, quests_on, capsys, monkeypatch):
    assert cli.main(["joke"]) == 0
    capsys.readouterr()
    entry = quests.read_state()["days"][_iso(_today())]
    assert entry["actions"]["joke"] == 1

    monkeypatch.setattr(cli, "_interactive", lambda: True)
    (home / "quests.json").unlink()
    assert cli.main(["joke"]) == 0
    err = capsys.readouterr().err
    assert "Achievement unlocked: First Steps" in err


def test_main_quests_shows_level_bar(home, quests_on, capsys):
    seeded = {"days": {_iso(_today()): {"commands": 27, "actions": {}}}}
    quests.state_path().write_text(json.dumps(seeded), encoding="utf-8")
    assert cli.main(["quests"]) == 0
    out = capsys.readouterr().out
    assert "Level 2 - 27 EXP total" in out
    assert "7/20 EXP to level 3" in out and "[#######-------------]" in out
    assert cli.main(["quests", "--json"]) == 0
    payload = json.loads(capsys.readouterr().out)
    # The plain `quests` run above itself earned 1 EXP before this display.
    assert (payload["level"], payload["exp_in_level"]) == (2, 8)


def test_main_bored_prints_pool_activity_and_earns_exp(
        home, quests_on, capsys):
    assert cli.main(["bored"]) == 0
    out = capsys.readouterr().out.strip()
    assert out in troll.BORED_ACTIVITIES
    entry = quests.read_state()["days"][_iso(_today())]
    assert entry["actions"]["bored"] == 1 and entry["commands"] == 1


def test_main_fun_family_routes_earn_their_member_exp(
        home, quests_on, capsys):
    assert cli.main(["fun", "joke", "2"]) == 0
    capsys.readouterr()
    assert cli.main(["fun", "bored"]) == 0
    capsys.readouterr()
    assert cli.main(["fun", "fortune"]) == 0
    capsys.readouterr()
    entry = quests.read_state()["days"][_iso(_today())]
    assert entry["actions"]["joke"] == 1
    assert entry["actions"]["bored"] == 1
    assert entry["actions"]["fun"] == 1
    assert entry["commands"] == 3


def test_main_joke_opted_out_by_default_fixture(home, capsys):
    # The autouse conftest fixture sets NOVIUM_NO_QUESTS=1 for the suite.
    assert cli.main(["joke"]) == 0
    capsys.readouterr()
    assert not quests.state_path().exists()
