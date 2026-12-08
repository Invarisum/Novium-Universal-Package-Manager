"""Hermetic tests for the stdlib-only third-party plugin system.

Every plugin is a tiny temporary file/package under an isolated NOVIUM_HOME.
Entry points are faked by monkeypatching ``entry_points``; no real distribution
metadata is read and no real plugin is ever installed or executed.
"""
from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path
from types import ModuleType, SimpleNamespace
from typing import Any

import pytest

from nupm import plugins


@pytest.fixture(autouse=True)
def home(monkeypatch: pytest.MonkeyPatch, tmp_path: Path):
    """Give every test its own NOVIUM_HOME and a clean module cache."""
    home = tmp_path / "home"
    home.mkdir()
    monkeypatch.setenv("NOVIUM_HOME", str(home))
    monkeypatch.delenv("NOVIUM_VERBOSE", raising=False)
    # No real entry points are consulted unless a test installs its own fakes.
    monkeypatch.setattr(plugins, "entry_points", lambda **kwargs: [])
    plugins._LOADED.clear()
    yield home
    plugins._LOADED.clear()
    for key in [key for key in sys.modules if key.startswith("nupm_plugin_")]:
        sys.modules.pop(key, None)


def _write_plugin(name: str, source: str) -> Path:
    plugin_dir = plugins.local_plugin_dir()
    plugin_dir.mkdir(parents=True, exist_ok=True)
    path = plugin_dir / f"{name}.py"
    path.write_text(source, encoding="utf-8")
    return path


def _write_package(name: str, source: str) -> Path:
    package = plugins.local_plugin_dir() / name
    package.mkdir(parents=True, exist_ok=True)
    (package / "__init__.py").write_text(source, encoding="utf-8")
    return package


def _fake_ep(name: str, value: str, summary: str = "") -> SimpleNamespace:
    return SimpleNamespace(
        name=name,
        value=value,
        dist=SimpleNamespace(metadata={"Summary": summary}),
    )


# --------------------------------------------------------------------------- #
# Paths                                                                        #
# --------------------------------------------------------------------------- #


def test_plugin_and_settings_paths(home: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    assert plugins.local_plugin_dir() == home / "plugins"
    assert plugins.settings_path() == home / "plugins.json"
    monkeypatch.delenv("NOVIUM_HOME")
    assert plugins.local_plugin_dir() == Path.home() / ".novium" / "plugins"


# --------------------------------------------------------------------------- #
# Discovery                                                                    #
# --------------------------------------------------------------------------- #


def test_discover_local_files_and_packages() -> None:
    _write_plugin("alpha", '"""Alpha doc."""\nVALUE = 1\n')
    _write_plugin("_hidden", "VALUE = 0\n")
    _write_package("mypkg", '"""Package doc."""\nVALUE = 2\n')
    _write_package("_skipme", "VALUE = 0\n")
    (plugins.local_plugin_dir() / "notes.txt").write_text("ignore me", encoding="utf-8")

    found = plugins.discover_plugins()

    assert list(found) == ["alpha", "mypkg"]
    assert all(info.source == "local" for info in found.values())
    assert found["alpha"].description == "Alpha doc."
    assert found["alpha"].module_name == "alpha"
    assert found["alpha"].location.endswith("alpha.py")
    assert found["mypkg"].module_name == "mypkg"
    assert found["mypkg"].location.endswith("mypkg")


def test_discovery_is_sorted_and_never_executes(
    home: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    marker = home / "executed.marker"
    _write_plugin(
        "zeta",
        "from pathlib import Path\n"
        f"Path({str(marker)!r}).write_text('x', encoding='utf-8')\n"
        "VALUE = 1\n",
    )
    _write_plugin("beta", "VALUE = 2\n")
    monkeypatch.setattr(
        plugins,
        "entry_points",
        lambda **kwargs: [_fake_ep("alpha", "fake.mod:run", "ep summary")],
    )

    found = plugins.discover_plugins()

    assert list(found) == ["alpha", "beta", "zeta"]
    assert found["alpha"].source == "entrypoint"
    assert found["alpha"].module_name == "fake.mod"
    assert found["alpha"].description == "ep summary"
    assert found["alpha"].location == "fake.mod:run"
    assert not marker.exists(), "discovery must not import plugin code"


def test_discover_entrypoints_old_metadata_api(monkeypatch: pytest.MonkeyPatch) -> None:
    ep = _fake_ep("legacy", "legacy.mod:main", "legacy summary")

    def old_api(*args: Any, **kwargs: Any) -> Any:
        if args or kwargs:
            raise TypeError("entry_points() takes no group argument")
        return {plugins.PLUGIN_GROUP: [ep]}

    monkeypatch.setattr(plugins, "entry_points", old_api)

    found = plugins.discover_plugins()

    assert list(found) == ["legacy"]
    assert found["legacy"].source == "entrypoint"
    assert found["legacy"].description == "legacy summary"


def test_discover_tolerates_broken_metadata(monkeypatch: pytest.MonkeyPatch) -> None:
    class Broken:
        def __getattr__(self, name: str) -> Any:
            raise RuntimeError("broken metadata")

    monkeypatch.setattr(
        plugins,
        "entry_points",
        lambda **kwargs: [Broken(), _fake_ep("good", "good.mod:main")],
    )
    found = plugins.discover_plugins()
    assert list(found) == ["good"]

    def backend_down(**kwargs: Any) -> Any:
        raise RuntimeError("metadata backend unavailable")

    monkeypatch.setattr(plugins, "entry_points", backend_down)
    assert plugins.discover_plugins() == {}


def test_local_plugin_shadows_entrypoint(monkeypatch: pytest.MonkeyPatch) -> None:
    _write_plugin("shared", "VALUE = 1\n")
    monkeypatch.setattr(
        plugins,
        "entry_points",
        lambda **kwargs: [_fake_ep("shared", "other.mod:main")],
    )
    assert plugins.discover_plugins()["shared"].source == "local"


# --------------------------------------------------------------------------- #
# Loading                                                                      #
# --------------------------------------------------------------------------- #


def test_load_plugin_caches_module() -> None:
    path = _write_plugin("alpha", "VALUE = 42\n")
    module = plugins.load_plugin("alpha")
    assert isinstance(module, ModuleType)
    assert module.VALUE == 42
    assert module.__file__ == str(path)
    assert plugins.load_plugin("alpha") is module


def test_load_package_plugin() -> None:
    _write_package("mypkg", "VALUE = 7\n")
    assert plugins.load_plugin("mypkg").VALUE == 7


def test_load_unknown_or_broken_plugin_raises() -> None:
    with pytest.raises(plugins.PluginError, match="unknown plugin"):
        plugins.load_plugin("missing")

    _write_plugin("boom", "raise RuntimeError('boom')\n")
    with pytest.raises(plugins.PluginError, match="failed to import"):
        plugins.load_plugin("boom")


# --------------------------------------------------------------------------- #
# Settings                                                                     #
# --------------------------------------------------------------------------- #


def test_enable_disable_persists_and_writes_atomically() -> None:
    plugins.enable_plugin("alpha")
    assert plugins.load_settings() == {"enabled": ["alpha"], "disabled": []}

    plugins.disable_plugin("alpha")
    assert plugins.load_settings() == {"enabled": [], "disabled": ["alpha"]}

    plugins.enable_plugin("alpha")
    assert plugins.load_settings() == {"enabled": ["alpha"], "disabled": []}

    raw = plugins.settings_path().read_text(encoding="utf-8")
    assert json.loads(raw)["enabled"] == ["alpha"]
    assert not list(plugins.settings_path().parent.glob(".plugins-*"))


def test_load_settings_tolerates_corrupt_and_wrong_types() -> None:
    plugins.settings_path().write_text("not json", encoding="utf-8")
    assert plugins.load_settings() == {"enabled": [], "disabled": []}

    plugins.settings_path().write_text(
        '{"enabled": "oops", "disabled": [1, "x"]}', encoding="utf-8"
    )
    assert plugins.load_settings() == {"enabled": [], "disabled": ["x"]}


def test_new_local_plugins_are_enabled_by_default() -> None:
    _write_plugin("fresh", "VALUE = 1\n")
    found = plugins.discover_plugins()
    listing = plugins.format_plugin_list(found, plugins.load_settings())
    assert "[enabled]" in listing


# --------------------------------------------------------------------------- #
# Commands and hooks                                                           #
# --------------------------------------------------------------------------- #


def test_plugin_commands_from_commands_dict_and_register() -> None:
    _write_plugin(
        "cmds",
        "import argparse\n\n"
        "def first(args: argparse.Namespace) -> int:\n"
        "    return 1\n\n"
        "COMMANDS = {'first': first}\n\n"
        "def register(registry):\n"
        "    registry.command('second', lambda args: 2)\n",
    )
    _write_plugin("off", "COMMANDS = {'off': lambda args: 9}\n")
    plugins.disable_plugin("off")

    commands = plugins.plugin_commands()

    assert set(commands) == {"first", "second"}
    assert commands["first"](argparse.Namespace()) == 1
    assert commands["second"](argparse.Namespace()) == 2


def test_plugin_commands_skip_failures_and_log_only_when_verbose(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    _write_plugin(
        "bad",
        "def register(registry):\n    raise RuntimeError('registration failed')\n",
    )
    _write_plugin("good", "COMMANDS = {'ok': lambda args: 0}\n")

    assert list(plugins.plugin_commands()) == ["ok"]
    assert "registration failed" not in capsys.readouterr().err

    monkeypatch.setenv("NOVIUM_VERBOSE", "1")
    assert list(plugins.plugin_commands()) == ["ok"]
    assert "registration failed" in capsys.readouterr().err


def test_plugin_hooks_collect_results_and_swallow_exceptions() -> None:
    _write_plugin(
        "hooks",
        "def add(**kwargs):\n"
        "    return kwargs['value'] + 1\n\n"
        "def bad(**kwargs):\n"
        "    raise RuntimeError('hook failed')\n\n"
        "HOOKS = {'ping': add, 'boom': bad}\n",
    )

    assert plugins.plugin_hooks("ping", value=4) == [5]
    assert plugins.plugin_hooks("unknown") == []
    assert plugins.plugin_hooks("boom") == []


def test_entry_points_fallback_and_iteration_failures(monkeypatch: pytest.MonkeyPatch) -> None:
    def boom(*args: Any, **kwargs: Any) -> Any:
        if kwargs:
            raise TypeError("no group argument")
        raise RuntimeError("metadata backend down")

    monkeypatch.setattr(plugins, "entry_points", boom)
    assert plugins._iter_entry_points() == []

    class BadIterable:
        def __iter__(self):
            raise RuntimeError("cannot iterate")

    monkeypatch.setattr(plugins, "entry_points", lambda **kwargs: BadIterable())
    assert plugins._iter_entry_points() == []


def test_entrypoint_metadata_is_filtered(monkeypatch: pytest.MonkeyPatch) -> None:
    entries = [
        SimpleNamespace(name="nodist", value="nodist.mod:run", dist=None),
        SimpleNamespace(name=123, value="bad.mod:run", dist=None),
        SimpleNamespace(name="_hidden", value="hidden.mod:run", dist=None),
        SimpleNamespace(name="", value="empty.mod:run", dist=None),
    ]
    monkeypatch.setattr(plugins, "entry_points", lambda **kwargs: entries)
    found = plugins._entrypoint_plugins()
    assert list(found) == ["nodist"]
    assert found["nodist"].description == ""


def test_broken_local_plugin_has_no_description() -> None:
    _write_plugin("broken", "def (:\n")
    assert plugins.discover_plugins()["broken"].description == ""


def test_load_entrypoint_plugin(monkeypatch: pytest.MonkeyPatch) -> None:
    module = ModuleType("fake_ep_mod")
    monkeypatch.setitem(sys.modules, "fake_ep_mod", module)
    monkeypatch.setattr(
        plugins, "entry_points", lambda **kwargs: [_fake_ep("epmod", "fake_ep_mod:run")]
    )
    assert plugins.load_plugin("epmod") is module


def test_load_plugin_with_missing_location() -> None:
    info = plugins.PluginInfo(
        name="gone",
        source="local",
        location=str(Path("definitely-not-a-real-plugin-path")),
        module_name="gone",
    )
    with pytest.raises(ImportError, match="does not exist"):
        plugins._import_from_location(info)


def test_load_settings_ignores_non_dict_json() -> None:
    plugins.settings_path().parent.mkdir(parents=True, exist_ok=True)
    plugins.settings_path().write_text("[1, 2]", encoding="utf-8")
    assert plugins.load_settings() == {"enabled": [], "disabled": []}


def test_save_settings_cleans_up_temp_file_on_failure(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    def failing_replace(*args: Any) -> None:
        raise OSError("read-only destination")

    monkeypatch.setattr(plugins.os, "replace", failing_replace)
    with pytest.raises(OSError):
        plugins.save_settings({"enabled": ["x"]})
    assert not list(plugins.settings_path().parent.glob(".plugins-*"))


def test_enable_disable_are_idempotent() -> None:
    plugins.enable_plugin("x")
    plugins.enable_plugin("x")
    assert plugins.load_settings()["enabled"] == ["x"]
    assert plugins._is_enabled("x", {"enabled": ["x"], "disabled": []})
    plugins.disable_plugin("x")
    plugins.disable_plugin("x")
    assert plugins.load_settings()["disabled"] == ["x"]


def test_registry_rejects_invalid_commands() -> None:
    registry = plugins._Registry()
    with pytest.raises(plugins.PluginError, match="non-empty"):
        registry.command("", lambda args: 0)
    with pytest.raises(plugins.PluginError, match="not callable"):
        registry.command("x", "not callable")  # type: ignore[arg-type]


def test_plugin_commands_ignore_invalid_declared_entries() -> None:
    _write_plugin("weird", "COMMANDS = {'': lambda args: 0, 'num': 5}\n")
    assert plugins.plugin_commands() == {}


def test_plugin_hooks_skip_disabled_plugins() -> None:
    _write_plugin("hooked", "HOOKS = {'ping': lambda **kwargs: 'ran'}\n")
    plugins.disable_plugin("hooked")
    assert plugins.plugin_hooks("ping") == []


def test_format_plugin_list() -> None:
    _write_plugin("alpha", '"""First."""\n')
    _write_plugin("beta", '"""Second."""\n')
    plugins.disable_plugin("beta")

    lines = plugins.format_plugin_list(
        plugins.discover_plugins(), plugins.load_settings()
    ).splitlines()

    assert len(lines) == 2
    assert lines[0].startswith("[enabled] alpha (local) ")
    assert "First." in lines[0]
    assert lines[1].startswith("[disabled] beta (local) ")
