"""Third-party plugin support for NUPM (stdlib only).

Discovery is deliberately *passive*: it reads entry-point metadata and the
local plugin directory, but never imports or executes plugin code.  Modules
are imported only from the explicit ``load_plugin`` / ``plugin_commands`` /
``plugin_hooks`` entry points, i.e. on an actual CLI invocation.

Local plugins live in ``<NOVIUM_HOME or ~/.novium>/plugins`` as either
``*.py`` files or package directories containing ``__init__.py``.  Names
starting with ``_`` are ignored in both sources.
"""
from __future__ import annotations

import argparse
import ast
import contextlib
import importlib
import importlib.util
import json
import os
import sys
import tempfile
import tokenize
from collections.abc import Callable, Iterable
from dataclasses import dataclass
from importlib.metadata import entry_points
from pathlib import Path
from types import ModuleType
from typing import Any, cast

PLUGIN_GROUP = "nupm.plugins"

# Modules imported on demand, keyed by plugin name.  Discovery never touches
# this cache; only load_plugin() populates it.
_LOADED: dict[str, ModuleType] = {}


class PluginError(RuntimeError):
    """Raised when a plugin is unknown or cannot be imported."""


@dataclass
class PluginInfo:
    """Passive description of a discovered plugin."""

    name: str
    source: str  # "entrypoint" | "local"
    location: str
    module_name: str
    description: str = ""


def _novium_home() -> Path:
    root = os.environ.get("NOVIUM_HOME", "").strip()
    return Path(root).expanduser() if root else Path.home() / ".novium"


def local_plugin_dir() -> Path:
    """Directory holding local plugin files/packages."""
    return _novium_home() / "plugins"


def settings_path() -> Path:
    """Path of the JSON file recording enabled/disabled plugin names."""
    return _novium_home() / "plugins.json"


# --------------------------------------------------------------------------- #
# Discovery (never imports plugin code)                                        #
# --------------------------------------------------------------------------- #


def _iter_entry_points() -> list[Any]:
    """Return entry points in PLUGIN_GROUP, tolerating old/new metadata APIs."""
    try:
        eps = entry_points(group=PLUGIN_GROUP)  # Python >= 3.10
    except TypeError:
        try:
            all_eps = entry_points()  # Python <= 3.9 returns a group mapping
            select = getattr(all_eps, "select", None)
            eps = (select(group=PLUGIN_GROUP) if callable(select)
                   else cast(Any, all_eps).get(PLUGIN_GROUP, []))
        except Exception:
            return []
    except Exception:
        return []
    try:
        return list(eps)
    except Exception:
        return []


def _entrypoint_plugins() -> dict[str, PluginInfo]:
    result: dict[str, PluginInfo] = {}
    for ep in _iter_entry_points():
        try:
            name = getattr(ep, "name", None)
            value = getattr(ep, "value", None)
            if not isinstance(name, str) or not isinstance(value, str):
                continue
            if not name or name.startswith("_"):
                continue
            location = value.strip()
            module_name = location.partition(":")[0].strip()
            description = ""
            dist = getattr(ep, "dist", None)
            if dist is not None:
                description = str(dist.metadata.get("Summary", "") or "")
            result[name] = PluginInfo(
                name=name,
                source="entrypoint",
                location=location,
                module_name=module_name,
                description=description,
            )
        except Exception:
            # Broken metadata for one entry point must not hide the others.
            continue
    return result


def _module_docstring(path: Path) -> str:
    """Read a module's first docstring line without executing it."""
    try:
        with tokenize.open(path) as fh:
            tree = ast.parse(fh.read(), filename=str(path))
        lines = (ast.get_docstring(tree) or "").strip().splitlines()
        return lines[0].strip() if lines else ""
    except (OSError, SyntaxError, UnicodeError, ValueError):
        return ""


def _local_plugins() -> dict[str, PluginInfo]:
    result: dict[str, PluginInfo] = {}
    root = local_plugin_dir()
    try:
        children: Iterable[Path] = sorted(root.iterdir(), key=lambda p: p.name)
    except (OSError, ValueError):
        return result
    for child in children:
        try:
            if child.is_file() and child.suffix == ".py":
                name = child.stem
                location = str(child.resolve())
                description = _module_docstring(child)
            elif child.is_dir() and (child / "__init__.py").is_file():
                name = child.name
                location = str(child.resolve())
                description = _module_docstring(child / "__init__.py")
            else:
                continue
        except OSError:
            continue
        if not name or name.startswith("_"):
            continue
        result[name] = PluginInfo(
            name=name,
            source="local",
            location=location,
            module_name=name,
            description=description,
        )
    return result


def discover_plugins() -> dict[str, PluginInfo]:
    """Discover all plugins, sorted by name. Local plugins shadow entry points."""
    found: dict[str, PluginInfo] = {}
    found.update(_entrypoint_plugins())
    found.update(_local_plugins())  # a local plugin with the same name wins
    return {name: found[name] for name in sorted(found)}


# --------------------------------------------------------------------------- #
# Explicit loading                                                             #
# --------------------------------------------------------------------------- #


def _import_from_location(info: PluginInfo) -> ModuleType:
    if info.source == "entrypoint":
        return importlib.import_module(info.module_name)

    path = Path(info.location)
    if not path.exists():
        raise ImportError(f"plugin location does not exist: {path}")
    is_package = path.is_dir()
    source = path / "__init__.py" if is_package else path
    module_name = f"nupm_plugin_{info.name}"
    spec = importlib.util.spec_from_file_location(
        module_name,
        str(source),
        submodule_search_locations=[str(path)] if is_package else None,
    )
    if spec is None or spec.loader is None:
        raise ImportError(f"cannot create an import spec for plugin {info.name!r}")
    module = importlib.util.module_from_spec(spec)
    sys.modules[module_name] = module
    try:
        spec.loader.exec_module(module)
    except Exception:
        sys.modules.pop(module_name, None)
        raise
    return module


def load_plugin(name: str) -> ModuleType:
    """Import a discovered plugin by name, caching the resulting module."""
    cached = _LOADED.get(name)
    if cached is not None:
        return cached
    info = discover_plugins().get(name)
    if info is None:
        raise PluginError(f"unknown plugin: {name!r}")
    try:
        module = _import_from_location(info)
    except PluginError:
        raise
    except Exception as exc:
        raise PluginError(f"failed to import plugin {name!r}: {exc}") from exc
    _LOADED[name] = module
    return module


# --------------------------------------------------------------------------- #
# Settings (enabled / disabled)                                                #
# --------------------------------------------------------------------------- #


def _str_list(value: Any) -> list[str]:
    if isinstance(value, list):
        return [item for item in value if isinstance(item, str)]
    return []


def load_settings() -> dict[str, Any]:
    """Load plugin settings, tolerating a missing or corrupt file."""
    try:
        with settings_path().open("r", encoding="utf-8") as fh:
            data = json.load(fh)
    except (OSError, ValueError):
        data = {}
    if not isinstance(data, dict):
        data = {}
    return {
        "enabled": _str_list(data.get("enabled")),
        "disabled": _str_list(data.get("disabled")),
    }


def save_settings(settings: dict[str, Any]) -> None:
    """Atomically persist plugin settings."""
    path = settings_path()
    path.parent.mkdir(parents=True, exist_ok=True)
    payload = {
        "enabled": _str_list(settings.get("enabled")),
        "disabled": _str_list(settings.get("disabled")),
    }
    fd, tmp_name = tempfile.mkstemp(prefix=".plugins-", suffix=".tmp", dir=str(path.parent))
    tmp = Path(tmp_name)
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as fh:
            json.dump(payload, fh, indent=2, sort_keys=True)
            fh.write("\n")
            fh.flush()
            with contextlib.suppress(OSError):
                os.fsync(fh.fileno())
        os.replace(tmp, path)
    except Exception:
        with contextlib.suppress(OSError):
            tmp.unlink(missing_ok=True)
        raise


def _is_enabled(name: str, settings: dict[str, Any]) -> bool:
    """A plugin is enabled unless explicitly disabled; new ones default on."""
    if name in _str_list(settings.get("disabled")):
        return False
    if name in _str_list(settings.get("enabled")):
        return True
    return True


def enable_plugin(name: str) -> None:
    """Mark a plugin enabled (clearing any explicit disable)."""
    settings = load_settings()
    enabled = list(_str_list(settings.get("enabled")))
    disabled = [item for item in _str_list(settings.get("disabled")) if item != name]
    if name not in enabled:
        enabled.append(name)
    settings["enabled"] = enabled
    settings["disabled"] = disabled
    save_settings(settings)


def disable_plugin(name: str) -> None:
    """Mark a plugin disabled (clearing any explicit enable)."""
    settings = load_settings()
    enabled = [item for item in _str_list(settings.get("enabled")) if item != name]
    disabled = list(_str_list(settings.get("disabled")))
    if name not in disabled:
        disabled.append(name)
    settings["enabled"] = enabled
    settings["disabled"] = disabled
    save_settings(settings)


# --------------------------------------------------------------------------- #
# Commands and hooks                                                           #
# --------------------------------------------------------------------------- #


def _verbose() -> bool:
    flag = os.environ.get("NOVIUM_VERBOSE", "").strip().lower()
    if flag in {"1", "true", "yes", "on"}:
        return True
    return any(arg in {"-v", "-vv", "--verbose"} for arg in sys.argv[1:])


def _warn(name: str, exc: BaseException) -> None:
    if _verbose():
        print(f"nupm: plugin {name!r}: {exc}", file=sys.stderr)


class _Registry:
    """Minimal registry passed to a plugin's ``register(registry)`` hook."""

    def __init__(self) -> None:
        self.commands: dict[str, Callable[[argparse.Namespace], int]] = {}

    def command(self, name: str, func: Callable[[argparse.Namespace], int]) -> None:
        if not isinstance(name, str) or not name:
            raise PluginError("command names must be non-empty strings")
        if not callable(func):
            raise PluginError(f"command {name!r} is not callable")
        self.commands[name] = func


def plugin_commands() -> dict[str, Callable[[argparse.Namespace], int]]:
    """Collect commands from all enabled plugins via COMMANDS / register()."""
    commands: dict[str, Callable[[argparse.Namespace], int]] = {}
    settings = load_settings()
    for name in discover_plugins():
        if not _is_enabled(name, settings):
            continue
        try:
            module = load_plugin(name)
            registry = _Registry()
            declared = getattr(module, "COMMANDS", None)
            if isinstance(declared, dict):
                for cmd_name, func in declared.items():
                    if isinstance(cmd_name, str) and cmd_name and callable(func):
                        registry.command(cmd_name, func)
            register = getattr(module, "register", None)
            if callable(register):
                register(registry)
            commands.update(registry.commands)
        except Exception as exc:
            _warn(name, exc)
            continue
    return commands


def plugin_hooks(event: str, **kwargs: Any) -> list[Any]:
    """Invoke ``HOOKS[event]`` on all enabled plugins, swallowing failures."""
    results: list[Any] = []
    settings = load_settings()
    for name in discover_plugins():
        if not _is_enabled(name, settings):
            continue
        try:
            module = load_plugin(name)
            hooks = getattr(module, "HOOKS", None)
            hook = hooks.get(event) if isinstance(hooks, dict) else None
            if callable(hook):
                results.append(hook(**kwargs))
        except Exception as exc:
            _warn(name, exc)
            continue
    return results


def format_plugin_list(plugins: dict[str, PluginInfo], settings: dict[str, Any]) -> str:
    """Render one line per plugin with an enabled marker and its source."""
    lines: list[str] = []
    for name in sorted(plugins):
        info = plugins[name]
        marker = "enabled" if _is_enabled(name, settings) else "disabled"
        detail = f" - {info.description}" if info.description else ""
        lines.append(f"[{marker}] {name} ({info.source}) {info.location}{detail}")
    return "\n".join(lines)
