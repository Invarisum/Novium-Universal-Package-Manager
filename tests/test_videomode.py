"""Director's-cut video mode: deterministic jokes + version on camera."""
from __future__ import annotations

import json

import pytest

from nupm import troll, videomode


@pytest.fixture(autouse=True)
def _isolated_state(tmp_path, monkeypatch):
    monkeypatch.setenv("NOVIUM_HOME", str(tmp_path / "home"))


def test_disabled_by_default():
    assert videomode.enabled() is False
    assert videomode.joke_index(10) is None
    assert videomode.version_override() is None
    assert videomode.read_state() == {}


def test_update_and_read_roundtrip():
    state = videomode.update(enabled=True, joke_index=3, version="1.4.0")
    assert state == {"enabled": True, "joke_index": 3, "version": "1.4.0"}
    assert videomode.enabled() is True
    assert videomode.joke_index(10) == 3
    assert videomode.version_override() == "1.4.0"
    on_disk = json.loads(
        (videomode._state_path()).read_text(encoding="utf-8"))
    assert on_disk["joke_index"] == 3


def test_clear_disables_and_drops_overrides():
    videomode.update(enabled=True, joke_index=1, version="9.9.9")
    videomode.clear()
    assert videomode.enabled() is False
    assert videomode.joke_index(10) is None
    assert videomode.version_override() is None


def test_joke_index_out_of_range_falls_back_to_random():
    videomode.update(enabled=True, joke_index=999)
    assert videomode.joke_index(10) is None
    videomode.update(joke_index=-1)
    assert videomode.joke_index(10) is None


def test_joke_index_non_integer_falls_back_to_random():
    videomode.update(enabled=True, joke_index="actor")
    assert videomode.joke_index(10) is None


def test_joke_index_missing_is_typeerror_path():
    # `mode on` with nothing queued: int(None) raises TypeError -> random.
    videomode.update(enabled=True)
    assert videomode.joke_index(10) is None


def test_joke_index_unconvertible_object_falls_back_to_random():
    videomode.update(enabled=True, joke_index=[1, 2])
    assert videomode.joke_index(10) is None


def test_empty_version_string_is_no_override():
    videomode.update(enabled=True, version="")
    assert videomode.version_override() is None


def test_state_path_defaults_to_home_when_novium_home_unset(monkeypatch, tmp_path):
    monkeypatch.delenv("NOVIUM_HOME", raising=False)
    monkeypatch.setenv("USERPROFILE", str(tmp_path))
    monkeypatch.setenv("HOME", str(tmp_path))
    assert videomode._state_path() == tmp_path / ".novium" / "video-mode.json"


def test_disabled_state_ignores_queued_joke():
    videomode.update(enabled=False, joke_index=2)
    assert videomode.joke_index(10) is None


def test_random_joke_deterministic_when_queued():
    videomode.update(enabled=True, joke_index=0)
    first = troll.random_joke()
    assert first == troll._TROLL_JOKES[0]
    videomode.update(joke_index=4)
    assert troll.random_joke() == troll._TROLL_JOKES[4]


def test_typo_joke_deterministic_when_queued():
    videomode.update(enabled=True, joke_index=0)
    needle = troll.typo_joke("instal", "install")
    assert needle == troll._TYPO_JOKES[0].format(bad="instal",
                                                 good="install")


def test_corrupt_state_file_reads_empty(tmp_path):
    state = videomode._state_path()
    state.parent.mkdir(parents=True, exist_ok=True)
    state.write_text("{not json", encoding="utf-8")
    assert videomode.read_state() == {}
    assert videomode.enabled() is False


def test_display_version_override_flows_through_cli(capsys):
    from nupm.cli import build_parser

    videomode.update(enabled=True, version="1.4.0")
    with pytest.raises(SystemExit) as exc:
        build_parser().parse_args(["--version"])
    assert exc.value.code == 0
    assert "nupm 1.4.0" in capsys.readouterr().out


def test_cli_main_fast_version_path_respects_override(capsys):
    from nupm import cli

    videomode.update(enabled=True, version="1.4.0")
    with pytest.raises(SystemExit) as exc:
        cli.main(["--version"])
    assert exc.value.code == 0
    assert capsys.readouterr().out.strip() == "nupm 1.4.0"


def test_cli_main_fast_version_path_shows_pkg_version_when_off(capsys):
    import nupm
    from nupm import cli

    with pytest.raises(SystemExit) as exc:
        cli.main(["-V"])
    assert exc.value.code == 0
    assert capsys.readouterr().out.strip() == f"nupm {nupm.__version__}"


def test_display_version_without_override_shows_pkg_version():
    import nupm
    from nupm.cli import _display_version

    assert _display_version() == nupm.__version__
    videomode.update(enabled=True, version="1.4.0")
    assert _display_version() == "1.4.0"
    videomode.update(enabled=False)
    assert _display_version() == nupm.__version__
