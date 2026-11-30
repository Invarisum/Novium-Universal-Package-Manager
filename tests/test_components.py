"""Component-style dev-tools installs with rustup-like progress."""
from __future__ import annotations

import argparse
import contextlib
import io
from unittest import mock

from nupm import cli, components
from nupm.commands import cmd_devtools
from nupm.commands_index import COMMANDS


def test_progress_human():
    assert components.progress_human(1024) == "1.00 KiB"
    assert components.progress_human(23.25 * 1024 * 1024) == "23.25 MiB"
    assert components.progress_human(7) == "7 B"


def test_rust_and_llama_components(monkeypatch):
    monkeypatch.setattr(components, "_llama_release",
                        lambda: ("https://example.test/llama.zip", "b9999"))
    items = components.components_for_devtools()
    names = [item.name for item in items]
    assert names[0] == "llama.cpp"
    assert set(components.RUST_COMPONENTS) <= set(names)
    assert all(item.url.startswith("https://") for item in items)


def test_parser_and_index_include_devtools():
    parser = cli.build_parser()
    subparsers = [a for a in parser._actions
                  if isinstance(a, argparse._SubParsersAction)]
    choices = set(subparsers[0].choices)
    assert {"dev-tools", "dev", "llama"} <= choices
    assert {"dev-tools", "dev", "llama"} <= COMMANDS


def test_cmd_devtools_uses_component_installer():
    args = argparse.Namespace(yes=True, jobs=2)
    with mock.patch.object(components, "components_for_devtools",
                           return_value=[components.Component("cargo", "https://x")]), \
         mock.patch.object(components, "install_components", return_value=0) as install, \
         contextlib.redirect_stdout(io.StringIO()) as out:
        assert cmd_devtools(args) == 0
    text = out.getvalue()
    assert "info: profile set to default" in text
    assert "info: verifying registry and filling internal mirrors" in text
    assert install.call_args.kwargs["jobs"] == 2
