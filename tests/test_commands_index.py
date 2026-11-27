"""The pre-parse typo fast path must stay in sync with the real parser."""
from __future__ import annotations

import argparse

from nupm import cli
from nupm.commands_index import COMMANDS


def test_index_matches_parser_choices():
    parser = cli.build_parser()
    for action in parser._actions:
        if isinstance(action, argparse._SubParsersAction):
            assert set(action.choices) == COMMANDS
            return
    raise AssertionError("no subparsers found")


def test_typo_does_not_import_command_modules(monkeypatch):
    import sys

    monkeypatch.delitem(sys.modules, "nupm.commands", raising=False)
    import io
    from contextlib import redirect_stderr

    err = io.StringIO()
    with redirect_stderr(err):
        try:
            cli.main(["instl"])
        except SystemExit as exc:
            assert exc.code == 2
    assert "unknown command 'instl'" in err.getvalue()
    assert "Did you mean 'install'?" in err.getvalue()
