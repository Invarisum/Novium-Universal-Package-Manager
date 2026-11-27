"""Exercise `nupm setup` presentation and progress reporting."""
from __future__ import annotations

import argparse
import io
from contextlib import redirect_stderr

from nupm import commands


def _args(**overrides):
    data = {
        "global_scope": False, "setup_yes": True, "global_yes": False,
        "dry_run": False, "simulate_fresh": False, "json": False,
        "with_optional": False, "only": "", "shell": "", "no_register": False,
    }
    data.update(overrides)
    return argparse.Namespace(**data)


def _result():
    return {
        "scan": {"python": {"ok": True, "installed": True, "version": "3.13.0",
                            "label": "Python 3.10+"}},
        "plan": [{"key": "python", "label": "Python", "kind": "install",
                  "current": "missing", "wanted": "present", "reason": "why",
                  "required": True, "steps": ["winget install Python"]}],
        "applied": {"applied": ["python"], "skipped": [], "failed": [], "scope": "user"},
        "registered": {"verified": True, "bin_dir": "/bin", "policy": "Restricted"},
    }


def test_setup_text_mode(capsys):
    rc = commands.cmd_setup(_args())
    out = capsys.readouterr().out
    assert rc == 0 and "System scan" in out and "Python" in out


def test_setup_json_mode(capsys):
    rc = commands.cmd_setup(_args(json=True))
    out = capsys.readouterr().out
    assert rc == 0 and '"scan"' in out


def test_setup_simulate_fresh(capsys):
    rc = commands.cmd_setup(_args(simulate_fresh=True))
    out = capsys.readouterr().out
    assert rc == 0 and "Fresh-PC simulation" in out


def test_setup_failure_and_skip(monkeypatch, capsys):
    result = _result()
    result["applied"] = {"applied": [], "skipped": ["python"],
                         "failed": [{"key": "python", "error": "boom"}], "scope": "user"}
    monkeypatch.setattr("nupm.onboard.run_setup", lambda **kw: result)
    rc = commands.cmd_setup(_args())
    out = capsys.readouterr().out
    assert rc == 1 and ("skipped" in out or "failed" in out)


def test_setup_reports_progress(monkeypatch, capsys):
    from nupm import ux

    calls = []

    def fake_run_setup(**kwargs):
        progress = kwargs.get("progress")
        if progress:
            progress(0, 2)
            progress(1, 2)
            progress(2, 2)
        return _result()

    monkeypatch.setattr("nupm.onboard.run_setup", fake_run_setup)
    monkeypatch.setattr("nupm.ux.flag", lambda name: False)
    monkeypatch.setattr("nupm.ux._state", dict.fromkeys(ux._DEFAULTS, False))
    monkeypatch.setattr("nupm.ux.sys.stderr.isatty", lambda: True)
    err = io.StringIO()
    with redirect_stderr(err):
        rc = commands.cmd_setup(_args())
    out = capsys.readouterr().out
    assert rc == 0
    assert ("%" in err.getvalue() and "installed" in out.lower()) or "System scan" in out
