"""`nupm daemon` command handlers."""
from __future__ import annotations

import argparse
from unittest import mock

from nupm import commands


def _args(action="status"):
    return argparse.Namespace(action=action)


def test_daemon_status(capsys):
    with mock.patch("nupm.daemon.status", return_value={"running": True, "port": 1, "token": "x"}):
        assert commands.cmd_daemon(_args()) == 0
    assert "running" in capsys.readouterr().out


def test_daemon_status_stopped(capsys):
    with mock.patch("nupm.daemon.status", return_value={"running": False}):
        assert commands.cmd_daemon(_args()) == 0
    assert "stopped" in capsys.readouterr().out


def test_daemon_stop(capsys):
    with mock.patch("nupm.daemon.stop", return_value=True):
        assert commands.cmd_daemon(_args("stop")) == 0
    with mock.patch("nupm.daemon.stop", return_value=False):
        assert commands.cmd_daemon(_args("stop")) == 1


def test_daemon_start_when_running(capsys):
    with mock.patch("nupm.daemon.status", return_value={"running": True}):
        assert commands.cmd_daemon(_args("start")) == 0
    assert "already running" in capsys.readouterr().out


def test_daemon_start_spawns_server(monkeypatch, capsys):
    statuses = [{"running": False}, {"running": True, "port": 1, "token": "x"}]
    monkeypatch.setattr("nupm.daemon.status", lambda: statuses.pop(0))
    monkeypatch.setattr("nupm.commands.time.sleep", lambda _n: None)
    with mock.patch("nupm.commands.subprocess.Popen") as popen:
        assert commands.cmd_daemon(_args("start")) == 0
    assert popen.called
    assert "started" in capsys.readouterr().out


def test_daemon_start_failure(monkeypatch, capsys):
    monkeypatch.setattr("nupm.daemon.status", lambda: {"running": False})
    monkeypatch.setattr("nupm.commands.time.sleep", lambda _n: None)
    with mock.patch("nupm.commands.subprocess.Popen"):
        assert commands.cmd_daemon(_args("start")) == 1


def test_daemon_unknown(capsys):
    assert commands.cmd_daemon(_args("bogus")) == 2
