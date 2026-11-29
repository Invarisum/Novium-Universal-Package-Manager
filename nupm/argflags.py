"""Lightweight argparse helpers shared by the CLI and command handlers.

These used to live in :mod:`nupm.commands`, which meant building the parser
imported every command handler (and the whole install engine) even for
``nupm --help``.  Keeping them in a dependency-free leaf module lets the parser
be built in a few milliseconds; the heavy modules are imported only when a
command actually runs.
"""
from __future__ import annotations

import argparse


def _add_signature_flags(p: argparse.ArgumentParser) -> None:
    p.add_argument("--require-signature", action="store_true",
                   help="Refuse to install from an unsigned/untrusted registry")
    p.add_argument("--publisher-key", default="", metavar="B64",
                   help="Pin an out-of-band Ed25519 publisher public key (base64)")


def _add_common_install_flags(p: argparse.ArgumentParser) -> None:
    p.add_argument("--dry-run", action="store_true",
                   help="Resolve and print the plan without installing")
    p.add_argument("--json", action="store_true",
                   help="Emit machine-readable JSON (with --dry-run)")
    p.add_argument("--offline", action="store_true",
                   help="Never touch the network; install only from the local cache")
    p.add_argument("--yes", "-y", action="store_true",
                   help="Automatically install a suggested correction without prompting")
    p.add_argument("--interactive", "-I", action="store_true",
                   help="Prompt before installing each package / version choice")
    p.add_argument("--missing-only", action="store_true",
                   help="Skip packages already in the local cache; only fetch what's missing")
    p.add_argument("--to", default="", metavar="PATH",
                   help="Install packages into this directory instead of the default project store")
    p.add_argument("--from-file", default="", metavar="FILE",
                   help="Install multiple package specs, one per line, from this file")
    p.add_argument("--reinstall", action="store_true",
                   help="Force re-download and re-install, bypassing the cache")
    p.add_argument("--target", default="", metavar="NAME",
                   help="Build target (e.g. novium_n1); selects target-specific artifacts")
    _add_signature_flags(p)


def _add_frozen_flag(p: argparse.ArgumentParser) -> None:
    p.add_argument("--frozen", action="store_true",
                   help="Install verbatim from the lockfile; no re-resolution, "
                        "fail on drift or a cache miss")


__all__ = ["_add_common_install_flags", "_add_frozen_flag", "_add_signature_flags"]
