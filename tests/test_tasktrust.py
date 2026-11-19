"""Hermetic tests for NUPM's configurable task-trust gate.

No real prompts or terminals are used: ``sys.stdin`` is replaced with a tiny
fake and ``builtins.input`` is patched per test via ``monkeypatch``.
"""
from __future__ import annotations

import hashlib
import json
import sys
from pathlib import Path

import pytest

from nupm import tasktrust
from nupm.tasktrust import TaskDenied


class _Stdin:
    """Minimal stdin stand-in exposing only the ``isatty`` probe we need."""

    def __init__(self, tty: bool = False) -> None:
        self._tty = tty

    def isatty(self) -> bool:
        return self._tty


def _set_tty(monkeypatch: pytest.MonkeyPatch, tty: bool = True) -> None:
    monkeypatch.setattr(sys, "stdin", _Stdin(tty))


def _answer(monkeypatch: pytest.MonkeyPatch, value: str = "y") -> list[str]:
    """Patch input to return ``value`` and record the prompts it receives."""
    prompts: list[str] = []

    def fake_input(prompt: str = "") -> str:
        prompts.append(prompt)
        return value

    monkeypatch.setattr("builtins.input", fake_input)
    return prompts


def _raise_on_input(monkeypatch: pytest.MonkeyPatch, exc: Exception) -> None:
    def fake_input(prompt: str = "") -> str:
        raise exc

    monkeypatch.setattr("builtins.input", fake_input)


@pytest.fixture(autouse=True)
def _hermetic(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv("NOVIUM_TASK_POLICY", raising=False)
    monkeypatch.setattr(sys, "stdin", _Stdin(False))
    _raise_on_input(monkeypatch, AssertionError("input() should not be called"))


def test_command_hash_is_stable_and_normalizes_outer_whitespace() -> None:
    expected = hashlib.sha256(b"echo hi").hexdigest()
    assert tasktrust.command_hash("echo hi") == expected
    assert tasktrust.command_hash("  echo hi  ") == expected
    assert tasktrust.command_hash("\techo hi\n") == expected
    # Internal whitespace is part of the command and must not be collapsed.
    assert tasktrust.command_hash("echo  hi") != expected


def test_trust_file_location(tmp_path: Path) -> None:
    assert tasktrust.trust_file(tmp_path) == tmp_path / ".novium" / "task-trust.json"


def test_load_missing_file_returns_repaired_defaults_without_writing(tmp_path: Path) -> None:
    assert tasktrust.load_trust(tmp_path) == {
        "version": 1, "allow": [], "deny": [], "policy": "ask",
    }
    assert not tasktrust.trust_file(tmp_path).exists()


def test_load_corrupt_json_is_tolerated(tmp_path: Path) -> None:
    path = tasktrust.trust_file(tmp_path)
    path.parent.mkdir(parents=True)
    path.write_text("{not valid json", encoding="utf-8")
    assert tasktrust.load_trust(tmp_path)["allow"] == []
    assert tasktrust.load_trust(tmp_path)["policy"] == "ask"


def test_load_repairs_keys_and_malformed_entries(tmp_path: Path) -> None:
    path = tasktrust.trust_file(tmp_path)
    path.parent.mkdir(parents=True)
    path.write_text(json.dumps({
        "version": "1",
        "allow": [None, "junk", {"command": "no hash"},
                  {"hash": "good", "command": "echo ok"}],
        "deny": "not-a-list",
        "policy": "bogus",
    }), encoding="utf-8")
    data = tasktrust.load_trust(tmp_path)
    assert data["version"] == 1
    assert data["allow"] == [{"hash": "good", "command": "echo ok"}]
    assert data["deny"] == []
    assert data["policy"] == "ask"


def test_save_trust_is_atomic_and_leaves_no_temp_files(tmp_path: Path) -> None:
    tasktrust.save_trust(tmp_path, {"version": 1, "allow": [], "deny": [],
                                    "policy": "never"})
    path = tasktrust.trust_file(tmp_path)
    assert path.is_file()
    assert [p.name for p in path.parent.iterdir()] == ["task-trust.json"]
    assert tasktrust.load_trust(tmp_path)["policy"] == "never"


def test_always_mode_runs_without_recording(tmp_path: Path) -> None:
    tasktrust.deny_command(tmp_path, "echo blocked")
    assert tasktrust.check_task("echo blocked", tmp_path,
                                config={"task_policy": "always"}) is True
    assert tasktrust.check_task("echo anything", tmp_path,
                                env={"NOVIUM_TASK_POLICY": "always"}) is True
    # 'always' remembers nothing: the pre-existing deny is untouched either way.
    assert len(tasktrust.load_trust(tmp_path)["deny"]) == 1


def test_never_mode_denies_even_previously_allowed(tmp_path: Path) -> None:
    tasktrust.allow_command(tmp_path, "echo ok")
    with pytest.raises(TaskDenied):
        tasktrust.check_task("echo ok", tmp_path, config={"task_policy": "never"})
    with pytest.raises(TaskDenied):
        tasktrust.check_task("echo new", tmp_path, env={"NOVIUM_TASK_POLICY": "never"})
    assert tasktrust.list_trusted(tmp_path) != []


def test_env_overrides_config_and_invalid_values_fall_back(tmp_path: Path) -> None:
    # Env wins over config.
    assert tasktrust.check_task("echo x", tmp_path,
                                config={"task_policy": "never"},
                                env={"NOVIUM_TASK_POLICY": "always"}) is True
    with pytest.raises(TaskDenied):
        tasktrust.check_task("echo x", tmp_path,
                             config={"task_policy": "always"},
                             env={"NOVIUM_TASK_POLICY": "never"})
    # An invalid env value is ignored, so config still applies.
    assert tasktrust.policy_for(tmp_path, config={"task_policy": "always"},
                                env={"NOVIUM_TASK_POLICY": "bogus"}) == "always"
    assert tasktrust.policy_for(tmp_path, config={"task_policy": "bogus"}) == "ask"


def test_policy_for_can_read_stored_file_policy(tmp_path: Path) -> None:
    data = tasktrust.load_trust(tmp_path)
    data["policy"] = "always"
    tasktrust.save_trust(tmp_path, data)
    assert tasktrust.policy_for(tmp_path) == "always"
    # Config still overrides the on-disk policy.
    assert tasktrust.policy_for(tmp_path, config={"task_policy": "never"}) == "never"


def test_first_yes_is_recorded_and_persists_across_calls(tmp_path: Path,
                                                         monkeypatch: pytest.MonkeyPatch) -> None:
    _set_tty(monkeypatch)
    prompts = _answer(monkeypatch, "y")
    assert tasktrust.check_task("echo build", tmp_path) is True
    assert len(prompts) == 1
    assert "echo build" in prompts[0]

    stored = tasktrust.load_trust(tmp_path)
    assert stored["allow"][0]["hash"] == tasktrust.command_hash("echo build")
    assert stored["allow"][0]["command"] == "echo build"
    assert stored["allow"][0]["approved_at"]

    # The second call must not prompt again (input still patched to assert).
    assert tasktrust.check_task("  echo build  ", tmp_path) is True
    assert len(prompts) == 1


def test_first_no_is_recorded_and_persists_across_calls(tmp_path: Path,
                                                        monkeypatch: pytest.MonkeyPatch) -> None:
    _set_tty(monkeypatch)
    _answer(monkeypatch, "n")
    with pytest.raises(TaskDenied):
        tasktrust.check_task("rm -rf stuff", tmp_path)
    stored = tasktrust.load_trust(tmp_path)
    assert stored["deny"][0]["hash"] == tasktrust.command_hash("rm -rf stuff")
    assert stored["allow"] == []
    with pytest.raises(TaskDenied):
        tasktrust.check_task("rm -rf stuff", tmp_path)


def test_default_answer_is_deny(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    _set_tty(monkeypatch)
    _answer(monkeypatch, "")
    with pytest.raises(TaskDenied):
        tasktrust.check_task("echo x", tmp_path)
    assert len(tasktrust.load_trust(tmp_path)["deny"]) == 1


def test_assume_yes_allows_and_records_without_prompting(tmp_path: Path) -> None:
    assert tasktrust.check_task("echo ci", tmp_path, assume_yes=True,
                                non_interactive=True) is True
    assert [entry["command"] for entry in tasktrust.list_trusted(tmp_path)] == ["echo ci"]


def test_non_interactive_denial_explains_how_to_proceed(tmp_path: Path) -> None:
    with pytest.raises(TaskDenied) as info:
        tasktrust.check_task("echo ci", tmp_path, non_interactive=True)
    message = str(info.value)
    assert "--yes" in message
    assert "NOVIUM_TASK_POLICY=always" in message
    # Non-interactive refusal must not silently remember anything.
    assert not tasktrust.trust_file(tmp_path).exists()

    # A non-TTY stdin (the hermetic default) is denied even without the flag.
    with pytest.raises(TaskDenied):
        tasktrust.check_task("echo ci", tmp_path)


def test_eof_records_deny(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    _set_tty(monkeypatch)
    _raise_on_input(monkeypatch, EOFError())
    with pytest.raises(TaskDenied):
        tasktrust.check_task("echo eof", tmp_path)
    assert len(tasktrust.load_trust(tmp_path)["deny"]) == 1


def test_keyboard_interrupt_records_deny(tmp_path: Path,
                                         monkeypatch: pytest.MonkeyPatch) -> None:
    _set_tty(monkeypatch)
    _raise_on_input(monkeypatch, KeyboardInterrupt())
    with pytest.raises(TaskDenied):
        tasktrust.check_task("echo interrupt", tmp_path)
    assert len(tasktrust.load_trust(tmp_path)["deny"]) == 1


def test_explainer_is_called_before_prompt(tmp_path: Path,
                                           monkeypatch: pytest.MonkeyPatch) -> None:
    _set_tty(monkeypatch)
    _answer(monkeypatch, "yes")
    seen: list[str] = []
    assert tasktrust.check_task("echo explain", tmp_path,
                                explainer=seen.append) is True
    assert seen == ["echo explain"]


def test_explicit_allow_helpers_and_listing(tmp_path: Path) -> None:
    tasktrust.allow_command(tmp_path, "echo first")
    tasktrust.allow_command(tmp_path, "echo second")
    listed = tasktrust.list_trusted(tmp_path)
    assert [entry["command"] for entry in listed] == ["echo first", "echo second"]
    listed[0]["command"] = "tampered"
    assert tasktrust.list_trusted(tmp_path)[0]["command"] == "echo first"


def test_allow_and_deny_helpers_move_a_command_between_lists(tmp_path: Path) -> None:
    tasktrust.deny_command(tmp_path, "echo flip")
    assert len(tasktrust.load_trust(tmp_path)["deny"]) == 1
    tasktrust.allow_command(tmp_path, "echo flip")
    data = tasktrust.load_trust(tmp_path)
    assert [e["command"] for e in data["allow"]] == ["echo flip"]
    assert data["deny"] == []
    # Re-allowing the same command must not duplicate the entry.
    tasktrust.allow_command(tmp_path, "echo flip")
    assert len(tasktrust.load_trust(tmp_path)["allow"]) == 1
    tasktrust.deny_command(tmp_path, "echo flip")
    assert len(tasktrust.load_trust(tmp_path)["deny"]) == 1


def test_clear_trust_forgets_decisions(tmp_path: Path) -> None:
    tasktrust.allow_command(tmp_path, "echo a")
    tasktrust.deny_command(tmp_path, "echo b")
    tasktrust.clear_trust(tmp_path)
    assert tasktrust.list_trusted(tmp_path) == []
    assert tasktrust.load_trust(tmp_path)["deny"] == []
    assert tasktrust.load_trust(tmp_path)["policy"] == "ask"


def test_long_commands_are_truncated_in_prompts_and_errors(tmp_path: Path,
                                                           monkeypatch: pytest.MonkeyPatch) -> None:
    secret = "API_TOKEN=supersecretvalue"
    command = "echo build " + ("x" * 200) + " " + secret

    _set_tty(monkeypatch)
    prompts = _answer(monkeypatch, "n")
    with pytest.raises(TaskDenied) as info:
        tasktrust.check_task(command, tmp_path)
    assert "supersecretvalue" not in prompts[0]
    assert "supersecretvalue" not in str(info.value)
    assert len(prompts[0]) <= len("nupm: run declared task? [y/N] ") + tasktrust.DISPLAY_LIMIT + 2

    tasktrust.clear_trust(tmp_path)
    with pytest.raises(TaskDenied) as info:
        tasktrust.check_task(command, tmp_path, non_interactive=True)
    assert "supersecretvalue" not in str(info.value)
