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


def test_rust_target_platforms(monkeypatch):
    monkeypatch.setattr(components.sys, "platform", "darwin")
    monkeypatch.setattr(components.platform, "machine", lambda: "arm64")
    assert components._rust_target() == "aarch64-apple-darwin"
    monkeypatch.setattr(components.platform, "machine", lambda: "x86_64")
    assert components._rust_target() == "x86_64-apple-darwin"
    monkeypatch.setattr(components.sys, "platform", "linux")
    assert components._rust_target() == "x86_64-unknown-linux-gnu"
    monkeypatch.setattr(components.platform, "machine", lambda: "aarch64")
    assert components._rust_target() == "aarch64-unknown-linux-gnu"
    monkeypatch.setattr(components.sys, "platform", "win32")
    monkeypatch.delenv("PROCESSOR_ARCHITEW6432", raising=False)
    monkeypatch.setenv("PROCESSOR_ARCHITECTURE", "AMD64")
    assert components._rust_target() == "x86_64-pc-windows-msvc"
    monkeypatch.setenv("PROCESSOR_ARCHITECTURE", "ARM64")
    assert components._rust_target() == "aarch64-pc-windows-msvc"
    # Emulated x86 Python on ARM64 Windows: native arch wins via W6432.
    monkeypatch.setenv("PROCESSOR_ARCHITECTURE", "x86")
    monkeypatch.setenv("PROCESSOR_ARCHITEW6432", "ARM64")
    assert components._rust_target() == "aarch64-pc-windows-msvc"


class _FakeResponse:
    def __init__(self, payload: bytes):
        self._payload = payload

    def read(self):
        return self._payload

    def __enter__(self):
        return self

    def __exit__(self, *a):
        return False


def _llama_payload(assets):
    import json as _json

    return _FakeResponse(_json.dumps(
        {"tag_name": "b7777", "assets": assets}).encode())


def test_llama_release_env_override(monkeypatch):
    monkeypatch.setenv("NOVIUM_LLAMA_URL", "https://example.test/custom.zip")
    monkeypatch.setenv("NOVIUM_LLAMA_VERSION", "v9")
    assert components._llama_release() == ("https://example.test/custom.zip", "v9")
    monkeypatch.delenv("NOVIUM_LLAMA_VERSION")
    assert components._llama_release() == ("https://example.test/custom.zip", "custom")


def test_llama_release_from_api(monkeypatch):
    monkeypatch.delenv("NOVIUM_LLAMA_URL", raising=False)
    monkeypatch.setattr(components.sys, "platform", "win32")
    # Simulate an x86_64 Windows host regardless of where the test runs:
    # without these, _machine_arch falls back to the host's real arch
    # (arm64 on macOS runners) and picks ARM assets.
    monkeypatch.delenv("PROCESSOR_ARCHITEW6432", raising=False)
    monkeypatch.setenv("PROCESSOR_ARCHITECTURE", "AMD64")
    monkeypatch.setattr(components.platform, "machine", lambda: "AMD64")
    payload = _llama_payload([
        {"name": "llama-b7777-bin-win-cpu-x64.zip",
         "browser_download_url": "https://example.test/win.zip"},
        {"name": "llama-b7777-bin-linux-x64.zip",
         "browser_download_url": "https://example.test/linux.zip"},
    ])
    with mock.patch("urllib.request.urlopen", return_value=payload):
        assert components._llama_release() == ("https://example.test/win.zip", "b7777")


def test_llama_release_no_matching_asset(monkeypatch):
    monkeypatch.delenv("NOVIUM_LLAMA_URL", raising=False)
    monkeypatch.setattr(components.sys, "platform", "linux")
    payload = _llama_payload([
        {"name": "readme.txt", "browser_download_url": "https://example.test/r"},
    ])
    with mock.patch("urllib.request.urlopen", return_value=payload):
        assert components._llama_release() is None


def test_llama_release_network_failure(monkeypatch):
    monkeypatch.delenv("NOVIUM_LLAMA_URL", raising=False)
    with mock.patch("urllib.request.urlopen", side_effect=OSError("offline")):
        assert components._llama_release() is None


def test_devtools_without_llama_warns(monkeypatch, capsys):
    monkeypatch.setattr(components, "_llama_release", lambda: None)
    items = components.components_for_devtools()
    assert all(i.name != "llama.cpp" for i in items)
    assert "could not resolve" in capsys.readouterr().err


class _FakeStderr:
    def __init__(self, tty=True):
        self._tty = tty
        self.writes = []

    def isatty(self):
        return self._tty

    def write(self, text):
        self.writes.append(text)

    def flush(self):
        pass


def test_reporter_terminal_paths(monkeypatch):
    import time as _time

    comp = components.Component("cargo", "https://x")
    comp.started = _time.monotonic() - 2.0
    fake = _FakeStderr(tty=True)
    monkeypatch.setattr(components.sys, "stderr", fake)
    report = components._reporter(comp)
    report(5 << 20, 10 << 20)   # MiB/s path with total + ETA + bar
    report(2048, None)          # KiB/s path without total
    assert comp.downloaded == 2048
    text = "".join(fake.writes)
    assert "MiB/s" in text and "ETA" in text
    assert "KiB/s" in text


def test_reporter_quiet_when_not_tty(monkeypatch):
    comp = components.Component("cargo", "https://x")
    fake = _FakeStderr(tty=False)
    monkeypatch.setattr(components.sys, "stderr", fake)
    components._reporter(comp)(1234, 9999)
    assert comp.downloaded == 1234
    assert fake.writes == []


def _fake_download(url, dest, **kwargs):
    from pathlib import Path as _P

    _P(dest).write_bytes(b"payload-bytes")
    if kwargs.get("progress"):
        kwargs["progress"](len(b"payload-bytes"), len(b"payload-bytes"))


def _install_env(tmp_path, monkeypatch, *, download_side_effect=None,
                 exes=("cargo.exe",), precreate_target=False):
    from nupm import downloader, engine

    monkeypatch.setattr(engine, "tools_root", lambda: tmp_path)
    monkeypatch.setattr(engine, "load_manifest", dict)
    saved = {}
    monkeypatch.setattr(engine, "save_manifest",
                        lambda m: saved.update(m))
    monkeypatch.setattr(engine, "extract",
                        lambda src, dst, kind="zip": _extract_touch(dst))
    monkeypatch.setattr(engine, "find_executables",
                        lambda target, names: [target / e for e in exes])
    monkeypatch.setattr(engine, "write_shims",
                        lambda name, xs, scope: [tmp_path / f"{name}.cmd"])
    dl = _fake_download
    if download_side_effect is not None:
        dl = mock.Mock(side_effect=download_side_effect)
    monkeypatch.setattr(downloader, "download", dl)
    monkeypatch.setattr(downloader, "max_bytes_default", lambda: 10 << 30)
    if precreate_target:
        (tmp_path / "cargo" / "1.0").mkdir(parents=True)
        (tmp_path / "cargo" / "1.0" / "stale.txt").write_text("old")
    return saved


def _extract_touch(dst):
    from pathlib import Path as _P

    _P(dst).mkdir(parents=True, exist_ok=True)
    (_P(dst) / "cargo.exe").write_bytes(b"exe")


def test_install_components_empty(tmp_path, capsys):
    assert components.install_components([]) == 1
    assert "nothing to install" in capsys.readouterr().err


def test_install_components_happy_path(tmp_path, monkeypatch, capsys):
    saved = _install_env(tmp_path, monkeypatch, precreate_target=True)
    comp = components.Component("cargo", "https://example.test/cargo.zip",
                                version="1.0")
    rc = components.install_components([comp], jobs=1)
    assert rc == 0
    assert "installed" in capsys.readouterr().out
    entry = saved["cargo"]
    assert entry["version"] == "1.0"
    assert entry["exes"] and entry["shims"]
    assert comp.destination is not None and comp.destination.is_file()


def test_install_components_download_failure(tmp_path, monkeypatch, capsys):
    _install_env(tmp_path, monkeypatch,
                 download_side_effect=OSError("network down"))
    comp = components.Component("cargo", "https://example.test/cargo.zip",
                                version="1.0")
    rc = components.install_components([comp], jobs=1)
    assert rc == 1
    assert "network down" in capsys.readouterr().err


def test_install_components_no_executable(tmp_path, monkeypatch, capsys):
    _install_env(tmp_path, monkeypatch, exes=())
    comp = components.Component("cargo", "https://example.test/cargo.zip",
                                version="1.0")
    rc = components.install_components([comp], jobs=1)
    assert rc == 1
    assert "no executable found" in capsys.readouterr().err
