"""Command-Line Interface (CLI) for Novium Universal Package Manager (NUPM).

This module is the argparse front-end. The install engine lives in
``nupm.install`` and the command handlers in ``nupm.commands``; their public
names are re-exported here for backwards compatibility.
"""
from __future__ import annotations

import argparse
import os
import subprocess
import sys
from pathlib import Path
from typing import Any, NoReturn

from . import __version__ as _pkg_version

# fastmatch is only needed for typo correction / error handling; import lazily
# so normal command execution doesn't pay for it.
fastmatch: Any = None


def _ensure_fastmatch() -> Any:
    global fastmatch
    if fastmatch is None:
        from . import fastmatch as _fm
        fastmatch = _fm
    return fastmatch


class _LazyModule:
    """Defer importing a helper module until an attribute is actually used."""

    __slots__ = ("_module", "name")

    def __init__(self, name: str) -> None:
        object.__setattr__(self, "name", name)
        object.__setattr__(self, "_module", None)

    def _resolve(self):
        module = object.__getattribute__(self, "_module")
        if module is None:
            from importlib import import_module

            module = import_module("." + object.__getattribute__(self, "name"),
                                   "nupm")
            object.__setattr__(self, "_module", module)
        return module

    def __getattr__(self, name: str):
        return getattr(self._resolve(), name)

    def __setattr__(self, name: str, value) -> None:
        setattr(self._resolve(), name, value)


theme = _LazyModule("theme")
ux = _LazyModule("ux")

# Importing every command module up front made even ``nupm --version`` load
# ~40 NUPM modules / 240 stdlib modules. Resolve the public CLI names on first
# use instead; ``build_parser`` still sees exactly the same callables.
_LAZY_IMPORTS: dict[str, tuple[str, str]] = {
    "BACKENDS": (".backends", "BACKENDS"),
    "DEFAULT_TIMEOUT": (".downloader", "DEFAULT_TIMEOUT"),
    "SHELLS": (".shell", "SHELLS"),
    "check_for_updates": (".install", "check_for_updates"),
    "execute_install": (".install", "execute_install"),
    "parse_package_spec": (".install", "parse_package_spec"),
    "joke_command": (".troll", "joke_command"),
    "random_joke": (".troll", "random_joke"),
    "trollify": (".troll", "trollify"),
}
for _cmd in (
    # These two are called *while* building the parser, so they live in a
    # dependency-free leaf module instead of pulling in every command handler.
    # (They are overridden just below.)
    "_add_common_install_flags", "_add_frozen_flag",
    "cmd_add", "cmd_audit", "cmd_b", "cmd_bundle", "cmd_cache", "cmd_ci",
    "cmd_clean", "cmd_completion", "cmd_config", "cmd_daemon",
    "cmd_devtools", "cmd_doctor", "cmd_env", "cmd_error_code",
    "cmd_explain", "cmd_export", "cmd_export_cdeps", "cmd_fetch", "cmd_fix",
    "cmd_log",
    "cmd_git", "cmd_harden", "cmd_help", "cmd_import", "cmd_index", "cmd_info",
    "cmd_init", "cmd_install", "cmd_job", "cmd_joke", "cmd_keygen",
    "cmd_licenses", "cmd_lint", "cmd_list", "cmd_lock", "cmd_manifest",
    "cmd_new", "cmd_next", "cmd_novium", "cmd_outdated", "cmd_pack", "cmd_plugin",
    "cmd_holiday", "cmd_profile", "cmd_prune", "cmd_publish", "cmd_quests", "cmd_quickstart", "cmd_r",
    "cmd_register", "cmd_register_cloud", "cmd_register_local", "cmd_reinstall",
    "cmd_restore",
    "cmd_remove", "cmd_repair", "cmd_rollback", "cmd_runtime", "cmd_sbom",
    "cmd_search", "cmd_self_update", "cmd_serve", "cmd_share", "cmd_shell",
    "cmd_sign_index", "cmd_software", "cmd_status", "cmd_stress", "cmd_t",
    "cmd_task",
    "cmd_toolchain", "cmd_tree", "cmd_trust", "cmd_uninstall", "cmd_update",
    "cmd_vendor", "cmd_verify", "cmd_why", "cmd_why_not", "cmd_workspace",
    "cmd_x", "cmd_setup", "cmd_benchmark", "cmd_fun", "cmd_bored",
):
    _LAZY_IMPORTS[_cmd] = (".commands", _cmd)

# Parser-time helpers must not import the command engine.
for _flag_helper in ("_add_common_install_flags", "_add_frozen_flag"):
    _LAZY_IMPORTS[_flag_helper] = (".argflags", _flag_helper)


class _LazyCommand:
    """Callable placeholder for a command handler.

    ``build_parser()`` only needs *a callable* for ``set_defaults(func=...)``.
    Resolving the real handler at call time keeps ``--help`` and argument
    validation from importing every command module (and the install engine).
    """

    __slots__ = ("module", "name")

    def __init__(self, module: str, name: str) -> None:
        self.module = module
        self.name = name

    def resolve(self):
        from importlib import import_module

        func = getattr(import_module(self.module, "nupm"), self.name)
        if self.name.startswith("cmd_"):
            from . import commands

            commands._ensure_handler_globals(func)
        return func

    def __call__(self, *args, **kwargs):
        return self.resolve()(*args, **kwargs)

    def __repr__(self) -> str:
        return f"<lazy {self.module}:{self.name}>"


# Install proxies for every lazily resolved callable.  ``setdefault`` keeps a
# monkeypatch applied before the first parser build (tests rely on that).
for _lazy_name, (_lazy_module, _lazy_attr) in tuple(_LAZY_IMPORTS.items()):
    if _lazy_name not in ("BACKENDS", "DEFAULT_TIMEOUT", "SHELLS"):
        globals().setdefault(_lazy_name, _LazyCommand(_lazy_module, _lazy_attr))


def __getattr__(name: str):
    target = _LAZY_IMPORTS.get(name)
    if target is None:
        raise AttributeError(f"module {__name__!r} has no attribute {name!r}")
    from importlib import import_module

    value = getattr(import_module(target[0], __name__.rpartition(".")[0]), target[1])
    globals()[name] = value
    return value


def __dir__():
    return sorted(set(globals()) | set(_LAZY_IMPORTS))


#: Static parser-time mirrors of the small tables in ``backends``, ``shell``
#: and ``downloader``.  Importing those modules just to build argparse costs
#: ~170 ms; the authoritative values are still resolved lazily on first
#: attribute access and are asserted against these mirrors by the test suite.
_BACKEND_NAMES = ("apt", "cargo", "go", "pip", "uv")
#: Install additionally supports the winget CLI as an explicit delegate.
_INSTALL_BACKEND_NAMES = (*_BACKEND_NAMES, "winget")
_SHELL_NAMES = ("powershell", "pwsh", "bash", "zsh")
_DEFAULT_TIMEOUT = 30.0

#: Set by _HighlightParser.error() so main() does not also print its legacy
#: (and frequently wrong) "unknown command" fallback for subparser errors.
_PARSER_ERROR_HANDLED = False
#: Raw argv shared with subparsers (which do not inherit root attributes).
_PARSER_ARGV: list[str] = []
#: Deferred typo correction + joke, used by the interactive "run it?" prompt.
_PARSER_CORRECTION: tuple[str, list[str]] | None = None
_PARSER_JOKE: str = ""


def _stdin_is_console() -> bool:
    """True only for a real console stdin (not a pipe/file/NUL device).

    MSVCRT ``_isatty`` reports true for the NUL device, so a plain
    ``sys.stdin.isatty()`` check misclassifies ``< NUL`` redirections as
    interactive on Windows. ``GetConsoleMode`` only succeeds for real
    console handles.
    """
    isatty = getattr(sys.stdin, "isatty", None)
    if not isatty or not isatty():
        return False
    if sys.platform == "win32":
        try:
            import ctypes
            import msvcrt

            mode = ctypes.c_ulong()
            return bool(ctypes.windll.kernel32.GetConsoleMode(
                msvcrt.get_osfhandle(0), ctypes.byref(mode)))
        except Exception:
            return False
    return True


def _interactive() -> bool:
    """True only for a real human terminal (argparse errors predate ux.session)."""
    if not _stdin_is_console():
        return False
    argv = list(_PARSER_ARGV) or sys.argv[1:]
    if any(flag in argv for flag in ("--non-interactive", "--json", "--quiet")):
        return False
    return not (os.environ.get("NOVIUM_AGENT") or os.environ.get("NOVIUM_NON_INTERACTIVE")
                or os.environ.get("NOVIUM_QUIET") or os.environ.get("NOVIUM_JSON"))


def _json_requested(argv: list[str] | None = None) -> bool:
    """True when the caller asked for machine-readable output.

    Error paths run before ux.session exists, so they cannot use
    ux.flag(); this mirrors ux semantics (flag in argv or NOVIUM_JSON).
    """
    if os.environ.get("NOVIUM_JSON", "").strip().lower() in ("1", "true", "yes", "on"):
        return True
    argv = list(sys.argv[1:] if argv is None else argv)
    return "--json" in argv


def _display_version() -> str:
    """Version string shown on camera; the studio can override it (video mode)."""
    from .videomode import version_override

    return version_override() or _pkg_version


def _json_error(message: str, *, exit_code: int = 2, code: str = "",
                **extra) -> None:
    """Emit one machine-readable error line on stderr.

    Agents get a stable envelope instead of decorated human text (and no
    troll joke): {"error": ..., "exit_code": ..., ...}. A catalog code
    (``X-XX``) is included when known.
    """
    import json as _json

    payload = {"error": message, "exit_code": exit_code}
    if code:
        payload["code"] = code
    payload.update(extra)
    print(_json.dumps(payload), file=sys.stderr)


def _error_code(exc: BaseException) -> str:
    """Look up the catalog code (``X-XX``) for a raised exception."""
    from . import errors

    _register_exception_codes()
    code = errors.EXCEPTION_CODES.get(type(exc))
    if code:
        return code
    for base in type(exc).__mro__[1:]:
        code = errors.EXCEPTION_CODES.get(base)
        if code:
            return code
    return ""


def _print_bug_report(exc: BaseException, args: argparse.Namespace) -> None:
    """Print a ready-to-paste bug report for unexpected (uncoded) errors."""
    import platform as _platform

    from . import __version__
    from .guard import redact

    print("---", file=sys.stderr)
    print("This looks like a NUPM bug (error code 5-05).", file=sys.stderr)
    print(f"  nupm:     {_pkg_version or __version__}", file=sys.stderr)
    print(f"  python:   {_platform.python_version()} ({sys.platform})",
          file=sys.stderr)
    print(f"  command:  nupm {getattr(args, 'command', '')}",
          file=sys.stderr)
    print(f"  error:    {redact(str(exc))[:200]}", file=sys.stderr)
    print("  Please report: https://github.com/Invarisum/"
          "Novium-Universal-Package-Manager/issues", file=sys.stderr)


def _register_exception_codes() -> None:
    """Map well-known exceptions to error-catalog codes (idempotent)."""
    from . import errors

    if errors.EXCEPTION_CODES:
        return
    from .backends import BackendError
    from .manifest import ManifestError
    from .registry import RegistryError, RegistrySignatureError
    from .resolver import ResolverError
    from .security import SecurityError

    errors.register_exception(ManifestError, "1-02")
    errors.register_exception(ResolverError, "2-01")
    errors.register_exception(SecurityError, "2-14")
    errors.register_exception(RegistrySignatureError, "2-09")
    errors.register_exception(RegistryError, "3-05")
    errors.register_exception(BackendError, "2-06")


def _interactive_picker() -> int:
    """Show a tiny 6-item menu when the user types just `nupm` (no subcommand).

    AI agents never reach here — they call `nupm add python --json` directly.
    """
    from . import holidays, theme, ux

    print(theme.header(f"Novium Package Manager v{_pkg_version}"))
    active = holidays.active_holiday()
    if active:
        print(theme.paint(holidays.greeting_for(active), "orange", bold=True))
    mariah = holidays.mariah_thaw()
    if mariah:
        print(theme.paint(mariah, "orange", bold=True))
    print()
    print("What do you want to do?")
    print()
    items = [
        ("1", "add",    "install a package into this project"),
        ("2", "run",    "sync deps, build if needed, then run the project"),
        ("3", "install","install everything declared in novium.json"),
        ("4", "doctor", "check and fix this machine (PATH, toolchain, registry)"),
        ("5", "remove", "uninstall a package and re-sync"),
        ("6", "advanced", "show every command (power users)"),
    ]
    for num, cmd, desc in items:
        print(f"  {num}. {ux.bold(cmd)} - {desc}")
    print()

    if not _interactive():
        print("nupm: no subcommand given and stdin is not a TTY.", file=sys.stderr)
        print("   Try: nupm add <pkg>  |  nupm install  |  nupm doctor --fix", file=sys.stderr)
        print("   Use nupm help all for the full command reference.", file=sys.stderr)
        return 2

    cmd_map = {
        "1": "add", "2": "run", "3": "install", "4": "doctor",
        "5": "remove", "6": "advanced",
        "add": "add", "run": "run", "install": "install",
        "doctor": "doctor", "remove": "remove", "advanced": "advanced",
        "help": "advanced",
    }
    # Re-ask on typos instead of dumping the user back at the shell:
    # a menu that exits on the first invalid keystroke is a dead end.
    target = None
    while target is None:
        try:
            pick = input(theme.ask("Pick a number (1-6, q to quit): ")).strip()
        except (EOFError, KeyboardInterrupt):
            print()
            return 130
        choice = pick.lower()
        if choice in ("q", "quit", "exit"):
            return 0
        target = cmd_map.get(choice)
        if target is None:
            if pick:
                print(f"nupm: '{pick}' isn't a valid choice.", file=sys.stderr)
            print("       Enter 1-6 or a command name (q to quit).", file=sys.stderr)

    if target == "advanced":
        # Re-enter main with --advanced so the full parser is shown.
        return main(["--advanced", "help"])

    if target == "add":
        while True:
            try:
                name = input(theme.ask("Package name: ")).strip()
            except (EOFError, KeyboardInterrupt):
                print()
                return 130
            if name:
                break
            print("nupm add: package name required (Ctrl-C to cancel).",
                  file=sys.stderr)
        return main(["add", name])

    return main([target])


_PYTHON_WARNED = False


def _warn_untested_python() -> None:
    """One-time heads-up for Python versions newer than the tested matrix."""
    import sys

    global _PYTHON_WARNED
    if _PYTHON_WARNED:
        return
    if sys.version_info < (3, 14) or os.environ.get("NOVIUM_NO_VERSION_WARN"):
        return
    if any(flag in sys.argv[1:] for flag in ("--quiet", "--json")):
        return
    _PYTHON_WARNED = True
    print(
        f"nupm: note: Python {sys.version_info.major}.{sys.version_info.minor} "
        "is newer than the tested 3.10-3.13 range; some optional backends "
        "may not have wheels yet. Set NOVIUM_NO_VERSION_WARN=1 to silence.",
        file=sys.stderr,
    )


def _maybe_start_daemon(command: str) -> None:
    """Best-effort background daemon start so later commands stay <100 ms.

    Called after a command finishes. It never runs inside the daemon itself,
    for the ``daemon`` command, for scripted runs that opted out, or when a
    state file already says the server is alive.
    """
    if (os.environ.get("NOVIUM_IN_DAEMON")
            or os.environ.get("NOVIUM_NO_AUTODAEMON")
            or command == "daemon"):
        return
    try:
        from . import daemon

        if daemon.status().get("running"):
            return

        daemon.spawn_detached(daemon.spawn_argv())
    except Exception:
        pass  # performance optimisation only; never fail a command for it


def _bind_parser_names() -> None:
    """Bind the handful of *values* the parser needs while being built.

    Command handlers are lazy callables (see :class:`_LazyCommand`); only the
    backend/shell tables and the download timeout are needed at parser-build
    time, and those come from tiny leaf modules.
    """
    from importlib import import_module

    for name in ("BACKENDS", "DEFAULT_TIMEOUT", "SHELLS"):
        if name not in globals():
            module, attr = _LAZY_IMPORTS[name]
            globals()[name] = getattr(import_module(module, "nupm"), attr)

__all__ = [
    "build_parser",
    "check_for_updates",
    "cmd_add",
    "cmd_audit",
    "cmd_b",
    "cmd_benchmark",
    "cmd_bored",
    "cmd_bundle",
    "cmd_cache",
    "cmd_ci",
    "cmd_clean",
    "cmd_completion",
    "cmd_config",
    "cmd_daemon",
    "cmd_devtools",
    "cmd_doctor",
    "cmd_env",
    "cmd_explain",
    "cmd_export",
    "cmd_export_cdeps",
    "cmd_fetch",
    "cmd_fix",
    "cmd_fun",
    "cmd_git",
    "cmd_harden",
    "cmd_help",
    "cmd_holiday",
    "cmd_import",
    "cmd_index",
    "cmd_info",
    "cmd_init",
    "cmd_install",
    "cmd_job",
    "cmd_joke",
    "cmd_keygen",
    "cmd_licenses",
    "cmd_lint",
    "cmd_list",
    "cmd_lock",
    "cmd_manifest",
    "cmd_new",
    "cmd_next",
    "cmd_novium",
    "cmd_outdated",
    "cmd_pack",
    "cmd_plugin",
    "cmd_profile",
    "cmd_prune",
    "cmd_publish",
    "cmd_quests",
    "cmd_quickstart",
    "cmd_r",
    "cmd_register",
    "cmd_register_cloud",
    "cmd_register_local",
    "cmd_reinstall",
    "cmd_remove",
    "cmd_repair",
    "cmd_rollback",
    "cmd_runtime",
    "cmd_sbom",
    "cmd_search",
    "cmd_self_update",
    "cmd_serve",
    "cmd_setup",
    "cmd_share",
    "cmd_shell",
    "cmd_sign_index",
    "cmd_software",
    "cmd_stress",
    "cmd_t",
    "cmd_task",
    "cmd_toolchain",
    "cmd_tree",
    "cmd_trust",
    "cmd_uninstall",
    "cmd_update",
    "cmd_vendor",
    "cmd_verify",
    "cmd_why",
    "cmd_why_not",
    "cmd_workspace",
    "cmd_x",
    "execute_install",
    "main",
    "parse_package_spec",
    "random_joke",
]


class _FamilyHelpAction(argparse.Action):
    """Print the full family CLI help and exit (like argparse's ``help`` action)."""

    def __call__(self, parser, namespace, values, option_string=None):
        from .family import build_parser as family_parser

        family_parser().print_help()
        parser.exit(0)


#: Commands shown by default (``nupm`` with no args shows an interactive picker
#: of these six; everything else is one ``nupm help all`` or ``--advanced`` away).
EVERYDAY_COMMANDS: frozenset[str] = frozenset({
    "init", "add", "i",        # add a package
    "run", "r",                # run the project
    "install",                 # install all declared deps
    "doctor",                  # scan + fix the machine
    "remove",                  # uninstall a package
    "help",                    # show help
    "fun", "joke", "bored",    # the fun family (see `nupm help`)
    "quests", "next", "holiday",  # habit loop + holiday specials
})

#: Commands that feed the quests/streaks habit loop (see nupm.quests).
_QUEST_COMMANDS: frozenset[str] = frozenset({
    "add", "bored", "code", "doctor", "error-code", "fun", "holiday", "i",
    "install", "joke", "log", "next", "quests", "reinstall", "restore",
    "search", "setup", "status",
})


def build_parser(show_all: bool = False) -> argparse.ArgumentParser:
    parser = _HighlightParser(
        prog="nupm",
        formatter_class=_ThemeHelpFormatter,
        description="Novium Universal Package Manager (NUPM) - Unified package and asset manager for the Novium stack.",
    )
    parser.add_argument("--registry", default="", help="Registry URL or local path override")
    parser.add_argument("--version", action="version",
                        version=f"nupm {_display_version()}")
    parser.add_argument("--quiet", action="store_true", help="Only print essential output")
    parser.add_argument("--json", dest="global_json", action="store_true",
                        help="Machine-readable output where supported")
    parser.add_argument("--yes", "-y", dest="global_yes", action="store_true",
                        help="Answer yes to confirmation prompts")
    parser.add_argument("--dry-run", dest="dry_run", action="store_true",
                        help="Preview actions without changing anything "
                             "(works with every command)")
    parser.add_argument("--non-interactive", action="store_true",
                        help="Never prompt; decline safely by default")
    parser.add_argument("--verbose", action="store_true", help="Show extra context")
    parser.add_argument("--explain", action="store_true",
                        help="Show security/policy context for decisions and failures")
    parser.add_argument("--advanced", action="store_true",
                        help="Show every command (same as `nupm help all`)")
    subparsers = parser.add_subparsers(dest="command", required=True,
                                       action=_ThemeSubParsersAction)

    # discovery / calm UX
    p_help = subparsers.add_parser("help", help="Show every command (default help shows the everyday ones)")
    p_help.add_argument("topic", nargs="?", choices=["all"], help="all")
    p_help.add_argument("--json", action="store_true", help="Emit machine-readable JSON")
    p_help.set_defaults(func=cmd_help)

    p_quick = subparsers.add_parser("quickstart", help="Friendly first-run check")
    p_quick.add_argument("--path", default=".", help="Project directory (default: cwd)")
    p_quick.set_defaults(func=cmd_quickstart)

    # Habit loop: daily quests, streaks, achievements + one-word guidance.
    p_quests = subparsers.add_parser(
        "quests", help="Today's quests, your streak and achievements")
    p_quests.add_argument("--achievements", action="store_true",
                          help="List every achievement and its progress")
    p_quests.add_argument("--json", action="store_true",
                          help="Emit machine-readable JSON")
    p_quests.set_defaults(func=cmd_quests)

    p_next = subparsers.add_parser(
        "next", help="Print the single best next command for this project")
    p_next.set_defaults(func=cmd_next)

    p_holiday = subparsers.add_parser(
        "holiday", help="Holiday-week special (only works during its week)")
    p_holiday.add_argument("holiday", nargs="?", default="",
                           help="Holiday id (see --list); omit for this week's")
    p_holiday.add_argument("--list", dest="holiday_list", action="store_true",
                           help="List every holiday and its week status")
    p_holiday.add_argument("--json", action="store_true",
                           help="Emit machine-readable JSON")
    p_holiday.set_defaults(func=cmd_holiday)

    # Fresh-PC onboarding: scan dependencies, install with approval, register.
    p_setup = subparsers.add_parser(
        "setup", aliases=["onboard", "bootstrap"],
        help="Scan a fresh PC, install missing tools with approval and register NUPM globally",
    )
    p_setup.add_argument("--global", dest="global_scope", action="store_true",
                         help="Install/register machine-wide (needs elevation) instead of per-user")
    p_setup.add_argument("--yes", "-y", dest="setup_yes", action="store_true",
                         help="Approve all proposed installs and registration steps")
    p_setup.add_argument("--dry-run", action="store_true",
                         help="Show the plan without changing anything")
    p_setup.add_argument("--json", action="store_true", help="Emit machine-readable JSON")
    p_setup.add_argument("--only", default="", metavar="A,B",
                         help="Only scan these requirements "
                              "(python,git,curl,pip,cmake,ninja,node,go,uv,cargo)")
    p_setup.add_argument("--with-optional", action="store_true",
                         help="Include optional build/language tools in the plan")
    p_setup.add_argument("--shell", default="", metavar="A,B",
                         help="Shells to register (default: powershell,pwsh on Windows; bash,zsh elsewhere)")
    p_setup.add_argument("--no-register", action="store_true",
                         help="Only scan/install; do not touch PATH or shell profiles")
    p_setup.add_argument("--simulate-fresh", action="store_true",
                         help="Verify the fresh-PC flow: pretend no tools exist (implies --dry-run)")
    p_setup.set_defaults(func=cmd_setup)

    # Component-style installer: llama.cpp + dev toolchain (rustup-like UX).
    p_dev = subparsers.add_parser(
        "dev-tools", aliases=["dev", "llama"],
        help="Install llama.cpp and dev tools with per-component progress",
    )
    p_dev.add_argument("--yes", "-y", dest="yes", action="store_true",
                       help="Install without prompting")
    p_dev.add_argument("--jobs", type=int, default=4, help="Parallel downloads (default: 4)")
    p_dev.add_argument("--offline", action="store_true",
                       help="Only install from the local component cache (no network; "
                            "also via NOVIUM_OFFLINE=1)")
    p_dev.set_defaults(func=cmd_devtools)

    # Performance benchmarks: startup, latency and install ETA.
    p_bench = subparsers.add_parser(
        "benchmark", help="Measure startup, command latency and install/verify ETA",
    )
    p_bench.add_argument("--runs", type=int, default=3,
                         help="Median sample count for each micro-benchmark (default: 3)")
    p_bench.add_argument("--size", type=int, default=150, metavar="MB",
                         help="Installer size used for the ETA estimate (default: 150)")
    p_bench.add_argument("--json", action="store_true", help="Emit machine-readable JSON")
    p_bench.set_defaults(func=cmd_benchmark)

    # Boredom relief: easter eggs, trolls and tiny toys under one umbrella.
    p_fun = subparsers.add_parser("fun", help="The fun family: joke, bored, fortunes, facts, roasts, timers")
    p_fun.add_argument("action", nargs="?", default="list",
                       help="joke | bored | fortune | fact | quote | dadjoke | magic8ball | "
                            "coinflip | ascii | roast | blame | excuse | timer | pomodoro | "
                            "countdown | clock | list")
    p_fun.add_argument("value", nargs="?", default="",
                       help="Question for magic8ball, art name, or duration/target")
    p_fun.add_argument("--target", default="", help="Roast/blame target")
    p_fun.add_argument("--seconds", type=int, default=0, help="Seconds for timer/countdown")
    p_fun.add_argument("--minutes", type=int, default=0, help="Minutes for pomodoro")
    p_fun.add_argument("--json", action="store_true", help="Emit machine-readable JSON")
    p_fun.set_defaults(func=cmd_fun)

    p_explain = subparsers.add_parser("explain", help="Explain policy, audit history and tool recommendations")
    p_explain.add_argument("command", nargs=argparse.REMAINDER,
                           help="Optional failed command to explain")
    p_explain.add_argument("--path", default=".", help="Project directory (default: cwd)")
    p_explain.add_argument("--json", action="store_true", help="Emit machine-readable JSON")
    p_explain.set_defaults(func=cmd_explain)

    # Error-code catalog lookup: `nupm code 2-04` explains any X-XX code
    # without leaving the terminal (the CLI's error blocks deep-link here).
    p_code = subparsers.add_parser(
        "code", aliases=["error-code"],
        help="Explain an error code (X-XX) from docs/error_codes.md")
    p_code.add_argument("code", nargs="?", default="",
                        help="Error code like 2-04 (omit with --list)")
    p_code.add_argument("--list", action="store_true",
                        help="List every catalog code")
    p_code.add_argument("--json", action="store_true",
                        help="Emit machine-readable JSON")
    p_code.set_defaults(func=cmd_error_code)

    # Git-like history for every file NUPM writes.
    p_log = subparsers.add_parser(
        "log", help="Show what NUPM changed (per file, or the recent tail)")
    p_log.add_argument("path", nargs="?", default="",
                       help="File to inspect (omit for the global tail)")
    p_log.add_argument("--limit", type=int, default=0,
                       help="Max entries to show (default: 30 global tail)")
    p_log.add_argument("--json", action="store_true",
                       help="Emit machine-readable JSON")
    p_log.set_defaults(func=cmd_log)

    p_restore = subparsers.add_parser(
        "restore",
        help="Restore a file from NUPM history (undo installs, cleans, edits)")
    p_restore.add_argument("file", nargs="?", default="",
                           help="File to restore")
    p_restore.add_argument("--to", type=int, default=0, metavar="N",
                           help="Restore the Nth-newest snapshot (0 = latest)")
    p_restore.add_argument("--json", action="store_true",
                           help="Emit machine-readable JSON")
    p_restore.set_defaults(func=cmd_restore)

    # One-glance health dashboard: project, sync state, cache, daemon.
    p_status = subparsers.add_parser(
        "status", help="One-glance project + machine health dashboard")
    p_status.add_argument("--path", default=".", help="Project directory (default: cwd)")
    p_status.add_argument("--json", action="store_true",
                          help="Emit machine-readable JSON")
    p_status.set_defaults(func=cmd_status)

    # init
    p_init = subparsers.add_parser("init", help="Initialize a new novium.json manifest")
    p_init.add_argument("name", nargs="?", help="Package name")
    p_init.add_argument("--kind", choices=["lang", "cabi", "model", "dataset", "crate", "python", "skill", "hardware", "workspace"], default="lang")
    p_init.add_argument("--edition", default="2024")
    p_init.add_argument("--path", default=".")
    p_init.add_argument("--force", action="store_true")
    p_init.set_defaults(func=cmd_init)

    # add
    p_add = subparsers.add_parser("add", help="Add and install a dependency")
    p_add.add_argument("package", help="Package spec: [kind:]name[@version], e.g. cabi:runtime@1.0.0 or math@^1.0")
    p_add.add_argument("--no-source", action="store_true", help="Never build from source")
    p_add.add_argument("--editable", action="store_true",
                       help="Symlink a local path into the project store instead of copying (dev mode)")
    p_add.add_argument("--jobs", type=int, default=8, help="Parallel fetch workers")
    p_add.add_argument("--dev", action="store_true",
                       help="Add the package as part of the 'dev' profile")
    p_add.add_argument("--usual", action="store_true",
                       help="Add the package as part of the 'usual' profile")
    _add_common_install_flags(p_add)
    p_add.set_defaults(func=cmd_add)

    # remove
    p_remove = subparsers.add_parser("remove", help="Remove a dependency")
    p_remove.add_argument("package", help="Package name to remove")
    p_remove.add_argument("--via", choices=_BACKEND_NAMES, default="",
                          help="Delegate removal to pip/uv/cargo/go/apt")
    p_remove.add_argument("--background", action="store_true",
                          help="Run removal in the background; returns a job id immediately")
    _add_common_install_flags(p_remove)
    p_remove.set_defaults(func=cmd_remove)

    # uninstall
    p_uninstall = subparsers.add_parser("uninstall", help="Uninstall a package from the store (no manifest change)")
    p_uninstall.add_argument("package", help="Package name to uninstall")
    p_uninstall.add_argument("--kind", default="lang", help="Package kind (default: lang)")
    p_uninstall.add_argument("--background", action="store_true",
                             help="Run uninstall in the background; returns a job id immediately")
    _add_common_install_flags(p_uninstall)
    p_uninstall.set_defaults(func=cmd_uninstall)

    # rollback: revert to the previous lockfile + manifest snapshot
    p_rollback = subparsers.add_parser("rollback", help="Revert to the previous install snapshot")
    p_rollback.add_argument("--path", default=".", help="Project directory (default: .)")
    p_rollback.add_argument("--yes", "-y", action="store_true",
                            help="Apply rollback without prompting")
    p_rollback.set_defaults(func=cmd_rollback)

    # reinstall: force re-download and re-install all locked packages
    p_reinstall = subparsers.add_parser("reinstall", help="Reinstall all locked packages, bypassing cache")
    p_reinstall.add_argument("--path", default=".", help="Project directory (default: .)")
    p_reinstall.add_argument("--registry", dest="cmd_registry", default="",
                             help="Registry URL or local path override")
    _add_common_install_flags(p_reinstall)
    p_reinstall.set_defaults(func=cmd_reinstall)

    # bundle: named groups of packages installed together
    p_bundle = subparsers.add_parser("bundle", help="Manage named package bundles")
    p_bundle.add_argument("action", choices=["create", "list", "install", "remove"],
                          help="create | list | install <name> | remove <name>")
    p_bundle.add_argument("name", nargs="?", help="Bundle name (for create/install/remove)")
    p_bundle.add_argument("specs", nargs="*", help="Package specs (for create)")
    p_bundle.add_argument("--path", default=".", help="Project directory (default: .)")
    p_bundle.add_argument("--yes", "-y", action="store_true",
                          help="Apply without prompting")
    p_bundle.add_argument("--force", action="store_true",
                          help="Overwrite existing bundle on create")
    p_bundle.set_defaults(func=cmd_bundle)

    # install / sync
    p_install = subparsers.add_parser("install", help="Install and resolve all dependencies")
    p_install.add_argument("package", nargs="?", help="Optional package spec or family member (e.g. compiler)")
    p_install.add_argument("version", nargs="?", default="",
                           help="Version for an external tool (e.g. `nupm i python 3.13.2`)")
    p_install.add_argument("--global", dest="install_global", action="store_true",
                           help="Install/register the tool machine-wide (needs elevation)")
    p_install.add_argument("--from-page", default="", metavar="URL",
                           help="Show install options from a download page and install one")
    p_install.add_argument("--pick", type=int, default=0, metavar="N",
                           help="Choose option N from --from-page (default: best match)")
    p_install.add_argument("--list", action="store_true",
                           help="With --from-page: only list the download options")
    p_install.add_argument("--from-url", default="", metavar="URL",
                           help="Install any tool directly from a vendor URL (NUPM's own engine)")
    p_install.add_argument("--name", default="", metavar="NAME",
                           help="Tool name for --from-url")
    p_install.add_argument("--exe", action="append", default=[], metavar="PATH",
                           help="Executable path inside the archive (repeatable)")
    p_install.add_argument("--archive", default="", metavar="TYPE",
                           help="Archive format: zip|tar.gz|tgz|tar.bz2|tar.xz|none")
    p_install.add_argument("--sha256", default="", metavar="HEX",
                           help="Expected SHA-256 of the downloaded archive")
    p_install.add_argument("--insecure", action="store_true",
                           help="Allow unverified TLS if the OS certificate store fails")
    p_install.add_argument("--version", dest="flag_version", default="", metavar="VER",
                           help="Version label (alternative to the positional form)")
    p_install.add_argument("--no-source", action="store_true", help="Never build from source")
    p_install.add_argument("--jobs", type=int, default=8, help="Parallel fetch workers")
    p_install.add_argument("--background", action="store_true",
                           help="Run install in the background; returns a job id immediately")
    p_install.add_argument("--dev", action="store_true",
                           help="Install the developer profile (python, rust, go, cmake, "
                                "ninja, ctest, msys, flutter, uv, node, git, docker, etc.)")
    p_install.add_argument("--usual", action="store_true",
                           help="Install the usual profile for normal users (chrome, firefox, "
                                "vscode, vlc, discord, spotify, zoom, obsidian, etc.)")
    p_install.add_argument("--no-dev", action="store_true",
                           help="Remove all 'dev' profile packages from manifest before installing")
    p_install.add_argument("--no-usual", action="store_true",
                           help="Remove all 'usual' profile packages from manifest before installing")
    p_install.add_argument("--pin", action="store_true",
                           help="Pin profile packages to exact resolved versions instead of '*'")
    p_install.add_argument("--platform", default="", metavar="PLATFORM",
                           help="Platform filter for profile packages (windows/macos/linux; "
                                "default: host platform)")
    _add_common_install_flags(p_install)
    _add_frozen_flag(p_install)
    p_install.add_argument("--estimate", action="store_true",
                           help="Preview packages, sizes and rough download time only")
    p_install.add_argument("--via", "--thru", dest="via",
                           choices=_INSTALL_BACKEND_NAMES, default="",
                           help="Delegate to pip/uv/cargo/go/apt, or install "
                                "explicitly through the winget CLI (Windows)")
    p_install.set_defaults(func=cmd_install)

    p_sync = subparsers.add_parser("sync", help="Synchronize dependencies with lockfile")
    p_sync.add_argument("--no-source", action="store_true", help="Never build from source")
    p_sync.add_argument("--jobs", type=int, default=8, help="Parallel fetch workers")
    p_sync.add_argument("--background", action="store_true",
                        help="Run sync in the background; returns a job id immediately")
    _add_common_install_flags(p_sync)
    _add_frozen_flag(p_sync)
    p_sync.set_defaults(func=cmd_install)

    # update / upgrade
    p_update = subparsers.add_parser("update", help="Update dependencies to latest compatible versions")
    p_update.add_argument("package", nargs="?", help="Specific package to update")
    p_update.add_argument("--no-source", action="store_true", help="Never build from source")
    p_update.add_argument("--jobs", type=int, default=8, help="Parallel fetch workers")
    p_update.add_argument("--all", action="store_true", help="Update every workspace member")
    p_update.add_argument("--bump", choices=["patch", "minor", "major"], default="minor",
                          help="How far to bump versions (default: minor)")
    p_update.add_argument("--background", action="store_true",
                          help="Run update in the background; returns a job id immediately")
    _add_common_install_flags(p_update)
    p_update.set_defaults(func=cmd_update)

    p_upgrade = subparsers.add_parser("upgrade", help="Alias for update")
    p_upgrade.add_argument("package", nargs="?", help="Specific package to update")
    p_upgrade.add_argument("--no-source", action="store_true", help="Never build from source")
    p_upgrade.add_argument("--jobs", type=int, default=8, help="Parallel fetch workers")
    p_upgrade.add_argument("--all", action="store_true", help="Update every workspace member")
    p_upgrade.add_argument("--bump", choices=["patch", "minor", "major"], default="minor",
                           help="How far to bump versions (default: minor)")
    p_upgrade.add_argument("--background", action="store_true",
                           help="Run update in the background; returns a job id immediately")
    _add_common_install_flags(p_upgrade)
    p_upgrade.set_defaults(func=cmd_update)

    # list
    p_list = subparsers.add_parser("list", help="List installed packages")
    p_list.add_argument("--kind", help="Filter by package kind")
    p_list.add_argument("--profile", help="Filter by profile name (dev, usual, custom)")
    p_list.add_argument("--via", choices=_BACKEND_NAMES, default="",
                        help="List packages from pip/uv/cargo/go/apt")
    p_list.add_argument("--json", action="store_true",
                        help="Emit machine-readable JSON")
    p_list.set_defaults(func=cmd_list)

    # search
    p_search = subparsers.add_parser("search", help="Search registries for packages")
    p_search.add_argument("query", nargs="?", default="", help="Name/description/tag substring")
    p_search.add_argument("--kind", help="Filter by package kind")
    for _flag in ("browser", "lang", "editor", "media", "dev", "runtime",
                  "terminal"):
        p_search.add_argument(f"--{_flag}", action="store_true",
                              help=f"Only show {_flag}-related packages")
    p_search.add_argument("--via", choices=_BACKEND_NAMES, default="",
                          help="Search pip/uv/cargo/go/apt instead of NUPM registries")
    p_search.add_argument("--dry-run", action="store_true",
                          help="For --via: print the command without executing")
    p_search.add_argument("--json", action="store_true", help="Emit machine-readable JSON")
    p_search.set_defaults(func=cmd_search)

    # tree
    p_tree = subparsers.add_parser("tree", help="Display dependency tree")
    p_tree.add_argument("--json", action="store_true",
                        help="Emit machine-readable JSON")
    p_tree.set_defaults(func=cmd_tree)

    # why
    p_why = subparsers.add_parser("why", help="Explain why a package is in dependencies")
    p_why.add_argument("package", help="Package name")
    p_why.add_argument("--json", action="store_true",
                       help="Emit machine-readable JSON")
    p_why.set_defaults(func=cmd_why)

    # why-not: can a specific version be installed here?
    p_whynot = subparsers.add_parser(
        "why-not", help="Explain whether a package version is installable")
    p_whynot.add_argument("spec", help="Package spec: name or name@version")
    p_whynot.add_argument("--path", default=".", help="Project directory")
    p_whynot.add_argument("--json", action="store_true",
                          help="Emit machine-readable JSON")
    p_whynot.set_defaults(func=cmd_why_not)

    # outdated
    p_out = subparsers.add_parser("outdated", help="Show newer versions matching each requirement")
    p_out.add_argument("--workspace", action="store_true",
                       help="Check every workspace member")
    p_out.add_argument("--json", action="store_true", help="Emit machine-readable JSON")
    p_out.add_argument("--digest", action="store_true",
                       help="Print a tidy grouped summary with exact upgrade commands")
    p_out.set_defaults(func=cmd_outdated)

    # audit
    p_audit = subparsers.add_parser("audit", help="Audit manifest + lockfile coherence + advisories")
    p_audit.add_argument("--advisories", default="", metavar="FILE",
                         help="Extra/override advisory JSON (list or {advisories:[...]})")
    p_audit.add_argument("--no-vuln", action="store_true",
                         help="Skip the vulnerability/advisory scan")
    p_audit.add_argument("--json", action="store_true",
                         help="Emit machine-readable JSON")
    p_audit.set_defaults(func=cmd_audit)

    # doctor
    p_daemon = subparsers.add_parser("daemon", help="Start/stop the persistent fast-command server")
    p_daemon.add_argument("action", nargs="?", default="status",
                          help="start | stop | status")
    p_daemon.set_defaults(func=cmd_daemon)

    p_doc = subparsers.add_parser("doctor", help="Check cache, registry, toolchains, workspace")
    p_doc.add_argument("--repair", action="store_true",
                       help="Repair missing/corrupt packages after the diagnostic check")
    p_doc.add_argument("--fix", action="store_true",
                       help="Apply safe one-shot project fixes after the check")
    p_doc.add_argument("--yes", "-y", action="store_true",
                       help="Apply repairs without prompting (with --repair)")
    p_doc.add_argument("--no-verify", action="store_true",
                       help="Skip checksum verification (with --repair)")
    p_doc.add_argument("--json", action="store_true",
                       help="Emit machine-readable JSON")
    p_doc.set_defaults(func=cmd_doctor)

    # verify
    p_verify = subparsers.add_parser("verify", help="Verify package installation and lockfile checksums")
    p_verify.add_argument("--json", action="store_true",
                          help="Emit machine-readable JSON")
    p_verify.set_defaults(func=cmd_verify)

    # clean
    p_clean = subparsers.add_parser("clean", help="Clean project .novium directory and artifacts")
    p_clean.add_argument("--all", action="store_true", help="Remove all .novium caches, lockfiles, and link maps")
    p_clean.add_argument("--software", help="Operate on a workspace member (name or path)")
    p_clean.add_argument("--dry-run", action="store_true", help="Report what would be cleaned without deleting")
    p_clean.set_defaults(func=cmd_clean)

    # info
    p_info = subparsers.add_parser("info", help="Show package details")
    p_info.add_argument("package", help="Package name")
    p_info.add_argument("--registry", dest="cmd_registry", default="",
                        help="Registry URL to look up the package in")
    p_info.set_defaults(func=cmd_info)

    # pack
    p_pack = subparsers.add_parser("pack", help="Pack directory into .nupkg archive")
    p_pack.add_argument("path", nargs="?", default=".")
    p_pack.add_argument("--out", help="Output directory")
    p_pack.set_defaults(func=cmd_pack)

    # publish
    p_publish = subparsers.add_parser("publish", help="Publish package to registry")
    p_publish.add_argument("path", nargs="?", default=".")
    p_publish.add_argument("--key", default="", help="Ed25519 private key file to sign the archive")
    p_publish.add_argument("--publisher", default="", help="Publisher name embedded in the signature")
    p_publish.add_argument("--url", default="", help="Publish to a share server base URL (e.g. http://host:8901) instead of a local directory")
    p_publish.add_argument("--token", default="", help="Upload token for --url servers (default: $NOVIUM_REGISTRY_TOKEN)")
    p_publish.set_defaults(func=cmd_publish)

    # register-local: track a local file/dir so edits propagate everywhere.
    p_reg_local = subparsers.add_parser(
        "register-local",
        help="Register a local file/directory as a watched source.",
    )
    p_reg_local.add_argument("name", help="Name to register the source under.")
    p_reg_local.add_argument("path", help="Local file or directory path.")
    p_reg_local.set_defaults(func=cmd_register_local)

    # register-cloud: track a cloud URL so updates propagate everywhere.
    p_reg_cloud = subparsers.add_parser(
        "register-cloud",
        help="Register a cloud URL as a watched source.",
    )
    p_reg_cloud.add_argument("name", help="Name to register the source under.")
    p_reg_cloud.add_argument("url", help="Cloud URL of the file/archive.")
    p_reg_cloud.set_defaults(func=cmd_register_cloud)

    # register: list / sync / remove registered sources.
    p_reg = subparsers.add_parser("register", help="Manage registered sources.")
    p_reg.add_argument("action", choices=["list", "sync", "watch", "remove"],
                       help="list | sync | watch | remove <name>")
    p_reg.add_argument("name", nargs="?", help="Source name (for remove).")
    p_reg.add_argument("--json", action="store_true",
                       help="Emit machine-readable JSON (with sync).")
    p_reg.add_argument("--interval", type=int, default=5,
                       help="Poll interval in seconds (with `watch`)")
    p_reg.set_defaults(func=cmd_register)

    # git: cooperate with git (.gitignore, init, status)
    p_git = subparsers.add_parser("git", help="Cooperate with git (.gitignore, init, status)")
    p_git.add_argument("action", choices=["ignore", "status", "init"],
                       help="ignore | status | init")
    p_git.add_argument("--path", default=".", help="Project directory (default: .)")
    p_git.set_defaults(func=cmd_git)

    # prune: remove packages not required by novium.json
    p_prune = subparsers.add_parser("prune", help="Remove packages not required by novium.json")
    p_prune.add_argument("--path", default=".", help="Project directory (default: .)")
    p_prune.add_argument("--dry-run", action="store_true",
                         help="Report what would be pruned without removing anything")
    p_prune.add_argument("--yes", "-y", action="store_true",
                         help="Apply prune without prompting")
    p_prune.add_argument("--json", action="store_true",
                         help="Emit machine-readable JSON")
    p_prune.set_defaults(func=cmd_prune)

    # runtime: Novium runtime version manager
    p_rt = subparsers.add_parser("runtime", help="Manage Novium runtime toolchains (version manager)")
    p_rt.add_argument("action", choices=["install", "list", "use", "current", "remove"],
                      help="install | list | use <name>@<version> | current | remove <name>@<version>")
    p_rt.add_argument("name", nargs="?", help="Runtime name")
    p_rt.add_argument("version", nargs="?", help="Runtime version (for install/use/remove)")
    p_rt.add_argument("source", nargs="?", help="Local path or URL to runtime archive (for install)")
    p_rt.add_argument("--kind", default="runtime", choices=["lang", "runtime", "compiler", "emulator"],
                      help="Runtime kind (default: runtime)")
    p_rt.add_argument("--active", action="store_true",
                      help="Set as active after install (for install)")
    p_rt.set_defaults(func=cmd_runtime)

    # x: one-off execution without touching the project manifest
    p_x = subparsers.add_parser("x", help="Run a package one-off without installing to the project")
    p_x.add_argument("package", help="Package spec to run")
    p_x.add_argument("extra", nargs=argparse.REMAINDER, help="Args passed to the package entrypoint")
    p_x.add_argument("--registry", dest="cmd_registry", default="",
                     help="Registry URL to resolve the package from")
    p_x.set_defaults(func=cmd_x)

    # config: get / set / list configuration values
    p_config = subparsers.add_parser("config", help="Manage NUPM configuration")
    p_config.add_argument("action", choices=["get", "set", "list"],
                          help="get <key> | set <key> <value> | list")
    p_config.add_argument("key", nargs="?", help="Config key (for get/set)")
    p_config.add_argument("value", nargs="?", help="Config value (for set)")
    p_config.add_argument("--json", action="store_true",
                          help="Emit machine-readable JSON (with list)")
    p_config.set_defaults(func=cmd_config)

    # export: bundle project + locked packages into a tarball
    p_export = subparsers.add_parser("export",
                                     help="Export project + locked packages to a tarball")
    p_export.add_argument("--path", default=".", help="Project directory (default: .)")
    p_export.add_argument("--out", default="", help="Output archive path")
    p_export.add_argument("--dry-run", action="store_true",
                          help="Report what would be exported without writing")
    p_export.add_argument("--json", action="store_true",
                          help="Emit machine-readable JSON")
    p_export.set_defaults(func=cmd_export)

    # import: restore a project export tarball
    p_import = subparsers.add_parser("import",
                                     help="Import a project export tarball")
    p_import.add_argument("file", help="Export archive path")
    p_import.add_argument("--path", default=".", help="Project directory (default: .)")
    p_import.add_argument("--registry", dest="cmd_registry", default="",
                          help="Registry URL for re-install")
    p_import.add_argument("--dry-run", action="store_true",
                          help="Report what would be imported without writing")
    p_import.add_argument("--json", action="store_true",
                          help="Emit machine-readable JSON")
    p_import.set_defaults(func=cmd_import)

    # cache
    p_cache = subparsers.add_parser("cache", help="Manage global package cache")
    p_cache.add_argument("action",
                         choices=["list", "clean", "verify", "objects", "gc", "du",
                                  "share", "export", "import"])
    p_cache.add_argument("--path", default=".", help="Project directory for `share`")
    p_cache.add_argument("--json", action="store_true", help="For `du`: machine-readable output")
    p_cache.add_argument("--top", type=int, default=10, help="For `du`: number of largest entries")
    p_cache.add_argument("--kind", help="Filter by kind")
    p_cache.add_argument("--dry-run", action="store_true", help="For `gc`/`clean`: report without deleting")
    p_cache.add_argument("--all", action="store_true", help="For `clean`: also remove downloaded archives and content objects")
    p_cache.add_argument("--out", default="", help="For `export`: output archive path")
    p_cache.add_argument("file", nargs="?", default="", help="For `import`: archive path")
    p_cache.set_defaults(func=cmd_cache)

    # vendor: materialize locked tree into ./vendor for air-gapped/audited builds
    p_vendor = subparsers.add_parser("vendor", help="Vendor locked packages into ./vendor")
    p_vendor.add_argument("--path", default=".", help="Project directory (default: cwd)")
    p_vendor.add_argument("--out", default="", help="Output directory (default: ./vendor)")
    p_vendor.add_argument("--dry-run", action="store_true", help="Report without writing")
    p_vendor.add_argument("--offline", action="store_true", help="Use cache only (no network)")
    p_vendor.add_argument("--json", action="store_true", help="Emit machine-readable JSON")
    p_vendor.set_defaults(func=cmd_vendor)

    # workspace
    p_ws = subparsers.add_parser("workspace", help="Multi-project workspace operations")
    p_ws.add_argument("action", choices=["status", "audit", "sync", "install", "build",
                                         "graph", "link"])
    p_ws.add_argument("member", nargs="?", help="Member to build (with `build`)")
    p_ws.add_argument("--path", default=".")
    p_ws.add_argument("--profile", default="release")
    p_ws.add_argument("--members", default="", metavar="A,B",
                      help="Comma-separated members to build/install")
    p_ws.add_argument("--frozen", action="store_true",
                      help="Install verbatim from each member's lockfile")
    p_ws.add_argument("--offline", action="store_true",
                      help="Use cache only while installing")
    p_ws.add_argument("--target", default="", metavar="NAME",
                      help="Build target for `install` (e.g. novium_n1)")
    p_ws.add_argument("--jobs", type=int, default=8,
                      help="Parallel fetch workers per member install")
    p_ws.add_argument("--format", default="dot", choices=["dot", "mermaid", "json"],
                      help="Graph output format (with `graph`)")
    p_ws.set_defaults(func=cmd_workspace)

    # novium: the full family umbrella CLI. The standalone `novium` command is
    # a pure build/run/test/lint front-end; everything else lives here.
    p_novium = subparsers.add_parser(
        "novium", add_help=False,
        help="Full Novium family CLI (list, runtime install, i, use, b, t, ...)",
    )
    # Declare the family CLI's global flags here so argparse captures flags
    # placed before the first positional; cmd_novium rebuilds their original
    # order when forwarding to nupm.family.main.
    p_novium.add_argument(
        "-h", "--help", action=_FamilyHelpAction, nargs=0,
        help="Show the full Novium family CLI help",
    )
    p_novium.add_argument("--version", action="version", version=f"novium {_pkg_version}")
    p_novium.add_argument("--stack", default="", metavar="DIR",
                          help="Workspace root (default: discover novium.workspace.json)")
    p_novium.add_argument("--dry-run", action="store_true",
                          help="Print the delegated nupm command without running it")
    p_novium.add_argument(
        "extra", nargs=argparse.REMAINDER,
        help="Arguments forwarded to the family CLI (e.g. `i runtime`)",
    )
    p_novium.set_defaults(func=cmd_novium)

    # shell: generate/install a snippet that controls shims and $env vars
    p_shell = subparsers.add_parser(
        "shell", help="Generate/install a shell init for Novium shims and env vars",
    )
    p_shell.add_argument("action", choices=["init", "prompt"],
                         help="init | prompt")
    p_shell.add_argument("shell", nargs="?", choices=_SHELL_NAMES,
                         help="powershell | pwsh | bash | zsh (for `init`)")
    p_shell.add_argument("--root", default="", metavar="DIR",
                         help="Source checkout to route shims to (default: discover)")
    p_shell.add_argument("--path", default=".", help="Project directory for `prompt`")
    p_shell.add_argument("--theme", default="", metavar="NAME",
                         help="Prompt theme: plain | compact | color | minimal")
    p_shell.add_argument("--no-color", action="store_true",
                         help="Disable ANSI colors for the color prompt theme")
    p_shell.add_argument("--python", default="", metavar="EXE",
                         help="Python interpreter used by checkout shims (default: auto-detect python, python3, py)")
    p_shell.add_argument("--env", action="append", default=[], metavar="NAME=VALUE",
                         help="Set a NOVIUM_* env var in the snippet (repeatable)")
    p_shell.add_argument("--install", action="store_true",
                         help="Append to the shell profile instead of printing")
    p_shell.add_argument("--profile", default="", metavar="FILE",
                         help="Profile file for --install (default: per-user shell profile)")
    p_shell.set_defaults(func=cmd_shell)

    # software: global ledger + per-project accounting and recommendations
    p_sw = subparsers.add_parser(
        "software", help="Inventory of installed software and recommendations",
    )
    p_sw.add_argument("action", choices=["list", "scan", "recommend"],
                      help="list | scan | recommend")
    p_sw.add_argument("--path", default=".", help="Project directory (default: cwd)")
    p_sw.add_argument("--json", action="store_true", help="Emit machine-readable JSON")
    p_sw.set_defaults(func=cmd_software)

    # toolchain: coordinate external tools with NUPM/novium
    p_tc = subparsers.add_parser(
        "toolchain",
        help="Coordinate cmake/gcc/ninja/cargo/pip/uv/go/apt with NUPM",
    )
    p_tc.add_argument("action", choices=["detect", "list", "exec", "shims", "recommend"],
                      help="detect | list | exec | shims | recommend")
    p_tc.add_argument("extra", nargs=argparse.REMAINDER,
                      help="For exec: [tool] [args...]")
    p_tc.add_argument("--tool", default="", help="Tool name for `exec`")
    p_tc.add_argument("--path", default=".", help="Project directory (default: cwd)")
    p_tc.add_argument("--json", action="store_true", help="Emit machine-readable JSON")
    p_tc.set_defaults(func=cmd_toolchain)

    # serve
    p_serve = subparsers.add_parser("serve", help="Start local HTTP package registry")
    p_serve.add_argument("--dir", help="Directory holding packages and registry.json")
    p_serve.add_argument("--host", default="127.0.0.1")
    p_serve.add_argument("--port", type=int, default=8900)
    p_serve.add_argument("--upnp", action="store_true",
                         help="Map this port on the router via UPnP for off-LAN clients")
    p_serve.set_defaults(func=cmd_serve)

    # export-c-deps
    p_cdeps = subparsers.add_parser("export-c-deps", help="Generate .novium-cdeps.json for C/C++ compiler")
    p_cdeps.set_defaults(func=cmd_export_cdeps)

    # manifest: validate / show the current project's novium.json
    p_man = subparsers.add_parser("manifest", help="Validate or print the project manifest")
    p_man.add_argument("--path", default=".")
    p_man.add_argument("--json", action="store_true", help="Print canonical manifest JSON")
    p_man.set_defaults(func=cmd_manifest)

    # stress: run the Universal Stress Framework for this project/workspace
    p_stress = subparsers.add_parser("stress", help="Run novium_stress for this project or workspace")
    p_stress.add_argument("--tier", default="quick", choices=["quick", "standard", "ruthless", "apocalypse"])
    p_stress.add_argument("--only", default="", help="Comma-separated suite substrings (default: this project's suite)")
    p_stress.add_argument("--path", default=".", help="Project dir (default: cwd)")
    p_stress.add_argument("--changed", action="store_true",
                          help="Run only suites affected by working-tree changes (git; "
                               "projects without a repo are always included)")
    p_stress.add_argument("--base", default="", metavar="REF",
                          help="With --changed: diff against this git ref instead of the working tree")
    p_stress.add_argument("--reuse", default="", metavar="REPORT_JSON",
                          help="Carry suites not run now from a cached report ('auto' = newest "
                               "stress-*.json in <workspace>/stress-artifacts)")
    p_stress.add_argument("--extra-args", default="", help="Extra args appended to novium_stress")
    p_stress.add_argument("--software", help="Run the workspace member's suite (name or path)")
    p_stress.add_argument("--baseline", default="", metavar="REPORT_JSON",
                          help="Compare against this stress report and fail on new findings")
    p_stress.add_argument("--gate-severity", default="", metavar="LEVEL",
                          choices=["info", "low", "med", "high", "critical"],
                          help="Minimum finding severity that fails the baseline gate")
    p_stress.set_defaults(func=cmd_stress)

    # --- tiny memorable commands: b / r / t / up / i ---
    p_b = subparsers.add_parser("b", help="Build current project (auto-syncs deps first)")
    p_b.add_argument("--profile", default="release", choices=["release", "debug"])
    p_b.add_argument("--no-sync", action="store_true")
    p_b.add_argument("--software", help="Workspace member to build (name or path)")
    p_b.set_defaults(func=cmd_b)

    p_build = subparsers.add_parser("build", help="Alias for `b`")
    p_build.add_argument("--profile", default="release", choices=["release", "debug"])
    p_build.add_argument("--no-sync", action="store_true")
    p_build.add_argument("--software", help="Workspace member to build (name or path)")
    p_build.set_defaults(func=cmd_b)

    p_r = subparsers.add_parser("r", help="Run current project (auto-syncs + builds if needed)")
    p_r.add_argument("extra", nargs=argparse.REMAINDER, help="Args passed to the app")
    p_r.add_argument("--no-sync", action="store_true")
    p_r.add_argument("--no-env", action="store_true", help="Ignore .novium/env isolation")
    p_r.add_argument("--software", help="Workspace member to run (name or path)")
    p_r.add_argument("--json", action="store_true", help="Emit machine-readable JSON")
    p_r.set_defaults(func=cmd_r)

    p_run = subparsers.add_parser("run", help="Alias for `r`")
    p_run.add_argument("extra", nargs=argparse.REMAINDER, help="Args passed to the app")
    p_run.add_argument("--no-sync", action="store_true")
    p_run.add_argument("--no-env", action="store_true", help="Ignore .novium/env isolation")
    p_run.add_argument("--software", help="Workspace member to run (name or path)")
    p_run.add_argument("--json", action="store_true", help="Emit machine-readable JSON")
    p_run.set_defaults(func=cmd_r)

    p_t = subparsers.add_parser("t", help="Test current project (declared task or nupm stress)")
    p_t.add_argument("--tier", default="quick", choices=["quick", "standard", "ruthless", "apocalypse"])
    p_t.add_argument("--only", default="")
    p_t.add_argument("--extra-args", default="")
    p_t.add_argument("--software", help="Test a workspace member (name or path)")
    p_t.add_argument("--baseline", default="", metavar="REPORT_JSON")
    p_t.add_argument("--gate-severity", default="", metavar="LEVEL",
                     choices=["info", "low", "med", "high", "critical"])
    p_t.set_defaults(func=cmd_t)

    p_test = subparsers.add_parser("test", help="Alias for `t`")
    p_test.add_argument("--tier", default="quick", choices=["quick", "standard", "ruthless", "apocalypse"])
    p_test.add_argument("--only", default="")
    p_test.add_argument("--extra-args", default="")
    p_test.add_argument("--software", help="Test a workspace member (name or path)")
    p_test.add_argument("--baseline", default="", metavar="REPORT_JSON")
    p_test.add_argument("--gate-severity", default="", metavar="LEVEL",
                        choices=["info", "low", "med", "high", "critical"])
    p_test.set_defaults(func=cmd_t)

    # lint: run the project/member's declared lint task
    p_lint = subparsers.add_parser("lint", help="Run the declared lint task (ecosystem.nupm.lint)")
    p_lint.add_argument("--software", help="Lint a workspace member (name or path)")
    p_lint.set_defaults(func=cmd_lint)

    # ci / check: one-shot gate across the whole pipeline
    for _name, _hint in (("ci", "One-shot gate: sync, build, test, harden, lock, audit, sbom"),
                         ("check", "Alias for `ci`")):
        p_ci = subparsers.add_parser(_name, help=_hint)
        p_ci.add_argument("--path", default=".")
        p_ci.add_argument("--json", action="store_true", help="Emit machine-readable JSON")
        p_ci.add_argument("--tier", default="quick",
                          choices=["quick", "standard", "ruthless", "apocalypse"])
        p_ci.add_argument("--no-build", action="store_true")
        p_ci.add_argument("--no-test", action="store_true")
        p_ci.add_argument("--no-harden", action="store_true")
        p_ci.add_argument("--no-audit", action="store_true")
        p_ci.add_argument("--no-sbom", action="store_true")
        p_ci.add_argument("--no-workspace", action="store_true")
        p_ci.add_argument("--offline", action="store_true")
        p_ci.add_argument("--frozen", action="store_true")
        p_ci.set_defaults(func=cmd_ci)

    # completion: generate a shell completion script
    p_comp = subparsers.add_parser("completion", help="Generate a shell completion script")
    p_comp.add_argument("shell", choices=["bash", "zsh", "powershell"])
    p_comp.set_defaults(func=cmd_completion)

    # joke: fun-family alias (canonical home is `nupm fun joke`)
    p_joke = subparsers.add_parser(
        "joke", help="Print package-manager-themed jokes (alias: nupm fun joke)")
    p_joke.add_argument("count", nargs="?", type=int, default=1,
                        help="How many distinct jokes to print (default: 1, never repeats)")
    p_joke.set_defaults(func=joke_command)

    # bored: fun-family alias (canonical home is `nupm fun bored`)
    p_bored = subparsers.add_parser(
        "bored", help="Random offline boredom-killer (alias: nupm fun bored)")
    p_bored.set_defaults(func=cmd_bored)

    # fetch / download: standalone resumable, checksum-verified downloader
    for _name, _hint in (("fetch", "Download files from URLs (resumable, checksum-verified)"),
                         ("download", "Alias for `fetch`")):
        p_fetch = subparsers.add_parser(_name, help=_hint)
        p_fetch.add_argument("urls", nargs="*", help="One or more http/https/file URLs")
        p_fetch.add_argument("--from", dest="from_file", default="", metavar="FILE",
                             help="Read url [dest] [sha256] entries from FILE")
        p_fetch.add_argument("-o", "--out", default="",
                             help="Output file (single URL) or target directory")
        p_fetch.add_argument("--checksum", default="", help="Expected hex digest")
        p_fetch.add_argument("--sha256", default="", help="Expected sha256 (shorthand)")
        p_fetch.add_argument("--algo", default="sha256",
                             choices=["sha256", "sha512", "sha1", "md5", "blake2b"],
                             help="Digest algorithm (default: sha256)")
        p_fetch.add_argument("--jobs", type=int, default=4, help="Parallel downloads")
        p_fetch.add_argument("--timeout", type=float, default=_DEFAULT_TIMEOUT)
        p_fetch.add_argument("--max-bytes", type=int, default=0,
                             help="Per-file size cap (default: NOVIUM_MAX_DOWNLOAD_BYTES)")
        p_fetch.add_argument("--no-resume", action="store_true",
                             help="Do not resume a partial <dest>.part download")
        p_fetch.add_argument("--stdout", action="store_true",
                             help="Stream to stdout (single URL)")
        p_fetch.add_argument("--background", action="store_true",
                             help="Queue the download as a background job")
        p_fetch.add_argument("--json", action="store_true", help="Emit machine-readable JSON")
        p_fetch.set_defaults(func=cmd_fetch)

    # share: LAN file sharing
    p_share = subparsers.add_parser(
        "share", help="Share files on the local network (loopback by default)",
    )
    p_share.add_argument("action", choices=["serve", "list", "pull", "push"],
                         help="serve | list | pull | push")
    p_share.add_argument("peer", nargs="?",
                         help="Peer host[:port] for list/pull/push")
    p_share.add_argument("name", nargs="?",
                         help="File name (pull) or local path (push)")
    p_share.add_argument("--dir", default=".", help="Directory to serve (default: cwd)")
    p_share.add_argument("--host", default="127.0.0.1",
                         help="Bind address for `serve` (default: loopback)")
    p_share.add_argument("--port", type=int, default=8901, help="Port for `serve`")
    p_share.add_argument("--token", default="",
                         help="Shared token (or NOVIUM_SHARE_TOKEN)")
    p_share.add_argument("--allow-upload", action="store_true",
                         help="Accept uploads in `serve`")
    p_share.add_argument("--upnp", action="store_true",
                         help="`serve`: map this port on the router via UPnP so "
                              "peers outside the LAN can connect")
    p_share.add_argument("--out", default="", help="Destination directory for `pull`")
    p_share.add_argument("--sha256", default="", help="Expected digest for `pull`")
    p_share.add_argument("--json", action="store_true", help="Machine-readable output")
    p_share.set_defaults(func=cmd_share)

    # plugin management
    p_plugin = subparsers.add_parser(
        "plugin", help="Manage third-party NUPM plugins",
    )
    p_plugin.add_argument("action", choices=["list", "enable", "disable", "info"],
                          help="list | enable | disable | info")
    p_plugin.add_argument("target", nargs="?", help="Plugin name")
    p_plugin.add_argument("--json", action="store_true", help="Machine-readable output")
    p_plugin.set_defaults(func=cmd_plugin)

    # project scaffolding
    p_new = subparsers.add_parser("new", help="Scaffold a new project from a template")
    p_new.add_argument("template", help="lang | python | cabi | rust | workspace")
    p_new.add_argument("name", nargs="?", help="Project name (omit with `list`)")
    p_new.add_argument("--path", default=".", help="Parent directory (default: cwd)")
    p_new.add_argument("--force", action="store_true", help="Overwrite existing files")
    p_new.add_argument("--json", action="store_true", help="Machine-readable output")
    p_new.set_defaults(func=cmd_new)

    # task trust management
    p_task = subparsers.add_parser(
        "task", help="Manage trust for declared/auto-detected project tasks")
    p_task.add_argument("action", choices=["trust", "list", "allow", "deny", "clear"],
                        help="trust | list | allow <command> | deny <command> | clear")
    p_task.add_argument("command", nargs=argparse.REMAINDER,
                        help="Command to allow/deny")
    p_task.add_argument("--path", default=".", help="Project directory (default: cwd)")
    p_task.add_argument("--json", action="store_true", help="Machine-readable output")
    p_task.set_defaults(func=cmd_task)

    # fix: diagnose and auto-repair common broken states
    p_fix = subparsers.add_parser("fix", help="Diagnose and auto-repair common project issues")
    p_fix.add_argument("--path", default=".", help="Project directory (default: .)")
    p_fix.add_argument("--yes", "-y", action="store_true",
                       help="Apply fixes without prompting")
    p_fix.set_defaults(func=cmd_fix)

    # repair: verify and reinstall missing or corrupt locked packages
    p_repair = subparsers.add_parser("repair", help="Repair broken or missing package installations")
    p_repair.add_argument("--path", default=".", help="Project directory (default: .)")
    p_repair.add_argument("--yes", "-y", action="store_true",
                          help="Apply repairs without prompting")
    p_repair.add_argument("--no-verify", action="store_true",
                          help="Skip checksum verification; just reinstall everything")
    p_repair.add_argument("--check", action="store_true",
                          help="Only report broken packages; do not install anything. "
                               "Exits non-zero if any package is missing or corrupt.")
    p_repair.set_defaults(func=cmd_repair)

    # profile: manage named package profiles (dev, usual, custom)
    p_profile = subparsers.add_parser("profile", help="Manage named package profiles")
    p_profile.add_argument("action", choices=["list", "show", "remove"],
                           help="list | show <name> | remove <name>")
    p_profile.add_argument("name", nargs="?", help="Profile name (for show/remove)")
    p_profile.add_argument("--platform", default="", metavar="PLATFORM",
                           help="Platform filter (windows/macos/linux; default: host)")
    p_profile.add_argument("--global", action="store_true", dest="global_profile",
                           help="Operate on the global profiles file (~/.novium/profiles.json)")
    p_profile.set_defaults(func=cmd_profile)

    # index: query an upstream ecosystem index and translate it to a NUPM entry
    p_index = subparsers.add_parser(
        "index", help="Query a PyPI/crates.io package and translate its metadata")
    p_index.add_argument("ecosystem", choices=["pypi", "crates"])
    p_index.add_argument("package", help="Package name")
    p_index.add_argument("--version", default="", help="Specific version (default: latest)")
    p_index.add_argument("--no-deps", action="store_true",
                         help="Skip dependency lookup (crates.io makes a second request)")
    p_index.add_argument("--all", action="store_true",
                         help="List every published version instead of one entry")
    p_index.add_argument("--json", action="store_true", help="Emit the raw NUPM entry as JSON")
    p_index.set_defaults(func=cmd_index)

    p_i = subparsers.add_parser("i", help="Alias for install (sync deps); `nupm i <pkg>` adds+installs it")
    p_i.add_argument("package", nargs="?", help="Optional package spec or family member (e.g. compiler)")
    p_i.add_argument("version", nargs="?", default="",
                     help="Version for an external tool (e.g. `nupm i python 3.13.2`)")
    p_i.add_argument("--global", dest="install_global", action="store_true",
                     help="Install/register the tool machine-wide (needs elevation)")
    p_i.add_argument("--from-page", default="", metavar="URL",
                     help="Show install options from a download page and install one")
    p_i.add_argument("--pick", type=int, default=0, metavar="N",
                     help="Choose option N from --from-page (default: best match)")
    p_i.add_argument("--list", action="store_true",
                     help="With --from-page: only list the download options")
    p_i.add_argument("--from-url", default="", metavar="URL",
                     help="Install any tool directly from a vendor URL (NUPM's own engine)")
    p_i.add_argument("--name", default="", metavar="NAME", help="Tool name for --from-url")
    p_i.add_argument("--exe", action="append", default=[], metavar="PATH",
                     help="Executable path inside the archive (repeatable)")
    p_i.add_argument("--archive", default="", metavar="TYPE",
                     help="Archive format: zip|tar.gz|tgz|tar.bz2|tar.xz|none")
    p_i.add_argument("--sha256", default="", metavar="HEX",
                     help="Expected SHA-256 of the downloaded archive")
    p_i.add_argument("--insecure", action="store_true",
                     help="Allow unverified TLS if the OS certificate store fails")
    p_i.add_argument("--version", dest="flag_version", default="", metavar="VER",
                     help="Version label (alternative to the positional form)")
    p_i.add_argument("--no-source", action="store_true", help="Never build from source")
    p_i.add_argument("--jobs", type=int, default=8, help="Parallel fetch workers")
    _add_common_install_flags(p_i)
    _add_frozen_flag(p_i)
    p_i.add_argument("--estimate", action="store_true",
                     help="Preview packages, sizes and rough download time only")
    p_i.add_argument("--via", "--thru", dest="via",
                     choices=_INSTALL_BACKEND_NAMES, default="",
                     help="Delegate to pip/uv/cargo/go/apt, or install "
                          "explicitly through the winget CLI (Windows)")
    p_i.set_defaults(func=cmd_install)

    p_up = subparsers.add_parser("up", help="Alias for update (new compatible deps)")
    p_up.add_argument("package", nargs="?")
    p_up.add_argument("--no-source", action="store_true", help="Never build from source")
    p_up.add_argument("--jobs", type=int, default=8, help="Parallel fetch workers")
    _add_common_install_flags(p_up)
    p_up.set_defaults(func=cmd_update)

    p_su = subparsers.add_parser("self-update", help="Update nupm itself from registry")
    p_su.add_argument("--check", action="store_true", help="Only check for a newer version")
    p_su.set_defaults(func=cmd_self_update)
    p_su2 = subparsers.add_parser("up-self", help="Alias for self-update")
    p_su2.set_defaults(func=cmd_self_update)

    # job: background job management
    p_job = subparsers.add_parser("job", help="Manage background jobs")
    p_job.add_argument("action", choices=["list", "status", "cancel"],
                       help="list | status <id> | cancel <id>")
    p_job.add_argument("id", nargs="?", help="Job id (for status/cancel)")
    p_job.set_defaults(func=cmd_job)

    # harden: v1.0 security & consistency gate (alias h)
    p_hard = subparsers.add_parser("harden", help="Security & consistency gate (manifest, lockfile, commands, cache)")
    p_hard.add_argument("--path", default=".")
    p_hard.add_argument("--no-workspace", action="store_true", help="Skip workspace audit findings")
    p_hard.set_defaults(func=cmd_harden)
    p_h = subparsers.add_parser("h", help="Alias for harden")
    p_h.add_argument("--path", default=".")
    p_h.add_argument("--no-workspace", action="store_true")
    p_h.set_defaults(func=cmd_harden)

    # lock: deterministic lockfile integrity (contentHash + checksums)
    p_lock = subparsers.add_parser("lock", help="Deterministic lockfile utilities")
    p_lock.add_argument("action", choices=["verify", "hash", "show", "create", "explain"])
    p_lock.add_argument("--path", default=".")
    p_lock.add_argument("--registry-url", default=None, help="Registry URL for `create` action (or set NOVIUM_REGISTRY)")
    p_lock.add_argument("--json", action="store_true",
                        help="For `explain`: machine-readable output")
    p_lock.set_defaults(func=cmd_lock)

    # env: isolated environment management (venv + activation scripts)
    p_env = subparsers.add_parser("env", help="Isolated environment management")
    p_env.add_argument("action", choices=["create", "show", "activate", "clean", "run"])
    p_env.add_argument("extra", nargs=argparse.REMAINDER,
                       help="For `run`: the command to execute inside the env")
    p_env.add_argument("--path", default=".")
    p_env.add_argument("--venv", action="store_true", help="Also create a Python virtualenv")
    p_env.add_argument("--dry-run", action="store_true", help="Print descriptor without writing")
    p_env.set_defaults(func=cmd_env)

    # keygen: Ed25519 signing keypair for signed registries
    p_keygen = subparsers.add_parser("keygen", help="Generate an Ed25519 signing keypair")
    p_keygen.add_argument("--out", default=".", help="Directory to write the key files into")
    p_keygen.set_defaults(func=cmd_keygen)

    # sign-index: sign a local registry.json in place
    p_sign = subparsers.add_parser("sign-index", help="Sign a local registry.json with a signing key")
    p_sign.add_argument("--registry-dir", default=".", help="Directory containing registry.json")
    p_sign.add_argument("--key", required=True, help="Path to the private signing key file")
    p_sign.add_argument("--publisher", default="", help="Publisher name to embed in the signature")
    p_sign.set_defaults(func=cmd_sign_index)

    # trust: manage the TOFU trust store
    p_trust = subparsers.add_parser("trust", help="Manage pinned publisher keys (TOFU trust store)")
    p_trust.add_argument("action", choices=["list", "add", "remove", "rotate"])
    p_trust.add_argument("publisher", nargs="?", help="Publisher name")
    p_trust.add_argument("key", nargs="?", help="Publisher public key (base64)")
    p_trust.set_defaults(func=cmd_trust)

    # sbom: CycloneDX SBOM derived from the deterministic lockfile
    p_sbom = subparsers.add_parser("sbom", help="Generate an SBOM from the lockfile")
    p_sbom.add_argument("--path", default=".")
    p_sbom.add_argument("--out", default="", help="Write SBOM JSON here (default: stdout)")
    p_sbom.add_argument("--format", choices=["cyclonedx", "spdx"], default="cyclonedx",
                        help="SBOM dialect (default: cyclonedx)")
    p_sbom.add_argument("--workspace", action="store_true",
                        help="Aggregate every workspace member into one document")
    p_sbom.add_argument("--timestamp", action="store_true",
                        help="Include a wall-clock timestamp (breaks byte-reproducibility)")
    p_sbom.add_argument("--diff", nargs=2, default=None, metavar=("A", "B"),
                        help="Compare two lockfiles/SBOMs/projects and report changes")
    p_sbom.add_argument("--json", action="store_true", help="With --diff: emit JSON")
    p_sbom.set_defaults(func=cmd_sbom)

    # licenses: dependency license inventory from the lockfile
    p_lic = subparsers.add_parser("licenses", help="List dependency licenses from the lockfile")
    p_lic.add_argument("--path", default=".")
    p_lic.add_argument("--json", action="store_true", help="Emit machine-readable JSON")
    p_lic.add_argument("--allow", default="", metavar="A,B",
                       help="Comma-separated allow-list; anything else (incl. UNKNOWN) fails")
    p_lic.add_argument("--deny", default="", metavar="X,Y",
                       help="Comma-separated licenses that must not appear")
    p_lic.add_argument("--strict", action="store_true",
                       help="Exit non-zero if any component declares no license")
    p_lic.set_defaults(func=cmd_licenses)

    # Keep every command invocable. `show_all` only controls what the help
    # formatter displays; `nupm --help` itself must enumerate the full CLI
    # surface (contract: agents parse `--help` to discover commands), so the
    # subparser entries are never trimmed — `nupm help` stays the curated,
    # calm view for humans.
    parser._show_all = show_all  # type: ignore[attr-defined]
    _ensure_dry_run_everywhere(parser)
    return parser


def _ensure_dry_run_everywhere(parser: argparse.ArgumentParser) -> None:
    """Guarantee every (sub)command accepts ``--dry-run``.

    Mutating commands implement real previews; read-only commands simply
    accept the flag. The root parser defines ``--dry-run`` with a normal
    ``False`` default, while every subparser uses ``default=SUPPRESS`` so the
    root value survives into the subcommand namespace (Python 3.13 applies
    subparser defaults unconditionally, which would otherwise clobber a
    root-level ``nupm --dry-run <command>``).
    """
    if parser.prog != "nupm":
        existing = None
        for action in parser._actions:
            if getattr(action, "dest", "") == "dry_run":
                existing = action
                break
        if existing is not None:
            existing.default = argparse.SUPPRESS
        else:
            parser.add_argument("--dry-run", dest="dry_run", action="store_true",
                                default=argparse.SUPPRESS,
                                help="Preview actions without changing anything")
    for action in parser._actions:
        if isinstance(action, argparse._SubParsersAction):
            for _name, sub in action.choices.items():
                _ensure_dry_run_everywhere(sub)


def _suggest_command(mistyped: str, parser: argparse.ArgumentParser) -> str | None:
    """Return a close subcommand match for ``mistyped``, or None."""
    subparsers_actions = [
        a for a in parser._actions if isinstance(a, argparse._SubParsersAction)
    ]
    if not subparsers_actions:
        return None
    choices = list(subparsers_actions[0].choices.keys())
    matches = _ensure_fastmatch().closest(mistyped, choices, n=1, cutoff=0.5)
    return matches[0] if matches else None


def _error_hint(exc: Exception, command: str) -> str:
    """One calm, actionable next step for the most common failures."""
    from .guard import SecurityError
    from .manifest import ManifestError
    from .resolver import ResolverError

    text = str(exc)
    if isinstance(exc, ResolverError) or "not found" in text.lower():
        return "nupm search <name>, then nupm add <spec>"
    if isinstance(exc, SecurityError) or "signature" in text.lower() or "checksum" in text.lower():
        return "nupm doctor, then nupm repair"
    if isinstance(exc, ManifestError) or "manifest" in text.lower():
        return "nupm init --force (or fix novium.json)"
    if isinstance(exc, FileNotFoundError):
        return "nupm init (create a manifest in this directory)"
    if command in ("b", "build", "r", "run", "t", "test"):
        return "nupm doctor, then nupm i (auto-sync dependencies)"
    return "nupm help (full command reference)"


class _ThemeHelpFormatter(argparse.RawDescriptionHelpFormatter):
    """Claude Code-style help: dim rules over section titles."""

    def start_section(self, heading: str | None) -> None:
        super().start_section(theme.header((heading or "options").upper()))


class _ThemeSubParsersAction(argparse._SubParsersAction):
    """Give every subparser the themed formatter."""

    def add_parser(self, name, **kwargs):
        kwargs.setdefault("formatter_class", _ThemeHelpFormatter)
        return super().add_parser(name, **kwargs)


class _HighlightParser(argparse.ArgumentParser):
    """Argparse parser with a compact, colour-highlighted error path.

    The stock ``error()`` dumps a ``usage:`` block followed by a one-line error
    that lists every subcommand when a command is mistyped. That is the "pure
    white error screen" users hit on a typo. We replace it with a short line
    that highlights the offending token and one actionable next step.
    """

    def error(self, message: str) -> NoReturn:
        global _PARSER_ERROR_HANDLED, _PARSER_CORRECTION, _PARSER_JOKE
        _PARSER_ERROR_HANDLED = True
        argv = list(_PARSER_ARGV)
        title, bad, notes, suggestion, joke = _classify_error(self, message, argv)
        if _json_requested(argv):
            extra = {}
            if bad:
                extra["detail"] = bad
            if suggestion:
                extra["try"] = suggestion
            _json_error(title, exit_code=2, **extra)
            self.exit(2, "")
        print(_render_error_line(self.prog, title, bad), file=sys.stderr)
        if title.startswith("unknown command") and suggestion:
            # One compact line instead of a stack of hints. An interactive
            # shell gets an "Enter to run it" prompt in main()'s exit handler.
            print("   " + "   ".join([*notes, f"{ux.cyan('Try:')} {suggestion}"]),
                  file=sys.stderr)
            corrected = suggestion.split()
            if corrected and corrected[0] == "nupm":
                corrected = corrected[1:]
            _PARSER_CORRECTION = (corrected[0], corrected[1:]) if corrected else None
            _PARSER_JOKE = joke
        else:
            for note in notes:
                print(f"   {note}", file=sys.stderr)
            if suggestion:
                print(f"   {ux.cyan('Try:')} {suggestion}", file=sys.stderr)
            if joke:
                from . import troll

                print(troll.line(joke), file=sys.stderr)
        self.exit(2, "")

    def format_help(self) -> str:
        text = super().format_help()
        if self.prog == "nupm" and ux.color_enabled():
            text = (theme.banner(_pkg_version) + "\n\n" + text + "\n\n"
                    + theme.tip("nupm setup repairs a fresh PC")
                    + "\n" + theme.tip("nupm help all lists every command") + "\n")
        return text


def _render_error_line(prog: str, title: str, bad: str | None) -> str:
    plain = f"{prog}: error: {title}"
    if not bad or not ux.color_enabled():
        body = ux.red(plain)
    else:
        quoted = f"'{bad}'"
        before, sep, after = plain.partition(quoted)
        if not sep:
            before, sep, after = plain.partition(bad)
        body = (ux.red(before) + ux.paint(sep, "bold", "red") + ux.red(after)
                if sep else ux.red(plain))
    # The ✗ / x mark echoes Claude Code's compact status glyph; the exact
    # "nupm: error: ..." substring stays contiguous for scripts and tests.
    return f"{theme.paint(theme.g().cross, 'red')} {body}"


def _joke_for(bad: str = "", suggestion: str = "") -> str:
    """Pick a joke for an error: a typo needle when we can name the culprit."""
    from . import troll

    if not troll.active():
        return ""
    if bad and suggestion:
        return troll.typo_joke(bad, suggestion)
    return troll.random_joke()


def _classify_error(
    parser: argparse.ArgumentParser, message: str, argv: list[str],
) -> tuple[str, str | None, list[str], str, str]:
    """Turn an argparse message into (title, bad token, notes, Try:, joke)."""
    import re

    match = re.search(r"invalid choice: '([^']*)'", message)
    if match:
        bad = match.group(1)
        if "argument command:" in message or parser.prog == "nupm":
            suggestion = _suggest_command(bad, parser)
            notes = []
            if suggestion:
                notes.append(f"Did you mean {ux.yellow(repr(suggestion))}?")
            # Drop global flags and the mistyped token; keep only real args
            # that follow it (e.g. `nupm --quiet instl --path X`).
            rest = " ".join(
                arg for arg in argv[1:] if not arg.startswith("-") and arg != bad
            )
            return (f"unknown command '{bad}'", bad, notes,
                    f"nupm {suggestion or 'help all'} {rest}".strip(),
                    _joke_for(bad, suggestion or ""))
        # 3.12 renders choices unquoted ("choose from lang, runtime");
        # 3.10/3.11/3.13 quote them ("choose from 'lang', 'runtime'").
        tail = message.split("(choose from", 1)[-1].rstrip(")")
        allowed = [v.strip().strip("'") for v in tail.split(",") if v.strip()]
        name = re.search(r"argument (--?[\w-]+):", message)
        option = name.group(1) if name else "value"
        notes = [f"Valid values: {ux.yellow(', '.join(allowed))}"] if allowed else []
        return (f"invalid value '{bad}' for {option}", bad, notes,
                f"{parser.prog} --help", _joke_for(bad))

    match = re.search(r"unrecognized arguments: (\S+)", message)
    if match:
        bad = match.group(1)
        options = [
            opt for action in parser._actions for opt in getattr(action, "option_strings", [])
            if opt.startswith("-")
        ]
        close = [item for item in _ensure_fastmatch().closest(bad, options, n=2, cutoff=0.6)
                 if item != bad]
        notes = []
        if bad.startswith("-") and close:
            notes.append(f"Did you mean {ux.yellow(repr(close[0]))}?")
        elif bad.startswith("-") and bad in options:
            notes.append("Global flags go before the command: "
                         f"{ux.yellow('nupm ' + bad + ' ...')}")
        return (f"unrecognized option '{bad}'" if bad.startswith("-")
                else f"unexpected argument '{bad}'", bad, notes,
                f"{parser.prog} --help", _joke_for(bad, close[0] if close else ""))

    match = re.search(r"the following arguments are required: (\S+)", message)
    if match:
        bad = match.group(1)
        return (f"missing required argument '{bad}'", bad, [],
                f"{parser.prog} --help", _joke_for())

    match = re.search(r"invalid \w+ value: '([^']*)'", message)
    if match:
        bad = match.group(1)
        name = re.search(r"argument (--?[\w-]+):", message)
        option = name.group(1) if name else "value"
        return (f"invalid value '{bad}' for {option}", bad, [],
                f"{parser.prog} --help", _joke_for(bad))

    return (message, None, [], "nupm help all", _joke_for())


def _find_fast_exe() -> Path | None:
    """Find ``nupm-fast.exe`` next to the running executable.

    The native fast client forwards argv to the persistent daemon over a
    socket, keeping every command under ~50 ms since Python is already
    loaded in the daemon process.
    """
    exe = Path(sys.executable).resolve()
    for cand in (exe.with_name("nupm-fast.exe"), exe.parent / "nupm-fast.exe"):
        if cand.is_file():
            return cand
    return None


def _record_quest_event(args: argparse.Namespace, result: object) -> None:
    """Feed a successful command into the quests loop; never raises."""
    if result or os.environ.get("NOVIUM_NO_QUESTS"):
        return
    if getattr(args, "command", "") not in _QUEST_COMMANDS:
        return
    try:
        from . import quests

        # Family routes count as their member: `fun joke` feeds the joke
        # quest/achievement, any other `fun <action>` is a generic `fun`.
        command = args.command
        if command == "fun" and getattr(args, "action", "") in ("joke", "bored"):
            command = args.action
        lines = quests.record_event(
            command, dry_run=bool(getattr(args, "dry_run", False)))
    except Exception:
        return
    if lines and _interactive():
        for line in lines:
            print(line, file=sys.stderr)


def main(argv: list[str] | None = None) -> int:
    # Fast path: `--version` needs no handlers, so skip building the full
    # parser (and importing every command module) entirely.
    fast_argv = list(argv if argv is not None else sys.argv[1:])
    _warn_untested_python()
    if fast_argv in (["--version"], ["-V"]):
        print(f"nupm {_display_version()}")
        raise SystemExit(0)

    # Internal flag: start the persistent daemon as a detached process.
    # Used by daemon.spawn_argv() to spawn the daemon from a frozen EXE
    # where ``sys.executable`` is nupm.exe (not python.exe), so we can't run
    # ``daemon.py`` directly.
    if fast_argv == ["_internal_daemon"]:
        os.environ["NOVIUM_IN_DAEMON"] = "1"
        from . import daemon
        daemon.serve()
        raise SystemExit(0)

    # No arguments at all → interactive picker (human only; agents use commands).
    if not fast_argv:
        return _interactive_picker()

    # Numeric shortcut: `nupm 4` → `nupm doctor` (picker options 1-6).
    if len(fast_argv) == 1 and fast_argv[0] in ("1", "2", "3", "4", "5", "6"):
        _picker_map = {"1": "add", "2": "run", "3": "install", "4": "doctor",
                       "5": "remove", "6": ("--advanced", "help")}
        target = _picker_map[fast_argv[0]]
        if isinstance(target, tuple):
            return main(list(target))
        return main([str(target)])

    # `--advanced` shows every command (same as `nupm help all`).
    show_all = "--advanced" in fast_argv
    if show_all:
        fast_argv = [a for a in fast_argv if a != "--advanced"]
    if not fast_argv:
        # `--advanced` with no command → show the full command reference.
        return main(["help", "all"])

    global _PARSER_ERROR_HANDLED, _PARSER_ARGV, _PARSER_CORRECTION, _PARSER_JOKE
    _PARSER_ERROR_HANDLED = False
    _PARSER_ARGV = list(fast_argv)
    _PARSER_CORRECTION = None
    _PARSER_JOKE = ""

    # --- Delegate to the persistent daemon via nupm-fast.exe ---------------
    # The installed `nupm` shim already tries nupm-fast.exe first, so this
    # only matters when nupm.exe is invoked directly. When a daemon state
    # file exists, hand argv to the native client (which fails fast with
    # exit 3 if the daemon is dead/wedged) and relay its result; the daemon
    # keeps Python loaded so warm commands run in ~10-80 ms. No subprocess
    # timeout here: the native client bounds connect/accept itself, and
    # killing it mid-command would double-execute mutating commands.
    # _maybe_start_daemon() (finally block below) starts the daemon after
    # this process finishes, so the *next* invocation is fast.
    if not os.environ.get("NOVIUM_IN_DAEMON"):
        from . import daemon

        _dstatus = daemon.status()
        _dversion = _dstatus.get("version") if _dstatus.get("running") else None
        if _dstatus.get("running") and _dversion and _dversion != _pkg_version:
            # Stale daemon from a previous version: it would keep serving
            # old code forever. Shut it down; this process runs the command
            # and the finally-block autostart brings up a fresh daemon.
            daemon.stop()
            _dstatus = {"running": False}
        if _dstatus.get("running"):
            _fast_exe = _find_fast_exe()
            if _fast_exe is not None:
                try:
                    _r = subprocess.run(
                        [str(_fast_exe), *fast_argv],
                        capture_output=True, text=True, check=False,
                    )
                    if _r.returncode != 3:  # 3 = daemon not available / fallback
                        sys.stdout.write(_r.stdout)
                        sys.stderr.write(_r.stderr)
                        return _r.returncode
                except (OSError, subprocess.SubprocessError):
                    pass  # fall through to Python processing

    # Fast typo path: avoid building the full parser (which imports every
    # command module) when the first non-flag token isn't a command at all.
    from .commands_index import COMMANDS as _KNOWN_COMMANDS

    suspect = ""
    skip_value = False
    for token in fast_argv:
        if skip_value:
            skip_value = False
            continue
        if token.startswith("-"):
            skip_value = token == "--registry"
            continue
        suspect = token
        break
    if suspect and suspect not in _KNOWN_COMMANDS:
        fast_matches = _ensure_fastmatch().closest(suspect, _KNOWN_COMMANDS, n=1, cutoff=0.5)
        guess = fast_matches[0] if fast_matches else ""
        if _json_requested(fast_argv):
            _json_error(f"unknown command '{suspect}'", exit_code=2,
                        command=suspect,
                        **({"suggestion": guess} if guess else {}))
            raise SystemExit(2)
        print(_render_error_line("nupm", f"unknown command '{suspect}'", suspect),
              file=sys.stderr)
        notes = [f"Did you mean {ux.yellow(repr(guess))}?"] if guess else []
        for note in notes:
            print(f"   {note}", file=sys.stderr)
        rest = " ".join(item for item in fast_argv[1:]
                        if not item.startswith("-") and item != suspect)
        print(f"   {ux.cyan('Try:')} nupm {guess or 'help all'} {rest}".strip(),
              file=sys.stderr)
        if guess and _interactive():
            try:
                sys.stderr.write(theme.prompt(
                    f"Run 'nupm {guess}' instead?", default=True))
                sys.stderr.flush()
                answer = sys.stdin.readline()
                accepted = answer.strip().lower() in ("", "y", "yes") if answer else False
            except (EOFError, KeyboardInterrupt):
                accepted = False
            if accepted:
                after = fast_argv[fast_argv.index(suspect) + 1:]
                return main([guess, *after])
        joke = _joke_for(suspect, guess)
        if joke:
            from . import troll

            print(troll.line(joke), file=sys.stderr)
        raise SystemExit(2)

    parser = build_parser(show_all=show_all)
    try:
        args = parser.parse_args(argv)
        # A few subcommands declare their own --registry; prefer it when given,
        # otherwise keep the global --registry value (argparse would shadow it).
        cmd_registry = getattr(args, "cmd_registry", "")
        if cmd_registry:
            args.registry = cmd_registry
        # Global --json is a convenience: subcommands with their own --json
        # should honour it too unless they explicitly opted out.
        if getattr(args, "global_json", False) and hasattr(args, "json") and not args.json:
            args.json = True
        # --advanced was stripped before parsing; surface it on args so
        # subcommands (e.g. `nupm --advanced help`) can see it.
        args.advanced = show_all
    except SystemExit as exc:
        # argparse calls sys.exit(2) on an invalid subcommand; suggest a
        # correction before giving up. Code 0 (--help/--version) must
        # propagate so callers/tests see the original behaviour.
        if exc.code == 2 and argv and not _PARSER_ERROR_HANDLED:
            suggestion = _suggest_command(argv[0], parser)
            if suggestion:
                print(
                    f"nupm: unknown command '{argv[0]}'. Did you mean '{suggestion}'?",
                    file=sys.stderr,
                )
                print(f"Try: nupm {suggestion} {' '.join(argv[1:])}", file=sys.stderr)
        if exc.code == 2 and _PARSER_ERROR_HANDLED:
            correction = _PARSER_CORRECTION
            if correction and _interactive():
                command, rest = correction
                try:
                    sys.stderr.write(theme.prompt(f"Run 'nupm {command}' instead?", default=True))
                    sys.stderr.flush()
                    line = sys.stdin.readline()
                    answer = line.strip().lower() if line else "n"
                except (EOFError, KeyboardInterrupt):
                    answer = "n"
                if answer in ("", "y", "yes"):
                    _PARSER_CORRECTION = None
                    return main([command, *rest])
            joke = _PARSER_JOKE
            if joke and not _json_requested(argv):
                from . import troll

                print(troll.line(joke), file=sys.stderr)
        raise
    with ux.session(args):
        try:
            from . import commands as _commands

            if isinstance(args.func, _LazyCommand):
                args.func = args.func.resolve()
            _commands._ensure_handler_globals(args.func)
            result = args.func(args)
            _record_quest_event(args, result)
            if ux.flag("explain"):
                from .guard import audit_path, verify_audit

                _ok, detail = verify_audit()
                ux.detail(f"audit: {detail} ({audit_path()})")
            return result
        except KeyboardInterrupt:
            print("\nnupm: interrupted", file=sys.stderr)
            return 130
        except Exception as e:
            from . import troll
            from .guard import redact

            _register_exception_codes()
            code = getattr(e, "code", "") or _error_code(e)
            if ux.flag("json"):
                _json_error(redact(str(e)), exit_code=1, code=code,
                            command=getattr(args, "command", "") or "")
                return 1
            ux.error(redact(str(e)), code=code)
            if not code:
                # Uncoded failure => likely a NUPM bug: give the user a
                # ready-to-paste report instead of a bare traceback hint.
                _print_bug_report(e, args)
            joke = troll.line()
            if joke:
                print(joke, file=sys.stderr)
            if ux.flag("verbose") or ux.flag("explain"):
                import traceback

                traceback.print_exc()
            ux.hint(_error_hint(e, getattr(args, "command", "")))
            return 1
        finally:
            _maybe_start_daemon(getattr(args, "command", ""))
