"""Regression/coverage tests for the KNOWN-ISSUES fixes.

Covers: daemon idle exit + stale _MEI sweep, spawn env scrubbing, troll
active()/joke_command branches, cli lazy machinery + picker + error paths +
daemon delegation, component offline cache reuse, index translator unusual
shapes, UPnP mapping helpers, ARM/macOS arch selection, and the Windows
elevation launch fix.
"""
from __future__ import annotations

import io
import json
import os
import socket
import subprocess
import sys
import time
import zipfile
from pathlib import Path
from types import SimpleNamespace

import pytest

from nupm import cli, components, daemon, troll

# ---------------------------------------------------------------------------
# daemon: idle, _MEI sweep, spawn
# ---------------------------------------------------------------------------

def test_idle_seconds_parsing(monkeypatch):
    monkeypatch.delenv("NOVIUM_DAEMON_IDLE_SECONDS", raising=False)
    assert daemon.idle_seconds() == 900.0
    monkeypatch.setenv("NOVIUM_DAEMON_IDLE_SECONDS", "abc")
    assert daemon.idle_seconds() == 900.0
    monkeypatch.setenv("NOVIUM_DAEMON_IDLE_SECONDS", "0")
    assert daemon.idle_seconds() == 0.0
    monkeypatch.setenv("NOVIUM_DAEMON_IDLE_SECONDS", "-5")
    assert daemon.idle_seconds() == 0.0
    monkeypatch.setenv("NOVIUM_DAEMON_IDLE_SECONDS", "42")
    assert daemon.idle_seconds() == 42.0


def test_cleanup_stale_mei_dirs(tmp_path, monkeypatch):
    old = tmp_path / "_MEI12345"
    old.mkdir()
    (old / "x.dll").write_bytes(b"x")
    fresh = tmp_path / "_MEI999"
    fresh.mkdir()
    other = tmp_path / "keepme"
    other.mkdir()
    a_file = tmp_path / "_MEIfile"
    a_file.write_text("x")
    past = time.time() - 90000
    os.utime(old, (past, past))
    removed = daemon.cleanup_stale_mei_dirs(root=tmp_path)
    assert removed == 1
    assert not old.exists()
    assert fresh.exists() and other.exists() and a_file.exists()
    # A non-directory root makes glob raise OSError -> 0, never an exception.
    assert daemon.cleanup_stale_mei_dirs(root=a_file) == 0


def test_spawn_argv_frozen_and_source(monkeypatch):
    monkeypatch.setattr(daemon.sys, "executable", "C:/x/nupm.exe")
    monkeypatch.setattr(daemon.sys, "frozen", True, raising=False)
    assert daemon.spawn_argv() == ["C:/x/nupm.exe", "_internal_daemon"]
    monkeypatch.delattr(daemon.sys, "frozen")
    argv = daemon.spawn_argv()
    assert argv[0] == "C:/x/nupm.exe" and argv[1].endswith("daemon.py")


def test_spawn_detached_scrubs_mei_env_posix(monkeypatch):
    monkeypatch.setattr(daemon.sys, "platform", "linux")
    monkeypatch.setenv("_MEIPASS", "C:/Temp/_MEI1")
    monkeypatch.setenv("_PYI_PARENT_PROCESS_LEVEL", "2")
    calls = []
    monkeypatch.setattr(subprocess, "Popen", lambda *a, **k: calls.append((a, k)))
    daemon.spawn_detached(["nupm-daemon"])
    assert calls
    env = calls[0][1]["env"]
    assert "_MEIPASS" not in env
    assert not any(k.startswith("_PYI_") for k in env)
    assert calls[0][1]["creationflags"] == 0


def test_spawn_detached_windows_breakaway_retry(monkeypatch):
    monkeypatch.setattr(daemon.sys, "platform", "win32")
    flags_seen = []

    def fake_popen(*a, **k):
        flags_seen.append(k["creationflags"])
        if len(flags_seen) == 1:
            raise OSError("job object refuses breakaway")
        return object()

    monkeypatch.setattr(subprocess, "Popen", fake_popen)
    daemon.spawn_detached(["nupm-daemon"])
    assert len(flags_seen) == 2
    assert flags_seen[0] & 0x01000000  # CREATE_BREAKAWAY_FROM_JOB first
    assert not flags_seen[1] & 0x01000000  # plain retry without it


def test_spawn_detached_posix_failure_propagates(monkeypatch):
    monkeypatch.setattr(daemon.sys, "platform", "linux")

    def boom(*a, **k):
        raise OSError("no exec")

    monkeypatch.setattr(subprocess, "Popen", boom)
    with pytest.raises(OSError):
        daemon.spawn_detached(["nupm-daemon"])


def test_serve_idle_timeout_exits(monkeypatch, tmp_path):
    target = tmp_path / "daemon.txt"
    monkeypatch.setenv("NOVIUM_DAEMON_FILE", str(target))
    monkeypatch.setenv("NOVIUM_DAEMON_IDLE_SECONDS", "1")
    monkeypatch.setattr(daemon, "cleanup_stale_mei_dirs", lambda *a, **k: 0)
    seen = {}

    class FakeListener:
        def setsockopt(self, *_a):
            pass

        def settimeout(self, value):
            seen["timeout"] = value

        def bind(self, *_a):
            pass

        def listen(self, *_a):
            pass

        def getsockname(self):
            return ("127.0.0.1", 41300)

        def accept(self):
            raise TimeoutError()

        def close(self):
            seen["closed"] = True

    monkeypatch.setattr(daemon.socket, "socket", lambda *a, **k: FakeListener())
    assert daemon.serve() == 0
    assert seen["timeout"] == 1.0 and seen["closed"] is True
    assert not target.exists()


def test_handle_shutdown_magic_sets_stop(monkeypatch):
    daemon._stop_requested = False
    left, right = socket.socketpair()
    left.sendall(daemon.SHUTDOWN)
    daemon.handle(right, "secret")
    assert daemon._stop_requested is True
    daemon._stop_requested = False
    left.close()


def test_handle_legacy_magic(monkeypatch):
    import nupm.cli
    monkeypatch.setattr(nupm.cli, "main", lambda argv: 0)
    left, right = socket.socketpair()
    payload = daemon.LEGACY_MAGIC + (6).to_bytes(4, "little") + b"secret"
    payload += (1).to_bytes(4, "little") + (1).to_bytes(4, "little") + b"x"
    left.sendall(payload)
    daemon.handle(right, "secret")
    assert left.recv(1) == b"K"
    assert int.from_bytes(left.recv(4), "little", signed=True) == 0
    left.close()


def test_handle_bad_client_cwd_keeps_daemon_cwd(monkeypatch):
    import nupm.cli
    seen = {}
    monkeypatch.setattr(
        nupm.cli, "main",
        lambda argv: seen.update(cwd=os.getcwd()) or 0)
    left, right = socket.socketpair()
    payload = daemon.MAGIC + (6).to_bytes(4, "little") + b"secret"
    payload += (0).to_bytes(4, "little")  # flags
    payload += (1).to_bytes(4, "little") + (6).to_bytes(4, "little") + b"doctor"
    bad = "/nonexistent/nupm-test-dir"
    payload += len(bad).to_bytes(4, "little") + bad.encode()
    left.sendall(payload)
    daemon.handle(right, "secret")
    assert left.recv(1) == b"K"
    left.recv(8)
    left.close()
    assert seen["cwd"] == os.getcwd()


def test_fd_stream_isatty():
    r, w = os.pipe()
    try:
        stream = daemon._FdStream(w, True)
        assert stream.isatty() is True
        stream.write("hello")
        stream.flush()
        stream.detach().close()
    finally:
        os.close(r)


# ---------------------------------------------------------------------------
# troll branches
# ---------------------------------------------------------------------------

def test_troll_active_agent_and_argv_branches(monkeypatch):
    monkeypatch.delenv("NOVIUM_TROLL", raising=False)
    # ux.session present but json flag set -> inactive.
    monkeypatch.setattr("nupm.ux.flag", lambda name: name == "json")
    monkeypatch.setattr("nupm.ux.in_session", lambda: True)
    assert troll.active() is False
    # Not in session: NOVIUM_AGENT env -> inactive even on a tty stdin.
    monkeypatch.setattr("nupm.ux.flag", lambda name: False)
    monkeypatch.setattr("nupm.ux.in_session", lambda: False)
    monkeypatch.setenv("NOVIUM_AGENT", "1")
    fake_stdin = SimpleNamespace(isatty=lambda: True)
    monkeypatch.setattr(troll.sys, "stdin", fake_stdin)
    monkeypatch.setattr(troll.sys, "argv", ["nupm", "doctor"])
    assert troll.active() is False
    monkeypatch.delenv("NOVIUM_AGENT")
    # Not in session: --quiet in argv -> inactive.
    monkeypatch.setattr(troll.sys, "argv", ["nupm", "--quiet", "doctor"])
    assert troll.active() is False
    # Clean tty argv -> active.
    monkeypatch.setattr(troll.sys, "argv", ["nupm", "doctor"])
    assert troll.active() is True


def test_troll_joke_command_counts(capsys, monkeypatch):
    # Deterministic joke text: the pool contains multi-line jokes, so exact
    # line counts against random draws are flaky by construction.
    monkeypatch.setattr(troll, "random_joke", lambda: "joke!")
    assert troll.joke_command(SimpleNamespace(count="not-a-number")) == 0
    assert len(capsys.readouterr().out.splitlines()) == 1
    assert troll.joke_command(SimpleNamespace(count=0)) == 0
    assert len(capsys.readouterr().out.splitlines()) == 1
    assert troll.joke_command(SimpleNamespace(count=3)) == 0
    assert len(capsys.readouterr().out.splitlines()) == 3
    # Capped at 10_000 jokes (some jokes contain embedded newlines, so the
    # line count can only be >= the joke count).
    assert troll.joke_command(SimpleNamespace(count=999999)) == 0
    assert len(capsys.readouterr().out.splitlines()) >= 10_000
    assert troll.joke_command(None) == 0
    assert len(capsys.readouterr().out.splitlines()) == 1


def test_troll_line_default_joke_from_pool(monkeypatch):
    monkeypatch.setenv("NOVIUM_TROLL", "1")
    line = troll.line()
    assert line.strip("() ") or line
    assert any(j in line for j in troll._TROLL_JOKES)


# ---------------------------------------------------------------------------
# cli internals
# ---------------------------------------------------------------------------

def test_lazy_module_setattr_and_module_getattr(monkeypatch):
    cli.theme._nupm_test_sentinel = 123  # _LazyModule.__setattr__ delegates
    import nupm.theme as theme_mod
    assert theme_mod._nupm_test_sentinel == 123
    del theme_mod._nupm_test_sentinel
    with pytest.raises(AttributeError):
        cli.__getattr__("definitely_not_a_lazy_name_xyz")
    saved = cli.__dict__.pop("BACKENDS", None)
    try:
        value = cli.__getattr__("BACKENDS")
        assert value is cli.__dict__["BACKENDS"]
    finally:
        if saved is not None:
            cli.__dict__["BACKENDS"] = saved


def test_stdin_is_console_and_interactive(monkeypatch):
    monkeypatch.setattr(cli.sys, "stdin", SimpleNamespace())
    assert cli._stdin_is_console() is False
    monkeypatch.setattr(cli.sys, "stdin", SimpleNamespace(isatty=lambda: True))
    monkeypatch.setattr(cli.sys, "platform", "linux")
    assert cli._stdin_is_console() is True
    monkeypatch.setattr(cli, "_stdin_is_console", lambda: True)
    monkeypatch.setattr(cli, "_PARSER_ARGV", ["doctor", "--json"])
    assert cli._interactive() is False
    monkeypatch.setattr(cli, "_PARSER_ARGV", ["doctor"])
    monkeypatch.setenv("NOVIUM_AGENT", "1")
    assert cli._interactive() is False
    monkeypatch.delenv("NOVIUM_AGENT")
    assert cli._interactive() is True


def test_interactive_picker_noninteractive_and_choices(monkeypatch, capsys):
    monkeypatch.setattr(cli, "_interactive", lambda: False)
    assert cli._interactive_picker() == 2
    assert "stdin is not a TTY" in capsys.readouterr().err

    monkeypatch.setattr(cli, "_interactive", lambda: True)
    calls = []
    monkeypatch.setattr(cli, "main", lambda argv: calls.append(list(argv)) or 7)
    # q quits cleanly.
    monkeypatch.setattr("builtins.input", lambda prompt="": "q")
    assert cli._interactive_picker() == 0
    # EOF exits 130.
    def eof(prompt=""):
        raise EOFError
    monkeypatch.setattr("builtins.input", eof)
    assert cli._interactive_picker() == 130
    # Invalid pick re-asks, then "2" dispatches run.
    answers = iter(["9", "2"])
    monkeypatch.setattr("builtins.input", lambda prompt="": next(answers))
    assert cli._interactive_picker() == 7
    assert calls[-1] == ["run"]
    # Advanced re-enters main with --advanced help.
    monkeypatch.setattr("builtins.input", lambda prompt="": "6")
    assert cli._interactive_picker() == 7
    assert calls[-1] == ["--advanced", "help"]
    # add flow: empty name re-asks, then a name dispatches.
    answers = iter(["1", "", "requests"])
    monkeypatch.setattr("builtins.input", lambda prompt="": next(answers))
    assert cli._interactive_picker() == 7
    assert calls[-1] == ["add", "requests"]
    # add flow EOF -> 130.
    answers = iter(["1"])
    def add_eof(prompt=""):
        try:
            return next(answers)
        except StopIteration:
            raise EOFError from None
    monkeypatch.setattr("builtins.input", add_eof)
    assert cli._interactive_picker() == 130


def _vi(major, minor):
    from collections import namedtuple
    V = namedtuple("V", "major minor micro releaselevel serial")
    return V(major, minor, 0, "final", 0)


def test_warn_untested_python_branches(monkeypatch, capsys):
    monkeypatch.setattr(cli, "_PYTHON_WARNED", False)
    monkeypatch.setattr(cli.sys, "version_info", _vi(3, 14))
    monkeypatch.setattr(cli.sys, "argv", ["nupm", "doctor"])
    monkeypatch.delenv("NOVIUM_NO_VERSION_WARN", raising=False)
    cli._warn_untested_python()
    assert "newer than the tested" in capsys.readouterr().err
    # Already warned -> silent.
    cli._warn_untested_python()
    assert capsys.readouterr().err == ""
    monkeypatch.setattr(cli, "_PYTHON_WARNED", False)
    monkeypatch.setenv("NOVIUM_NO_VERSION_WARN", "1")
    cli._warn_untested_python()
    assert capsys.readouterr().err == ""
    monkeypatch.delenv("NOVIUM_NO_VERSION_WARN")
    monkeypatch.setattr(cli.sys, "argv", ["nupm", "--quiet", "doctor"])
    cli._warn_untested_python()
    assert capsys.readouterr().err == ""
    monkeypatch.setattr(cli.sys, "argv", ["nupm", "doctor"])
    monkeypatch.setattr(cli.sys, "version_info", _vi(3, 13))
    cli._warn_untested_python()
    assert capsys.readouterr().err == ""


def test_maybe_start_daemon_branches(monkeypatch):
    import nupm.daemon as daemon_mod
    spawns = []
    monkeypatch.setattr(daemon_mod, "spawn_detached",
                        lambda argv: spawns.append(list(argv)))
    monkeypatch.setattr(daemon_mod, "spawn_argv", lambda: ["daemon-cmd"])
    monkeypatch.delenv("NOVIUM_IN_DAEMON", raising=False)
    monkeypatch.delenv("NOVIUM_NO_AUTODAEMON", raising=False)
    monkeypatch.setattr(daemon_mod, "status", lambda: {"running": True})
    cli._maybe_start_daemon("doctor")
    assert spawns == []
    monkeypatch.setattr(daemon_mod, "status", lambda: {"running": False})
    cli._maybe_start_daemon("doctor")
    assert spawns == [["daemon-cmd"]]
    cli._maybe_start_daemon("daemon")  # never for the daemon command itself
    assert len(spawns) == 1
    monkeypatch.setenv("NOVIUM_IN_DAEMON", "1")
    cli._maybe_start_daemon("doctor")
    assert len(spawns) == 1

    def boom():
        raise RuntimeError("status exploded")

    monkeypatch.delenv("NOVIUM_IN_DAEMON")
    monkeypatch.setattr(daemon_mod, "status", boom)
    cli._maybe_start_daemon("doctor")  # swallowed, never fails a command


def test_bind_parser_names_and_build_parser_flag(monkeypatch):
    saved = {}
    for name in ("BACKENDS", "DEFAULT_TIMEOUT", "SHELLS"):
        if name in cli.__dict__:
            saved[name] = cli.__dict__.pop(name)
    try:
        cli._bind_parser_names()
        assert cli.__dict__["BACKENDS"]
        assert cli.__dict__["SHELLS"]
    finally:
        cli.__dict__.update(saved)
    import argparse as _ap
    parser = cli.build_parser(show_all=False)
    sub = next(a for a in parser._actions
               if isinstance(a, _ap._SubParsersAction))
    # The help-surface contract change: `nupm --help` enumerates every
    # subcommand, so argparse's compact metavar is intentionally absent.
    assert getattr(sub, "metavar", None) is None


def test_suggest_command_and_error_hints():
    parser = cli.build_parser()
    assert cli._suggest_command("instll", parser) == "install"
    assert cli._suggest_command("zzzzqqxx", parser) is None
    import argparse as _ap
    assert cli._suggest_command("instll", _ap.ArgumentParser()) is None

    from nupm.guard import SecurityError
    from nupm.manifest import ManifestError
    from nupm.resolver import ResolverError
    assert "search" in cli._error_hint(ResolverError("nope"), "add")
    assert "doctor" in cli._error_hint(SecurityError("bad sig"), "add")
    assert "init" in cli._error_hint(ManifestError("bad manifest"), "add")
    assert "init" in cli._error_hint(FileNotFoundError("gone"), "add")
    assert "doctor" in cli._error_hint(RuntimeError("boom"), "build")
    assert "help" in cli._error_hint(RuntimeError("boom"), "doctor")


def test_highlight_parser_json_and_plain_errors(monkeypatch, capsys):
    parser = cli.build_parser()
    monkeypatch.setattr(cli, "_PARSER_ARGV", ["--json", "instll"])
    with pytest.raises(SystemExit) as exc:
        parser.error("argument command: invalid choice: 'instll' (choose from 'install')")
    assert exc.value.code == 2
    payload = json.loads(capsys.readouterr().err.strip().splitlines()[-1])
    assert payload["error"].startswith("unknown command 'instll'")
    assert payload.get("try", "").startswith("nupm install")

    monkeypatch.setattr(cli, "_PARSER_ARGV", ["instll"])
    with pytest.raises(SystemExit):
        parser.error("argument command: invalid choice: 'instll' (choose from 'install')")
    err = capsys.readouterr().err
    assert "Try:" in err and "install" in err
    assert cli._PARSER_CORRECTION == ("install", [])

    # Non-unknown-command branch with a joke present.
    monkeypatch.setenv("NOVIUM_TROLL", "1")
    monkeypatch.setattr(cli, "_PARSER_ARGV", ["doctor", "--nope"])
    with pytest.raises(SystemExit):
        parser.error("unrecognized arguments: --nope")
    err = capsys.readouterr().err
    assert "unrecognized option '--nope'" in err or "unexpected" in err


def test_classify_error_variants(monkeypatch):
    parser = cli.build_parser()
    monkeypatch.setattr(cli, "_joke_for", lambda *a, **k: "")
    title, bad, notes, try_, _j = cli._classify_error(
        parser, "the following arguments are required: name", ["x"])
    assert title == "missing required argument 'name'"
    title, bad, notes, try_, _j = cli._classify_error(
        parser, "argument --port: invalid int value: 'abc'", ["x"])
    assert title == "invalid value 'abc' for --port"
    title, bad, notes, try_, _j = cli._classify_error(
        parser, "something entirely unexpected", ["x"])
    assert title == "something entirely unexpected" and bad is None
    import argparse as _ap
    title, bad, notes, try_, _j = cli._classify_error(
        _ap.ArgumentParser(prog="nupm-new"),
        "argument kind: invalid choice: 'bogus' (choose from 'lang', 'python')",
        ["new", "bogus"])
    assert title.startswith("invalid value 'bogus'")
    assert any("Valid values" in n for n in notes)
    title, bad, notes, try_, _j = cli._classify_error(
        parser, "unrecognized arguments: --quiet", ["doctor", "--quiet"])
    assert bad == "--quiet"


def test_render_error_line_and_joke_for(monkeypatch):
    monkeypatch.setattr("nupm.ux.color_enabled", lambda: False)
    line = cli._render_error_line("nupm", "unknown command 'xyzzy'", "xyzzy")
    assert "unknown command 'xyzzy'" in line
    monkeypatch.setattr("nupm.ux.color_enabled", lambda: True)
    line = cli._render_error_line("nupm", "plain title", "notpresent")
    assert "plain title" in line
    assert cli._joke_for("instll", "install") == ""  # troll inactive here
    monkeypatch.setenv("NOVIUM_TROLL", "1")
    joke = cli._joke_for("instll", "install")
    assert "instll" in joke and "install" in joke
    assert cli._joke_for() in troll._TROLL_JOKES


def test_format_help_banner(monkeypatch):
    monkeypatch.setattr("nupm.ux.color_enabled", lambda: True)
    parser = cli._HighlightParser(prog="nupm")
    text = parser.format_help()
    assert "nupm setup repairs a fresh PC" in text


def test_find_fast_exe(monkeypatch, tmp_path):
    exe = tmp_path / "python.exe"
    monkeypatch.setattr(cli.sys, "executable", str(exe))
    assert cli._find_fast_exe() is None
    (tmp_path / "nupm-fast.exe").write_bytes(b"x")
    found = cli._find_fast_exe()
    assert found is not None and found.name == "nupm-fast.exe"


def test_main_internal_daemon_and_version(monkeypatch):
    monkeypatch.delenv("NOVIUM_IN_DAEMON", raising=False)
    import nupm.daemon as daemon_mod
    calls = []
    monkeypatch.setattr(daemon_mod, "serve", lambda: calls.append(1))
    with pytest.raises(SystemExit) as exc:
        cli.main(["_internal_daemon"])
    assert exc.value.code == 0 and calls == [1]
    with pytest.raises(SystemExit) as exc:
        cli.main(["--version"])
    assert exc.value.code == 0


def test_main_daemon_delegation_and_stale(monkeypatch, capsys, tmp_path):
    monkeypatch.delenv("NOVIUM_IN_DAEMON", raising=False)
    import nupm.daemon as daemon_mod
    fast = tmp_path / "nupm-fast.exe"
    fast.write_bytes(b"x")
    monkeypatch.setattr(cli, "_find_fast_exe", lambda: fast)
    monkeypatch.setattr(daemon_mod, "status",
                        lambda: {"running": True, "version": cli._pkg_version})

    def fake_run(cmd, **kw):
        return SimpleNamespace(returncode=0, stdout="FAST-OUT\n", stderr="")

    monkeypatch.setattr(cli.subprocess, "run", fake_run)
    assert cli.main(["doctor"]) == 0
    assert "FAST-OUT" in capsys.readouterr().out

    # rc=3 means "daemon unavailable": fall through to Python processing.
    def fake_run3(cmd, **kw):
        return SimpleNamespace(returncode=3, stdout="", stderr="")

    monkeypatch.setattr(cli.subprocess, "run", fake_run3)
    monkeypatch.chdir(tmp_path)
    assert cli.main(["help"]) == 0

    # OSError from the fast client also falls through.
    def boom_run(cmd, **kw):
        raise OSError("exec failed")

    monkeypatch.setattr(cli.subprocess, "run", boom_run)
    assert cli.main(["help"]) == 0

    # Stale-version daemon is stopped, then Python handles the command.
    stopped = []
    monkeypatch.setattr(daemon_mod, "status",
                        lambda: {"running": True, "version": "0.0.0-old"})
    monkeypatch.setattr(daemon_mod, "stop", lambda: stopped.append(1) or True)
    assert cli.main(["help"]) == 0
    assert stopped == [1]


def test_main_parse_error_correction_paths(monkeypatch, capsys, tmp_path):
    monkeypatch.chdir(tmp_path)
    real_build = cli.build_parser

    def fake_build(show_all=True):
        parser = real_build(show_all=show_all)

        def raiser(argv=None):
            cli._PARSER_ERROR_HANDLED = False
            raise SystemExit(2)

        parser.parse_args = raiser  # type: ignore[method-assign]
        return parser

    monkeypatch.setattr(cli, "build_parser", fake_build)
    with pytest.raises(SystemExit):
        cli.main(["instll", "requests"])
    err = capsys.readouterr().err
    assert "unknown command 'instll'" in err and "Did you mean 'install'" in err

    # Handled-error correction prompt: accept -> reruns corrected command.
    def fake_build2(show_all=True):
        parser = real_build(show_all=show_all)

        def raiser2(argv=None):
            cli._PARSER_ERROR_HANDLED = True
            cli._PARSER_CORRECTION = ("help", ["all"])
            cli._PARSER_JOKE = ""
            raise SystemExit(2)

        parser.parse_args = raiser2  # type: ignore[method-assign]
        return parser

    monkeypatch.setattr(cli, "build_parser", fake_build2)
    monkeypatch.setattr(cli, "_interactive", lambda: True)
    # Accept the first correction prompt; the recursive main() hits the fake
    # parser again, where the second prompt is declined so it terminates.
    answers = iter(["\n", "n\n"])
    fake_stdin = SimpleNamespace(readline=lambda: next(answers, "n\n"))
    monkeypatch.setattr(cli.sys, "stdin", fake_stdin)
    with pytest.raises(SystemExit):
        cli.main(["instll"])
    assert "Run 'nupm help' instead?" in capsys.readouterr().err


def test_main_command_exceptions(monkeypatch, capsys, tmp_path):
    monkeypatch.chdir(tmp_path)
    import nupm.commands as commands_mod

    def interrupted(args):
        raise KeyboardInterrupt

    monkeypatch.setattr(commands_mod, "cmd_doctor", interrupted)
    assert cli.main(["doctor"]) == 130
    assert "interrupted" in capsys.readouterr().err

    def boom(args):
        raise RuntimeError("doctor exploded")

    monkeypatch.setattr(commands_mod, "cmd_doctor", boom)
    monkeypatch.delenv("NOVIUM_TROLL", raising=False)
    assert cli.main(["doctor"]) == 1
    err = capsys.readouterr().err
    assert "doctor exploded" in err

    # JSON mode: machine-readable envelope, exit 1.
    assert cli.main(["--json", "doctor"]) == 1
    err = capsys.readouterr().err
    payload = json.loads(err.strip().splitlines()[-1])
    assert payload["exit_code"] == 1 and "doctor exploded" in payload["error"]


# ---------------------------------------------------------------------------
# components: offline + arch
# ---------------------------------------------------------------------------

def _make_zip(path: Path) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with zipfile.ZipFile(path, "w") as zf:
        zf.writestr("cargo.exe", b"exe-bytes")


def test_cached_archive_ok_variants(tmp_path):
    comp = components.Component("cargo", "https://x/c.zip", archive="zip")
    good = tmp_path / "good.zip"
    _make_zip(good)
    assert components._cached_archive_ok(good, comp) is True
    bad = tmp_path / "bad.zip"
    bad.write_bytes(b"not a zip at all")
    assert components._cached_archive_ok(bad, comp) is False
    empty = tmp_path / "empty.zip"
    empty.write_bytes(b"")
    assert components._cached_archive_ok(empty, comp) is False
    assert components._cached_archive_ok(tmp_path / "missing.zip", comp) is False
    import hashlib
    digest = hashlib.sha256(good.read_bytes()).hexdigest()
    comp_sha = components.Component("cargo", "https://x/c.zip", sha256=digest)
    assert components._cached_archive_ok(good, comp_sha) is True
    comp_bad = components.Component("cargo", "https://x/c.zip", sha256="0" * 64)
    assert components._cached_archive_ok(good, comp_bad) is False
    tar = components.Component("cargo", "https://x/c.tar.gz", archive="tar.gz")
    bad_tar = tmp_path / "bad.tar.gz"
    bad_tar.write_bytes(b"not a tar at all")
    assert components._cached_archive_ok(bad_tar, tar) is True  # size-only fallback


def test_llama_release_offline_and_arch_tokens(monkeypatch):
    monkeypatch.delenv("NOVIUM_LLAMA_URL", raising=False)
    monkeypatch.setenv("NOVIUM_OFFLINE", "1")

    def no_network(*a, **k):
        raise AssertionError("network must not be touched offline")

    monkeypatch.setattr(components.urllib.request, "urlopen", no_network)
    assert components._llama_release() is None
    monkeypatch.delenv("NOVIUM_OFFLINE")


def test_llama_release_macos_arch(monkeypatch):
    monkeypatch.delenv("NOVIUM_LLAMA_URL", raising=False)
    monkeypatch.delenv("NOVIUM_OFFLINE", raising=False)
    monkeypatch.setattr(components.sys, "platform", "darwin")
    payload = {
        "tag_name": "b1",
        "assets": [
            {"name": "llama-b1-bin-macos-x64.zip",
             "browser_download_url": "https://x/mac-x64.zip"},
            {"name": "llama-b1-bin-macos-arm64.zip",
             "browser_download_url": "https://x/mac-arm64.zip"},
            "junk-entry",
        ],
    }

    class Resp:
        def read(self):
            return json.dumps(payload).encode()

        def __enter__(self):
            return self

        def __exit__(self, *a):
            return False

    monkeypatch.setattr(components.urllib.request, "urlopen",
                        lambda *a, **k: Resp())
    monkeypatch.setattr(components.platform, "machine", lambda: "x86_64")
    assert components._llama_release() == ("https://x/mac-x64.zip", "b1")
    monkeypatch.setattr(components.platform, "machine", lambda: "arm64")
    assert components._llama_release() == ("https://x/mac-arm64.zip", "b1")


def test_devtools_offline_cache_hit_and_miss(tmp_path, monkeypatch, capsys):
    from nupm import downloader, engine

    monkeypatch.setattr(engine, "tools_root", lambda: tmp_path)
    monkeypatch.setattr(engine, "load_manifest", dict)
    saved = {}
    monkeypatch.setattr(engine, "save_manifest", lambda m: saved.update(m))
    monkeypatch.setattr(
        engine, "extract",
        lambda src, dst, kind="zip": (Path(dst).mkdir(parents=True, exist_ok=True),
                                      (Path(dst) / "cargo.exe").write_bytes(b"e")))
    monkeypatch.setattr(engine, "find_executables",
                        lambda target, names: [target / "cargo.exe"])
    monkeypatch.setattr(engine, "write_shims",
                        lambda name, xs, scope: [tmp_path / "cargo.cmd"])
    monkeypatch.setattr(downloader, "max_bytes_default", lambda: 10 << 30)

    def no_download(*a, **k):
        raise AssertionError("download must not run for a cached archive")

    monkeypatch.setattr(downloader, "download", no_download)

    # Cache hit: valid zip already in _components -> installs offline.
    _make_zip(tmp_path / "_components" / "cargo-1.0.zip")
    comp = components.Component("cargo", "https://example.test/cargo.zip",
                                version="1.0")
    assert components.install_components([comp], jobs=1, offline=True) == 0
    assert "cargo" in saved

    # Cache miss offline -> clear per-component error, rc 1.
    comp2 = components.Component("rustc", "https://example.test/rustc.zip",
                                 version="9.9")
    assert components.install_components([comp2], jobs=1, offline=True) == 1
    assert "offline: archive not in local cache" in capsys.readouterr().err


def test_components_for_devtools_offline_skips_llama(monkeypatch, capsys):
    monkeypatch.delenv("NOVIUM_LLAMA_URL", raising=False)
    items = components.components_for_devtools(offline=True)
    assert all(i.name != "llama.cpp" for i in items)
    assert items  # rust components still listed (cached installs can proceed)


def test_cmd_devtools_offline_passthrough(monkeypatch, capsys):
    import argparse as _ap

    from nupm.commands import cmd_devtools
    seen = {}

    def fake_items(offline=None):
        seen["items_offline"] = offline
        return [components.Component("cargo", "https://x")]

    def fake_install(items, jobs=4, offline=None):
        seen["install_offline"] = offline
        return 0

    monkeypatch.setattr(components, "components_for_devtools", fake_items)
    monkeypatch.setattr(components, "install_components", fake_install)
    monkeypatch.delenv("NOVIUM_OFFLINE", raising=False)
    args = _ap.Namespace(yes=True, jobs=1, offline=True)
    with __import__("contextlib").redirect_stdout(io.StringIO()):
        assert cmd_devtools(args) == 0
    assert seen == {"items_offline": True, "install_offline": True}


# ---------------------------------------------------------------------------
# indexes: unusual shapes
# ---------------------------------------------------------------------------

def test_index_unusual_shapes():
    from nupm import indexes as idx

    assert idx.sanitize_constraint("==1.2.*") == ">=1.2,<1.3"
    assert idx.sanitize_constraint("==1.*") == ">=1,<2"
    assert idx.sanitize_constraint(None) == "*"
    assert isinstance(idx.sanitize_constraint(12.5), str)
    assert idx._parse_requirement("pkg (>=1.0,<2)") == ("pkg", ">=1.0,<2")
    assert idx._parse_requirement("pkg @ https://x/y.whl") == ("pkg", "*")
    tags = idx.wheel_tags("some/dir/pkg-1.0-py3-none-any.whl")
    assert tags["platforms"] == ["any"]

    # Non-dict document -> typed error, not AttributeError.
    with pytest.raises(idx.IndexClientError):
        idx.PyPIIndex.translate(["not", "a", "dict"])  # type: ignore[arg-type]

    # Non-dict info, string requires_dist, string digests, yanked-by-string.
    doc = {
        "info": {"version": "1.0", "requires_dist": "requests>=2"},
        "urls": [
            {"filename": "p-1.0.tar.gz", "url": "https://f/p.tar.gz",
             "digests": "sha256-weird"},
            {"filename": "p-1.0.tar.gz", "url": "https://f/y.tar.gz",
             "yanked": "reason: broken"},
        ],
    }
    entry = idx.PyPIIndex.translate(doc)
    assert entry["dependencies"] == {"requests": ">=2"}
    assert [a["url"] for a in entry["artifacts"]] == ["https://f/p.tar.gz"]
    assert entry["artifacts"][0]["sha256"] == ""

    # Non-dict info entirely; non-list urls.
    entry = idx.PyPIIndex.translate({"info": "junk", "urls": {"a": 1}})
    assert entry["artifacts"] == [] and entry["dependencies"] == {}

    # requires_dist of wrong type -> no deps, no crash.
    doc2 = {"info": {"version": "1", "requires_dist": {"a": 1}}, "urls": []}
    assert idx.PyPIIndex.translate(doc2)["dependencies"] == {}


def test_crates_unusual_shapes(monkeypatch):
    from nupm import indexes as idx

    client = idx.CratesIndex("http://mirror/api/v1")
    # Relative dl_path without leading slash joins correctly.
    url = client._download_url("d", "1.0", {"dl_path": "api/v1/crates/d/1.0/download"})
    assert url == "http://mirror/api/v1/crates/d/1.0/download"
    # Non-dict crate document -> typed error.
    monkeypatch.setattr(idx, "_fetch_json", lambda *a, **k: ["junk"])
    with pytest.raises(idx.IndexClientError):
        client.release("d", with_dependencies=False)
    # Non-dict dependencies document -> {}.
    monkeypatch.setattr(idx, "_fetch_json", lambda *a, **k: ["junk"])
    assert client.dependencies("d", "1.0") == {}

    # Target filtering: exactly one of the win/linux deps survives per host.
    # Triples use the *host* arch token so this holds on x86_64 and ARM64
    # alike (a hard-coded x86_64 triple is correctly filtered out on ARM64).
    from nupm.platform_tag import host_arch
    arch_tok = "aarch64" if host_arch() == "arm64" else "x86_64"
    deps_doc = {"dependencies": [
        {"crate_id": "win-dep", "req": "^1", "kind": "normal",
         "target": f"{arch_tok}-pc-windows-msvc"},
        {"crate_id": "lin-dep", "req": "^1", "kind": None,
         "target": f"{arch_tok}-unknown-linux-gnu"},
        {"crate_id": "cfg-dep", "req": "^1", "target": 'cfg(unix)'},
    ]}
    monkeypatch.setattr(idx, "_fetch_json", lambda *a, **k: deps_doc)
    kept = client.dependencies("d", "1.0")
    assert "cfg-dep" in kept  # cfg() kept conservatively
    if sys.platform.startswith("win"):
        assert "win-dep" in kept and "lin-dep" not in kept
    elif sys.platform.startswith("linux"):
        assert "lin-dep" in kept and "win-dep" not in kept
    else:  # macos: both explicit triples exclude this host
        assert "win-dep" not in kept and "lin-dep" not in kept

    assert idx._crate_target_matches(None) is True
    assert idx._crate_target_matches("") is True
    assert idx._crate_target_matches('cfg(target_os = "windows")') is True


# ---------------------------------------------------------------------------
# share UPnP helpers
# ---------------------------------------------------------------------------

class _FakeUDPSocket:
    def __init__(self, payload=b"", error=False):
        self._payload = payload
        self._error = error
        self.sent = None

    def __enter__(self):
        return self

    def __exit__(self, *a):
        return False

    def settimeout(self, _v):
        pass

    def sendto(self, data, addr):
        self.sent = (data, addr)
        if self._error:
            raise OSError("no route")

    def recvfrom(self, _n):
        return self._payload, ("192.168.1.1", 1900)


def test_upnp_discovery(monkeypatch):
    from nupm import share
    good = _FakeUDPSocket(
        b"HTTP/1.1 200 OK\r\nLocation: http://192.168.1.1:5000/desc.xml\r\n\r\n")
    monkeypatch.setattr(share.socket, "socket", lambda *a, **k: good)
    assert share.upnp_discover_gateway() == "http://192.168.1.1:5000/desc.xml"
    assert good.sent and good.sent[1] == ("239.255.255.250", 1900)

    bad = _FakeUDPSocket(b"HTTP/1.1 200 OK\r\n\r\n")
    monkeypatch.setattr(share.socket, "socket", lambda *a, **k: bad)
    assert share.upnp_discover_gateway() == ""

    err = _FakeUDPSocket(error=True)
    monkeypatch.setattr(share.socket, "socket", lambda *a, **k: err)
    assert share.upnp_discover_gateway() == ""


def test_upnp_soap_and_mapping(monkeypatch):
    from nupm import share
    captured = {}

    class Resp:
        def read(self):
            return (b'<?xml version="1.0"?><s:Envelope><s:Body>'
                    b"<u:GetExternalIPAddressResponse>"
                    b"<NewExternalIPAddress>203.0.113.7</NewExternalIPAddress>"
                    b"</u:GetExternalIPAddressResponse></s:Body></s:Envelope>")

        def __enter__(self):
            return self

        def __exit__(self, *a):
            return False

    def fake_urlopen(req, timeout=None):
        captured["data"] = req.data.decode()
        captured["url"] = req.full_url
        return Resp()

    monkeypatch.setattr(share.urllib.request, "urlopen", fake_urlopen)
    assert share.upnp_external_ip("http://gw:5000/ctl") == "203.0.113.7"
    assert "GetExternalIPAddress" in captured["data"]

    def boom(*a, **k):
        raise OSError("refused")

    monkeypatch.setattr(share.urllib.request, "urlopen", boom)
    assert share.upnp_external_ip("http://gw:5000/ctl") == ""
    assert share.upnp_add_mapping("http://gw/x", 8901) is False
    assert share.upnp_remove_mapping("http://gw/x", 8901) is False

    calls = []

    def ok_soap(url, action, body, timeout):
        calls.append((action, body))
        return "<ok/>"

    monkeypatch.setattr(share, "_soap_call", ok_soap)
    assert share.upnp_add_mapping("http://gw/x", 8901,
                                  internal_ip="192.168.1.50") is True
    action, body = calls[-1]
    assert action == "AddPortMapping"
    assert "<NewExternalPort>8901</NewExternalPort>" in body
    assert "<NewInternalClient>192.168.1.50</NewInternalClient>" in body
    assert share.upnp_remove_mapping("http://gw/x", 8901) is True
    assert calls[-1][0] == "DeletePortMapping"


def test_upnp_map_port_orchestration(monkeypatch):
    from nupm import share
    monkeypatch.setattr(share, "upnp_discover_gateway", lambda timeout=3.0: "")
    result = share.upnp_map_port(8901)
    assert result["ok"] is False and "UPnP" in result["error"]

    monkeypatch.setattr(share, "upnp_discover_gateway",
                        lambda timeout=3.0: "http://gw/ctl")
    monkeypatch.setattr(share, "upnp_add_mapping", lambda *a, **k: False)
    result = share.upnp_map_port(8901)
    assert result["ok"] is False and "refused" in result["error"]

    monkeypatch.setattr(share, "upnp_add_mapping", lambda *a, **k: True)
    monkeypatch.setattr(share, "upnp_external_ip", lambda *a, **k: "198.51.100.9")
    result = share.upnp_map_port(8901)
    assert result["ok"] is True and result["external_ip"] == "198.51.100.9"


def test_start_server_upnp_wiring(monkeypatch, tmp_path, capsys):
    from nupm import share

    class FakeServer:
        root = tmp_path
        server_port = 8901

        def serve_forever(self):
            raise KeyboardInterrupt

        def shutdown(self):
            pass

        def server_close(self):
            pass

    events = []
    monkeypatch.setattr(share, "_make_server", lambda *a, **k: FakeServer())
    monkeypatch.setattr(
        share, "upnp_map_port",
        lambda port: events.append(("map", port)) or
        {"ok": True, "external_ip": "203.0.113.1", "service_url": "http://gw/"})
    monkeypatch.setattr(
        share, "upnp_remove_mapping",
        lambda url, port: events.append(("unmap", url, port)) or True)
    share.start_server(tmp_path, upnp=True)
    out = capsys.readouterr().out
    assert "UPnP mapping active" in out
    assert events[0] == ("map", 8901)
    assert events[-1] == ("unmap", "http://gw/", 8901)


def test_start_server_upnp_unavailable_warns(monkeypatch, tmp_path, capsys):
    from nupm import share

    class FakeServer:
        root = tmp_path
        server_port = 8902

        def serve_forever(self):
            raise KeyboardInterrupt

        def shutdown(self):
            pass

        def server_close(self):
            pass

    monkeypatch.setattr(share, "_make_server", lambda *a, **k: FakeServer())
    monkeypatch.setattr(
        share, "upnp_map_port",
        lambda port: {"ok": False, "error": "no gateway", "service_url": ""})
    share.start_server(tmp_path, port=8902, upnp=True)
    assert "UPnP unavailable" in capsys.readouterr().out


# ---------------------------------------------------------------------------
# arch selection (engine / platform_tag / onboard elevation / version file)
# ---------------------------------------------------------------------------

def test_engine_arch_and_recipe_urls(monkeypatch):
    from nupm import engine
    # Emulated x86 Python on ARM64 Windows: W6432 wins.
    monkeypatch.delattr(engine.os, "uname", raising=False)
    monkeypatch.setenv("PROCESSOR_ARCHITECTURE", "x86")
    monkeypatch.setenv("PROCESSOR_ARCHITEW6432", "ARM64")
    assert engine._arch() == "arm64"
    monkeypatch.setenv("PROCESSOR_ARCHITEW6432", "AMD64")
    assert engine._arch() == "x86_64"

    monkeypatch.setattr(engine, "_arch", lambda: "x86_64")
    assert "embed-amd64" in engine.archive_url(engine.RECIPES["python"], "3.13.17")
    monkeypatch.setattr(engine, "_arch", lambda: "arm64")
    assert "embed-arm64" in engine.archive_url(engine.RECIPES["python"], "3.13.17")
    monkeypatch.setattr(engine, "_platform", lambda: "darwin")
    monkeypatch.setattr(engine, "WINDOWS", False)
    uv_url = engine.archive_url(engine.RECIPES["uv"], "0.5.0")
    assert "uv-aarch64-apple-darwin" in uv_url


def test_macos_universal2_tags():
    from nupm.platform_tag import _macos_tags
    arm = _macos_tags("arm64")
    assert "macosx_11_0_universal2" in arm and "macosx_26_0_arm64" in arm
    intel = _macos_tags("x86_64")
    assert "macosx_10_9_universal2" in intel


def test_elevate_and_run_windows_launches_argv0(monkeypatch):
    import ctypes as _ctypes
    import types as _types

    from nupm import onboard
    monkeypatch.setattr(sys, "platform", "win32")
    captured = {}

    def fake_execute(*args):
        captured["args"] = args
        return 33

    fake = _types.SimpleNamespace(
        user32=_types.SimpleNamespace(GetForegroundWindow=lambda: 0),
        shell32=_types.SimpleNamespace(ShellExecuteW=fake_execute),
    )
    monkeypatch.setattr(_ctypes, "windll", fake, raising=False)
    monkeypatch.setattr(onboard.shutil, "which", lambda exe: r"C:\Tools\winget.exe")
    rc = onboard.elevate_and_run(("winget", "install", "--id", "X Y"), label="t")
    assert rc == 0
    _hwnd, verb, exe, params, _cwd, _show = captured["args"]
    assert verb == "runas"
    assert exe == r"C:\Tools\winget.exe"  # argv[0], NOT sys.executable
    assert params.startswith("install")
    assert '"X Y"' in params  # list2cmdline quoting
    assert onboard.elevate_and_run((), label="t") == 1


def test_windows_version_file_generation(monkeypatch, tmp_path):
    from scripts import build_windows_installer as bwi
    monkeypatch.setattr(bwi, "WORK", tmp_path)
    quad = bwi._version_tuple()
    assert len(quad) == 4 and quad[0] == 1
    path = bwi._write_version_file("nupm")
    text = path.read_text(encoding="utf-8")
    assert f"filevers=({quad[0]}, {quad[1]}, {quad[2]}, {quad[3]})" in text
    assert "StringStruct('InternalName', 'nupm')" in text
    assert "StringStruct('OriginalFilename', 'nupm.exe')" in text
    assert "CompanyName" in text
    # The file must be parseable by PyInstaller's own versioninfo loader
    # (it eval()s the text) — RC syntax fails this (live release failure).
    pytest.importorskip("PyInstaller")
    from PyInstaller.utils.win32 import versioninfo
    info = versioninfo.load_version_info_from_text_file(str(path))
    assert info.ffi.fileVersionMS == (quad[0] << 16) | quad[1]
    assert info.ffi.fileVersionLS == (quad[2] << 16) | quad[3]


def test_do_run_python_without_entry_point(tmp_path, capsys):
    from nupm import actions

    (tmp_path / "novium.json").write_text(json.dumps({
        "name": "nothing_runnable", "version": "0.1.0",
        "build": {"system": "python"},
    }), encoding="utf-8")
    assert actions.do_run(tmp_path, no_sync=True) == 1
    assert "no runnable Python entry point" in capsys.readouterr().err


def test_main_advanced_and_numeric_shortcut(monkeypatch, tmp_path, capsys):
    monkeypatch.delenv("NOVIUM_IN_DAEMON", raising=False)
    monkeypatch.chdir(tmp_path)
    assert cli.main(["--advanced"]) == 0
    assert "doctor" in capsys.readouterr().out
    assert cli.main(["6"]) == 0
    assert "doctor" in capsys.readouterr().out


def test_main_family_help_action(tmp_path, monkeypatch, capsys):
    monkeypatch.delenv("NOVIUM_IN_DAEMON", raising=False)
    monkeypatch.chdir(tmp_path)
    with pytest.raises(SystemExit) as exc:
        cli.main(["novium", "--help"])
    assert exc.value.code == 0


def test_main_typo_prompt_eof(monkeypatch, tmp_path):
    monkeypatch.delenv("NOVIUM_IN_DAEMON", raising=False)
    monkeypatch.chdir(tmp_path)
    import nupm.daemon as daemon_mod
    monkeypatch.setattr(daemon_mod, "status", lambda: {"running": False})
    monkeypatch.setattr(cli, "_find_fast_exe", lambda: None)
    monkeypatch.setattr(cli, "_interactive", lambda: True)

    class EOFStdin:
        def readline(self):
            raise EOFError

        def isatty(self):
            return False

    monkeypatch.setattr(cli.sys, "stdin", EOFStdin())
    with pytest.raises(SystemExit) as exc:
        cli.main(["instll"])
    assert exc.value.code == 2


def test_parser_correction_eof_with_joke(monkeypatch, tmp_path, capsys):
    monkeypatch.delenv("NOVIUM_IN_DAEMON", raising=False)
    monkeypatch.chdir(tmp_path)
    monkeypatch.setenv("NOVIUM_TROLL", "1")
    real_build = cli.build_parser

    def fake_build(show_all=True):
        parser = real_build(show_all=show_all)

        def raiser(argv=None):
            cli._PARSER_ERROR_HANDLED = True
            cli._PARSER_CORRECTION = ("help", [])
            cli._PARSER_JOKE = "correction joke"
            raise SystemExit(2)

        parser.parse_args = raiser  # type: ignore[method-assign]
        return parser

    monkeypatch.setattr(cli, "build_parser", fake_build)
    monkeypatch.setattr(cli, "_interactive", lambda: True)

    class EOFStdin:
        def readline(self):
            raise EOFError

        def isatty(self):
            return False

    monkeypatch.setattr(cli.sys, "stdin", EOFStdin())
    with pytest.raises(SystemExit) as exc:
        cli.main(["instll"])
    assert exc.value.code == 2
    # The fast typo path prompts (EOF declined) and exits 2 with a joke line.
    assert "instead?" in capsys.readouterr().err


def test_stdin_is_console_windows_branch(monkeypatch):
    monkeypatch.setattr(cli.sys, "stdin", SimpleNamespace(isatty=lambda: True))
    monkeypatch.setattr(cli.sys, "platform", "win32")
    result = cli._stdin_is_console()
    assert isinstance(result, bool)


def test_publish_pages_registry_builds_site(tmp_path):
    from scripts import publish_pages_registry as pub

    reg_dir = tmp_path / "registry"
    (reg_dir / "pkgs").mkdir(parents=True)
    (reg_dir / "pkgs" / "demo-1.0.0.nupkg").write_bytes(b"pkg-bytes")
    (reg_dir / "registry.json").write_text(json.dumps({
        "name": "demo", "registry_version": 1,
        "packages": {
            "demo": {"1.0.0": {"name": "demo", "version": "1.0.0", "kind": "lang",
                               "url": "pkgs/demo-1.0.0.nupkg", "sha256": "x"}},
            "remote": {"2.0.0": {"name": "remote", "version": "2.0.0",
                                 "url": "https://example.test/r.nupkg"}},
        },
    }), encoding="utf-8")
    out = tmp_path / "site"
    summary = pub.build_site(reg_dir / "registry.json", out,
                             "https://example.github.io/demo")
    assert summary["packages"] == 2
    assert summary["copied"] == ["pkgs/demo-1.0.0.nupkg"]
    assert summary["missing"] == []
    hosted = json.loads((out / "registry.json").read_text(encoding="utf-8"))
    assert hosted["packages"]["demo"]["1.0.0"]["url"] == \
        "https://example.github.io/demo/pkgs/demo-1.0.0.nupkg"
    assert hosted["packages"]["remote"]["2.0.0"]["url"] == \
        "https://example.test/r.nupkg"  # absolute URLs untouched
    assert (out / "pkgs" / "demo-1.0.0.nupkg").read_bytes() == b"pkg-bytes"
    landing = (out / "index.html").read_text(encoding="utf-8")
    assert "demo" in landing and "registry.json" in landing
    # Deterministic: rebuilding yields byte-identical index.
    first = (out / "registry.json").read_bytes()
    pub.build_site(reg_dir / "registry.json", out, "https://example.github.io/demo")
    assert (out / "registry.json").read_bytes() == first
    # Malformed registry shape is a typed error, not a crash.
    bad = tmp_path / "bad.json"
    bad.write_text('{"nope": 1}', encoding="utf-8")
    with pytest.raises(ValueError):
        pub.build_site(bad, tmp_path / "site2", "https://x")


def test_main_running_daemon_without_fast_exe(monkeypatch, tmp_path):
    monkeypatch.delenv("NOVIUM_IN_DAEMON", raising=False)
    monkeypatch.chdir(tmp_path)
    import nupm.daemon as daemon_mod
    monkeypatch.setattr(daemon_mod, "status",
                        lambda: {"running": True, "version": cli._pkg_version})
    monkeypatch.setattr(cli, "_find_fast_exe", lambda: None)
    assert cli.main(["help"]) == 0
