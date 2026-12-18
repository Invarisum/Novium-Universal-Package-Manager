"""UX pack: `nupm code`, `nupm status`, `lock explain`, tree/why/verify --json,
`install --via winget` (+`--thru`), and the crash-reporter block."""
from __future__ import annotations

import json
import sys
from unittest import mock

from nupm import commands, errors
from nupm.cli import build_parser


def _run(argv: list[str]) -> tuple[int, str]:
    """Run a command; returns (rc, combined stdout+stderr)."""
    args = build_parser().parse_args(argv)
    commands._ensure_handler_globals(args.func)
    import contextlib
    import io

    buf = io.StringIO()
    err = io.StringIO()
    with contextlib.redirect_stdout(buf), contextlib.redirect_stderr(err):
        rc = args.func(args)
    return rc, buf.getvalue() + err.getvalue()


def _parse_json(text: str):
    """Parse the trailing pretty-printed JSON document from mixed output."""
    try:
        return json.loads(text)
    except json.JSONDecodeError:
        idx = text.find("\n{")
        return json.loads(text[idx + 1:])


def _project(tmp_path, deps=None, lock=True):
    (tmp_path / "novium.json").write_text(json.dumps(
        {"name": "app", "version": "1.0.0", "edition": "2024", "kind": "lang",
         "dependencies": deps or {}}), encoding="utf-8")
    if lock:
        (tmp_path / "novium.lock.json").write_text(json.dumps({
            "lockfileVersion": 2, "contentHash": "0" * 64,
            "packages": {
                "lang:math": {"name": "math", "version": "1.0.0",
                              "kind": "lang", "checksum": "x",
                              "dependencies": {}},
                "lang:app-helpers": {"name": "app-helpers",
                                     "version": "0.2.0", "kind": "lang",
                                     "checksum": "y",
                                     "dependencies": {"math": "*"}},
            },
        }), encoding="utf-8")


# ------------------------------------------------------------------ code -- #

def test_code_lookup_known(capsys):
    rc, out = _run(["code", "2-04"])
    assert rc == 0
    assert "code 2-04: checksum mismatch" in out
    assert "inspection: downloaded artifact hash does not match" in out
    assert "docs/error_codes.md#2-04" in out


def test_code_lookup_json(capsys):
    rc, out = _run(["code", "3-04", "--json"])
    assert rc == 0
    payload = _parse_json(out)
    assert payload["code"] == "3-04"
    assert payload["category"] == 3
    assert payload["title"] == "timeout"


def test_code_list_and_default(capsys):
    rc, out = _run(["code", "--list"])
    assert rc == 0
    assert "NUPM error codes" in out and "2-04" in out
    rc, out = _run(["code"])
    assert rc == 0
    assert "NUPM error codes" in out


def test_code_list_json(capsys):
    rc, out = _run(["code", "--list", "--json"])
    assert rc == 0
    payload = _parse_json(out)
    assert isinstance(payload, list) and len(payload) == len(errors.ERRORS)


def test_code_unknown_is_coded_error(capsys):
    rc, out = _run(["code", "9-99"])
    assert rc == 1
    assert "unknown error code: 9-99" in out
    assert "code 9-99" in out  # fallback block


# ---------------------------------------------------------------- status -- #

def test_status_text_and_json(tmp_path, monkeypatch):
    monkeypatch.setenv("NOVIUM_DAEMON_FILE",
                       str(tmp_path / "daemon.txt"))
    monkeypatch.chdir(tmp_path)
    _project(tmp_path)
    rc, out = _run(["status", "--path", str(tmp_path)])
    assert rc == 0
    assert "Project: app" in out
    assert "lockfile:" in out
    assert "sync:       up to date" in out
    assert "DRIFT" not in out
    rc, out = _run(["status", "--path", str(tmp_path), "--json"])
    assert rc == 0
    payload = _parse_json(out)
    assert payload["manifest"]["name"] == "app"
    assert payload["lockfile"]["packages"] == 2
    assert payload["sync"]["ok"] is True


def test_status_reports_drift_with_code_1_05(tmp_path, monkeypatch):
    import os
    import time

    monkeypatch.chdir(tmp_path)
    _project(tmp_path)
    # Changing the manifest after the lockfile makes the project stale.
    (tmp_path / "novium.json").write_text(json.dumps({
        "name": "app", "version": "1.0.1", "edition": "2024",
        "kind": "lang", "dependencies": {"math": "*"},
    }), encoding="utf-8")
    future = time.time() + 5
    os.utime(tmp_path / "novium.json", (future, future))
    rc, out = _run(["status", "--path", str(tmp_path)])
    assert rc == 0
    assert "DRIFT (novium.json newer than lockfile)  [code 1-05]" in out
    assert "sync:       up to date" not in out
    rc, out = _run(["status", "--path", str(tmp_path), "--json"])
    assert rc == 0
    payload = _parse_json(out)
    assert payload["sync"]["ok"] is False
    assert payload["sync"]["reason"] == "novium.json newer than lockfile"


def test_status_reports_invalid_manifest(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    (tmp_path / "novium.json").write_text("{broken", encoding="utf-8")
    rc, out = _run(["status", "--path", str(tmp_path)])
    assert rc == 0
    assert "INVALID" in out and "1-02" in out


def test_status_reports_running_daemon(tmp_path, monkeypatch):
    from nupm import daemon

    monkeypatch.chdir(tmp_path)
    _project(tmp_path)
    with mock.patch.object(daemon, "status",
                           return_value={"running": True, "port": 8123}):
        rc, out = _run(["status", "--path", str(tmp_path)])
    assert rc == 0
    assert "running on port 8123" in out


# ----------------------------------------------------------- lock explain -- #

def test_lock_explain_text_and_json(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    _project(tmp_path, deps={"math": "^1.0"})
    rc, out = _run(["lock", "explain", "--path", str(tmp_path)])
    assert rc == 0
    assert "direct dependency" in out
    assert "pulled by app-helpers" in out
    assert "contentHash" in out
    rc, out = _run(["lock", "explain", "--path", str(tmp_path), "--json"])
    assert rc == 0
    payload = _parse_json(out)
    rows = {r["name"]: r for r in payload["packages"]}
    assert rows["math"]["direct"] is True
    assert rows["math"]["pulled_by"] == ["app-helpers"]
    assert rows["app-helpers"]["direct"] is False


def test_lock_explain_without_manifest(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    _project(tmp_path)
    (tmp_path / "novium.json").unlink()
    rc, out = _run(["lock", "explain", "--path", str(tmp_path)])
    assert rc == 0
    assert "transitive" in out or "direct dependency" in out


# ---------------------------------------------------- tree/why/verify json -- #

def test_tree_json(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    _project(tmp_path, deps={"math": "^1.0"})
    rc, out = _run(["tree", "--json"])
    assert rc == 0
    payload = _parse_json(out)
    names = {r["name"]: r for r in payload["packages"]}
    assert names["math"]["direct"] is True
    assert names["math"]["dependencies"] == []
    assert names["app-helpers"]["dependencies"] == ["math"]


def test_why_json_direct_and_transitive(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    _project(tmp_path, deps={"math": "^1.0"})
    rc, out = _run(["why", "math", "--json"])
    assert rc == 0
    payload = _parse_json(out)
    assert payload["present"] is True
    kinds = [r["type"] for r in payload["reasons"]]
    assert "direct" in kinds and "dependency" in kinds
    direct = next(r for r in payload["reasons"] if r["type"] == "direct")
    assert direct["requirement"] == "^1.0"


def test_why_json_absent(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    _project(tmp_path)
    rc, out = _run(["why", "ghost", "--json"])
    assert rc == 1
    payload = _parse_json(out)
    assert payload["present"] is False


def _materialize_stores(tmp_path) -> None:
    """Create store folders whose metadata matches the test lockfile."""
    from nupm.cache import local_store_dir

    for name, version, checksum in (("math", "1.0.0", "x"),
                                    ("app-helpers", "0.2.0", "y")):
        folder = local_store_dir(tmp_path, "lang", name, version)
        folder.mkdir(parents=True, exist_ok=True)
        (folder / ".novium-package.json").write_text(
            json.dumps({"name": name, "version": version,
                        "checksum": checksum}), encoding="utf-8")


def test_verify_json_ok_and_missing(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    _project(tmp_path)
    _materialize_stores(tmp_path)
    rc, out = _run(["verify", "--json"])
    assert rc == 0
    payload = _parse_json(out)
    assert payload["ok"] is True and payload["issues"] == 0
    # Removing a store folder counts as an issue.
    import shutil as _shutil

    from nupm.cache import local_store_dir

    _shutil.rmtree(local_store_dir(tmp_path, "lang", "math", "1.0.0"))
    rc, out = _run(["verify", "--json"])
    payload = _parse_json(out)
    assert rc == 1
    assert payload["ok"] is False
    assert any(p["kind"] == "missing" for p in payload["problems"])


def test_verify_text_summary(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    _project(tmp_path)
    _materialize_stores(tmp_path)
    rc, out = _run(["verify"])
    assert rc == 0
    assert "All installed packages verified and match lockfile." in out


# ------------------------------------------------- install --via winget -- #

def _install_args(package):
    return argparse_namespace(package)


def argparse_namespace(package):
    import argparse as _ap

    return _ap.Namespace(
        package=package, registry="", dev=False, usual=False, no_dev=False,
        no_usual=False, pin=False, platform="", from_file="", from_page="",
        from_url="", list=False, pick=0, name="", flag_version="",
        version="", archive="", exe="", sha256="", install_global=False,
        estimate=False, via="winget", insecure=False, background=False,
        json=False, dry_run=False, offline=False, yes=False,
        interactive=False, missing_only=False, to="", target="",
        reinstall=False, no_source=False, jobs=8, frozen=False,
        require_signature=False, publisher_key="", editable=False,
    )


def test_install_via_winget_success(monkeypatch, capsys):
    monkeypatch.setattr(sys, "platform", "win32")
    with mock.patch.object(commands, "_install_external_tool",
                           return_value=None), \
            mock.patch("nupm.family.toolchain_install_spec",
                       return_value=None), \
            mock.patch.object(commands, "cmd_add", return_value=4), \
            mock.patch.object(commands, "_install_via_winget_cli",
                               return_value=0) as winget:
        rc = commands.cmd_install(_install_args("Git.Git"))
    assert rc == 0
    winget.assert_called_once()
    assert winget.call_args.args[0] == "Git.Git"


def test_install_via_winget_requires_windows(monkeypatch, capsys):
    monkeypatch.setattr(sys, "platform", "linux")
    rc = commands.cmd_install(_install_args("Git.Git"))
    assert rc == 1
    assert "code 5-06" in capsys.readouterr().err


def test_install_via_winget_needs_id(monkeypatch):
    monkeypatch.setattr(sys, "platform", "win32")
    rc = commands.cmd_install(_install_args(""))
    assert rc == 2


def test_install_via_winget_missing_cli(monkeypatch, capsys):
    monkeypatch.setattr(sys, "platform", "win32")
    with mock.patch.object(commands, "_install_via_winget_cli",
                           return_value=None):
        rc = commands.cmd_install(_install_args("Git.Git"))
    assert rc == 1
    assert "code 2-11" in capsys.readouterr().err


def test_thru_alias_parses():
    args = build_parser().parse_args(["i", "--thru", "winget", "Git.Git"])
    assert args.via == "winget"
    args = build_parser().parse_args(["install", "--via", "winget", "x"])
    assert args.via == "winget"


# ------------------------------------------------------- crash reporter -- #

def test_unmapped_exception_prints_bug_report(tmp_path, monkeypatch, capsys):
    from nupm import cli

    monkeypatch.setenv("NOVIUM_NO_AUTODAEMON", "1")
    with mock.patch.object(commands, "cmd_list",
                           side_effect=RuntimeError("mystery failure")):
        rc = cli.main(["list"])
    err = capsys.readouterr().err
    assert rc == 1
    assert "looks like a NUPM bug" in err
    assert "error:    mystery failure" in err
    assert "github.com/Invarisum" in err


def test_mapped_exception_skips_bug_report(tmp_path, monkeypatch, capsys):
    from nupm import cli, commands
    from nupm.manifest import ManifestError

    monkeypatch.setenv("NOVIUM_NO_AUTODAEMON", "1")
    with mock.patch.object(commands, "cmd_list",
                           side_effect=ManifestError("bad")):
        rc = cli.main(["list"])
    err = capsys.readouterr().err
    assert rc == 1
    assert "code 1-02" in err
    assert "looks like a NUPM bug" not in err
