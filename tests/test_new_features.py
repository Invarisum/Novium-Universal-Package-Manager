"""Tests for workspace-wide install and live registered-source sync."""
from __future__ import annotations

import argparse
import json
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from nupm import commands
from nupm.cli import build_parser


class TestWorkspaceInstall(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp(prefix="nupm-ws-install-")
        self.members = {}
        for key in ("alpha", "beta"):
            d = Path(self.tmp) / key
            d.mkdir()
            (d / "novium.json").write_text(
                json.dumps({"name": key, "version": "1.0.0"}), encoding="utf-8")
            self.members[key] = d
        (Path(self.tmp) / "novium.workspace.json").write_text(
            json.dumps({"workspace": "t", "members": {
                k: {"path": k, "version": "1.0.0"} for k in self.members
            }}), encoding="utf-8")

    def tearDown(self):
        import shutil
        shutil.rmtree(self.tmp, ignore_errors=True)

    def _args(self, **kw):
        defaults = {"action": "install", "path": self.tmp, "member": None,
                    "members": "", "profile": "release", "frozen": False,
                    "offline": False, "format": "dot"}
        defaults.update(kw)
        return argparse.Namespace(**defaults)

    def test_install_all_members(self):
        with mock.patch("nupm.install.execute_install", return_value=0) as run:
            rc = commands.cmd_workspace(self._args())
        self.assertEqual(rc, 0)
        self.assertEqual(run.call_count, 2)
        for call in run.call_args_list:
            self.assertIn(call.args[0], [p.resolve() for p in self.members.values()])

    def test_install_selected_member_with_flags(self):
        with mock.patch("nupm.install.execute_install", return_value=0) as run:
            rc = commands.cmd_workspace(self._args(member="alpha", frozen=True,
                                                   offline=True))
        self.assertEqual(rc, 0)
        run.assert_called_once()
        self.assertEqual(run.call_args.args[0], self.members["alpha"].resolve())
        self.assertTrue(run.call_args.kwargs["frozen"])
        self.assertTrue(run.call_args.kwargs["offline"])

    def test_unknown_member_fails(self):
        with mock.patch("nupm.install.execute_install") as run:
            rc = commands.cmd_workspace(self._args(member="nope"))
        self.assertEqual(rc, 1)
        run.assert_not_called()


class TestRegisterWatch(unittest.TestCase):
    def test_watch_syncs_then_stops_on_interrupt(self):
        args = argparse.Namespace(action="watch", interval=1, json=False)
        with mock.patch("nupm.commands.sync_sources", return_value=0) as sync, \
             mock.patch("nupm.commands.time.sleep", side_effect=KeyboardInterrupt):
            rc = commands.cmd_register(args)
        self.assertEqual(rc, 0)
        sync.assert_called_once_with(json_out=False)


class TestParserExposesNewActions(unittest.TestCase):
    def test_register_watch(self):
        args = build_parser().parse_args(["register", "watch", "--interval", "2"])
        self.assertEqual(args.action, "watch")
        self.assertEqual(args.interval, 2)

    def test_workspace_install(self):
        args = build_parser().parse_args(
            ["workspace", "install", "--members", "runtime,emulator", "--frozen"])
        self.assertEqual(args.action, "install")
        self.assertEqual(args.members, "runtime,emulator")
        self.assertTrue(args.frozen)


if __name__ == "__main__":
    unittest.main()
