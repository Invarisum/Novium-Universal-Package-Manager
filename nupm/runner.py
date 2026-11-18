"""The ``novium`` CLI: a focused build / run / test / lint front-end.

Where ``nupm`` is the full package manager, the standalone ``novium`` command
is the day-to-day runner/builder for the Novium stack. It deliberately exposes
only the four actions of the dev loop, each targeting either the current
project or any workspace member::

    novium build                  # build the current project
    novium b runtime              # build a workspace member
    novium run -- --flag          # run the current project with arguments
    novium t emulator             # test the emulator member
    novium lint runtime           # run the runtime member's lint task

The broader *family umbrella* CLI (``list``, ``runtime install``, ``i``,
``use``, ...) is still available as a subcommand of nupm::

    nupm novium list
    nupm novium i runtime

Both entry points share :mod:`nupm.family`'s member resolution and delegate to
``nupm.cli`` so exit codes and error handling stay identical to NUPM.
"""
from __future__ import annotations

import argparse
import os
import sys
from collections.abc import Sequence
from pathlib import Path

from . import __version__ as _pkg_version
from .family import resolve_member
from .workspace import WorkspaceManager

# The standalone `novium` command is intentionally limited to the dev loop.
# Family-management actions live under `nupm novium ...` (see nupm.family).
RUNNER_ACTIONS: dict[str, str] = {
    "build": "build",
    "b": "build",
    "run": "run",
    "r": "run",
    "test": "test",
    "t": "test",
    "lint": "lint",
}

#: Machine-wide commands that do not target a workspace member.
GLOBAL_ACTIONS: frozenset[str] = frozenset({"software", "toolchain"})

_NUPM_ACTION: dict[str, str] = {
    "build": "b",
    "run": "r",
    "test": "t",
    "lint": "lint",
}

_EXAMPLES = """examples:
  novium build                        build the current project
  novium b runtime                    build the runtime member
  novium run runtime -- --flag        run a member with arguments
  novium t emulator                   test the emulator member
  novium lint runtime                 run the runtime member's lint task
  novium --dry-run b runtime          print the delegated nupm command

The full family CLI (list, install, runtime, use, ...) is available as
`nupm novium ...`.
"""


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="novium",
        description="Novium runner & builder - build, run, test and lint the current "
                    "project or a stack member.",
        epilog=_EXAMPLES,
        formatter_class=argparse.RawDescriptionHelpFormatter,
    )
    parser.add_argument("--version", action="version", version=f"novium {_pkg_version}")
    parser.add_argument(
        "--stack", default="", metavar="DIR",
        help="Workspace root (default: discover novium.workspace.json)",
    )
    parser.add_argument(
        "--dry-run", action="store_true",
        help="Print the delegated nupm command without running it",
    )
    parser.add_argument(
        "args", nargs=argparse.REMAINDER,
        help="<action> [member] [extra args...]",
    )
    return parser


def _dispatch(argv: list[str], cwd: Path | None = None) -> int:
    """Run a NUPM command in-process, optionally from another directory."""
    from .cli import main as nupm_main

    previous = Path.cwd()
    if cwd is not None:
        os.chdir(str(cwd))
    try:
        return int(nupm_main(argv))
    except SystemExit as exc:
        return int(exc.code or 0)
    finally:
        os.chdir(str(previous))


def main(argv: Sequence[str] | None = None) -> int:
    parser = build_parser()
    ns = parser.parse_args(list(argv) if argv is not None else None)
    tokens = [str(t) for t in (ns.args or [])]

    if not tokens or tokens[0] in ("-h", "--help"):
        parser.print_help()
        return 0

    # Global flags may also appear after the action, as in the family CLI.
    dry_run = bool(ns.dry_run)
    if "--dry-run" in tokens:
        dry_run = True
        tokens.remove("--dry-run")

    if tokens[0] in GLOBAL_ACTIONS:
        argv_out = [tokens[0], *tokens[1:]]
        if dry_run:
            print(f"novium: dry-run -> nupm {' '.join(argv_out)}")
            return 0
        return _dispatch(argv_out)

    ws = WorkspaceManager(ns.stack or None)

    first = tokens[0]
    if first in RUNNER_ACTIONS:
        action = RUNNER_ACTIONS[first]
        rest = tokens[1:]
        member = resolve_member(rest[0], ws) if rest else None
        if member is not None:
            rest = rest[1:]
    else:
        member = resolve_member(first, ws)
        if member is None:
            print(f"novium: unknown action or member '{first}'", file=sys.stderr)
            print("Run `novium --help` for supported actions.", file=sys.stderr)
            return 2
        if len(tokens) < 2 or tokens[1] not in RUNNER_ACTIONS:
            print(f"novium: '{member.key}' needs a build/run/test/lint action",
                  file=sys.stderr)
            return 2
        action = RUNNER_ACTIONS[tokens[1]]
        rest = tokens[2:]

    argv_out = [_NUPM_ACTION[action], *rest]
    cwd = member.path if member is not None else None

    if dry_run:
        print(f"novium: dry-run -> nupm {' '.join(argv_out)} (cwd={cwd or Path.cwd()})")
        return 0

    label = member.key if member is not None else "current project"
    print(f"novium: {label} -> nupm {' '.join(argv_out)}", flush=True)
    return _dispatch(argv_out, cwd=cwd)


__all__ = ["RUNNER_ACTIONS", "build_parser", "main"]
