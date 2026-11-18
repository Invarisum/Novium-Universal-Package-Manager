"""The full Novium family CLI, exposed as ``nupm novium ...``.

NUPM already knows the whole stack through ``novium.workspace.json``. This
module exposes that knowledge as the family umbrella CLI::

    nupm novium list                    # every family member
    nupm novium runtime install         # == nupm novium i runtime
    nupm novium i runtime               # shorthand (action first)
    nupm novium b runtime               # build a member
    nupm novium t emulator              # test a member
    nupm novium lint runtime            # run a member's declared lint task

Both ``<member> <action>`` and ``<action> <member>`` orders are accepted; the
shorthand form is what makes ``i runtime`` a drop-in alias for
``runtime install``. Everything is executed in-process by delegating to
``nupm.cli.main`` so exit codes and error handling stay identical to NUPM.

The standalone ``novium`` executable is a focused build/run/test/lint runner
(:mod:`nupm.runner`); all other family actions live here.
"""
from __future__ import annotations

import argparse
import os
import sys
from collections.abc import Sequence
from pathlib import Path

from . import __version__ as _pkg_version
from .workspace import WorkspaceManager, WorkspaceMember

# Friendly names, kinds and aliases for the workspace members. Only the four
# runtime kinds understood by `nupm runtime` are used for --kind; everything
# else falls back to "runtime".
MEMBER_NAMES: dict[str, str] = {
    "language": "novium-lang",
    "runtime": "novium-runtime",
    "emulator": "novium-emulator",
    "aicompiler": "novium-compiler",
    "test-framework": "novium-stress",
    "upm": "novium-upm",
}

MEMBER_KINDS: dict[str, str] = {
    "language": "lang",
    "runtime": "runtime",
    "emulator": "emulator",
    "aicompiler": "compiler",
}

MEMBER_ALIASES: dict[str, str] = {
    "lang": "language",
    "language": "language",
    "rt": "runtime",
    "runtime": "runtime",
    "emu": "emulator",
    "emulator": "emulator",
    "ai": "aicompiler",
    "aicomp": "aicompiler",
    "compiler": "aicompiler",
    "aicompiler": "aicompiler",
    "novium-compiler": "aicompiler",
    "novium-ai-compiler": "aicompiler",
    "novium-runtime": "runtime",
    "novium-emulator": "emulator",
    "novium-lang": "language",
    "novium-language": "language",
    "novium-upm": "upm",
    "virt": "virt",
    "nve": "virt",
    "virtualization": "virt",
    "rag": "rag",
    "ingest": "ingester",
    "ingester": "ingester",
    "mind": "mind",
    "noviummind": "mind",
    "ghe": "lifestyle",
    "health": "lifestyle",
    "lifestyle": "lifestyle",
    "nupm": "upm",
    "upm": "upm",
    "pkg": "upm",
    "tf": "test-framework",
    "tests": "test-framework",
    "testframework": "test-framework",
    "test-framework": "test-framework",
    "eda": "eda",
}

ACTION_ALIASES: dict[str, str] = {
    "install": "install",
    "i": "install",
    "list": "list",
    "ls": "list",
    "use": "use",
    "switch": "use",
    "current": "current",
    "cur": "current",
    "which": "current",
    "remove": "remove",
    "rm": "remove",
    "uninstall": "remove",
    "build": "build",
    "b": "build",
    "run": "run",
    "r": "run",
    "test": "test",
    "t": "test",
    "stress": "stress",
    "st": "stress",
    "lint": "lint",
    "doctor": "doctor",
    "doc": "doctor",
    "manifest": "manifest",
    "m": "manifest",
    "audit": "audit",
    "outdated": "outdated",
    "out": "outdated",
    "ci": "ci",
    "check": "ci",
    "status": "status",
    "info": "status",
    "show": "status",
    "members": "members",
    "verify": "verify",
    "fix": "fix",
    "repair": "repair",
    "clean": "clean",
    "tree": "tree",
    "workspace": "workspace",
}

# Actions delegated to `nupm <action> --software <member>`.
SOFTWARE_ACTIONS: dict[str, str] = {
    "build": "b",
    "run": "r",
    "test": "t",
    "stress": "stress",
    "lint": "lint",
}

# Actions that operate on the member's directory (no --software/--path flag).
CWD_ACTIONS: frozenset[str] = frozenset(
    {"audit", "doctor", "outdated", "verify", "fix", "repair", "clean", "tree", "ci"}
)

RUNTIME_ACTIONS: frozenset[str] = frozenset({"install", "list", "use", "current", "remove"})

_EXAMPLES = """examples:
  nupm novium list                    list every family member
  nupm novium runtime                 show details for the runtime member
  nupm novium runtime install         install the runtime toolchain
  nupm novium i runtime               shorthand for `nupm novium runtime install`
  nupm novium i lang                  install the language toolchain
  nupm novium i emu                   install the emulator toolchain
  nupm novium use runtime             make the runtime toolchain active
  nupm novium runtime current         show the active toolchain
  nupm novium b runtime               build the runtime member
  nupm novium t emulator              test the emulator member
  nupm novium lint runtime            run the runtime member's lint task
  nupm novium doctor runtime          run `nupm doctor` in the runtime folder
  nupm novium --dry-run i runtime     print the delegated nupm command
"""


def _norm(value: str) -> str:
    return value.strip().lower().replace("_", "-").replace(" ", "-").replace("\\", "-")


def resolve_member(token: str, ws: WorkspaceManager):
    """Resolve a member alias, key, folder name, or path to a WorkspaceMember."""
    key = MEMBER_ALIASES.get(_norm(token), _norm(token))
    for member in ws.members.values():
        if key in (_norm(member.key), _norm(member.path.name)):
            return member
    candidate = Path(token)
    if not candidate.is_absolute():
        candidate = Path.cwd() / candidate
    try:
        candidate = candidate.resolve()
    except OSError:
        return None
    for member in ws.members.values():
        try:
            if member.path.resolve() == candidate:
                return member
        except OSError:
            continue
    return None


def _version_for(member, ws: WorkspaceManager) -> str:
    info = (ws.config.get("members") or {}).get(member.key) or {}
    version = info.get("version")
    if not version and member.manifest is not None:
        version = getattr(member.manifest, "version", "")
    return str(version or "0.0.0")


def _name_for(member) -> str:
    return MEMBER_NAMES.get(member.key, f"novium-{member.key}")


def _kind_for(member) -> str:
    return MEMBER_KINDS.get(member.key, "runtime")


def _split_extras(extras: Sequence[str]) -> tuple[list[str], list[str]]:
    """Split trailing tokens into (flags, positionals), keeping --kind's value."""
    flags: list[str] = []
    pos: list[str] = []
    i = 0
    while i < len(extras):
        token = extras[i]
        if token == "--kind":
            flags.append(token)
            if i + 1 < len(extras):
                flags.append(extras[i + 1])
                i += 2
            else:
                i += 1
            continue
        if token.startswith("-"):
            flags.append(token)
        else:
            pos.append(token)
        i += 1
    return flags, pos


def _runtime_argv(action: str, member, ws: WorkspaceManager,
                  extras: Sequence[str]) -> list[str]:
    flags, pos = _split_extras(extras)
    name = _name_for(member)
    version = _version_for(member, ws)
    kind = _kind_for(member)
    has_kind = "--kind" in flags

    if action == "install":
        if len(pos) == 1 and "@" in pos[0]:
            spec_name, _, spec_version = pos[0].partition("@")
            argv = ["runtime", "install", spec_name, spec_version, str(member.path)]
        elif len(pos) == 2:
            argv = ["runtime", "install", pos[0], pos[1], str(member.path)]
        elif pos:
            argv = ["runtime", "install", *pos[:3]]
        else:
            argv = ["runtime", "install", name, version, str(member.path)]
        if not has_kind:
            argv += ["--kind", kind]
        if "--no-active" in flags:
            flags.remove("--no-active")
        else:
            argv.append("--active")
        argv += flags
        return argv

    if action in ("use", "remove"):
        if not pos:
            pos = [name, version]
        elif len(pos) == 1 and "@" in pos[0]:
            spec_name, _, spec_version = pos[0].partition("@")
            pos = [spec_name, spec_version]
        elif len(pos) == 1:
            target = resolve_member(pos[0], ws)
            if target is not None:
                pos = [_name_for(target), _version_for(target, ws)]
                kind = _kind_for(target)
            else:
                pos = [pos[0], version]
        argv = ["runtime", action, *pos[:2]]
        if not has_kind:
            argv += ["--kind", kind]
        argv += flags
        return argv

    if action == "current":
        return ["runtime", "current", *flags]
    return ["runtime", "list", *flags]


def toolchain_install_spec(token: str, ws: WorkspaceManager | None = None):
    """Resolve a family alias to (name, version, source, kind).

    Shared by `novium i <member>` and `nupm i <member>` so both entry points
    install the same toolchain with the same name/version/kind.
    """
    ws = ws or WorkspaceManager()
    member = resolve_member(token, ws)
    if member is None:
        return None
    return (_name_for(member), _version_for(member, ws),
            str(member.path), _kind_for(member))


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


def _print_members(ws: WorkspaceManager) -> None:
    print(f"Novium family - {ws.root}")
    print(f"{'member':20} {'version':10} {'kind':10} path")
    for key, member in sorted(ws.members.items()):
        state = " " if member.path.is_dir() else "!"
        print(f"{state} {key[:20]:20} {_version_for(member, ws):10} "
              f"{_kind_for(member):10} {member.path}")
    print("\nUse `nupm novium <member> <action>` or the shorthand "
          "`nupm novium <action> <member>`.")
    print("Example: nupm novium i runtime")


def _print_member(member, ws: WorkspaceManager) -> None:
    info = (ws.config.get("members") or {}).get(member.key) or {}
    print(f"{member.key}  ({_name_for(member)})")
    print(f"  version   : {_version_for(member, ws)}")
    print(f"  runtime   : {_kind_for(member)}")
    print(f"  role      : {member.role or info.get('role', '')}")
    print(f"  path      : {member.path}")
    print(f"  manifest  : {'yes' if member.manifest else 'no'}")
    if member.provides:
        print(f"  provides  : {', '.join(str(p) for p in member.provides)}")
    print("\nActions:")
    print(f"  nupm novium i {member.key}       install as a toolchain")
    print(f"  novium b {member.key}            build")
    print(f"  novium t {member.key}            test")
    print(f"  novium lint {member.key}         lint")
    print(f"  nupm novium doctor {member.key}  diagnose")


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="novium",
        description="Novium family CLI - manage every member of the Novium software stack.",
        epilog=_EXAMPLES,
        formatter_class=argparse.RawDescriptionHelpFormatter,
    )
    parser.add_argument("--version", action="version", version=f"novium {_pkg_version}")
    parser.add_argument("--stack", default="", metavar="DIR",
                        help="Workspace root (default: discover novium.workspace.json)")
    parser.add_argument("--dry-run", action="store_true",
                        help="Print the delegated nupm command without running it")
    parser.add_argument("args", nargs=argparse.REMAINDER,
                        help="<member> <action> | <action> <member>")
    return parser


def main(argv: Sequence[str] | None = None) -> int:
    parser = build_parser()
    ns = parser.parse_args(list(argv) if argv is not None else None)
    tokens = [str(t) for t in (ns.args or [])]

    if tokens and tokens[0] in ("-h", "--help"):
        parser.print_help()
        return 0

    ws = WorkspaceManager(ns.stack or None)
    dry_run = bool(ns.dry_run)
    if "--dry-run" in tokens:
        dry_run = True
        tokens.remove("--dry-run")

    if not tokens:
        _print_members(ws)
        return 0

    # Machine-wide commands do not target a family member: forward them to the
    # main CLI directly so both `nupm software` and `nupm novium software` work.
    if tokens[0] in ("software", "toolchain"):
        global_argv = [tokens[0], *tokens[1:]]
        if dry_run:
            print(f"novium: dry-run -> nupm {' '.join(global_argv)} (cwd={ws.root})")
            return 0
        return _dispatch(global_argv, cwd=ws.root)

    first = tokens[0]
    member = None
    if first in ACTION_ALIASES:
        action = ACTION_ALIASES[first]
        rest = tokens[1:]
        if rest and resolve_member(rest[0], ws) is not None:
            member = resolve_member(rest[0], ws)
            extras = rest[1:]
        else:
            extras = rest
    else:
        member = resolve_member(first, ws)
        if member is None and first in ("runtime", "rt"):
            # `runtime` is also the version-manager namespace, even when the
            # stack has no member by that name.
            member = WorkspaceMember(key="runtime", path=Path.cwd(),
                                     role="Novium runtime version manager")
        if member is None:
            print(f"novium: unknown member or action '{first}'", file=sys.stderr)
            print("Run `novium list` to see family members.", file=sys.stderr)
            return 2
        rest = tokens[1:]
        action = ACTION_ALIASES.get(rest[0], rest[0]) if rest else "status"
        extras = rest[1:]

    if action == "workspace":
        argv_out = ["workspace", *extras]
        if dry_run:
            print(f"novium: dry-run -> nupm {' '.join(argv_out)} (cwd={ws.root})")
            return 0
        return _dispatch(argv_out, cwd=ws.root)

    if action == "members" or (action == "list" and member is None):
        _print_members(ws)
        return 0

    if member is None:
        print(f"novium: '{action}' needs a family member, e.g. `novium i runtime`",
              file=sys.stderr)
        print("Run `novium list` to see family members.", file=sys.stderr)
        return 2

    if action == "status":
        _print_member(member, ws)
        return 0

    if action in RUNTIME_ACTIONS:
        argv_out = _runtime_argv(action, member, ws, extras)
    elif action in SOFTWARE_ACTIONS:
        argv_out = [SOFTWARE_ACTIONS[action], "--software", member.key, *extras]
    elif action == "manifest":
        argv_out = ["manifest", "--path", str(member.path), *extras]
    elif action in CWD_ACTIONS:
        argv_out = [action, *extras]
    else:
        print(f"novium: unknown action '{action}' for '{member.key}'", file=sys.stderr)
        print("Run `novium --help` for supported actions.", file=sys.stderr)
        return 2

    if dry_run:
        cwd = member.path if action in CWD_ACTIONS else Path.cwd()
        print(f"novium: dry-run -> nupm {' '.join(argv_out)} (cwd={cwd})")
        return 0

    cwd = member.path if action in CWD_ACTIONS else None
    print(f"novium: {member.key} -> nupm {' '.join(argv_out)}", flush=True)
    return _dispatch(argv_out, cwd=cwd)


__all__ = ["ACTION_ALIASES", "MEMBER_ALIASES", "build_parser", "main",
           "resolve_member", "toolchain_install_spec"]
