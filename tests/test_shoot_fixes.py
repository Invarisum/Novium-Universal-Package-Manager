"""Filming-day fixes: `nupm new` usage guard + cwd-relative `log`/`restore`."""
from __future__ import annotations

import argparse

from nupm import commands, filelog


def test_new_without_project_name_is_clean_usage_error(capsys):
    rc = commands.cmd_new(argparse.Namespace(
        template="fresh", name=None, path=".", force=False, json=False,
        dry_run=False))
    assert rc == 2
    err = capsys.readouterr().err
    assert "project name is required" in err
    assert "nupm new lang" in err


def test_log_and_restore_accept_cwd_relative_path(tmp_path, monkeypatch, capsys):
    monkeypatch.setenv("NOVIUM_HOME", str(tmp_path / "home"))
    project = tmp_path / "proj"
    project.mkdir()
    monkeypatch.chdir(project)
    target = project / "novium.json"
    target.write_text('{"v": 1}', encoding="utf-8")
    assert filelog.snapshot(target.resolve(), command="test") is not None
    target.write_text('{"v": 2}', encoding="utf-8")

    rc = commands.cmd_log(argparse.Namespace(path="novium.json", json=False,
                                             limit=0))
    assert rc == 0
    assert "History for novium.json" in capsys.readouterr().out

    rc = commands.cmd_restore(argparse.Namespace(file="novium.json", to=0,
                                                 json=False))
    assert rc == 0
    assert "Restored" in capsys.readouterr().out
    assert target.read_text(encoding="utf-8") == '{"v": 1}'
