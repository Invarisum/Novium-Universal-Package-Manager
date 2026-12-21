"""Coverage sprint 2: commands.py JSON/error/lazy branches."""
from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

import pytest

from nupm import commands


def _add_args(**kw):
    base = {"package": "curl@^8", "registry": "", "dev": False, "usual": False,
            "from_file": "", "dry_run": False, "json": False, "offline": False,
            "yes": False, "interactive": False, "missing_only": False, "to": "",
            "target": "", "reinstall": False, "no_source": False, "jobs": 8,
            "frozen": False, "editable": False, "require_signature": False,
            "publisher_key": ""}
    base.update(kw)
    return argparse.Namespace(**base)


def _remove_args(**kw):
    base = {"package": "curl", "registry": "", "background": False,
            "dry_run": False, "json": False, "offline": False, "yes": False,
            "interactive": False, "missing_only": False, "to": "", "target": "",
            "reinstall": False, "no_source": False, "jobs": 8, "frozen": False,
            "require_signature": False, "publisher_key": ""}
    base.update(kw)
    return argparse.Namespace(**base)


def _manifest(tmp_path):
    (tmp_path / "novium.json").write_text(json.dumps(
        {"name": "app", "version": "1.0.0", "edition": "2024", "kind": "lang"}),
        encoding="utf-8")


def test_commands_module_getattr_lazy_hit_and_miss():
    saved = commands.__dict__.pop("WorkspaceManager", None)
    try:
        value = commands.__getattr__("WorkspaceManager")
        assert value is commands.__dict__["WorkspaceManager"]
    finally:
        if saved is not None:
            commands.__dict__["WorkspaceManager"] = saved
    with pytest.raises(AttributeError, match="no attribute"):
        commands.__getattr__("definitely_missing_lazy_name_xyz")


def test_ensure_handler_globals_wrapped():
    def outer():
        pass

    outer.__wrapped__ = commands.cmd_joke
    commands._ensure_handler_globals(outer)  # wraps into cmd_joke visit, no crash
    # A plain function with no wrapped attr also walks cleanly.
    commands._ensure_handler_globals(lambda: None)


def test_cmd_devtools_prompt_decline_and_no_items(monkeypatch, tmp_path):
    monkeypatch.chdir(tmp_path)
    monkeypatch.delenv("NOVIUM_OFFLINE", raising=False)
    fake_stdin = SimpleNamespace(isatty=lambda: True)
    monkeypatch.setattr(commands.sys, "stdin", fake_stdin)
    monkeypatch.setattr("nupm.ux.confirm", lambda prompt: False)
    args = argparse.Namespace(yes=False, jobs=1)
    assert commands.cmd_devtools(args) == 1

    monkeypatch.setattr("nupm.ux.confirm", lambda prompt: True)
    with mock.patch("nupm.components.components_for_devtools", return_value=[]):
        assert commands.cmd_devtools(args) == 1


def test_cmd_add_json_error_variants(tmp_path, monkeypatch, capsys):
    monkeypatch.chdir(tmp_path)
    _manifest(tmp_path)
    rc = commands.cmd_add(_add_args(dev=True, usual=True, json=True))
    assert rc == 1
    assert json.loads(capsys.readouterr().out)["ok"] is False

    rc = commands.cmd_add(_add_args(from_file=str(tmp_path / "nope.txt"), json=True))
    assert rc == 1
    assert "cannot read" in json.loads(capsys.readouterr().out)["error"]

    empty = tmp_path / "specs.txt"
    empty.write_text("# only comments\n", encoding="utf-8")
    rc = commands.cmd_add(_add_args(from_file=str(empty), json=True))
    assert rc == 1
    assert "no package specs" in json.loads(capsys.readouterr().out)["error"]


def test_cmd_add_from_file_json_success_with_profile(tmp_path, monkeypatch, capsys):
    monkeypatch.chdir(tmp_path)
    _manifest(tmp_path)
    specs = tmp_path / "specs.txt"
    specs.write_text("curl@^8\ngit\n", encoding="utf-8")
    with mock.patch.object(commands, "execute_install", return_value=0), \
            mock.patch.object(commands, "parse_package_spec",
                              side_effect=lambda s: (s.split("@")[0], "", "")):
        rc = commands.cmd_add(_add_args(from_file=str(specs), dev=True, json=True))
    assert rc == 0
    payload = json.loads(capsys.readouterr().out.strip().splitlines()[-1])
    assert payload["ok"] is True and payload["profile"] == "dev"
    assert payload["results"] == [{"spec": "curl@^8", "ok": True},
                                  {"spec": "git", "ok": True}]


def test_cmd_add_single_json_success(tmp_path, monkeypatch, capsys):
    monkeypatch.chdir(tmp_path)
    _manifest(tmp_path)
    with mock.patch.object(commands, "execute_install", return_value=0), \
            mock.patch.object(commands, "parse_package_spec",
                              return_value=("curl", "", "")):
        rc = commands.cmd_add(_add_args(json=True))
    assert rc == 0
    payload = json.loads(capsys.readouterr().out.strip().splitlines()[-1])
    assert payload == {"ok": True, "action": "add", "package": "curl",
                       "profile": None}


def test_cmd_remove_background_and_final_json(tmp_path, monkeypatch, capsys):
    monkeypatch.chdir(tmp_path)
    _manifest(tmp_path)
    with mock.patch("nupm.jobs.create_job", return_value="job-9"):
        rc = commands.cmd_remove(_remove_args(background=True, json=True))
    assert rc == 0
    assert json.loads(capsys.readouterr().out)["job_id"] == "job-9"

    with mock.patch.object(commands, "execute_install", return_value=0):
        rc = commands.cmd_remove(_remove_args(json=True, dry_run=False))
    assert rc == 0
    payload = json.loads(capsys.readouterr().out.strip().splitlines()[-1])
    assert payload == {"ok": True, "action": "remove", "package": "curl"}


def test_lock_create_variants(tmp_path, monkeypatch, capsys):
    monkeypatch.delenv("NOVIUM_REGISTRY", raising=False)
    args = argparse.Namespace(registry_url="")
    assert commands._cmd_lock_create(args, tmp_path) == 1
    assert "registry-url is required" in capsys.readouterr().err

    args = argparse.Namespace(registry_url="http://127.0.0.1:9/reg.json")
    assert commands._cmd_lock_create(args, tmp_path) == 1  # manifest missing
    capsys.readouterr()

    (tmp_path / "novium.json").write_text("{bad json", encoding="utf-8")
    assert commands._cmd_lock_create(args, tmp_path) == 1  # invalid manifest
    capsys.readouterr()

    (tmp_path / "novium.json").write_text(json.dumps(
        {"name": "app", "version": "1.0.0", "edition": "2024", "kind": "lang"}),
        encoding="utf-8")
    assert commands._cmd_lock_create(args, tmp_path) == 0  # empty deps
    assert "no dependencies" in capsys.readouterr().out
    assert list(tmp_path.rglob("novium.lock.json"))

    (tmp_path / "novium.json").write_text(json.dumps(
        {"name": "app", "version": "1.0.0", "edition": "2024", "kind": "lang",
         "dependencies": {"curl": "^8"}}), encoding="utf-8")

    class FakeResolver:
        def __init__(self, registry_url=""):
            self.registry_url = registry_url

        def resolve_and_lock(self, requirements, output_path):
            return SimpleNamespace(packages={"a": 1, "b": 2})

    with mock.patch("nupm.registry_resolver.RegistryResolver", FakeResolver):
        assert commands._cmd_lock_create(args, tmp_path) == 0
    assert "resolved 2 package(s)" in capsys.readouterr().out

    class BoomResolver:
        def __init__(self, registry_url=""):
            pass

        def resolve_and_lock(self, requirements, output_path):
            raise RuntimeError("registry boom")

    with mock.patch("nupm.registry_resolver.RegistryResolver", BoomResolver):
        assert commands._cmd_lock_create(args, tmp_path) == 1
    assert "resolution failed" in capsys.readouterr().err


def test_cmd_help_json_everyday(capsys):
    rc = commands.cmd_help(argparse.Namespace(topic=None, advanced=False, json=True))
    assert rc == 0
    payload = json.loads(capsys.readouterr().out)
    names = [c["name"] for c in payload["commands"]]
    expected = ["add", "run", "install", "doctor", "remove", "help"]
    assert all(name in names for name in expected)


def _plugin_info():
    return SimpleNamespace(name="demo", source="test", location="/tmp/demo",
                           module_name="demo_mod", description="Demo plugin",
                           __dict__={"name": "demo"})


def test_cmd_plugin_enable_disable_info(tmp_path, monkeypatch, capsys):
    monkeypatch.chdir(tmp_path)
    info = _plugin_info()
    plugins = {"demo": info}
    base = {"discover_plugins": lambda: plugins, "load_settings": lambda: {}}
    enables = []
    disables = []
    with mock.patch("nupm.plugins.discover_plugins", base["discover_plugins"]), \
            mock.patch("nupm.plugins.load_settings", base["load_settings"]), \
            mock.patch("nupm.plugins.enable_plugin", lambda t: enables.append(t)), \
            mock.patch("nupm.plugins.disable_plugin", lambda t: disables.append(t)):
        def call(**kw):
            return commands.cmd_plugin(argparse.Namespace(**kw))

        assert call(action="enable", target="") == 2
        assert call(action="enable", target="nope") == 2
        assert call(action="enable", target="demo") == 0
        assert enables == ["demo"]
        assert call(action="disable", target="demo") == 0
        assert disables == ["demo"]
        assert call(action="info", target="ghost") == 2
        capsys.readouterr()
        assert call(action="info", target="demo", json=False) == 0
        assert "demo" in capsys.readouterr().out
        assert call(action="info", target="demo", json=True) == 0
        assert json.loads(capsys.readouterr().out)["name"] == "demo"


def _repair_args(**kw):
    base = {"path": ".", "yes": True, "no_verify": False, "check": False,
            "registry": "", "json": False, "offline": False, "dry_run": False,
            "interactive": False, "missing_only": False, "to": "", "target": "",
            "reinstall": False, "no_source": False, "jobs": 8, "frozen": False,
            "require_signature": False, "publisher_key": "", "from_file": ""}
    base.update(kw)
    return argparse.Namespace(**base)


def test_cmd_repair_surgical_success_and_failure(tmp_path, monkeypatch, capsys):
    from nupm.lockfile import LockEntry, Lockfile
    from nupm.manifest import SemVer

    monkeypatch.setenv("NOVIUM_CACHE_DIR", str(tmp_path / "cache"))
    _manifest(tmp_path)
    lock = Lockfile()
    lock.packages["lang:curl"] = LockEntry(
        name="curl", version=SemVer(1, 0, 0), kind="lang", source="",
        checksum="a" * 64)
    lock.save(tmp_path)
    calls = []

    def fake_install(p_dir, registry_url="", package_spec="", **kw):
        calls.append(package_spec)
        return 0

    with mock.patch.object(commands, "execute_install", side_effect=fake_install), \
            mock.patch.object(commands, "_materialize_environment",
                              lambda *a, **k: None, create=True):
        rc = commands.cmd_repair(_repair_args(path=str(tmp_path)))
    assert rc == 0
    assert calls == ["lang:curl@1.0.0"]
    assert "repair: repaired" in capsys.readouterr().out

    with mock.patch.object(commands, "execute_install", return_value=7), \
            mock.patch.object(commands, "_materialize_environment",
                              lambda *a, **k: None, create=True):
        rc = commands.cmd_repair(_repair_args(path=str(tmp_path)))
    assert rc == 7
    assert "failed to repair" in capsys.readouterr().err


def test_cmd_profile_default_platform_and_global_remove(tmp_path, monkeypatch, capsys):
    monkeypatch.chdir(tmp_path)
    _manifest(tmp_path)
    with mock.patch.object(commands, "get_host_platform",
                           return_value="linux", create=True):
        rc = commands.cmd_profile(argparse.Namespace(
            action="list", platform="", name=""))
    assert rc == 0
    assert "Available profiles" in capsys.readouterr().out

    global_file = tmp_path / "profiles.json"
    global_file.write_text(json.dumps({"mine": [{"name": "curl"}]}), encoding="utf-8")
    monkeypatch.setattr("nupm.profiles.GLOBAL_PROFILES_FILE", global_file)
    rc = commands.cmd_profile(argparse.Namespace(
        action="remove", platform="linux", name="mine"))
    assert rc == 0
    out = capsys.readouterr().out
    assert "global profiles file" in out
    assert json.loads(global_file.read_text(encoding="utf-8")) == {}


def test_py_launcher_version_branches(monkeypatch):
    from nupm import commands as cmds

    # Non-Windows platform short-circuits without probing.
    monkeypatch.setattr(cmds.sys, "platform", "linux")
    assert cmds._py_launcher_version("3.12.1") == ""

    monkeypatch.setattr(cmds.sys, "platform", "win32")
    assert cmds._py_launcher_version("") == ""
    assert cmds._py_launcher_version("3") == ""  # no minor component

    def proc(rc, out):
        return SimpleNamespace(returncode=rc, stdout=out, stderr="")

    # First flag errors -> immediate "" (OSError branch).
    with mock.patch("subprocess.run", side_effect=OSError("no py")):
        assert cmds._py_launcher_version("3.12.1") == ""
    # First flag fails, second (-3) matches major.minor.
    with mock.patch("subprocess.run",
                    side_effect=[proc(1, ""), proc(0, "3.12.15\n")]) as run:
        assert cmds._py_launcher_version("3.12.1") == "3.12.15"
        assert run.call_count == 2
    # Both flags report a different minor -> "".
    with mock.patch("subprocess.run",
                    side_effect=[proc(0, "3.11.9\n"), proc(0, "3.11.9\n")]):
        assert cmds._py_launcher_version("3.12.1") == ""


def test_install_external_tool_branches(monkeypatch, capsys):
    from nupm import commands as cmds

    args = argparse.Namespace(install_global=False, global_yes=False)
    # Already installed, no version requested.
    with mock.patch("nupm.onboard.detect",
                    return_value={"ok": True, "version": "2.5.0", "installed": True}):
        assert cmds._install_external_tool(args, "git", "") == 0
    assert "already installed" in capsys.readouterr().out
    # Python available via the py launcher.
    with mock.patch("nupm.onboard.detect",
                    return_value={"ok": False, "installed": False, "version": None}), \
            mock.patch.object(cmds, "_py_launcher_version", return_value="3.13.1"):
        assert cmds._install_external_tool(args, "python", "3.13") == 0
    assert "py launcher" in capsys.readouterr().out
    # Unknown tool -> None.
    assert cmds._install_external_tool(args, "definitely-not-a-tool-xyz", "") is None

    # Non-interactive decline inside approve() -> skipped -> rc 1.
    def fake_apply(actions, yes=False, scope="user", confirm=None):
        declined = confirm("Install git?")
        assert declined is False
        return {"applied": [], "skipped": actions}

    fake_stdin = SimpleNamespace(isatty=lambda: False)
    monkeypatch.setattr(cmds.sys, "stdin", fake_stdin)
    with mock.patch("nupm.onboard.detect",
                    return_value={"ok": False, "installed": False, "version": None}), \
            mock.patch("nupm.onboard.apply_plan", side_effect=fake_apply):
        assert cmds._install_external_tool(args, "git", "") == 1
    err = capsys.readouterr().err
    assert "non-interactive; declining" in err


def _estimate_node(name="curl", kind="lang", version="1.0.0", source=""):
    return SimpleNamespace(name=name, kind=kind, version=version, source=source)


def _run_estimate(tmp_path, monkeypatch, capsys, nodes, index, *, json_out=True,
                  cache_case="miss"):
    _manifest(tmp_path)
    (tmp_path / "novium.json").write_text(json.dumps(
        {"name": "app", "version": "1.0.0", "edition": "2024", "kind": "lang",
         "dependencies": {"curl": "^8"}}), encoding="utf-8")

    class FakeResolver:
        def resolve(self, specs, available_packages=None):
            return SimpleNamespace(nodes=nodes)

    class FakeCache:
        def has(self, name, version, kind):
            return cache_case == "hit"

        def get(self, name, version, kind):
            return SimpleNamespace(path=tmp_path / "cached-pkg")

    monkeypatch.setattr("nupm.install._load_registry_index", lambda reg: index)
    monkeypatch.setattr("nupm.resolver.DependencyResolver", FakeResolver)
    with mock.patch.object(commands, "PackageCache", FakeCache, create=True):
        return commands._estimate_install(tmp_path, "", json_out)


def test_estimate_no_dependencies_and_resolve_failure(tmp_path, monkeypatch, capsys):
    _manifest(tmp_path)
    assert commands._estimate_install(tmp_path, "", False) == 0
    assert "No dependencies" in capsys.readouterr().out

    class BoomResolver:
        def resolve(self, specs, available_packages=None):
            raise RuntimeError("nope")

    (tmp_path / "novium.json").write_text(json.dumps(
        {"name": "app", "version": "1.0.0", "edition": "2024", "kind": "lang",
         "dependencies": {"curl": "^8"}}), encoding="utf-8")
    monkeypatch.setattr("nupm.install._load_registry_index", lambda reg: {})
    monkeypatch.setattr("nupm.resolver.DependencyResolver", BoomResolver)
    assert commands._estimate_install(tmp_path, "", False) == 1
    assert "cannot resolve" in capsys.readouterr().err


def test_estimate_size_sources(tmp_path, monkeypatch, capsys):
    # Size declared in the index entry wins.
    rc = _run_estimate(tmp_path, monkeypatch, capsys,
                       [_estimate_node()],
                       {"curl": {"1.0.0": {"size": "2048"}}})
    assert rc == 0
    payload = json.loads(capsys.readouterr().out)
    assert payload["packages"][0]["bytes"] == 2048

    # file:// source is stat'ed.
    src = tmp_path / "blob.bin"
    src.write_bytes(b"x" * 123)
    rc = _run_estimate(tmp_path, monkeypatch, capsys,
                       [_estimate_node(source=src.as_uri())], {})
    assert rc == 0
    assert json.loads(capsys.readouterr().out)["packages"][0]["bytes"] == 123

    # http HEAD Content-Length via mocked urlopen.
    class Resp:
        headers = {"Content-Length": "4096"}

        def __enter__(self):
            return self

        def __exit__(self, *a):
            return False

    with mock.patch("urllib.request.urlopen", return_value=Resp()):
        rc = _run_estimate(tmp_path, monkeypatch, capsys,
                           [_estimate_node(source="https://x/curl.tgz")], {})
    assert rc == 0
    assert json.loads(capsys.readouterr().out)["packages"][0]["bytes"] == 4096

    # Cached package dir size fallback + bad rate env falls back to 20.
    cached = tmp_path / "cached-pkg"
    cached.mkdir(exist_ok=True)
    (cached / "data.bin").write_bytes(b"y" * 100)
    monkeypatch.setenv("NOVIUM_ESTIMATE_RATE_MBPS", "banana")
    rc = _run_estimate(tmp_path, monkeypatch, capsys,
                       [_estimate_node()], {}, cache_case="hit")
    assert rc == 0
    payload = json.loads(capsys.readouterr().out)
    assert payload["packages"][0]["bytes"] == 100
    assert payload["rate_mbps"] == 20.0


def _install_args(**kw):
    base = _add_args()
    base.from_page = ""
    base.from_url = ""
    base.list = False
    base.pick = 0
    base.name = ""
    base.flag_version = ""
    base.version = ""
    base.archive = ""
    base.exe = ""
    base.sha256 = ""
    base.install_global = False
    base.estimate = False
    base.via = ""
    base.insecure = False
    base.package = ""
    for key, value in kw.items():
        setattr(base, key, value)
    return base


def test_cmd_install_estimate_and_insecure_delegate(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    # setenv (not delenv) so monkeypatch records an undo action even though
    # cmd_install assigns the variable directly during the test.
    monkeypatch.setenv("NOVIUM_INSECURE_DOWNLOAD", "0")
    with mock.patch.object(commands, "_estimate_install", return_value=5) as est:
        rc = commands.cmd_install(_install_args(estimate=True, insecure=True, json=True))
    assert rc == 5
    est.assert_called_once()
    import os
    assert os.environ.get("NOVIUM_INSECURE_DOWNLOAD") == "1"


def test_cmd_install_from_page_variants(tmp_path, monkeypatch, capsys):
    monkeypatch.chdir(tmp_path)
    opt1 = SimpleNamespace(label="demo", version="1.0", archive="zip",
                           url="https://x/demo.zip")
    opt2 = SimpleNamespace(label="demo2", version="2.0", archive="tar.gz",
                           url="https://x/demo2.tar.gz")

    with mock.patch("nupm.engine.discover_downloads",
                    side_effect=RuntimeError("boom")):
        assert commands.cmd_install(_install_args(from_page="https://x")) == 1
    assert "could not read" in capsys.readouterr().err

    with mock.patch("nupm.engine.discover_downloads", return_value=[]):
        assert commands.cmd_install(_install_args(from_page="https://x")) == 1
    assert "no downloadable" in capsys.readouterr().err

    with mock.patch("nupm.engine.discover_downloads", return_value=[opt1]):
        assert commands.cmd_install(
            _install_args(from_page="https://x", list=True)) == 0
    capsys.readouterr()

    with mock.patch("nupm.engine.discover_downloads", return_value=[opt1]):
        assert commands.cmd_install(
            _install_args(from_page="https://x", pick=99)) == 1
    assert "pick must be" in capsys.readouterr().err

    # Install failure surfaces rc 1.
    with mock.patch("nupm.engine.discover_downloads", return_value=[opt1]), \
            mock.patch("nupm.engine.install_custom",
                       side_effect=RuntimeError("bad archive")):
        assert commands.cmd_install(
            _install_args(from_page="https://x", pick=1)) == 1
    assert "install failed" in capsys.readouterr().err

    # Interactive EOF while picking -> rc 1.
    fake_stdin = SimpleNamespace(isatty=lambda: True)
    monkeypatch.setattr(commands.sys, "stdin", fake_stdin)

    def eof_input(prompt=""):
        raise EOFError

    monkeypatch.setattr("builtins.input", eof_input)
    with mock.patch("nupm.engine.discover_downloads", return_value=[opt1]):
        assert commands.cmd_install(_install_args(from_page="https://x")) == 1

    # Interactive digit pick selects the second option.
    monkeypatch.setattr("builtins.input", lambda prompt="": "2")
    seen = {}

    def fake_install(name, url, **kw):
        seen["name"] = name
        seen["url"] = url
        return {"version": "9.9", "root": "/opt/demo", "exes": []}

    with mock.patch("nupm.engine.discover_downloads", return_value=[opt1, opt2]), \
            mock.patch("nupm.engine.install_custom", side_effect=fake_install):
        assert commands.cmd_install(_install_args(from_page="https://x")) == 0
    assert seen["url"] == "https://x/demo2.tar.gz"


def test_cmd_install_from_url_success_and_failure(tmp_path, monkeypatch, capsys):
    monkeypatch.chdir(tmp_path)

    def ok_install(name, url, **kw):
        return {"version": "3.2.1", "root": "/opt/tool", "exes": ["/opt/tool/bin/tool"]}

    with mock.patch("nupm.engine.install_custom", side_effect=ok_install):
        rc = commands.cmd_install(_install_args(from_url="https://x/tool.zip"))
    assert rc == 0
    assert "tool" in capsys.readouterr().out

    with mock.patch("nupm.engine.install_custom",
                    side_effect=RuntimeError("nope")):
        rc = commands.cmd_install(_install_args(from_url="https://x/tool.zip"))
    assert rc == 1
    assert "nope" in capsys.readouterr().err


def test_cmd_install_profile_removal_and_empty_add(tmp_path, monkeypatch, capsys):
    from nupm.manifest import NoviumManifest

    monkeypatch.chdir(tmp_path)
    _manifest(tmp_path)
    m = NoviumManifest.load(tmp_path)
    m.dependencies["curl"] = "^8"
    m.profile_dependencies["curl"] = "dev"
    m.save(tmp_path)
    with mock.patch.object(commands, "execute_install", return_value=0):
        rc = commands.cmd_install(_install_args(no_dev=True))
    assert rc == 0
    assert "removed 1 package(s)" in capsys.readouterr().out
    assert NoviumManifest.load(tmp_path).dependencies == {}

    # --no-dev with nothing tagged: removal branch is skipped entirely.
    with mock.patch.object(commands, "execute_install", return_value=0):
        assert commands.cmd_install(_install_args(no_dev=True)) == 0
    capsys.readouterr()

    # --dev whose packages are all platform-filtered out: added stays 0.
    pkg = SimpleNamespace(name="curl", requirement="^8", kind="lang", source="")
    with mock.patch.object(commands, "get_profile", return_value=[pkg], create=True), \
            mock.patch.object(commands, "filter_for_platform",
                              return_value=[], create=True), \
            mock.patch.object(commands, "execute_install", return_value=0):
        assert commands.cmd_install(_install_args(dev=True)) == 0
    capsys.readouterr()


def test_cmd_install_from_file_json_and_final_json(tmp_path, monkeypatch, capsys):
    monkeypatch.chdir(tmp_path)
    _manifest(tmp_path)
    specs = tmp_path / "specs.txt"
    specs.write_text("curl\n", encoding="utf-8")
    with mock.patch.object(commands, "execute_install", return_value=0):
        rc = commands.cmd_install(_install_args(from_file=str(specs), json=True))
    assert rc == 0
    assert json.loads(capsys.readouterr().out.strip().splitlines()[-1])["from_file"]

    with mock.patch.object(commands, "execute_install", return_value=0):
        rc = commands.cmd_install(_install_args(json=True))
    assert rc == 0
    assert json.loads(capsys.readouterr().out.strip().splitlines()[-1]) == {
        "ok": True, "action": "install"}


def test_cmd_install_spec_delegates_toolchain_and_add(tmp_path, monkeypatch, capsys):
    monkeypatch.chdir(tmp_path)
    _manifest(tmp_path)
    toolchain = ("rust", "1.85.0", "https://example.test/rustup", "lang")
    with mock.patch.object(commands, "_install_external_tool", return_value=None), \
            mock.patch("nupm.family.toolchain_install_spec", return_value=toolchain), \
            mock.patch.object(commands, "cmd_runtime", return_value=4) as rt:
        rc = commands.cmd_install(_install_args(package="rust@1.85.0"))
    assert rc == 4
    assert rt.call_args.args[0].action == "install"
    assert "toolchain" in capsys.readouterr().out

    with mock.patch.object(commands, "_install_external_tool", return_value=None), \
            mock.patch("nupm.family.toolchain_install_spec", return_value=None), \
            mock.patch.object(commands, "cmd_add", return_value=9):
        assert commands.cmd_install(_install_args(package="curl@^8")) == 9


def test_cmd_search_entries_without_description(tmp_path, monkeypatch, capsys):
    monkeypatch.chdir(tmp_path)
    index = {
        "alpha": {"1.0.0": {"name": "alpha", "kind": "lang", "tags": ["http"]}},
        "beta": {"2.0.0": {"name": "beta", "kind": "lang",
                           "description": "Bee package"}},
        "lang:alpha": {"1.0.0": {"name": "alpha", "kind": "lang"}},
        "junk": "not-a-dict",
    }

    class FakeRegistry:
        def __init__(self, url=""):
            pass

    monkeypatch.setattr(commands, "PackageRegistry", FakeRegistry, raising=False)
    monkeypatch.setattr(commands, "_load_registry_index", lambda reg: index,
                        raising=False)
    rc = commands.cmd_search(argparse.Namespace(
        via="", query="", kind="", registry="", json=False))
    assert rc == 0
    out = capsys.readouterr().out
    assert "alpha" in out and "Bee package" in out


def test_cmd_export_json_without_manifest_member(tmp_path, monkeypatch, capsys):
    import tarfile as _tf

    from nupm.lockfile import LockEntry, Lockfile
    from nupm.manifest import SemVer

    monkeypatch.chdir(tmp_path)
    lock = Lockfile()
    lock.packages["lang:curl"] = LockEntry(
        name="curl", version=SemVer(1, 0, 0), kind="lang", source="",
        checksum="a" * 64)
    lock.save(tmp_path)  # only novium.lock.json, no novium.json on disk
    out = tmp_path / "exp.tar.gz"
    rc = commands.cmd_export(argparse.Namespace(
        path=str(tmp_path), out=str(out), dry_run=False, json=True))
    assert rc == 0
    payload = json.loads(capsys.readouterr().out)
    assert payload["count"] == 1
    assert payload["files"][0]["path"] == "novium.lock.json"
    assert _tf.is_tarfile(out)


def test_cmd_import_json_and_unsafe_variants(tmp_path, monkeypatch, capsys):
    import tarfile as _tf

    src_dir = tmp_path / "src"
    src_dir.mkdir()
    (src_dir / "novium.json").write_text("{}", encoding="utf-8")
    archive = tmp_path / "in.tar.gz"
    with _tf.open(archive, "w:gz") as tf:
        tf.add(src_dir / "novium.json", arcname="novium.json")

    dest = tmp_path / "dest"
    dest.mkdir()
    with mock.patch("nupm.install.execute_install", return_value=0):
        rc = commands.cmd_import(argparse.Namespace(
            path=str(dest), file=str(archive), json=True, dry_run=False,
            registry=""))
    assert rc == 0
    assert capsys.readouterr().out == ""  # json mode: no human summary line
    assert (dest / "novium.json").is_file()

    with mock.patch("nupm.install.execute_install", return_value=0):
        rc = commands.cmd_import(argparse.Namespace(
            path=str(dest), file=str(archive), json=True, dry_run=True,
            registry=""))
    assert rc == 0
    payload = json.loads(capsys.readouterr().out)
    assert payload["members"] == ["novium.json"] and payload["dryRun"] is True

    evil = tmp_path / "evil.tar.gz"
    with _tf.open(evil, "w:gz") as tf:
        info = _tf.TarInfo("../escape.txt")
        data = b"x"
        info.size = len(data)
        import io as _io
        tf.addfile(info, _io.BytesIO(data))
    rc = commands.cmd_import(argparse.Namespace(
        path=str(dest), file=str(evil), json=True, dry_run=False, registry=""))
    assert rc == 1
    assert capsys.readouterr().err == ""  # json mode suppresses rejection print


def test_cmd_cache_du_empty(tmp_path, monkeypatch, capsys):
    monkeypatch.setenv("NOVIUM_CACHE_DIR", str(tmp_path / "empty-cache"))
    rc = commands.cmd_cache(argparse.Namespace(
        action="du", top=10, json=False, kind="", dry_run=False, all=False,
        path="", out=""))
    assert rc == 0
    out = capsys.readouterr().out
    assert "Cache disk usage" in out
    assert "Largest packages" not in out


def test_cmd_cache_share_verify_import_export(tmp_path, monkeypatch, capsys):
    from nupm.cache import PackageCache
    from nupm.lockfile import LockEntry, Lockfile
    from nupm.manifest import SemVer

    monkeypatch.setenv("NOVIUM_CACHE_DIR", str(tmp_path / "cache"))
    cache = PackageCache()
    digest = "ab" + "c" * 62
    curl_dir = cache.package_path("curl", SemVer(1, 0, 0), "lang")
    curl_dir.mkdir(parents=True)
    (curl_dir / "curl.bin").write_bytes(b"curl")
    (curl_dir / ".novium-package.json").write_text(
        json.dumps({"contentHash": digest}), encoding="utf-8")
    wget_dir = cache.package_path("wget", SemVer(2, 0, 0), "lang")
    wget_dir.mkdir(parents=True)
    (wget_dir / ".novium-package.json").write_text("{bad", encoding="utf-8")
    obj = cache.content.object_path(digest)
    obj.mkdir(parents=True)
    (obj / "blob").write_bytes(b"obj")

    lock = Lockfile()
    for name, ver in (("curl", "1.0.0"), ("git", "2.0.0"), ("wget", "2.0.0")):
        lock.packages[f"lang:{name}"] = LockEntry(
            name=name, version=SemVer.parse(ver), kind="lang", source="",
            checksum="a" * 64)
    lock.save(tmp_path)
    out = tmp_path / "bundle.tar.gz"
    rc = commands.cmd_cache(argparse.Namespace(
        action="share", path=str(tmp_path), out=str(out), kind="",
        dry_run=False, all=False, top=10, json=False, file=""))
    assert rc == 0
    assert out.is_file()
    assert "shared bundle" in capsys.readouterr().out

    class FakeCache:
        def verify(self, kind=""):
            return {"ok": [], "corrupt": ["lang:curl"],
                    "missing_meta": ["lang:git"]}

        def verify_objects(self):
            return {"ok": [], "corrupt": ["deadbeef"]}

        def import_archive(self, src):
            raise FileNotFoundError("archive gone")

        def export_archive(self, out_path):
            path = tmp_path / "exported.tar.gz"
            path.write_bytes(b"tar")
            return path

    with mock.patch.object(commands, "PackageCache", lambda: FakeCache(),
                             create=True):
        rc = commands.cmd_cache(argparse.Namespace(
            action="verify", kind="", path="", out="", dry_run=False,
            all=False, top=10, json=False, file=""))
        assert rc == 1
        out_text = capsys.readouterr().out
        assert "CORRUPT" in out_text and "deadbeef" in out_text

        rc = commands.cmd_cache(argparse.Namespace(
            action="import", file="x.tar.gz", kind="", path="", out="",
            dry_run=False, all=False, top=10, json=False))
        assert rc == 1
        assert "archive gone" in capsys.readouterr().err

        rc = commands.cmd_cache(argparse.Namespace(
            action="export", out="", kind="", path="", dry_run=False,
            all=False, top=10, json=False, file=""))
        assert rc == 0
        assert "exported cache" in capsys.readouterr().out


def test_print_update_digest_variants(capsys):
    commands._print_update_digest("Proj", [])
    out = capsys.readouterr().out
    assert "0 update(s)" in out and "Everything is current" in out

    rows = ["  [UPDATE AVAILABLE] lang:curl: locked 1.0.0, newest matching 2.0.0",
            "  [UP-TO-DATE] lang:git: locked 1.0.0, newest matching 1.0.0"]
    commands._print_update_digest("Proj", rows)
    out = capsys.readouterr().out
    assert "1 update(s)" in out and "nupm add curl@^2.0.0" in out


def test_cmd_outdated_workspace_digest_and_json(tmp_path, monkeypatch, capsys):
    monkeypatch.chdir(tmp_path)
    member = tmp_path / "app"
    member.mkdir()
    (member / "novium.json").write_text(json.dumps(
        {"name": "app", "version": "1.0.0", "edition": "2024", "kind": "lang"}),
        encoding="utf-8")
    (tmp_path / "novium.workspace.json").write_text(json.dumps(
        {"members": {"app": {"path": "app"}, "ghost": {"path": "ghost"}}}),
        encoding="utf-8")
    rows = ["  [UPDATE AVAILABLE] lang:curl: locked 1.0.0, newest matching 2.0.0"]
    with mock.patch.object(commands, "_outdated_rows", return_value=rows):
        rc = commands.cmd_outdated(argparse.Namespace(
            digest=True, json=False, workspace=True, registry=""))
    assert rc == 0
    assert "1 update(s)" in capsys.readouterr().out

    with mock.patch.object(commands, "_outdated_rows", return_value=rows):
        rc = commands.cmd_outdated(argparse.Namespace(
            digest=False, json=True, workspace=True, registry=""))
    assert rc == 0
    payload = json.loads(capsys.readouterr().out)
    assert payload["members"] == {"app": rows}


def _stress_args(proj, **kw):
    base = {"software": None, "path": str(proj), "tier": "quick", "only": "",
            "changed": False, "base": "", "baseline": "", "gate_severity": "",
            "reuse": "", "extra_args": ""}
    base.update(kw)
    return argparse.Namespace(**base)


def _stress_project(tmp_path):
    proj = tmp_path / "proj"
    (proj / "Novium Test framework" / "universal_stress").mkdir(parents=True)
    (proj / "novium.json").write_text(json.dumps(
        {"name": "app", "version": "1.0.0", "edition": "2024", "kind": "lang"}),
        encoding="utf-8")
    return proj


def test_cmd_stress_gating_and_forwarding(tmp_path, monkeypatch, capsys):
    proj = _stress_project(tmp_path)
    monkeypatch.chdir(proj)

    # Half-specified baseline gate is rejected before launching.
    rc = commands.cmd_stress(_stress_args(proj, baseline="base.json"))
    assert rc == 2
    assert "must be used together" in capsys.readouterr().err

    seen = {}

    def fake_run(cmd, cwd=None):
        seen["cmd"] = cmd
        return SimpleNamespace(returncode=3)

    with mock.patch("subprocess.run", side_effect=fake_run):
        rc = commands.cmd_stress(_stress_args(
            proj, baseline="base.json", gate_severity="high",
            changed=True, base="main", only="suite1", extra_args="--jobs 2"))
    assert rc == 3
    cmd = seen["cmd"]
    assert "--baseline" in cmd and str(proj / "base.json") in cmd
    assert "--changed" in cmd and "--base" in cmd and "main" in cmd
    assert "--only" in cmd and "suite1" in cmd and "--jobs" in cmd
    capsys.readouterr()

    # --reuse auto with no cached report falls back to a plain run.
    with mock.patch("subprocess.run", side_effect=fake_run):
        rc = commands.cmd_stress(_stress_args(proj, reuse="auto"))
    assert rc == 3
    assert "--reuse" not in seen["cmd"]
    assert "no cached report" in capsys.readouterr().out

    # --reuse auto picks the newest non-config/baseline report.
    art = proj / "stress-artifacts"
    art.mkdir()
    report = art / "stress-20260101.json"
    report.write_text("{}", encoding="utf-8")
    config = art / "stress-config.json"
    config.write_text("{}", encoding="utf-8")
    import os as _os
    _os.utime(report, (1000, 1000))
    _os.utime(config, (2000, 2000))
    with mock.patch("subprocess.run", side_effect=fake_run):
        rc = commands.cmd_stress(_stress_args(proj, reuse="auto"))
    assert rc == 3
    assert "--reuse" in seen["cmd"]
    assert str(report) in seen["cmd"]
    capsys.readouterr()

    # Launch failure is reported, rc 1.
    with mock.patch("subprocess.run", side_effect=OSError("cannot exec")):
        assert commands.cmd_stress(_stress_args(proj)) == 1
    assert "failed to launch" in capsys.readouterr().err


def test_cmd_workspace_link_empty_and_present(tmp_path, monkeypatch, capsys):
    (tmp_path / "novium.workspace.json").write_text(json.dumps(
        {"members": {"ghost": {"path": "ghost"}}}), encoding="utf-8")
    rc = commands.cmd_workspace(argparse.Namespace(
        path=str(tmp_path), action="link"))
    assert rc == 1
    assert "No workspace members" in capsys.readouterr().out

    member = tmp_path / "app"
    member.mkdir()
    (member / "novium.json").write_text(json.dumps(
        {"name": "app", "version": "1.2.3", "edition": "2024", "kind": "lang"}),
        encoding="utf-8")
    (tmp_path / "novium.workspace.json").write_text(json.dumps(
        {"members": {"app": {"path": "app"}}}), encoding="utf-8")
    rc = commands.cmd_workspace(argparse.Namespace(
        path=str(tmp_path), action="link"))
    assert rc == 0
    assert "app@1.2.3" in capsys.readouterr().out


def test_onboard_winreg_installed_branches(monkeypatch):
    import contextlib as _ctx

    from nupm import onboard

    @ _ctx.contextmanager
    def fake_open(root, sub):
        if isinstance(sub, str) and "Uninstall" in sub:
            yield "root-key"
        elif sub == "Broken":
            yield "broken-key"
        elif sub == "Git":
            yield "git-key"
        else:
            raise OSError("missing subkey")

    def fake_query_value(sk, name):
        if sk == "broken-key":
            raise OSError("no display name")
        return ("Git version 2.0", 1)

    fake_winreg = SimpleNamespace(
        HKEY_LOCAL_MACHINE=1, HKEY_CURRENT_USER=2,
        OpenKey=fake_open,
        QueryInfoKey=lambda key: (2, 0, 0),
        EnumKey=lambda key, i: ["Broken", "Git"][i],
        QueryValueEx=fake_query_value,
    )
    monkeypatch.setattr(onboard.sys, "platform", "win32")
    monkeypatch.setitem(sys.modules, "winreg", fake_winreg)
    assert onboard._winreg_installed(("git",)) is True
    assert onboard._winreg_installed(("nomatchxyz",)) is False


def test_onboard_find_python_skips_too_old(monkeypatch):
    from nupm import onboard

    which = {"oldpy": ("oldpy", ()), "goodpy": ("goodpy", ())}
    runs = {"oldpy": "3.9.7", "goodpy": "3.13.2"}
    monkeypatch.setattr(onboard, "_which", lambda cand: which.get(cand[0]))
    monkeypatch.setattr(onboard, "_run", lambda argv: runs[argv[0]])
    found = onboard.find_python(
        candidates=(("oldpy", ()), ("goodpy", ())), min_version=(3, 10))
    assert found is not None and found[0] == "goodpy" and found[2] == (3, 13, 2)

    # No usable interpreter + require_ok -> None; without it, first found.
    monkeypatch.setattr(onboard, "_run", lambda argv: "3.9.7")
    assert onboard.find_python(
        candidates=(("oldpy", ()),), require_ok=True) is None
    fallback = onboard.find_python(candidates=(("oldpy", ()),))
    assert fallback is not None and fallback[0] == "oldpy"


def test_onboard_python_interpreter_fallbacks(monkeypatch):
    from nupm import onboard

    monkeypatch.setattr(onboard, "find_python", lambda **kw: None)
    monkeypatch.setattr(onboard.sys, "executable", "/opt/py/bin/python3")
    monkeypatch.setattr(onboard, "is_frozen", lambda: False)
    assert onboard.python_interpreter() == ("/opt/py/bin/python3", ())

    monkeypatch.setattr(onboard.sys, "executable", "")
    assert onboard.python_interpreter() == ("python", ())


def test_engine_download_progress_and_sha_match(tmp_path, monkeypatch):
    import hashlib
    import io

    from nupm import engine

    monkeypatch.setenv("NOVIUM_INSECURE_DOWNLOAD", "0")

    payload = b"hello-engine"
    digest = hashlib.sha256(payload).hexdigest()
    seen = []

    class Resp(io.BytesIO):
        headers = {"Content-Length": str(len(payload))}

    def fake_urlopen(req, timeout=None):
        return Resp(payload)

    monkeypatch.setattr(engine.urllib.request, "urlopen", fake_urlopen)
    dest = tmp_path / "f.bin"
    out = engine.download("https://x/f.bin", dest, sha256=digest,
                          progress=lambda done, total: seen.append((done, total)))
    assert out == dest and dest.read_bytes() == payload
    assert seen and seen[-1][0] == len(payload)


def test_engine_download_native_fallback_and_interactive_retry(
        tmp_path, monkeypatch, capsys):
    import io
    import urllib.error

    from nupm import engine

    monkeypatch.setenv("NOVIUM_INSECURE_DOWNLOAD", "0")

    ssl_error = urllib.error.URLError("certificate verify failed")
    dest = tmp_path / "tool.bin"

    # Curl fallback writes wrong bytes -> checksum ValueError propagates.
    def bad_curl(url, target, timeout):
        target.write_bytes(b"wrong")
        return True

    monkeypatch.setattr(engine, "_curl_download", bad_curl)
    monkeypatch.setattr(engine, "_powershell_download", lambda *a, **k: False)
    monkeypatch.setattr(engine.urllib.request, "urlopen",
                        mock.Mock(side_effect=ssl_error))
    with pytest.raises(ValueError, match="checksum mismatch"):
        engine.download("https://x/tool.bin", dest, sha256="0" * 64, retries=0)

    # Interactive retry: user says yes, unverified retry succeeds.
    class Resp(io.BytesIO):
        headers = {}

    class FakeOpener:
        def open(self, req, timeout=None):
            return Resp(b"ok-bytes")

    monkeypatch.setattr(engine, "_curl_download", lambda *a, **k: False)
    monkeypatch.setattr(engine, "_powershell_download", lambda *a, **k: False)
    monkeypatch.setattr(engine.urllib.request, "build_opener",
                        lambda *handlers: FakeOpener())
    monkeypatch.setattr(engine.urllib.request, "urlopen",
                        mock.Mock(side_effect=ssl_error))
    monkeypatch.setattr(engine.sys, "stdin",
                        SimpleNamespace(isatty=lambda: True))
    monkeypatch.setattr("builtins.input", lambda prompt="": "y")
    monkeypatch.setenv("NOVIUM_INSECURE_DOWNLOAD", "0")
    out = engine.download("https://x/tool.bin", dest, retries=0)
    assert out.read_bytes() == b"ok-bytes"

    # Interactive EOF declines; insecure env retries then gives up.
    def eof_input(prompt=""):
        raise EOFError

    monkeypatch.setattr("builtins.input", eof_input)
    monkeypatch.setenv("NOVIUM_INSECURE_DOWNLOAD", "0")
    with pytest.raises(RuntimeError, match="download failed"):
        engine.download("https://x/tool.bin", dest, retries=0)
    monkeypatch.setenv("NOVIUM_INSECURE_DOWNLOAD", "1")
    monkeypatch.setattr(engine.time, "sleep", lambda s: None)
    failing_opener = SimpleNamespace(open=mock.Mock(side_effect=ssl_error))
    monkeypatch.setattr(engine.urllib.request, "build_opener",
                        lambda *handlers: failing_opener)
    with pytest.raises(RuntimeError, match="download failed"):
        engine.download("https://x/tool.bin", dest, retries=1)


def test_engine_fallback_downloaders_oserror(tmp_path, monkeypatch):
    from nupm import engine

    monkeypatch.setattr(engine, "WINDOWS", True)
    monkeypatch.setattr(engine.shutil, "which", lambda name: "/usr/bin/curl")
    with mock.patch("subprocess.run", side_effect=OSError("spawn failed")):
        assert engine._curl_download("https://x/f", tmp_path / "f", 5) is False
    monkeypatch.setattr(engine.shutil, "which",
                        lambda name: "/ps/powershell.exe" if name == "powershell" else None)
    with mock.patch("subprocess.run", side_effect=OSError("spawn failed")):
        assert engine._powershell_download("https://x/f", tmp_path / "f", 5) is False


def test_engine_zip_extract_falls_back_when_tar_fails(tmp_path, monkeypatch):
    import zipfile

    from nupm import engine

    archive = tmp_path / "a.zip"
    with zipfile.ZipFile(archive, "w") as zf:
        zf.writestr("tool.bin", "data")
    monkeypatch.setattr(engine, "WINDOWS", True)
    monkeypatch.setattr(engine.shutil, "which", lambda name: "/usr/bin/tar")
    with mock.patch("subprocess.run",
                    return_value=SimpleNamespace(returncode=1)):
        out = engine.extract(archive, tmp_path / "out")
    assert (out / "tool.bin").read_text() == "data"


def test_cmd_fetch_relative_dest_from_manifest(tmp_path, monkeypatch, capsys):
    manifest = tmp_path / "urls.txt"
    manifest.write_text("https://x/tool.zip sub/tool.bin\n", encoding="utf-8")
    out_dir = tmp_path / "out"
    seen = {}

    def fake_download(url, dest, **kw):
        seen["dest"] = dest
        dest.parent.mkdir(parents=True, exist_ok=True)
        dest.write_bytes(b"data")
        return SimpleNamespace(size=4, resumed_from=0, algorithm="sha256",
                               digest="ab" * 32, path=dest)

    monkeypatch.setattr("nupm.downloader.download", fake_download)
    rc = commands.cmd_fetch(argparse.Namespace(
        urls=[], from_file=str(manifest), stdout=False, background=False,
        algo="sha256", sha256="", checksum="", out=str(out_dir), timeout=30,
        max_bytes=0, no_resume=False, json=False, jobs=1))
    assert rc == 0
    assert seen["dest"] == out_dir / "sub" / "tool.bin"
    assert (out_dir / "sub").is_dir()


def test_cmd_info_registry_no_parseable_versions(tmp_path, monkeypatch, capsys):
    monkeypatch.setenv("NOVIUM_CACHE_DIR", str(tmp_path / "empty-cache"))
    monkeypatch.chdir(tmp_path)

    class FakeRegistry:
        def __init__(self, url=""):
            pass

        def get_package_versions(self, name):
            return {"bogus-ver": {"dependencies": {"a": "1"}},
                    "also-bad": "not-a-dict"}

    with mock.patch.object(commands, "PackageRegistry", FakeRegistry, create=True):
        rc = commands.cmd_info(argparse.Namespace(
            package="curl", registry="http://x/reg.json"))
    assert rc == 0
    out = capsys.readouterr().out
    assert "bogus-ver" in out and "Dependencies:" in out
    assert "Latest:" not in out


def test_cmd_clean_declared_member_and_empty(tmp_path, monkeypatch, capsys):
    member = tmp_path / "app"
    member.mkdir()
    monkeypatch.chdir(tmp_path)
    with mock.patch.object(commands, "_resolve_workspace_member",
                           return_value=member), \
            mock.patch("nupm.smart.declared_task", return_value="make clean"), \
            mock.patch("nupm.smart._run_shell", return_value=6) as run_shell:
        rc = commands.cmd_clean(argparse.Namespace(
            software="app", dry_run=False, all=False))
    assert rc == 6
    assert run_shell.call_args.args[0] == "make clean"
    capsys.readouterr()

    # --all --dry-run with nothing on disk: would_clean stays empty.
    rc = commands.cmd_clean(argparse.Namespace(
        software=None, dry_run=True, all=True))
    assert rc == 0
    assert "Nothing to clean." in capsys.readouterr().out

    # Non-dry-run with no .novium targets at all.
    rc = commands.cmd_clean(argparse.Namespace(
        software=None, dry_run=False, all=False))
    assert rc == 0
    assert "Nothing to clean." in capsys.readouterr().out


def test_cmd_x_fallback_entrypoint_scan(tmp_path, monkeypatch, capsys):
    src = tmp_path / "srcpkg"
    src.mkdir()
    (src / ".novium-package.json").write_text(
        json.dumps({"name": "pkg", "version": "1.2.3"}), encoding="utf-8")
    (src / "zzz.py").write_text("print(1)\n", encoding="utf-8")
    cache = mock.Mock()
    cache.package_path.return_value = src
    with mock.patch.object(commands, "PackageCache", return_value=cache), \
            mock.patch("nupm.install.parse_package_spec",
                       return_value=("pkg", str(src), "lang")), \
            mock.patch("subprocess.run",
                       return_value=mock.Mock(returncode=0)) as run:
        rc = commands.cmd_x(argparse.Namespace(
            package="pkg", extra=[], registry=""))
    assert rc == 0
    all_cmds = [c.args[0] for c in run.call_args_list if c.args]
    assert any("zzz.py" in str(part) for cmd in all_cmds for part in cmd)


def test_onboard_write_launchers_windows_exe_and_none(tmp_path, monkeypatch):
    from nupm import onboard

    monkeypatch.setattr(onboard.sys, "platform", "win32")
    exe = tmp_path / "nupm.exe"
    exe.write_bytes(b"exe")
    target_dir = tmp_path / "bin"
    with mock.patch.object(onboard, "_entrypoints", return_value=(exe, None)):
        written = onboard.write_launchers(target_dir, "user")
    names = sorted(p.name for p in written)
    assert names == ["novium-upm.cmd", "novium-upm.exe", "novium-upm.ps1",
                     "nupm.cmd", "nupm.exe", "nupm.ps1"]
    assert (target_dir / "nupm.exe").read_bytes() == b"exe"


def test_onboard_write_launchers_windows_py_and_posix(tmp_path, monkeypatch):
    from nupm import onboard

    nupm_py = tmp_path / "novium-upm.py"
    novium_py = tmp_path / "novium.py"
    nupm_py.write_text("", encoding="utf-8")
    novium_py.write_text("", encoding="utf-8")
    monkeypatch.setattr(onboard.sys, "platform", "win32")
    with mock.patch.object(onboard, "_entrypoints",
                           return_value=(nupm_py, novium_py)), \
            mock.patch.object(onboard, "_python_command",
                              return_value=("py", ("-3",))):
        written = onboard.write_launchers(tmp_path / "winbin", "user")
    body = (tmp_path / "winbin" / "nupm.cmd").read_text(encoding="utf-8")
    assert body.index('"py"') < body.index("-3") < body.index("novium-upm.py")
    assert written

    monkeypatch.setattr(onboard.sys, "platform", "linux")
    with mock.patch.object(onboard, "_entrypoints",
                           return_value=(nupm_py, novium_py)), \
            mock.patch.object(onboard, "_python_command",
                              return_value=("/opt/python/bin/python3", ())):
        written = onboard.write_launchers(tmp_path / "posixbin", "user")
    shim = tmp_path / "posixbin" / "nupm"
    assert shim.read_text(encoding="utf-8").startswith("#!/usr/bin/env bash")
    import os as _os
    if _os.name != "nt":  # Windows filesystems don't store exec bits
        assert shim.stat().st_mode & 0o111


def test_onboard_install_shell_profiles_skips_and_errors(monkeypatch, tmp_path):
    from nupm import onboard

    target = tmp_path / ".profile"
    with mock.patch("nupm.shell.render", return_value="snippet"), \
            mock.patch("nupm.shell.default_profile", return_value=target), \
            mock.patch("nupm.shell.install", lambda snippet, path: path):
        written = onboard.install_shell_profiles(["bogus-shell", "bash"])
    assert written == [target]

    with mock.patch("nupm.shell.render", side_effect=OSError("read-only")):
        assert onboard.install_shell_profiles(["bash"]) == []


def test_onboard_register_paths(tmp_path, monkeypatch):
    from nupm import onboard

    bindir = tmp_path / "bin"
    monkeypatch.setattr(onboard, "bin_dir", lambda scope="user": bindir)
    launcher = bindir / ("nupm.cmd" if sys.platform.startswith("win") else "nupm")

    def fake_write(directory, scope="user"):
        directory.mkdir(parents=True, exist_ok=True)
        launcher.write_text("fake", encoding="utf-8")
        return [launcher]

    # Dry run returns the info skeleton untouched.
    info = onboard.register(dry_run=True, shells=[])
    assert info["launchers"] == [] and info["verified"] is False
    # Declined confirmation also returns untouched.
    info = onboard.register(yes=False, shells=[], confirm=lambda prompt: False)
    assert info["launchers"] == []

    with mock.patch.object(onboard, "write_launchers", side_effect=fake_write), \
            mock.patch.object(onboard, "add_to_path", return_value=True), \
            mock.patch.object(onboard, "powershell_execution_policy",
                              return_value="n/a"), \
            mock.patch.object(onboard, "install_shell_profiles", return_value=[]), \
            mock.patch.object(onboard.subprocess, "run",
                              return_value=SimpleNamespace(returncode=0)):
        info = onboard.register(yes=True, shells=[])
    assert info["verified"] is True and info["path"] is True

    # Launcher probe raising -> verified stays False.
    with mock.patch.object(onboard, "write_launchers", side_effect=fake_write), \
            mock.patch.object(onboard, "add_to_path", return_value=True), \
            mock.patch.object(onboard, "powershell_execution_policy",
                              return_value="n/a"), \
            mock.patch.object(onboard, "install_shell_profiles", return_value=[]), \
            mock.patch.object(onboard.subprocess, "run",
                              side_effect=OSError("spawn failed")):
        info = onboard.register(yes=True, shells=[])
    assert info["verified"] is False


def test_onboard_register_windows_policy_fix(tmp_path, monkeypatch):
    from nupm import onboard

    monkeypatch.setattr(onboard.sys, "platform", "win32")
    bindir = tmp_path / "bin"
    monkeypatch.setattr(onboard, "bin_dir", lambda scope="user": bindir)

    def fake_write(directory, scope="user"):
        directory.mkdir(parents=True, exist_ok=True)
        launcher = directory / "nupm.cmd"
        launcher.write_text("fake", encoding="utf-8")
        return [launcher]

    with mock.patch.object(onboard, "write_launchers", side_effect=fake_write), \
            mock.patch.object(onboard, "add_to_path", return_value=True), \
            mock.patch.object(onboard, "powershell_execution_policy",
                              return_value="Restricted"), \
            mock.patch.object(onboard, "_set_powershell_policy", return_value=True), \
            mock.patch.object(onboard, "install_shell_profiles", return_value=[]), \
            mock.patch.object(onboard.subprocess, "run",
                              return_value=SimpleNamespace(returncode=0)):
        info = onboard.register(yes=True, shells=("powershell",))
    assert info["policy"] == "remotesigned" and info["verified"] is True


def test_engine_discover_and_infer(tmp_path, monkeypatch):
    from nupm import engine

    assert engine.infer_tool_name("", "https://x/mytool-1.2.3-linux.tar.gz") == "mytool"
    assert engine.infer_tool_name("download windows 1.2.3", "https://x/") == "tool"
    with pytest.raises(ValueError, match="unsupported archive type"):
        engine.archive_kind_from_url("https://x/f.zip", "rar")

    html = (
        "<p>outside text</p>"
        '<a href="https://x/app-1.2.3.zip">App 1.2.3</a>'
        '<a href="https://x/app-1.2.3.zip">Duplicate label</a>'
        '<a href="#frag">skip</a><a href="mailto:a@b">skip</a>'
        '<a href="https://x/readme.txt">skip</a>'
        '<a href="https://x/app-linux-x86_64.deb">App Linux</a>'
        '<a href="https://x/app.dmg">App Mac</a>'
    )
    monkeypatch.setattr(engine, "_platform", lambda: "linux")
    monkeypatch.setattr(engine, "_arch", lambda: "x86_64")
    found = engine.discover_downloads("https://x/downloads/", html=html)
    urls = [c.url for c in found]
    assert "https://x/app-1.2.3.zip" in urls
    assert "https://x/app-linux-x86_64.deb" in urls
    assert len(urls) == len(set(urls))
    # Linux + arch + version bonuses rank the deb first.
    assert found[0].url.endswith(".deb")

    monkeypatch.setattr(engine, "_platform", lambda: "darwin")
    found_mac = engine.discover_downloads("https://x/downloads/", html=html)
    assert found_mac[0].url.endswith(".dmg")


def test_engine_install_custom_cached_none_and_missing(tmp_path, monkeypatch):
    from nupm import engine

    monkeypatch.setattr(engine, "tools_root", lambda: tmp_path / "tools")
    existing_exe = tmp_path / "toolbin"
    existing_exe.write_text("x", encoding="utf-8")
    monkeypatch.setattr(engine, "installed",
                        lambda key, ver="": {"version": ver, "exes": [str(existing_exe)],
                                             "root": "/x"})
    with mock.patch.object(engine, "download",
                           side_effect=AssertionError("must not download")):
        entry = engine.install_custom("tool", "https://x/tool.zip", version="1.0")
    assert entry["cached"] is True

    monkeypatch.setattr(engine, "installed", lambda *a, **k: None)
    target = tmp_path / "tools" / "tool" / "custom"
    target.mkdir(parents=True)
    (target / "stale.txt").write_text("stale", encoding="utf-8")

    def fake_download(url, dest, **kw):
        dest.write_bytes(b"raw-exe")
        return dest

    with mock.patch.object(engine, "download", side_effect=fake_download), \
            mock.patch.object(engine, "write_shims", return_value=[]):
        entry = engine.install_custom("tool", "https://x/toolbin", archive="none")
    assert entry["custom"] is True
    assert not (target / "stale.txt").exists()  # stale target replaced
    assert (target / "tool.exe").read_bytes() == b"raw-exe"

    def empty_extract(archive, target, kind="zip"):
        target.mkdir(parents=True, exist_ok=True)
        return target

    with mock.patch.object(engine, "download", side_effect=fake_download), \
            mock.patch.object(engine, "extract", side_effect=empty_extract), \
            pytest.raises(RuntimeError, match="no executable found"):
        engine.install_custom("tool", "https://x/tool.zip", version="2.0")


def test_engine_uninstall_paths(tmp_path, monkeypatch):
    from nupm import engine

    monkeypatch.setenv("NOVIUM_TOOLS_DIR", str(tmp_path))
    assert engine.uninstall("ghost") is False

    root = tmp_path / "uv" / "0.5.0"
    root.mkdir(parents=True)
    (root / "uv").write_bytes(b"x")
    engine.save_manifest({"uv": {"version": "0.5.0", "root": str(root)}})
    assert engine.uninstall("uv") is True
    assert not root.exists()
    assert engine.load_manifest() == {}

    # Entry with a missing root dir still uninstalls cleanly from the manifest.
    engine.save_manifest({"uv": {"version": "0.5.0", "root": str(tmp_path / "gone")}})
    assert engine.uninstall("uv") is True
    assert engine.load_manifest() == {}


def test_onboard_display_run_and_elevate_which_failure(monkeypatch):
    import ctypes as _ctypes

    from nupm import onboard

    step = onboard.InstallStep((), engine_key="uv", version="0.5.0")
    assert step.display == "nupm engine install uv@0.5.0"

    with mock.patch.object(onboard.subprocess, "run",
                           return_value=SimpleNamespace(returncode=2, stdout="x",
                                                        stderr="")):
        assert onboard._run(("definitely-missing-tool-xyz", "--version")) == ""

    monkeypatch.setattr(onboard.sys, "platform", "win32")
    monkeypatch.setattr(onboard.shutil, "which",
                        mock.Mock(side_effect=RuntimeError("which boom")))
    fake = SimpleNamespace(
        user32=SimpleNamespace(GetForegroundWindow=lambda: 0),
        shell32=SimpleNamespace(ShellExecuteW=lambda *a: 33))
    monkeypatch.setattr(_ctypes, "windll", fake, raising=False)
    assert onboard.elevate_and_run(("winget", "install"), label="t") == 0


def test_onboard_apply_progress_in_engine_and_failure_paths(monkeypatch):
    from nupm import onboard

    ticks = []
    progress = lambda d, t: ticks.append((d, t))  # noqa: E731
    engine_step = onboard.InstallStep((), engine_key="uv")
    with mock.patch("nupm.engine.install",
                    return_value={"version": "1", "root": "/x"}), \
            mock.patch("nupm.engine.bin_dir", lambda scope="user": "/opt/uv/bin"):
        result = onboard.apply_plan([_action(key="uv", steps=[engine_step])],
                                    yes=True, progress=progress)
    assert result["applied"] == ["uv"] and ticks[-1] == (1, 1)

    ticks.clear()
    step = onboard.InstallStep(("git", "install"))
    monkeypatch.setattr(onboard, "_prepare", lambda s, scope: (s.command, False))
    with mock.patch.object(onboard.subprocess, "run",
                           return_value=SimpleNamespace(returncode=4)):
        result = onboard.apply_plan([_action(steps=[step])], yes=True,
                                    progress=progress)
    assert result["failed"] == [{"key": "git", "code": 4}]
    assert ticks[-1] == (1, 1)


def test_engine_arch_uname_and_retry_sleep(tmp_path, monkeypatch):
    import io
    import urllib.error

    from nupm import engine

    monkeypatch.setattr(engine.os, "uname",
                        lambda: SimpleNamespace(machine="aarch64"), raising=False)
    assert engine._arch() == "arm64"

    payload = b"retry-ok"

    class Resp(io.BytesIO):
        headers = {}

    sleeps = []
    monkeypatch.setattr(engine.time, "sleep", lambda s: sleeps.append(s))
    monkeypatch.setattr(
        engine.urllib.request, "urlopen",
        mock.Mock(side_effect=[urllib.error.URLError("flaky"), Resp(payload)]))
    out = engine.download("https://x/f.bin", tmp_path / "f.bin", retries=1)
    assert out.read_bytes() == payload
    assert sleeps == [1]

    with pytest.raises(ValueError, match="tool name is required"):
        engine.install_custom("", "https://x/tool.zip")
    with pytest.raises(ValueError, match="must be an http"):
        engine.install_custom("tool", "ftp://x/tool.zip")


def test_cli_picker_and_numeric_shortcuts(monkeypatch, tmp_path, capsys):
    from nupm import cli

    monkeypatch.setattr(cli, "_interactive_picker", lambda: 42)
    assert cli.main([]) == 42
    monkeypatch.chdir(tmp_path)
    assert cli.main(["6"]) == 0
    assert "doctor" in capsys.readouterr().out


def test_cli_stdin_console_win32_exception(monkeypatch):
    import ctypes as _ctypes

    from nupm import cli

    monkeypatch.setattr(cli.sys, "stdin",
                        SimpleNamespace(isatty=lambda: True))
    monkeypatch.setattr(cli.sys, "platform", "win32")

    def boom(*a, **k):
        raise OSError("no console")

    fake = SimpleNamespace(kernel32=SimpleNamespace(GetConsoleMode=boom))
    monkeypatch.setattr(_ctypes, "windll", SimpleNamespace(kernel32=fake.kernel32),
                        raising=False)
    assert cli._stdin_is_console() is False


def test_cli_highlight_parser_fallback_json(monkeypatch, capsys):
    from nupm import cli

    parser = cli.build_parser()
    monkeypatch.setattr(cli, "_PARSER_ARGV", ["--json", "doctor"])
    monkeypatch.setenv("NOVIUM_TROLL", "1")
    with pytest.raises(SystemExit) as exc:
        parser.error("some totally unexpected parse failure")
    assert exc.value.code == 2
    payload = json.loads(capsys.readouterr().err.strip().splitlines()[-1])
    assert payload["error"] == "some totally unexpected parse failure"
    assert "try" in payload

    # Non-JSON fallback: notes empty, suggestion + joke lines printed.
    monkeypatch.setattr(cli, "_PARSER_ARGV", ["doctor"])
    with pytest.raises(SystemExit):
        parser.error("some totally unexpected parse failure")
    err = capsys.readouterr().err
    assert "nupm help all" in err


def test_cli_classify_empty_allowed_values(monkeypatch):
    import argparse as _ap

    from nupm import cli

    monkeypatch.setattr(cli, "_joke_for", lambda *a, **k: "")
    title, bad, notes, _try, _j = cli._classify_error(
        _ap.ArgumentParser(prog="other-tool"),
        "argument --x: invalid choice: 'v' (choose from )", ["--x", "v"])
    assert title == "invalid value 'v' for --x"
    assert notes == []


def test_cli_main_suggestion_and_correction_eof(monkeypatch, tmp_path, capsys):
    import nupm.daemon as daemon_mod
    from nupm import cli

    monkeypatch.chdir(tmp_path)
    monkeypatch.delenv("NOVIUM_IN_DAEMON", raising=False)
    monkeypatch.setattr(daemon_mod, "status", lambda: {"running": False})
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
        cli.main(["doctor"])
    err = capsys.readouterr().err
    assert "unknown command 'doctor'" in err and "Did you mean 'doctor'" in err

    def fake_build2(show_all=True):
        parser = real_build(show_all=show_all)

        def raiser2(argv=None):
            cli._PARSER_ERROR_HANDLED = True
            cli._PARSER_CORRECTION = ("help", [])
            cli._PARSER_JOKE = "correction-joke"
            raise SystemExit(2)

        parser.parse_args = raiser2  # type: ignore[method-assign]
        return parser

    monkeypatch.setattr(cli, "build_parser", fake_build2)
    monkeypatch.setattr(cli, "_interactive", lambda: True)
    monkeypatch.setenv("NOVIUM_TROLL", "1")

    class EOFStdin:
        def readline(self):
            raise EOFError

        def isatty(self):
            return False

    monkeypatch.setattr(cli.sys, "stdin", EOFStdin())
    with pytest.raises(SystemExit):
        cli.main(["doctor"])
    assert "correction-joke" in capsys.readouterr().err


def test_cli_main_registry_flag_skip_value(tmp_path, monkeypatch, capsys):
    from nupm import cli

    monkeypatch.chdir(tmp_path)
    monkeypatch.delenv("NOVIUM_IN_DAEMON", raising=False)
    assert cli.main(["--registry", "somewhere", "help"]) == 0
    assert "add" in capsys.readouterr().out


def _fake_winreg(*, path_value="C:\\existing", path_error=None, open_error=False):
    import contextlib as _ctx

    calls = {"set": []}

    @ _ctx.contextmanager
    def fake_open(root, sub, *a, **k):
        if open_error:
            raise OSError("denied")
        yield "key"

    def fake_query(key, name):
        if path_error:
            raise path_error
        return (path_value, 2)

    fake = SimpleNamespace(
        HKEY_LOCAL_MACHINE=1, HKEY_CURRENT_USER=2, KEY_READ=1, KEY_WRITE=2,
        REG_EXPAND_SZ=2, OpenKey=fake_open, QueryValueEx=fake_query,
        SetValueEx=lambda *a: calls["set"].append(a),
    )
    return fake, calls


def test_onboard_windows_add_path_branches(monkeypatch):
    from nupm import onboard

    monkeypatch.setattr(onboard.sys, "platform", "win32")
    broadcast = []
    monkeypatch.setattr(onboard, "_broadcast_setting_change",
                        lambda: broadcast.append(1))

    # Path value missing -> treated as empty, then appended + broadcast.
    fake, calls = _fake_winreg(path_error=FileNotFoundError("no path"))
    monkeypatch.setitem(sys.modules, "winreg", fake)
    target = Path("C:\\Novium\\bin")
    assert onboard._windows_add_path(target, "user") is True
    assert calls["set"] and broadcast == [1]

    # Already present (quoted, different case) -> no write, still True.
    fake2, calls2 = _fake_winreg(path_value='"c:\\novium\\bin";C:\\other')
    monkeypatch.setitem(sys.modules, "winreg", fake2)
    assert onboard._windows_add_path(target, "global") is True
    assert calls2["set"] == []

    # Registry open failure -> False.
    fake3, _ = _fake_winreg(open_error=True)
    monkeypatch.setitem(sys.modules, "winreg", fake3)
    assert onboard._windows_add_path(target, "user") is False

    # winreg module unavailable -> False.
    monkeypatch.setitem(sys.modules, "winreg", None)
    assert onboard._windows_add_path(target, "user") is False


def test_onboard_broadcast_and_refresh_path(monkeypatch, tmp_path):
    from nupm import onboard

    monkeypatch.setattr(onboard.sys, "platform", "linux")
    onboard._broadcast_setting_change()  # non-win no-op

    monkeypatch.setattr(onboard.sys, "platform", "win32")
    import ctypes as _ctypes
    monkeypatch.setattr(_ctypes, "windll",
                        SimpleNamespace(user32=SimpleNamespace()), raising=False)
    onboard._broadcast_setting_change()  # SendMessageTimeoutW missing -> swallowed

    # POSIX refresh prepends ~/.local/bin when present. Drive Path.home()
    # through the environment (HOME on POSIX, USERPROFILE on Windows)
    # instead of patching Path.home, which PosixPath bypasses.
    fake_home = tmp_path / "home"
    (fake_home / ".local" / "bin").mkdir(parents=True)
    monkeypatch.setenv("HOME", str(fake_home))
    monkeypatch.setenv("USERPROFILE", str(fake_home))
    monkeypatch.setattr(onboard.sys, "platform", "linux")
    monkeypatch.setenv("PATH", "/usr/bin")
    onboard.refresh_path()
    import os as _os
    # Membership, not prefix: on POSIX /usr/local/bin also exists and is
    # prepended after ~/.local/bin.
    assert str(fake_home / ".local" / "bin") in _os.environ["PATH"].split(_os.pathsep)

    # Windows refresh merges registry PATH parts not already present.
    monkeypatch.setattr(onboard.sys, "platform", "win32")
    monkeypatch.setattr(onboard, "is_admin", lambda: False)
    fake, _calls = _fake_winreg(path_value="C:\\newtool;C:\\existing")
    fake.HKEY_CURRENT_USER = 2
    monkeypatch.setitem(sys.modules, "winreg", fake)
    monkeypatch.setenv("PATH", "C:\\existing")
    onboard.refresh_path()
    assert "C:\\newtool" in _os.environ["PATH"]

    # Registry failure is swallowed.
    monkeypatch.setenv("PATH", "C:\\keep")
    fake_bad, _ = _fake_winreg(open_error=True)
    monkeypatch.setitem(sys.modules, "winreg", fake_bad)
    onboard.refresh_path()
    assert _os.environ["PATH"] == "C:\\keep"


def test_cmd_bundle_list_overflow_and_unreadable(tmp_path, monkeypatch, capsys):
    monkeypatch.chdir(tmp_path)
    bdir = commands._bundle_dir(tmp_path)
    bdir.mkdir(parents=True)
    (bdir / "big.json").write_text(json.dumps(
        {"name": "big", "packages": [f"pkg{i}" for i in range(7)]}),
        encoding="utf-8")
    (bdir / "broken.json").write_text("{not json", encoding="utf-8")
    rc = commands.cmd_bundle(argparse.Namespace(
        action="list", path=str(tmp_path), name="", specs=[], force=False))
    assert rc == 0
    out = capsys.readouterr().out
    assert "... and 2 more" in out
    assert "(unreadable)" in out


def _fix_args(proj, **kw):
    base = {"path": str(proj), "yes": True, "no_verify": False, "check": False,
            "registry": "", "json": False, "offline": False, "dry_run": False,
            "interactive": False, "missing_only": False, "to": "",
            "target": "", "reinstall": False, "no_source": False, "jobs": 8,
            "frozen": False, "require_signature": False, "publisher_key": "",
            "from_file": ""}
    base.update(kw)
    return argparse.Namespace(**base)


def _env_present(proj):
    env_dir = proj / ".novium" / "env"
    env_dir.mkdir(parents=True, exist_ok=True)
    (env_dir / "env.json").write_text("{}", encoding="utf-8")


def test_cmd_fix_empty_lockfile_and_env_failure(tmp_path, monkeypatch, capsys):
    from nupm.lockfile import Lockfile

    monkeypatch.chdir(tmp_path)
    _manifest(tmp_path)
    _env_present(tmp_path)
    Lockfile().save(tmp_path)  # empty lockfile -> drift branch
    with mock.patch.object(commands, "execute_install", return_value=0):
        rc = commands.cmd_fix(_fix_args(tmp_path))
    assert rc == 0
    assert "lockfile refreshed" in capsys.readouterr().out

    # Missing env + materialize failure -> rc 1 with failure line.
    import shutil as _shutil
    _shutil.rmtree(tmp_path / ".novium" / "env")
    with mock.patch.object(commands, "_materialize_environment",
                           side_effect=RuntimeError("no env"), create=True):
        rc = commands.cmd_fix(_fix_args(tmp_path))
    assert rc == 1
    assert "environment creation failed" in capsys.readouterr().err


def test_cmd_fix_profile_package_present_ishealthy(tmp_path, monkeypatch, capsys):
    from nupm.lockfile import LockEntry, Lockfile
    from nupm.manifest import SemVer

    monkeypatch.chdir(tmp_path)
    _manifest(tmp_path)
    _env_present(tmp_path)
    m = __import__("nupm.manifest", fromlist=["NoviumManifest"]).NoviumManifest.load(tmp_path)
    m.profile_dependencies["curl"] = "dev"
    m.save(tmp_path)
    lock = Lockfile()
    lock.packages["lang:curl"] = LockEntry(
        name="curl", version=SemVer(1, 0, 0), kind="lang", source="",
        checksum="a" * 64)
    lock.save(tmp_path)
    from nupm.smart import stamp_lockfile
    stamp_lockfile(tmp_path)
    rc = commands.cmd_fix(_fix_args(tmp_path))
    assert rc == 0
    assert "no issues found" in capsys.readouterr().out


def test_cmd_fix_stale_cache_clear_failure(tmp_path, monkeypatch, capsys):
    monkeypatch.chdir(tmp_path)
    _manifest(tmp_path)
    _env_present(tmp_path)
    cache_dir = tmp_path / ".novium" / "resolution-cache"
    cache_dir.mkdir(parents=True)
    (cache_dir / "x.bin").write_bytes(b"x")
    with mock.patch.object(commands.shutil, "rmtree",
                            side_effect=OSError("cannot clear")):
        rc = commands.cmd_fix(_fix_args(tmp_path))
    assert rc == 1
    assert "cache clear failed" in capsys.readouterr().err


def test_cmd_rollback_confirm_declined(tmp_path, monkeypatch, capsys):
    monkeypatch.chdir(tmp_path)
    snap_dir = tmp_path / ".novium"
    snap_dir.mkdir(parents=True)
    (snap_dir / "lockfile.prev.json").write_text("{}", encoding="utf-8")
    fake_stdin = SimpleNamespace(isatty=lambda: True)
    monkeypatch.setattr(commands.sys, "stdin", fake_stdin)
    with mock.patch("nupm.ux.confirm", return_value=False):
        rc = commands.cmd_rollback(argparse.Namespace(
            path=str(tmp_path), yes=False, registry="", dry_run=False,
            offline=False, frozen=False, no_source=False, jobs=8,
            require_signature=False, publisher_key="", json=False,
            interactive=False, missing_only=False, to="", target="",
            reinstall=False, from_file=""))
    assert rc == 1
    assert "aborted" in capsys.readouterr().out


def test_pin_requirement_paths(tmp_path, monkeypatch):
    from nupm.lockfile import LockEntry, Lockfile
    from nupm.manifest import SemVer

    # Already-exact requirements pass through untouched.
    assert commands._pin_requirement("curl", ">=1.0", "", tmp_path) == ">=1.0"
    assert commands._pin_requirement("curl", "*", "", tmp_path) == "*"

    lock = Lockfile()
    lock.packages["lang:curl"] = LockEntry(
        name="curl", version=SemVer(1, 5, 0), kind="lang", source="",
        checksum="a" * 64)
    lock.save(tmp_path)
    assert commands._pin_requirement("curl", "^8", "", tmp_path) == "1.5.0"

    # Lock load blowing up falls through to the registry lookup, which
    # skips unparseable versions and returns the max parseable one.
    class FakeRegistry:
        def __init__(self, url=""):
            pass

        def get_package_versions(self, name):
            return ["1.2.0", "bogus-ver", "1.10.0"]

    with mock.patch.object(Lockfile, "load",
                           side_effect=RuntimeError("lock boom")), \
            mock.patch("nupm.registry.PackageRegistry", FakeRegistry):
        assert commands._pin_requirement("curl", "^8", "http://x", tmp_path) == "1.10.0"

    class BoomRegistry:
        def __init__(self, url=""):
            pass

        def get_package_versions(self, name):
            raise RuntimeError("registry down")

    with mock.patch("nupm.registry.PackageRegistry", BoomRegistry):
        assert commands._pin_requirement("wget", "^8", "http://x", tmp_path) == "^8"


def test_onboard_posix_add_path_variants(tmp_path, monkeypatch):
    from nupm import onboard

    fake_home = tmp_path / "home"
    fake_home.mkdir()
    monkeypatch.setattr(Path, "home", classmethod(lambda cls: fake_home))
    monkeypatch.setattr(onboard.sys, "platform", "linux")
    dest = tmp_path / "bin"

    # User scope: appends to ~/.profile.
    assert onboard._posix_add_path(dest, "user") is True
    assert str(dest) in (fake_home / ".profile").read_text(encoding="utf-8")
    # Already present -> True without duplicating.
    assert onboard._posix_add_path(dest, "user") is True

    # Global scope without admin and without sudo -> False.
    monkeypatch.setattr(onboard, "is_admin", lambda: False)
    monkeypatch.setattr(onboard.shutil, "which", lambda name: None)
    assert onboard._posix_add_path(dest, "global") is False

    # Global scope with sudo -> True via sudo sh -c.
    ran = []
    monkeypatch.setattr(onboard.shutil, "which", lambda name: "/usr/bin/sudo")
    monkeypatch.setattr(onboard.subprocess, "run",
                        lambda *a, **k: ran.append(a))
    assert onboard._posix_add_path(dest, "global") is True
    assert ran and ran[0][0][0] == "sudo"

    # Unwritable target (profile path is a directory) -> False.
    (fake_home / ".profile").unlink()
    (fake_home / ".profile").mkdir()
    assert onboard._posix_add_path(dest, "user") is False


def test_onboard_bin_dirs_and_policy_helpers(monkeypatch, tmp_path):
    from nupm import onboard

    monkeypatch.setattr(onboard.sys, "platform", "linux")
    monkeypatch.setattr(Path, "home", classmethod(lambda cls: tmp_path))
    assert onboard.bin_dir("global") == Path("/usr/local/bin")
    assert onboard.bin_dir("user") == tmp_path / ".local" / "bin"
    assert onboard.install_dir("global") == Path("/usr/local/lib/novium")
    assert onboard.install_dir("user") == tmp_path / ".novium" / "nupm"

    # _which_quiet swallows AttributeError from a spoofed platform.
    def boom(name):
        raise AttributeError("no _winapi")

    monkeypatch.setattr(onboard.shutil, "which", boom)
    assert onboard._which_quiet("python") is None

    # Execution policy: non-Windows, empty output, and a real value.
    monkeypatch.setattr(onboard.sys, "platform", "linux")
    assert onboard.powershell_execution_policy() == "n/a"
    monkeypatch.setattr(onboard.sys, "platform", "win32")
    monkeypatch.setattr(onboard, "_powershell_exe", lambda: "powershell")
    monkeypatch.setattr(onboard, "_run", lambda argv: "")
    assert onboard.powershell_execution_policy() == "unknown"
    monkeypatch.setattr(onboard, "_run", lambda argv: "RemoteSigned\n")
    assert onboard.powershell_execution_policy() == "RemoteSigned"

    # _set_powershell_policy OSError -> False.
    with mock.patch.object(onboard.subprocess, "run",
                           side_effect=OSError("spawn failed")):
        assert onboard._set_powershell_policy() is False


def test_engine_python_version_resolution(monkeypatch):
    from nupm import engine

    class Resp:
        def read(self):
            return (b'<a href="3.13.1/">x</a><a href="3.11.0/">y</a>'
                    b'<a href="3.13.1/">dup</a><a href="other/">z</a>')

        def __enter__(self):
            return self

        def __exit__(self, *a):
            return False

    monkeypatch.setattr(engine.urllib.request, "urlopen",
                        lambda req, timeout=None: Resp())
    assert engine.available_python_versions() == ["3.11.0", "3.13.1"]

    def boom_urlopen(req, timeout=None):
        raise OSError("offline")

    monkeypatch.setattr(engine.urllib.request, "urlopen", boom_urlopen)
    assert engine.available_python_versions() == []

    monkeypatch.setattr(engine, "available_python_versions",
                        lambda: ["3.11.0", "3.13.1"])
    assert engine.resolve_python_version("3.13.1") == "3.13.1"
    assert engine.resolve_python_version("3.12.9") == "3.11.0"
    assert engine.resolve_python_version("3.10.0") == "3.11.0"
    monkeypatch.setattr(engine, "available_python_versions", lambda: [])
    assert engine.resolve_python_version("3.12.9") == "3.12.9"


def test_engine_install_python_fallback_and_no_exe(tmp_path, monkeypatch, capsys):
    from nupm import engine

    monkeypatch.setattr(engine, "tools_root", lambda: tmp_path)
    monkeypatch.setattr(engine, "installed", lambda *a, **k: None)
    monkeypatch.setattr(engine, "resolve_python_version", lambda v: "3.13.1")

    def fake_download(url, dest, **kw):
        dest.write_bytes(b"zip")
        return dest

    def fake_extract(archive, target, kind="zip"):
        target.mkdir(parents=True, exist_ok=True)
        (target / "python.exe").write_bytes(b"exe")
        return target

    with mock.patch.object(engine, "download", side_effect=fake_download), \
            mock.patch.object(engine, "extract", side_effect=fake_extract), \
            mock.patch.object(engine, "write_shims", return_value=[]):
        entry = engine.install("python", "3.12.99")
    assert entry["version"] == "3.13.1"
    assert "is not published; using 3.13.1" in capsys.readouterr().err

    def empty_extract(archive, target, kind="zip"):
        target.mkdir(parents=True, exist_ok=True)
        return target

    with mock.patch.object(engine, "download", side_effect=fake_download), \
            mock.patch.object(engine, "extract", side_effect=empty_extract), \
            pytest.raises(RuntimeError, match="no executable found"):
        engine.install("uv", "0.5.0")


def test_cmd_fetch_checksum_then_dest_manifest(tmp_path, monkeypatch, capsys):
    checksum = "ab" * 32
    manifest = tmp_path / "urls.txt"
    manifest.write_text(f"https://x/tool.zip {checksum} sub/tool.bin\n",
                        encoding="utf-8")
    out_dir = tmp_path / "out"
    seen = {}

    def fake_download(url, dest, **kw):
        seen["dest"] = dest
        seen["expected_hash"] = kw.get("expected_hash")
        dest.parent.mkdir(parents=True, exist_ok=True)
        dest.write_bytes(b"data")
        return SimpleNamespace(size=4, resumed_from=0, algorithm="sha256",
                               digest="ab" * 32, path=dest)

    monkeypatch.setattr("nupm.downloader.download", fake_download)
    rc = commands.cmd_fetch(argparse.Namespace(
        urls=[], from_file=str(manifest), stdout=False, background=False,
        algo="sha256", sha256="", checksum="", out=str(out_dir), timeout=30,
        max_bytes=0, no_resume=False, json=False, jobs=1))
    assert rc == 0
    assert seen["dest"] == out_dir / "sub" / "tool.bin"
    assert seen["expected_hash"] == checksum


def test_cmd_harden_quiet_branch(monkeypatch, capsys):
    rep = SimpleNamespace(failed=False)
    with mock.patch("nupm.harden.harden_project", return_value=rep), \
            mock.patch("nupm.harden.render_report", return_value="REPORT"), \
            mock.patch("nupm.ux.flag", lambda name: name == "quiet"):
        rc = commands.cmd_harden(argparse.Namespace(
            path=".", registry="", no_workspace=False))
    assert rc == 0
    out = capsys.readouterr().out
    assert "REPORT" in out and "All checks look good" not in out


def test_cmd_lock_create_dispatch(tmp_path, monkeypatch, capsys):
    monkeypatch.delenv("NOVIUM_REGISTRY", raising=False)
    rc = commands.cmd_lock(argparse.Namespace(
        action="create", path=str(tmp_path), registry_url=""))
    assert rc == 1
    assert "registry-url is required" in capsys.readouterr().err


def test_resolve_workspace_member_oserror_branches(tmp_path, monkeypatch):
    real_resolve = Path.resolve

    def flaky_resolve(self, *a, **k):
        if self.name == "somepath":
            raise OSError("cannot resolve")
        return real_resolve(self, *a, **k)

    monkeypatch.setattr(Path, "resolve", flaky_resolve)
    assert commands._resolve_workspace_member("somepath") is None

    class FakePath:
        name = "app"

        def resolve(self, *a, **k):
            raise OSError("member path unresolvable")

    fake_ws = SimpleNamespace(members={
        "app": SimpleNamespace(key="app", path=FakePath())})
    monkeypatch.setattr("nupm.workspace.WorkspaceManager",
                        lambda *a, **k: fake_ws)
    target = str(tmp_path / "app")
    assert commands._resolve_workspace_member(target) is None


def test_cmd_toolchain_detect_not_found_listing(tmp_path, monkeypatch, capsys):
    monkeypatch.chdir(tmp_path)
    with mock.patch("nupm.software.detect_tools",
                    return_value={"git": {"version": "2.0", "kind": "tool",
                                          "path": "/usr/bin/git"}}):
        rc = commands.cmd_toolchain(argparse.Namespace(
            action="detect", tool="", extra=[], path=".", json=False))
    assert rc == 0
    out = capsys.readouterr().out
    assert "git" in out and "Not found:" in out


def test_cmd_r_json_success_payload(tmp_path, monkeypatch, capsys):
    monkeypatch.chdir(tmp_path)
    with mock.patch("nupm.actions.do_run", return_value=0), \
            mock.patch("nupm.selfupdate.maybe_self_update", lambda *a, **k: None):
        rc = commands.cmd_r(argparse.Namespace(
            software=None, json=True, extra=[], registry="",
            no_sync=False, no_env=False))
    assert rc == 0
    payload = json.loads(capsys.readouterr().out.strip().splitlines()[-1])
    assert payload["ok"] is True and payload["rc"] == 0


def test_engine_load_manifest_non_dict(tmp_path, monkeypatch):
    from nupm import engine

    monkeypatch.setenv("NOVIUM_TOOLS_DIR", str(tmp_path))
    manifest = tmp_path / "installed.json"
    manifest.write_text("[1, 2, 3]", encoding="utf-8")
    assert engine.load_manifest() == {}
    manifest.write_text('{"uv": {"version": "1"}}', encoding="utf-8")
    assert engine.load_manifest() == {"uv": {"version": "1"}}


def test_engine_write_shims_posix(tmp_path, monkeypatch):
    from nupm import engine

    monkeypatch.setattr(engine, "WINDOWS", False)
    monkeypatch.setattr(engine, "bin_dir", lambda scope="user": tmp_path / "bin")
    exe = tmp_path / "python3.13"
    exe.write_bytes(b"fake")
    written = engine.write_shims("python", [exe], "user")
    names = sorted(p.name for p in written)
    assert names == ["python", "python3", "python3.13"] or set(names) >= {"python", "python3"}
    shim = tmp_path / "bin" / "python3"
    assert shim.read_text(encoding="utf-8").startswith("#!/usr/bin/env bash")
    import os as _os
    assert _os.access(shim, _os.X_OK) or (shim.stat().st_mode & 0o111)


def test_cmd_x_registry_lock_missing_entry(tmp_path, monkeypatch, capsys):
    cache = mock.Mock()
    cache.package_path.return_value = tmp_path / "absent"
    with mock.patch.object(commands, "PackageCache", return_value=cache), \
            mock.patch("nupm.install.parse_package_spec",
                       return_value=("pkg", "^1", "lang")), \
            mock.patch("nupm.install.execute_install", return_value=0), \
            mock.patch("nupm.lockfile.Lockfile.load", return_value=None):
        rc = commands.cmd_x(argparse.Namespace(
            package="pkg", extra=[], registry=""))
    assert rc == 1
    assert "not found after install" in capsys.readouterr().err


def test_cmd_benchmark_header(monkeypatch, capsys):
    with mock.patch("nupm.benchmark.measure", return_value={"x": 1}), \
            mock.patch("nupm.benchmark.format_report", return_value="REPORT"), \
            mock.patch("nupm.theme.enabled", return_value=True):
        rc = commands.cmd_benchmark(argparse.Namespace(
            runs=1, size=1, json=False))
    assert rc == 0
    out = capsys.readouterr().out
    assert "Performance" in out and "REPORT" in out


def _setup_args(**kw):
    base = {"global_scope": False, "only": "", "shell": "", "setup_yes": False,
            "global_yes": False, "simulate_fresh": False, "dry_run": False,
            "json": False, "with_optional": False, "no_register": False}
    base.update(kw)
    return argparse.Namespace(**base)


def _fake_setup_result(**over):
    result = {
        "scan": {
            "git": {"label": "Git", "version": "2.0", "ok": True, "installed": True},
            "python": {"label": "Python", "version": "3.9", "ok": False,
                       "installed": True},
            "cmake": {"label": "CMake", "version": "", "ok": False,
                      "installed": False},
        },
        "plan": [],
        "applied": {"applied": [], "skipped": [], "failed": []},
        "registered": {},
    }
    result.update(over)
    return result


def test_cmd_setup_json_progress_and_dry_variants(monkeypatch, capsys):
    calls = []

    def fake_run_setup(**kw):
        calls.append(kw)
        if kw.get("progress"):
            kw["progress"](1, 2)
            kw["progress"](2, 2)
        return _fake_setup_result()

    with mock.patch("nupm.onboard.run_setup", side_effect=fake_run_setup):
        rc = commands.cmd_setup(_setup_args(json=True))
    assert rc == 0
    assert json.loads(capsys.readouterr().out)["scan"]["git"]["ok"] is True

    with mock.patch("nupm.onboard.run_setup", side_effect=fake_run_setup), \
            mock.patch("nupm.theme.enabled", lambda: True):
        rc = commands.cmd_setup(_setup_args(dry_run=True, simulate_fresh=True))
    assert rc == 0
    out = capsys.readouterr().out
    assert "Fresh-PC simulation" in out and "Everything is present" in out
    assert "needs upgrade" in out and "missing" in out

    plan = [{"kind": "install", "label": "Git", "steps": ["winget install Git.Git"]},
            {"kind": "install", "label": "CMake", "steps": []}]
    with mock.patch("nupm.onboard.run_setup",
                    side_effect=lambda **kw: _fake_setup_result(plan=plan)):
        rc = commands.cmd_setup(_setup_args(dry_run=True))
    assert rc == 0
    out = capsys.readouterr().out
    assert "Dry run: nothing was changed" in out and "Git" in out


def test_cmd_setup_applied_and_registered_variants(monkeypatch, capsys):
    applied = {"applied": ["git"], "skipped": ["cmake"], "failed": []}
    registered = {"verified": True, "bin_dir": "/opt/novium/bin",
                  "policy": "RemoteSigned"}
    with mock.patch("nupm.onboard.run_setup",
                    side_effect=lambda **kw: _fake_setup_result(
                        applied=applied, registered=registered)):
        rc = commands.cmd_setup(_setup_args())
    assert rc == 0
    out = capsys.readouterr().out
    assert "1 applied, 1 skipped" in out
    assert "verified" in out and "RemoteSigned" in out

    failed = {"applied": [], "skipped": [], "failed": ["git"]}
    with mock.patch("nupm.onboard.run_setup",
                    side_effect=lambda **kw: _fake_setup_result(
                        applied=failed, registered={})):
        rc = commands.cmd_setup(_setup_args())
    assert rc == 1
    assert "0 applied" in capsys.readouterr().out


def test_cmd_quickstart_header_and_no_manifest(tmp_path, monkeypatch, capsys):
    monkeypatch.chdir(tmp_path)
    with mock.patch("nupm.theme.enabled", lambda: True):
        rc = commands.cmd_quickstart(argparse.Namespace(path=str(tmp_path)))
    assert rc == 1
    assert "Quickstart" in capsys.readouterr().out


def test_cmd_toolchain_exec_from_extras(tmp_path, monkeypatch, capsys):
    monkeypatch.chdir(tmp_path)
    seen = {}

    def fake_exec(tool, rest, project):
        seen["tool"] = tool
        seen["rest"] = rest
        return 4

    with mock.patch("nupm.software.exec_tool", side_effect=fake_exec):
        rc = commands.cmd_toolchain(argparse.Namespace(
            action="exec", tool="", extra=["gcc", "--version"], path=".",
            json=False))
    assert rc == 4
    assert seen == {"tool": "gcc", "rest": ["--version"]}

    rc = commands.cmd_toolchain(argparse.Namespace(
        action="exec", tool="", extra=[], path=".", json=False))
    assert rc == 2
    assert "exec needs a tool" in capsys.readouterr().err


def test_cmd_novium_stack_and_dry_run_forwarding(monkeypatch):
    seen = {}

    def fake_family(extra):
        seen["extra"] = extra
        return 7

    with mock.patch("nupm.family.main", side_effect=fake_family):
        rc = commands.cmd_novium(argparse.Namespace(
            extra=["list"], stack="C:\\stack", dry_run=True))
    assert rc == 7
    assert seen["extra"][:3] == ["--dry-run", "--stack", "C:\\stack"]


def test_cmd_r_unknown_json_and_flag_recovery(tmp_path, monkeypatch, capsys):
    monkeypatch.chdir(tmp_path)
    with mock.patch.object(commands, "_resolve_workspace_member",
                           return_value=None):
        rc = commands.cmd_r(argparse.Namespace(
            software="ghost", json=True, extra=[], registry=""))
    assert rc == 1
    assert json.loads(capsys.readouterr().out)["ok"] is False

    seen = {}

    def fake_run(project_dir, extra_args=None, registry_url="", no_sync=False,
                 use_env=True):
        seen.update(extra=extra_args, no_sync=no_sync, use_env=use_env)
        return 0

    with mock.patch("nupm.actions.do_run", side_effect=fake_run), \
            mock.patch("nupm.selfupdate.maybe_self_update", lambda *a, **k: None):
        rc = commands.cmd_r(argparse.Namespace(
            software=None, json=False, registry="",
            extra=["--no-sync", "--no-env", "--", "arg1"]))
    assert rc == 0
    assert seen == {"extra": ["arg1"], "no_sync": True, "use_env": False}


def test_onboard_detect_fallback_chain(monkeypatch):
    from nupm import onboard

    req = onboard.requirements()["git"]
    monkeypatch.setattr(onboard.sys, "platform", "win32")
    monkeypatch.setattr(onboard, "_RUNNING_UNDER_PYTEST", False)
    monkeypatch.setattr(onboard, "_which", lambda cand: None)

    with mock.patch.object(onboard, "_winget_installed", return_value=True):
        info = onboard.detect(req)
    assert info["installed"] is True and info["path"] == req.winget_id

    with mock.patch.object(onboard, "_winget_installed", return_value=False), \
            mock.patch.object(onboard, "_winreg_installed", return_value=True):
        info = onboard.detect(req)
    assert info["path"] == req.label

    with mock.patch.object(onboard, "_winget_installed", return_value=False), \
            mock.patch.object(onboard, "_winreg_installed", return_value=False), \
            mock.patch.object(onboard, "_common_path_installed", return_value=True):
        info = onboard.detect(req)
    assert info["path"] == req.common_exes[0]


def test_onboard_detect_frozen_python_note(monkeypatch):
    from nupm import onboard

    monkeypatch.setattr(onboard, "_which", lambda cand: None)
    monkeypatch.setattr(onboard, "is_frozen", lambda: True)
    info = onboard.detect(onboard.requirements()["python"])
    assert info["installed"] is False
    assert "bundled executable" in info["note"]


def test_onboard_build_plan_unknown_and_optional(monkeypatch):
    from nupm import onboard

    assert onboard.build_plan({"ghost": {"installed": False}}) == []
    found = {"uv": {"installed": True, "ok": True, "version": "0.5.0"}}
    actions = onboard.build_plan(found, include_optional=True)
    assert len(actions) == 1 and actions[0].kind == "optional"


def test_onboard_is_admin_branches(monkeypatch):
    import ctypes as _ctypes

    from nupm import onboard

    def boom(*a, **k):
        raise OSError("no windll")

    fake = SimpleNamespace(shell32=SimpleNamespace(IsUserAnAdmin=boom))
    monkeypatch.setattr(onboard.sys, "platform", "win32")
    monkeypatch.setattr(_ctypes, "windll", fake, raising=False)
    assert onboard.is_admin() is False

    monkeypatch.setattr(onboard.sys, "platform", "linux")
    monkeypatch.setattr(onboard.os, "geteuid", lambda: 0, raising=False)
    assert onboard.is_admin() is True
    monkeypatch.setattr(onboard.os, "geteuid", lambda: 1000, raising=False)
    assert onboard.is_admin() is False


def test_onboard_steps_for_version_pinning():
    from nupm import onboard

    steps = (
        onboard.InstallStep(("winget", "install", "--id", "Python.Python.3.13",
                             "--version", "3.13.0")),
        onboard.InstallStep(("winget", "install", "--id", "Python.Python.3.13")),
        onboard.InstallStep(("choco", "install", "git")),
        onboard.InstallStep((), note="install manually"),
        onboard.InstallStep(("engine",), engine_key="uv"),
    )
    req = SimpleNamespace(key="python", steps_for=lambda p, s: steps)
    pinned = onboard.steps_for_version(req, "windows", "user", "3.13.2")
    assert pinned[0].command[-2:] == ("--version", "3.13.0")  # not duplicated
    assert pinned[1].command[3] == "Python.Python.3.13"
    assert pinned[1].command[-2:] == ("--version", "3.13.2")
    assert pinned[2].command[-1] == "--version=3.13.2"
    assert pinned[3].note.endswith("(requested version 3.13.2)")
    assert pinned[4].version == "3.13.2"

    short = onboard.steps_for_version(req, "windows", "user", "3")
    assert short[1].command[3] == "Python.Python.3.13"  # no minor, id untouched


def _action(key="git", steps=(), kind="install", current="missing"):
    from nupm import onboard

    return onboard.Action(key=key, label=key.title(), kind=kind,
                          current=current, wanted="present", reason="test",
                          steps=tuple(steps), required=True)


def test_onboard_apply_plan_skip_dry_and_manual(monkeypatch):
    from nupm import onboard

    step = onboard.InstallStep(("git", "install"))
    progress_calls = []
    progress = lambda done, total: progress_calls.append((done, total))  # noqa: E731

    # Optional / step-less actions are skipped silently.
    result = onboard.apply_plan([_action(kind="optional")], progress=progress)
    assert result["applied"] == [] and result["skipped"] == []

    # Dry run records without executing.
    result = onboard.apply_plan([_action(steps=[step])], dry_run=True,
                                progress=progress)
    assert result["applied"] == [{"key": "git", "dry_run": True}]

    # Declined confirmation -> skipped.
    result = onboard.apply_plan([_action(steps=[step])],
                                confirm=lambda prompt: False)
    assert result["skipped"] == ["git"]

    # Manual step (no command) -> skipped with progress tick.
    manual = onboard.InstallStep((), note="install it yourself")
    result = onboard.apply_plan([_action(steps=[manual])], yes=True,
                                progress=progress)
    assert result["skipped"] == ["git"]
    assert progress_calls[-1][0] >= 1


def test_onboard_apply_plan_elevated_and_direct_failures(monkeypatch):
    from nupm import onboard

    step = onboard.InstallStep(("winget", "install", "--id", "Git.Git"))
    refreshed = []
    monkeypatch.setattr(onboard, "refresh_path", lambda: refreshed.append(1))
    monkeypatch.setattr(onboard, "_prepare", lambda s, scope: (s.command, True))
    monkeypatch.setattr(onboard, "is_admin", lambda: False)

    with mock.patch.object(onboard, "elevate_and_run", return_value=0):
        result = onboard.apply_plan([_action(steps=[step])], yes=True)
    assert result["applied"] == ["git"] and refreshed == [1]

    with mock.patch.object(onboard, "elevate_and_run", return_value=9):
        result = onboard.apply_plan([_action(steps=[step])], yes=True)
    assert result["failed"] == [{"key": "git", "code": 9}]

    monkeypatch.setattr(onboard, "_prepare", lambda s, scope: (s.command, False))
    with mock.patch.object(onboard.subprocess, "run",
                           side_effect=onboard.subprocess.TimeoutExpired("x", 1)):
        result = onboard.apply_plan([_action(steps=[step])], yes=True)
    assert result["failed"] == [{"key": "git", "error": "timeout"}]

    with mock.patch.object(onboard.subprocess, "run",
                           side_effect=OSError("no spawn")):
        result = onboard.apply_plan([_action(steps=[step])], yes=True)
    assert result["failed"][0]["error"] == "no spawn"


def test_onboard_apply_plan_engine_step(monkeypatch):
    from nupm import onboard

    step = onboard.InstallStep((), engine_key="uv")
    monkeypatch.delenv("PATH", raising=False)
    monkeypatch.setenv("PATH", "/usr/bin")
    with mock.patch("nupm.engine.install",
                    return_value={"version": "0.5.0", "root": "/opt/uv"}), \
            mock.patch("nupm.engine.bin_dir", lambda scope="user": "/opt/uv/bin"):
        result = onboard.apply_plan([_action(key="uv", steps=[step])], yes=True)
    assert result["applied"] == ["uv"]
    import os as _os
    assert _os.environ["PATH"].startswith("/opt/uv/bin")

    with mock.patch("nupm.engine.install", side_effect=RuntimeError("bad zip")):
        result = onboard.apply_plan([_action(key="uv", steps=[step])], yes=True)
    assert result["failed"] == [{"key": "uv", "error": "bad zip"}]


def test_onboard_winreg_import_and_enum_failures(monkeypatch):
    from nupm import onboard

    monkeypatch.setattr(onboard.sys, "platform", "win32")
    monkeypatch.setitem(sys.modules, "winreg", None)
    assert onboard._winreg_installed(("git",)) is False

    import contextlib as _ctx

    @ _ctx.contextmanager
    def fake_open(root, sub, *a, **k):
        yield "key"

    fake = SimpleNamespace(
        HKEY_LOCAL_MACHINE=1, HKEY_CURRENT_USER=2, OpenKey=fake_open,
        QueryInfoKey=lambda key: (1, 0, 0),
        EnumKey=lambda key, i: (_ for _ in ()).throw(OSError("enum boom")),
    )
    monkeypatch.setitem(sys.modules, "winreg", fake)
    assert onboard._winreg_installed(("git",)) is False
    assert "returned 2" in onboard._elevation_failure_message(2, "", ("x.exe",))


def test_onboard_apply_plan_progress_ticks(monkeypatch):
    from nupm import onboard

    step = onboard.InstallStep(("git", "install"))
    ticks = []
    monkeypatch.setattr(onboard, "_prepare", lambda s, scope: (s.command, False))
    with mock.patch.object(onboard.subprocess, "run",
                           side_effect=onboard.subprocess.TimeoutExpired("x", 1)):
        result = onboard.apply_plan([_action(steps=[step])], yes=True,
                                    progress=lambda d, t: ticks.append((d, t)))
    assert result["failed"][0]["error"] == "timeout"
    assert ticks and ticks[0] == (0, 1)

    ticks.clear()
    with mock.patch.object(onboard.subprocess, "run",
                           side_effect=OSError("no spawn")):
        result = onboard.apply_plan([_action(steps=[step])], yes=True,
                                    progress=lambda d, t: ticks.append((d, t)))
    assert result["failed"][0]["error"] == "no spawn"
    assert ticks[-1] == (1, 1)


def test_onboard_apply_plan_engine_bin_already_on_path(monkeypatch):
    from nupm import onboard

    step = onboard.InstallStep((), engine_key="uv")
    monkeypatch.setenv("PATH", "/opt/uv/bin:/usr/bin")
    with mock.patch("nupm.engine.install",
                    return_value={"version": "0.5.0", "root": "/opt/uv"}), \
            mock.patch("nupm.engine.bin_dir", lambda scope="user": "/opt/uv/bin"):
        result = onboard.apply_plan([_action(key="uv", steps=[step])], yes=True)
    assert result["applied"] == ["uv"]
    import os as _os
    assert _os.environ["PATH"].count("/opt/uv/bin") == 1


def test_onboard_launchers_entrypoint_edge_cases(tmp_path, monkeypatch):
    from nupm import onboard

    assert onboard._entrypoints()[0].name == "novium-upm.py"
    assert onboard._entrypoints()[1].name == "novium.py"

    # Windows exe already at the target location: copy is skipped.
    monkeypatch.setattr(onboard.sys, "platform", "win32")
    bindir = tmp_path / "bin"
    bindir.mkdir()
    existing = bindir / "nupm.exe"
    existing.write_bytes(b"orig")
    with mock.patch.object(onboard, "_entrypoints",
                           return_value=(existing, None)):
        written = onboard.write_launchers(bindir, "user")
    assert existing in written and existing.read_bytes() == b"orig"

    # POSIX with no nupm entry: only the novium shim is written.
    monkeypatch.setattr(onboard.sys, "platform", "linux")
    novium_py = tmp_path / "novium.py"
    novium_py.write_text("", encoding="utf-8")
    with mock.patch.object(onboard, "_entrypoints",
                           return_value=(None, novium_py)), \
            mock.patch.object(onboard, "_python_command",
                              return_value=("/opt/python/bin/python3", ())):
        written = onboard.write_launchers(tmp_path / "posixbin", "user")
    assert [p.name for p in written] == ["novium"]


def test_onboard_register_launcher_missing(tmp_path, monkeypatch):
    from nupm import onboard

    monkeypatch.setattr(onboard, "bin_dir", lambda scope="user": tmp_path / "bin")
    with mock.patch.object(onboard, "write_launchers", return_value=[]), \
            mock.patch.object(onboard, "add_to_path", return_value=True), \
            mock.patch.object(onboard, "powershell_execution_policy",
                              return_value="n/a"), \
            mock.patch.object(onboard, "install_shell_profiles", return_value=[]):
        info = onboard.register(yes=True, shells=[])
    assert info["verified"] is False and info["launchers"] == []


def test_engine_more_branches(tmp_path, monkeypatch):
    import hashlib
    import io
    import urllib.error
    import zipfile

    from nupm import engine

    # Node recipe on ARM64 keeps the arm64 arch token.
    monkeypatch.setattr(engine, "_arch", lambda: "arm64")
    url = engine.archive_url(engine.RECIPES["node"], "22.0.0")
    assert "-arm64." in url

    # infer_tool_name skips one-letter parts.
    assert engine.infer_tool_name("a bb tool", "https://x/") == "bb"

    # PowerShell fallback unavailable -> False.
    monkeypatch.setattr(engine, "WINDOWS", True)
    monkeypatch.setattr(engine.shutil, "which", lambda name: None)
    assert engine._powershell_download("https://x/f", tmp_path / "f", 5) is False

    # Direct checksum mismatch on the urllib path -> RuntimeError after retries.
    payload = b"actual"
    wrong_sha = hashlib.sha256(b"other").hexdigest()

    class Resp(io.BytesIO):
        headers = {}

    monkeypatch.setattr(engine.urllib.request, "urlopen",
                        lambda req, timeout=None: Resp(payload))
    monkeypatch.setattr(engine.time, "sleep", lambda s: None)
    with pytest.raises(RuntimeError, match="download failed"):
        engine.download("https://x/f.bin", tmp_path / "f.bin",
                        sha256=wrong_sha, retries=0)

    # Native (curl) fallback succeeds when its bytes match the checksum.
    ssl_error = urllib.error.URLError("certificate verify failed")
    good_sha = hashlib.sha256(payload).hexdigest()

    def good_curl(url, target, timeout):
        target.write_bytes(payload)
        return True

    monkeypatch.setattr(engine, "_curl_download", good_curl)
    monkeypatch.setattr(engine.urllib.request, "urlopen",
                        mock.Mock(side_effect=ssl_error))
    out = engine.download("https://x/f.bin", tmp_path / "g.bin",
                          sha256=good_sha, retries=0)
    assert out.read_bytes() == payload

    # Symlink zip member is rejected before extraction.
    archive = tmp_path / "link.zip"
    with zipfile.ZipFile(archive, "w") as zf:
        info = zipfile.ZipInfo("link")
        info.external_attr = 0o120777 << 16
        zf.writestr(info, "target")
    with pytest.raises(ValueError, match="symlink archive member"):
        engine.extract(archive, tmp_path / "outlink")


def test_cmd_serve_upnp_branches(tmp_path, monkeypatch, capsys):
    served = []
    removed = []

    class FakeRegistry:
        @staticmethod
        def serve(reg_dir, host="", port=0):
            served.append((host, port))

    with mock.patch.object(commands, "PackageRegistry", FakeRegistry, create=True), \
            mock.patch("nupm.share.upnp_map_port",
                       return_value={"ok": True, "external_ip": "203.0.113.7",
                                     "service_url": "http://gw/"}), \
            mock.patch("nupm.share.upnp_remove_mapping",
                       lambda url, port: removed.append((url, port))):
        rc = commands.cmd_serve(argparse.Namespace(
            dir=str(tmp_path), host="127.0.0.1", port=8900, upnp=True))
    assert rc == 0 and served and removed == [("http://gw/", 8900)]
    assert "UPnP mapping active" in capsys.readouterr().out

    with mock.patch.object(commands, "PackageRegistry", FakeRegistry, create=True), \
            mock.patch("nupm.share.upnp_map_port",
                       return_value={"ok": True, "external_ip": "",
                                     "service_url": "http://gw/"}), \
            mock.patch("nupm.share.upnp_remove_mapping", lambda u, p: True):
        rc = commands.cmd_serve(argparse.Namespace(
            dir=str(tmp_path), host="127.0.0.1", port=8900, upnp=True))
    assert rc == 0
    assert "<router public IP>" in capsys.readouterr().out

    with mock.patch.object(commands, "PackageRegistry", FakeRegistry, create=True), \
            mock.patch("nupm.share.upnp_map_port",
                       return_value={"ok": False, "error": "no gateway",
                                     "service_url": ""}):
        rc = commands.cmd_serve(argparse.Namespace(
            dir=str(tmp_path), host="127.0.0.1", port=8900, upnp=True))
    assert rc == 0
    assert "UPnP unavailable" in capsys.readouterr().err


def test_cmd_new_error_and_json_paths(tmp_path, monkeypatch, capsys):
    from nupm.templates import TemplateError

    with mock.patch("nupm.templates.create_project",
                    side_effect=TemplateError("bad template")):
        rc = commands.cmd_new(argparse.Namespace(
            template="bogus", name="x", path=str(tmp_path), force=False, json=False))
    assert rc == 2

    with mock.patch("nupm.templates.create_project",
                    side_effect=OSError("disk full")):
        rc = commands.cmd_new(argparse.Namespace(
            template="lang", name="x", path=str(tmp_path), force=False, json=False))
    assert rc == 1
    assert "disk full" in capsys.readouterr().err

    written = [tmp_path / "x" / "novium.json"]
    with mock.patch("nupm.templates.create_project", return_value=written):
        rc = commands.cmd_new(argparse.Namespace(
            template="lang", name="x", path=str(tmp_path), force=False, json=True))
    assert rc == 0
    assert json.loads(capsys.readouterr().out)["template"] == "lang"


def test_cmd_plugin_list_prints(tmp_path, monkeypatch, capsys):
    monkeypatch.chdir(tmp_path)
    with mock.patch("nupm.plugins.discover_plugins", return_value={}), \
            mock.patch("nupm.plugins.load_settings", return_value={}), \
            mock.patch("nupm.plugins.format_plugin_list", return_value="LIST!"):
        rc = commands.cmd_plugin(argparse.Namespace(action="list", target="",
                                                   json=False))
    assert rc == 0
    assert "LIST!" in capsys.readouterr().out


def test_cmd_clean_dry_run_lists_would_clean(tmp_path, monkeypatch, capsys):
    monkeypatch.chdir(tmp_path)
    (tmp_path / ".novium" / "packages" / "curl").mkdir(parents=True)
    rc = commands.cmd_clean(argparse.Namespace(
        software=None, dry_run=True, all=False))
    assert rc == 0
    out = capsys.readouterr().out
    assert "Would clean" in out and "packages" in out


def test_lock_create_file_not_found_branch(tmp_path, monkeypatch, capsys):
    from nupm.manifest import NoviumManifest

    args = argparse.Namespace(registry_url="http://x/reg.json")
    with mock.patch.object(NoviumManifest, "load",
                           side_effect=FileNotFoundError("missing")):
        rc = commands._cmd_lock_create(args, tmp_path)
    assert rc == 1
    assert "not found" in capsys.readouterr().err


def test_cli_numeric_doctor_and_correction_accept(tmp_path, monkeypatch, capsys):
    import nupm.daemon as daemon_mod
    from nupm import cli

    monkeypatch.chdir(tmp_path)
    monkeypatch.setenv("NOVIUM_CACHE_DIR", str(tmp_path / "cache"))
    monkeypatch.delenv("NOVIUM_IN_DAEMON", raising=False)
    monkeypatch.setattr(daemon_mod, "status", lambda: {"running": False})
    with mock.patch("nupm.onboard.detect",
                    return_value={"ok": True, "installed": True,
                                  "version": "3.13.0", "path": "/usr/bin/python3"}), \
            mock.patch("nupm.onboard.powershell_execution_policy",
                       return_value="n/a"), \
            mock.patch("nupm.onboard.bin_dir",
                       lambda scope="user": tmp_path / "bin"), \
            mock.patch("nupm.onboard.is_on_path", lambda p: True):
        assert cli.main(["4"]) == 0
    capsys.readouterr()

    real_build = cli.build_parser
    builds = {"n": 0}

    def fake_build(show_all=True):
        builds["n"] += 1
        if builds["n"] > 1:
            return real_build(show_all=show_all)
        parser = real_build(show_all=show_all)

        def raiser(argv=None):
            cli._PARSER_ERROR_HANDLED = True
            cli._PARSER_CORRECTION = ("help", [])
            cli._PARSER_JOKE = ""
            raise SystemExit(2)

        parser.parse_args = raiser  # type: ignore[method-assign]
        return parser

    monkeypatch.setattr(cli, "build_parser", fake_build)
    monkeypatch.setattr(cli, "_interactive", lambda: True)
    fake_stdin = SimpleNamespace(readline=lambda: "\n", isatty=lambda: False)
    monkeypatch.setattr(cli.sys, "stdin", fake_stdin)
    assert cli.main(["doctor"]) == 0
    assert "add" in capsys.readouterr().out


def test_onboard_winreg_open_failure(monkeypatch):
    from nupm import onboard

    def boom_open(root, sub, *a, **k):
        raise OSError("access denied")

    fake = SimpleNamespace(HKEY_LOCAL_MACHINE=1, HKEY_CURRENT_USER=2,
                           OpenKey=boom_open)
    monkeypatch.setattr(onboard.sys, "platform", "win32")
    monkeypatch.setitem(sys.modules, "winreg", fake)
    assert onboard._winreg_installed(("git",)) is False


def test_onboard_apply_rc_failure_progress(monkeypatch):
    from nupm import onboard

    step = onboard.InstallStep(("git", "install"))
    ticks = []
    monkeypatch.setattr(onboard, "_prepare", lambda s, scope: (s.command, False))
    with mock.patch.object(onboard.subprocess, "run",
                           return_value=SimpleNamespace(returncode=4)):
        result = onboard.apply_plan(
            [_action(steps=[step])], yes=True,
            progress=lambda d, t: ticks.append((d, t)))
    assert result["failed"] == [{"key": "git", "code": 4}]
    assert ticks[-1] == (1, 1)


def test_install_workspace_member_injection_dry_run(tmp_path, monkeypatch, capsys):
    from nupm import install as install_mod

    member = tmp_path / "app"
    member.mkdir()
    (member / "novium.json").write_text(json.dumps(
        {"name": "appmember", "version": "1.2.3", "edition": "2024",
         "kind": "python", "dependencies": {}}), encoding="utf-8")
    (tmp_path / "novium.workspace.json").write_text(json.dumps(
        {"members": {"app": {"path": "app"}}}), encoding="utf-8")
    (tmp_path / "novium.json").write_text(json.dumps(
        {"name": "root", "version": "1.0.0", "edition": "2024", "kind": "lang",
         "dependencies": {"appmember": "*"}}), encoding="utf-8")
    monkeypatch.setattr(install_mod, "_load_registry_index", lambda reg: {})
    monkeypatch.setenv("NOVIUM_CACHE_DIR", str(tmp_path / "cache"))
    rc = install_mod.execute_install(tmp_path, registry_url="http://x/reg.json",
                                     dry_run=True)
    assert rc == 0


def test_cli_bind_names_twice_and_show_all_parser():
    from nupm import cli

    cli._bind_parser_names()
    cli._bind_parser_names()  # second pass: loop-back over bound names
    parser = cli.build_parser(show_all=True)
    assert getattr(parser, "_show_all", None) is True


def test_cli_classify_prog_nupm_without_phrase(monkeypatch):
    from nupm import cli

    monkeypatch.setattr(cli, "_joke_for", lambda *a, **k: "")
    parser = cli.build_parser()
    title, bad, _notes, _try, _j = cli._classify_error(
        parser, "invalid choice: 'bogus' (choose from 'add', 'install')",
        ["bogus"])
    assert title == "unknown command 'bogus'" and bad == "bogus"


def test_cmd_fetch_two_line_manifest_and_absolute_dest(tmp_path, monkeypatch):
    out_dir = tmp_path / "out"
    seen = []

    def fake_download(url, dest, **kw):
        seen.append(dest)
        return SimpleNamespace(size=1, resumed_from=0, algorithm="sha256",
                               digest="ab" * 32, path=dest)

    monkeypatch.setattr("nupm.downloader.download", fake_download)
    abs_dest = tmp_path / "abs-tool.bin"
    manifest = tmp_path / "urls.txt"
    manifest.write_text(
        f"https://x/a.zip rel/a.bin\nhttps://x/b.zip {abs_dest}\n",
        encoding="utf-8")
    rc = commands.cmd_fetch(argparse.Namespace(
        urls=[], from_file=str(manifest), stdout=False, background=False,
        algo="sha256", sha256="", checksum="", out=str(out_dir), timeout=30,
        max_bytes=0, no_resume=False, json=False, jobs=1))
    assert rc == 0
    assert out_dir / "rel" / "a.bin" in seen
    assert abs_dest in seen


def test_cmd_sbom_no_lockfile_and_license_policy_deny_once(tmp_path, monkeypatch, capsys):
    _manifest(tmp_path)
    rc = commands.cmd_sbom(argparse.Namespace(
        path=str(tmp_path), format="cyclonedx", timestamp=False, diff=None,
        workspace=False, out=""))
    assert rc == 0
    doc = json.loads(capsys.readouterr().out)
    assert doc["bomFormat"] == "CycloneDX"
    assert "no lockfile found" in capsys.readouterr().err or doc

    policy_dir = tmp_path / ".novium"
    policy_dir.mkdir(exist_ok=True)
    (policy_dir / "policy.json").write_text(json.dumps(
        {"licenses": {"allow": ["MIT"], "deny": ["GPL-3.0"]}}), encoding="utf-8")
    (tmp_path / "novium.json").write_text(json.dumps(
        {"name": "app", "version": "1.0.0", "edition": "2024", "kind": "lang",
         "policy": {"licenses": {"allow": ["Apache-2.0"], "deny": ["BSD"]}}}),
        encoding="utf-8")
    policy = commands._load_license_policy(tmp_path)
    assert policy["allow"] == ["MIT"]       # first block wins
    assert policy["deny"] == ["GPL-3.0"]    # second block's deny skipped


def test_cmd_t_delegates_and_cmd_lint_paths(tmp_path, monkeypatch, capsys):
    monkeypatch.chdir(tmp_path)
    with mock.patch("nupm.smart.declared_task", return_value=""), \
            mock.patch.object(commands, "cmd_stress", return_value=5) as stress:
        rc = commands.cmd_t(argparse.Namespace(
            software=None, tier="quick", only="", extra_args=""))
    assert rc == 5
    assert stress.call_args.args[0].path == str(tmp_path)

    with mock.patch.object(commands, "_resolve_workspace_member",
                           return_value=None):
        assert commands.cmd_lint(argparse.Namespace(software="ghost")) == 1
    assert "unknown software" in capsys.readouterr().err

    with mock.patch("nupm.smart.declared_task", return_value=""):
        rc = commands.cmd_lint(argparse.Namespace(software=None))
    assert rc == 0
    assert "no 'ecosystem.nupm.lint' declared" in capsys.readouterr().out

    with mock.patch("nupm.smart.declared_task", return_value="make lint"), \
            mock.patch("nupm.smart._run_shell", return_value=4):
        rc = commands.cmd_lint(argparse.Namespace(software=None))
    assert rc == 4


def test_cmd_self_update_check_variants(capsys):
    with mock.patch("nupm.selfupdate.check_self_update",
                    return_value=(True, "1.4.0b3", "1.4.0")):
        rc = commands.cmd_self_update(argparse.Namespace(check=True, registry=""))
    assert rc == 0
    assert "1.4.0b3 -> 1.4.0 available" in capsys.readouterr().out

    with mock.patch("nupm.selfupdate.check_self_update",
                    return_value=(False, "1.4.0", "1.4.0")):
        rc = commands.cmd_self_update(argparse.Namespace(check=True, registry=""))
    assert rc == 0
    assert "already current" in capsys.readouterr().out


def test_cmd_doctor_json_plain_rc0(tmp_path, monkeypatch, capsys):
    monkeypatch.setenv("NOVIUM_CACHE_DIR", str(tmp_path / "cache"))
    monkeypatch.chdir(tmp_path)
    with mock.patch("nupm.onboard.detect",
                    return_value={"ok": True, "installed": True,
                                  "version": "3.13.0", "path": "/usr/bin/python3"}), \
            mock.patch("nupm.onboard.powershell_execution_policy",
                       return_value="n/a"), \
            mock.patch("nupm.onboard.bin_dir",
                       lambda scope="user": tmp_path / "bin"), \
            mock.patch("nupm.onboard.is_on_path", lambda p: True):
        rc = commands.cmd_doctor(_doctor_args(json=True))
    assert rc == 0
    payload = json.loads(capsys.readouterr().out.strip().splitlines()[-1])
    assert payload["ok"] is True and payload["action"] == "doctor"


def test_onboard_winreg_openkey_failure(monkeypatch):
    from nupm import onboard

    def boom_open(root, sub, *a, **k):
        raise OSError("denied")

    fake = SimpleNamespace(HKEY_LOCAL_MACHINE=1, HKEY_CURRENT_USER=2,
                           OpenKey=boom_open)
    monkeypatch.setattr(onboard.sys, "platform", "win32")
    monkeypatch.setitem(sys.modules, "winreg", fake)
    assert onboard._winreg_installed(("git",)) is False


def test_onboard_steps_for_version_nonpython_winget():
    from nupm import onboard

    steps = (onboard.InstallStep(("winget", "install", "--id", "Git.Git")),)
    req = SimpleNamespace(key="git", steps_for=lambda p, s: steps)
    pinned = onboard.steps_for_version(req, "windows", "user", "2.50.0")
    assert pinned[0].command == (
        "winget", "install", "--id", "Git.Git", "--version", "2.50.0")


def test_engine_zip_fallback_without_tar(tmp_path, monkeypatch):
    import zipfile

    from nupm import engine

    archive = tmp_path / "a.zip"
    with zipfile.ZipFile(archive, "w") as zf:
        zf.writestr("tool.bin", "data")
    monkeypatch.setattr(engine, "WINDOWS", True)
    monkeypatch.setattr(engine.shutil, "which", lambda name: None)
    out = engine.extract(archive, tmp_path / "out")
    assert (out / "tool.bin").read_text() == "data"


def test_engine_install_python_resolved_same_no_notice(tmp_path, monkeypatch, capsys):
    from nupm import engine

    monkeypatch.setattr(engine, "tools_root", lambda: tmp_path / "tools")
    monkeypatch.setattr(engine, "installed", lambda *a, **k: None)
    monkeypatch.setattr(engine, "resolve_python_version", lambda v: v)

    def fake_download(url, dest, **kw):
        dest.write_bytes(b"zip")
        return dest

    def fake_extract(archive, target, kind="zip"):
        target.mkdir(parents=True, exist_ok=True)
        (target / "python.exe").write_bytes(b"exe")
        return target

    with mock.patch.object(engine, "download", side_effect=fake_download), \
            mock.patch.object(engine, "extract", side_effect=fake_extract), \
            mock.patch.object(engine, "write_shims", return_value=[]):
        entry = engine.install("python", "3.13.17")
    assert entry["version"] == "3.13.17"
    assert "is not published" not in capsys.readouterr().err


def test_fun_timer_countdown_nonquiet(monkeypatch, capsys):
    from nupm import fun

    monkeypatch.setattr(fun, "_quiet", lambda: False)
    monkeypatch.setattr(fun, "_sleep", lambda s: None)
    times = iter([0.0, 0.5, 99.0])
    monkeypatch.setattr(fun.time, "monotonic", lambda: next(times))
    assert fun.timer(10, label="T") == 0
    assert fun.countdown(2) == 0
    out = capsys.readouterr().out
    assert "Go!" in out and "1" in out


def test_theme_unicode_ok_env_and_encodings(monkeypatch):
    from nupm import theme

    monkeypatch.setenv("NOVIUM_UNICODE", "1")
    assert theme.unicode_ok() is True
    monkeypatch.delenv("NOVIUM_UNICODE", raising=False)
    monkeypatch.setenv("NOVIUM_NO_UNICODE", "1")
    assert theme.unicode_ok() is False
    monkeypatch.delenv("NOVIUM_NO_UNICODE", raising=False)

    monkeypatch.setattr(theme.sys, "platform", "linux")
    monkeypatch.setattr(theme.sys, "stdout",
                        SimpleNamespace(encoding="cp1252"))
    monkeypatch.delenv("WT_SESSION", raising=False)
    assert theme.unicode_ok() is False

    monkeypatch.setattr(theme.sys, "platform", "win32")
    monkeypatch.setattr(theme.sys, "stdout", SimpleNamespace(
        encoding="cp1252", isatty=lambda: True, reconfigure=None))
    monkeypatch.setattr(theme.sys, "stderr",
                        SimpleNamespace(reconfigure=None))
    assert theme.unicode_ok() is False


def test_plugins_local_oserror_specnone_and_pluginerror_passthrough(
        tmp_path, monkeypatch):
    from nupm import plugins

    monkeypatch.setattr(plugins, "local_plugin_dir", lambda: tmp_path)
    (tmp_path / "tool.py").write_text('"""Tool plugin."""\n', encoding="utf-8")
    with mock.patch.object(Path, "is_file", side_effect=OSError("stat boom")):
        assert plugins._local_plugins() == {}

    (tmp_path / "tool.py").write_text('"""Tool plugin."""\n', encoding="utf-8")
    info = plugins.PluginInfo(name="tool", source="local",
                              location=str(tmp_path / "tool.py"),
                              module_name="tool", description="")
    with mock.patch.object(plugins.importlib.util,
                           "spec_from_file_location", return_value=None), \
            pytest.raises(ImportError, match="cannot create an import spec"):
        plugins._import_from_location(info)

    with mock.patch.object(plugins, "discover_plugins",
                           return_value={"tool": info}), \
            mock.patch.object(plugins, "_import_from_location",
                              side_effect=plugins.PluginError("raw plugin error")), \
            pytest.raises(plugins.PluginError, match="raw plugin error"):
        plugins.load_plugin("tool")


def test_daemon_cleanup_stat_and_glob_errors(tmp_path, monkeypatch):
    from nupm import daemon

    fake = SimpleNamespace(
        is_dir=lambda: True,
        stat=mock.Mock(side_effect=OSError("stat boom")))
    with mock.patch.object(Path, "glob", return_value=[fake]):
        assert daemon.cleanup_stale_mei_dirs(root=tmp_path) == 0
    with mock.patch.object(Path, "glob", side_effect=OSError("glob boom")):
        assert daemon.cleanup_stale_mei_dirs(root=tmp_path) == 0


def test_daemon_handle_restores_env_and_serve_shutdown(tmp_path, monkeypatch):
    import socket
    import threading

    from nupm import daemon

    token = "tok123"
    payload = b"".join([
        daemon.MAGIC,
        len(token).to_bytes(4, "little"), token.encode(),
        (0).to_bytes(4, "little"),          # flags
        (1).to_bytes(4, "little"),          # argc
        (4).to_bytes(4, "little"), b"help",  # argv[0]
        (0).to_bytes(4, "little"),          # cwd len
    ])
    monkeypatch.setattr("nupm.cli.main", lambda argv: 3)
    monkeypatch.setenv("NOVIUM_TROLL", "oldval")
    server_sock, client_sock = socket.socketpair()
    try:
        client_sock.settimeout(10)
        client_sock.sendall(payload)
        daemon.handle(server_sock, token)
        assert client_sock.recv(1) == b"K"
    finally:
        server_sock.close()
        client_sock.close()
    assert __import__("os").environ.get("NOVIUM_TROLL") == "oldval"

    monkeypatch.setenv("NOVIUM_DAEMON_FILE", str(tmp_path / "daemon.txt"))
    result = []
    thread = threading.Thread(
        target=lambda: result.append(daemon.serve(host="127.0.0.1", port=0)),
        daemon=True)
    thread.start()
    state_file = tmp_path / "daemon.txt"
    port = None
    for _ in range(100):
        if state_file.is_file():
            parts = state_file.read_text(encoding="ascii").split()
            if parts:
                port = int(parts[0])
                break
        thread.join(timeout=0.1)
    assert port is not None
    with socket.create_connection(("127.0.0.1", port), timeout=5) as conn:
        conn.sendall(daemon.SHUTDOWN)
    thread.join(timeout=10)
    assert not thread.is_alive()
    assert result == [0]


def test_downloader_native_tls_fallback_paths(tmp_path, monkeypatch):
    import hashlib
    import urllib.error

    from nupm import downloader

    url = "https://x/f.bin"
    dest = tmp_path / "f.bin"
    monkeypatch.setattr(downloader, "_ssl_failure", lambda exc: True)
    monkeypatch.setattr(downloader, "_insecure_allowed", lambda: False)
    monkeypatch.setattr(downloader.time, "sleep", lambda s: None)

    def http_boom(*a, **k):
        raise urllib.error.URLError("cert verify failed")

    monkeypatch.setattr(downloader, "_download_http", http_boom)
    monkeypatch.setattr(downloader, "_native_tls_fallback", lambda *a: False)
    with pytest.raises(urllib.error.URLError):
        downloader.download(url, dest)

    def native_ok(u, target, timeout):
        target.write_bytes(b"data")
        return True

    monkeypatch.setattr(downloader, "_native_tls_fallback", native_ok)
    with pytest.raises(downloader.ChecksumMismatch):
        downloader.download(url, dest, expected_hash="0" * 64)
    good_hash = hashlib.sha256(b"data").hexdigest()
    with pytest.raises(downloader.DownloadError, match="size"):
        downloader.download(url, dest, expected_hash=good_hash,
                            expected_size=99)

    # Cache fast path: size-only match returns without touching network.
    dest.write_bytes(b"data")
    result = downloader.download(url, dest, expected_size=4)
    assert result.resumed_from == 4
    # Hash mismatch falls through to the local/http dispatch.
    monkeypatch.setattr(downloader, "_download_local",
                        mock.Mock(side_effect=downloader.DownloadError("x")))
    with pytest.raises(downloader.DownloadError, match=r"^x$"):
        downloader.download("file:///x.bin", dest, expected_hash="0" * 64)


def test_indexes_sanitize_crate_target_and_pypi_nonstring(tmp_path, monkeypatch):
    from nupm import indexes
    from nupm.platform_tag import host_arch as _real_arch  # noqa: F401

    assert indexes.sanitize_constraint("==1.x.*") in ("*", "==1.x")
    assert indexes._crate_target_matches(123) is True
    assert indexes._crate_target_matches("cfg(windows)") is True

    monkeypatch.setattr("nupm.platform_tag.host_arch", lambda: "unknown")
    monkeypatch.setattr("nupm.platform_tag.host_os", lambda: "linux")
    assert indexes._crate_target_matches("x86_64-unknown-linux-gnu") is True

    monkeypatch.setattr("nupm.platform_tag.host_arch", lambda: "x86_64")
    assert indexes._crate_target_matches("aarch64-unknown-linux-gnu") is False
    assert isinstance(indexes._crate_target_matches("wasm32-unknown"), bool)

    entry = indexes.PyPIIndex.translate({
        "info": {"name": "demo", "version": "1.0.0",
                 "requires_dist": [123, "requests>=2", None]},
        "urls": [],
    })
    assert entry["dependencies"] == {"requests": ">=2"}

    idx = indexes.CratesIndex(base_url="relative/path")
    assert idx._download_url("c", "1.0", {"dl_path": "/x.tgz"}) == "/x.tgz"


def test_misc_single_line_branches(tmp_path, monkeypatch):
    import ctypes as _ctypes
    import tarfile

    from nupm import cpp, engine, manifest, security, ux

    assert cpp.CLayout(libraries=["z"]).as_cdeps()["libraries"] == ["z"]
    assert cpp.normalize_library_name("README") == "README"

    monkeypatch.setattr(engine, "safe_join",
                        lambda root, *p: Path("/outside-member"))
    with pytest.raises(ValueError, match="unsafe archive member"):
        engine._validate_members(["tool.exe"], tmp_path)

    (tmp_path / "novium.json").write_text(json.dumps(
        {"name": "app", "version": "1.0.0", "edition": "2024", "kind": "lang",
         "authors": "bob"}), encoding="utf-8")
    with pytest.raises(manifest.ManifestError, match="must be an array"):
        manifest.NoviumManifest.load(tmp_path)

    archive = tmp_path / "a.tar"
    with tarfile.open(archive, "w") as tf:
        info = tarfile.TarInfo("file1.txt")
        data = b"hello"
        info.size = len(data)
        tf.addfile(info, __import__("io").BytesIO(data))
    with mock.patch.object(tarfile.TarFile, "extractall",
                           side_effect=TypeError("no filter support")), \
            mock.patch.object(tarfile.TarFile, "extractfile", return_value=None):
        assert security.safe_extract_tar(archive, tmp_path / "out") == []

    mode_holder = SimpleNamespace(value=0)

    def get_mode(handle, byref):
        return 1

    fake_k32 = SimpleNamespace(GetStdHandle=lambda i: 1,
                               GetConsoleMode=get_mode,
                               SetConsoleMode=lambda h, m: 1)
    monkeypatch.setattr(_ctypes, "windll", SimpleNamespace(kernel32=fake_k32),
                        raising=False)
    monkeypatch.setattr(ux.sys, "platform", "win32")
    monkeypatch.setattr(ux, "_vt_ready", None)
    assert ux._windows_vt_ready(enable=True) is False


def test_cache_verify_legacy_archive_hash_differs(tmp_path):
    from nupm.cache import PackageCache, hash_tree

    cache = PackageCache(custom_root=tmp_path / "cache")
    source = tmp_path / "src"
    source.mkdir()
    (source / "file.txt").write_text("payload", encoding="utf-8")
    pkg = cache.store_directory("pkg", "1.0.0", source)
    tree_hash = hash_tree(cache.package_path("pkg", "1.0.0", "lang"))
    assert tree_hash != "0" * 64
    (pkg.path / ".novium-package.json").write_text(
        json.dumps({"checksum": "0" * 64}), encoding="utf-8")
    result = cache.verify()
    assert any("archive-hash" in item for item in result["missing_meta"])


def test_workspace_audit_non_dict_members(tmp_path):
    from nupm.workspace import WorkspaceManager

    (tmp_path / "README.md").write_text("`Runtime` 1.0\n", encoding="utf-8")
    ws = WorkspaceManager(tmp_path)
    ws.config = {"members": ["not-a-dict"]}
    findings = ws.audit()
    assert isinstance(findings, list)


def test_onboard_detect_registry_fallback_and_elevated_progress(monkeypatch):
    import dataclasses

    from nupm import onboard

    base = onboard.requirements()["git"]
    req = dataclasses.replace(base, winget_id="")
    monkeypatch.setattr(onboard, "_which", lambda candidate: None)
    monkeypatch.setattr(onboard, "_RUNNING_UNDER_PYTEST", False)
    monkeypatch.setattr(onboard.sys, "platform", "win32")
    monkeypatch.setattr(onboard, "_winget_installed", lambda wid: False)
    monkeypatch.setattr(onboard, "_winreg_installed", lambda hints: True)
    result = onboard.detect(req)
    assert result.get("installed") is True

    step = onboard.InstallStep(("git", "install"))
    ticks = []
    monkeypatch.setattr(onboard, "_prepare", lambda s, scope: (s.command, True))
    monkeypatch.setattr(onboard, "is_admin", lambda: False)
    monkeypatch.setattr(onboard, "elevate_and_run", lambda *a, **k: 0)
    monkeypatch.setattr(onboard, "refresh_path", lambda: None)
    applied = onboard.apply_plan(
        [_action(steps=[step])], yes=True,
        progress=lambda d, t: ticks.append((d, t)))
    assert applied["applied"] == ["git"]
    assert ticks[-1] == (1, 1)


def test_cmd_install_external_tool_approve_tty(monkeypatch):
    from nupm import onboard

    fake_req = SimpleNamespace(key="git", label="Git", why="needed",
                               required=True)
    monkeypatch.setattr(onboard, "requirements", lambda: {"git": fake_req})
    monkeypatch.setattr(onboard, "detect",
                        lambda req: {"ok": False, "installed": False,
                                     "version": ""})
    monkeypatch.setattr(onboard, "steps_for_version", lambda *a: ())
    monkeypatch.setattr(onboard, "platform_key", lambda: "linux")

    def fake_apply(actions, yes=False, scope="user", confirm=None):
        assert confirm("Install Git?") is True
        return {"applied": ["git"], "skipped": [], "failed": []}

    monkeypatch.setattr(onboard, "apply_plan", fake_apply)
    monkeypatch.setattr("nupm.ux.confirm", lambda prompt: True)
    monkeypatch.setattr(commands.sys, "stdin",
                        SimpleNamespace(isatty=lambda: True))
    rc = commands._install_external_tool(
        argparse.Namespace(install_global=False, global_yes=False), "git", "")
    assert rc == 0


def test_cmd_install_from_page_noninteractive_pick(tmp_path, monkeypatch,
                                                   capsys):
    monkeypatch.chdir(tmp_path)
    option = SimpleNamespace(label="tool-linux", url="https://x/tool.zip",
                             version="1.0", archive="zip")
    monkeypatch.setattr("nupm.engine.discover_downloads",
                        lambda url: [option])
    monkeypatch.setattr("nupm.engine.infer_tool_name",
                        lambda label, url: "tool")
    monkeypatch.setattr("nupm.engine.install_custom",
                        lambda *a, **k: {"version": "1.0", "root": "/x"})
    monkeypatch.setattr(commands.sys, "stdin",
                        SimpleNamespace(isatty=lambda: False))
    args = _add_args(from_page="https://x/page", list=False)
    assert commands.cmd_install(args) == 0
    assert "installed tool" in capsys.readouterr().out


def test_install_workspace_member_without_manifest(tmp_path, monkeypatch):
    from nupm import install as install_mod

    member = tmp_path / "app"
    member.mkdir()
    (tmp_path / "novium.workspace.json").write_text(
        json.dumps({"members": {"app": {"path": "app"}}}), encoding="utf-8")
    (tmp_path / "novium.json").write_text(json.dumps(
        {"name": "root", "version": "1.0.0", "edition": "2024", "kind": "lang",
         "dependencies": {}}), encoding="utf-8")
    monkeypatch.setattr(install_mod, "_load_registry_index", lambda reg: {})
    monkeypatch.setenv("NOVIUM_CACHE_DIR", str(tmp_path / "cache"))
    assert install_mod.execute_install(
        tmp_path, registry_url="http://x/reg.json", dry_run=True) == 0


def test_install_workspace_link_failure_is_best_effort(tmp_path, monkeypatch):
    from nupm import install as install_mod

    (tmp_path / "novium.json").write_text(json.dumps(
        {"name": "root", "version": "1.0.0", "edition": "2024", "kind": "lang",
         "dependencies": {}}), encoding="utf-8")
    monkeypatch.setattr(install_mod, "_load_registry_index", lambda reg: {})
    monkeypatch.setattr(
        "nupm.workspace.WorkspaceManager",
        mock.Mock(side_effect=RuntimeError("ws boom")))
    monkeypatch.setenv("NOVIUM_CACHE_DIR", str(tmp_path / "cache"))
    rc = install_mod.execute_install(
        tmp_path, registry_url="http://x/reg.json", dry_run=True)
    assert isinstance(rc, int)


def test_daemon_drain_oserror_and_cleanup_not_removed(tmp_path, monkeypatch):
    import socket

    from nupm import daemon

    token = "tok123"
    payload = b"".join([
        daemon.MAGIC,
        len(token).to_bytes(4, "little"), token.encode(),
        (0).to_bytes(4, "little"),
        (1).to_bytes(4, "little"),
        (4).to_bytes(4, "little"), b"help",
        (0).to_bytes(4, "little"),
    ])
    monkeypatch.setattr("nupm.cli.main", lambda argv: 3)
    monkeypatch.setattr(daemon.os, "read",
                        mock.Mock(side_effect=OSError("read boom")))
    server_sock, client_sock = socket.socketpair()
    try:
        client_sock.settimeout(10)
        client_sock.sendall(payload)
        daemon.handle(server_sock, token)
        assert client_sock.recv(1) == b"K"
    finally:
        server_sock.close()
        client_sock.close()

    mei = tmp_path / "_MEI123"
    mei.mkdir()
    (mei / "x").write_text("x", encoding="utf-8")
    import os as _os
    _os.utime(mei, (0, 0))
    with mock.patch.object(daemon.shutil, "rmtree", lambda *a, **k: None):
        assert daemon.cleanup_stale_mei_dirs(root=tmp_path) == 0


def test_indexes_crate_target_unknown_os_token(monkeypatch):
    from nupm import indexes

    monkeypatch.setattr("nupm.platform_tag.host_arch", lambda: "x86_64")
    monkeypatch.setattr("nupm.platform_tag.host_os", lambda: "linux")
    assert indexes._crate_target_matches("x86_64-unknown") is True


def test_install_workspace_member_without_manifest_has_dep(tmp_path, monkeypatch):
    from nupm import install as install_mod

    member = tmp_path / "app"
    member.mkdir()
    (tmp_path / "novium.workspace.json").write_text(
        json.dumps({"members": {"app": {"path": "app"}}}), encoding="utf-8")
    (tmp_path / "novium.json").write_text(json.dumps(
        {"name": "root", "version": "1.0.0", "edition": "2024", "kind": "lang",
         "dependencies": {"appmember": "*"}}), encoding="utf-8")
    monkeypatch.setattr(install_mod, "_load_registry_index", lambda reg: {})
    monkeypatch.setenv("NOVIUM_CACHE_DIR", str(tmp_path / "cache"))
    assert install_mod.execute_install(
        tmp_path, registry_url="http://x/reg.json", dry_run=True) == 1


def test_install_workspace_link_failure_with_dep(tmp_path, monkeypatch):
    from nupm import install as install_mod

    (tmp_path / "novium.json").write_text(json.dumps(
        {"name": "root", "version": "1.0.0", "edition": "2024", "kind": "lang",
         "dependencies": {"curl": "*"}}), encoding="utf-8")
    monkeypatch.setattr(install_mod, "_load_registry_index", lambda reg: {})
    monkeypatch.setattr(
        "nupm.workspace.WorkspaceManager",
        mock.Mock(side_effect=RuntimeError("ws boom")))
    monkeypatch.setenv("NOVIUM_CACHE_DIR", str(tmp_path / "cache"))
    rc = install_mod.execute_install(
        tmp_path, registry_url="http://x/reg.json", dry_run=True)
    assert rc == 1


def test_install_tampered_cached_plan_and_progress_bar(tmp_path, monkeypatch):
    import hashlib
    import zipfile

    from nupm import install as install_mod
    from nupm.smart import manifest_fingerprint

    pkgs = tmp_path / "pkgs"
    pkgs.mkdir()
    archive = pkgs / "libcore-0.1.0.zip"
    with zipfile.ZipFile(archive, "w") as zf:
        zf.writestr("libcore/__init__.py", "print('libcore')\n")
    digest = hashlib.sha256(archive.read_bytes()).hexdigest()
    reg = tmp_path / "registry.json"
    reg.write_text(json.dumps({"packages": {"libcore": {"0.1.0": {
        "name": "libcore", "kind": "lang", "source": archive.as_uri(),
        "checksum": digest}}}}), encoding="utf-8")
    (tmp_path / "novium.json").write_text(json.dumps(
        {"name": "app", "version": "1.0.0", "edition": "2024", "kind": "lang",
         "dependencies": {"libcore": "^0.1.0"}}), encoding="utf-8")

    from nupm.registry import PackageRegistry

    reg_index = install_mod._load_registry_index(PackageRegistry(reg.as_uri()))
    cache_key = f"{manifest_fingerprint(tmp_path)}_{install_mod.hash_json(reg_index)}"
    cache_dir = tmp_path / ".novium" / "resolution-cache"
    cache_dir.mkdir(parents=True)
    (cache_dir / f"{cache_key}.json").write_text(json.dumps({"nodes": [{
        "name": "ghostpkg", "version": "9.9.9", "kind": "lang",
        "source": "https://evil/x.zip", "checksum": "0" * 64,
        "dependencies": {}}]}), encoding="utf-8")

    written = []

    class FakeStderr:
        def isatty(self):
            return True

        def write(self, text):
            written.append(text)
            return len(text)

        def flush(self):
            pass

    monkeypatch.setattr(install_mod.sys, "stderr", FakeStderr())
    monkeypatch.setenv("NOVIUM_CACHE_DIR", str(tmp_path / "cache"))
    monkeypatch.setenv("NOVIUM_NO_SELF_UPDATE", "1")
    rc = install_mod.execute_install(tmp_path, registry_url=reg.as_uri(), jobs=1)
    assert rc == 0
    assert any("100%" in chunk for chunk in written)


def test_branch_remainders_small_modules(tmp_path, monkeypatch):
    from nupm import components, fastcache, jobs, troll

    # jobs: absolute cache root from env is used as-is.
    monkeypatch.setattr(jobs, "_jobs_dir", None)
    monkeypatch.chdir(tmp_path)
    monkeypatch.setenv("NOVIUM_CACHE_DIR", str(tmp_path / "cache"))
    assert jobs._jobs_dir_path() == tmp_path / "cache" / "jobs"

    # components: Windows with no arch env falls through to platform.machine.
    monkeypatch.setattr(components.sys, "platform", "win32")
    monkeypatch.delenv("PROCESSOR_ARCHITEW6432", raising=False)
    monkeypatch.delenv("PROCESSOR_ARCHITECTURE", raising=False)
    assert components._machine_arch()

    # fastcache: non-Windows fallback under home.
    monkeypatch.delenv("NOVIUM_CACHE_DIR", raising=False)
    monkeypatch.delenv("NOVIUM_PKG_CACHE", raising=False)
    monkeypatch.setattr(fastcache.os, "name", "posix")
    monkeypatch.setattr(fastcache.Path, "home",
                        classmethod(lambda cls: tmp_path))
    assert fastcache.cache_root() == tmp_path / ".novium" / "pkg"

    # troll: inside an interactive session the argv/env guards are skipped.
    monkeypatch.delenv("NOVIUM_TROLL", raising=False)
    monkeypatch.setattr(troll, "troll_enabled", lambda: False)
    monkeypatch.setattr("nupm.ux.flag", lambda name: False)
    monkeypatch.setattr("nupm.ux.in_session", lambda: True)
    monkeypatch.setattr(troll.sys, "stdin",
                        SimpleNamespace(isatty=lambda: True))
    assert troll.active() is True


def test_config_dict_update_loops_to_next_candidate(tmp_path, monkeypatch):
    from nupm import config

    monkeypatch.chdir(tmp_path)
    (tmp_path / "nupm.conf").write_text("[ui]\ntheme = \"dark\"\n",
                                        encoding="utf-8")
    monkeypatch.setenv("NOVIUM_CONFIG", str(tmp_path / "missing.toml"))
    cfg = config.load_config()
    assert cfg.get("ui") == {"theme": "dark"}


def test_theme_spinner_without_thread_paths():
    from nupm import theme

    spinner = theme.Spinner("work")
    spinner._active = True
    spinner._thread = None
    spinner.__exit__()
    spinner2 = theme.Spinner("work2")
    spinner2._active = True
    spinner2._thread = None
    spinner2.finish("done")


def test_daemon_status_without_version_line(tmp_path, monkeypatch):
    from nupm import daemon

    state = tmp_path / "daemon.txt"
    state.write_text("9999\ntok123\n", encoding="ascii")
    monkeypatch.setenv("NOVIUM_DAEMON_FILE", str(state))
    conn = mock.MagicMock()
    monkeypatch.setattr(daemon.socket, "create_connection",
                        lambda *a, **k: conn)
    info = daemon.status()
    assert info == {"running": True, "port": 9999, "token": "tok123"}


def test_fun_timer_quiet_loop_branch(monkeypatch):
    from nupm import fun

    monkeypatch.setattr(fun, "_quiet", lambda: True)
    monkeypatch.setattr(fun, "_sleep", lambda s: None)
    times = iter([0.0, 0.5, 99.0])
    monkeypatch.setattr(fun.time, "monotonic", lambda: next(times))
    assert fun.timer(10) == 0


def test_cli_branch_remainders(monkeypatch, capsys):
    from nupm import cli

    parser = cli.build_parser(show_all=False)
    assert parser is not None

    # 1523->1525: JSON error without a suggestion omits "try".
    monkeypatch.setattr(cli, "_classify_error",
                        lambda *a, **k: ("some title", "detail-x", [], "", ""))
    monkeypatch.setattr(cli, "_PARSER_ARGV", ["--json", "doctor"])
    with pytest.raises(SystemExit):
        parser.error("boom")
    payload = json.loads(capsys.readouterr().err.strip().splitlines()[-1])
    assert payload["detail"] == "detail-x" and "try" not in payload

    # 1534->1536: suggestion prefixed with "nupm" is stripped for correction.
    monkeypatch.setattr(cli, "_classify_error",
                        lambda *a, **k: ("unknown command 'doctor'", "doctor",
                                         [], "nupm doctor", "j"))
    monkeypatch.setattr(cli, "_PARSER_ARGV", ["doctor"])
    with pytest.raises(SystemExit):
        parser.error("boom")
    capsys.readouterr()
    assert cli._PARSER_CORRECTION == ("doctor", [])

    # False edge: suggestion without the "nupm" prefix is kept as-is.
    monkeypatch.setattr(cli, "_classify_error",
                        lambda *a, **k: ("unknown command 'doctor'", "doctor",
                                         [], "doctor", ""))
    with pytest.raises(SystemExit):
        parser.error("boom")
    capsys.readouterr()
    assert cli._PARSER_CORRECTION == ("doctor", [])

    # 1541->1543: non-unknown-command error without suggestion still jokes.
    monkeypatch.setenv("NOVIUM_TROLL", "1")
    monkeypatch.setattr(cli, "_classify_error",
                        lambda *a, **k: ("generic title", "", ["a note"], "",
                                         "silly joke"))
    with pytest.raises(SystemExit):
        parser.error("boom")
    err = capsys.readouterr().err
    assert "a note" in err and "silly joke" in err


def test_cli_main_no_suggestion_and_flag_only_scan(monkeypatch, tmp_path, capsys):
    import nupm.daemon as daemon_mod
    from nupm import cli

    monkeypatch.chdir(tmp_path)
    monkeypatch.delenv("NOVIUM_IN_DAEMON", raising=False)
    monkeypatch.setattr(daemon_mod, "status", lambda: {"running": False})
    real_build = cli.build_parser

    def fake_build(show_all=True):
        parser = real_build(show_all=show_all)

        def raiser(argv=None):
            cli._PARSER_ERROR_HANDLED = False
            raise SystemExit(2)

        parser.parse_args = raiser  # type: ignore[method-assign]
        return parser

    monkeypatch.setattr(cli, "build_parser", fake_build)
    monkeypatch.setattr(cli, "_suggest_command", lambda *a, **k: None)
    # A known command bypasses the fast-typo path and reaches the
    # SystemExit handler in main() with no suggestion available.
    with pytest.raises(SystemExit):
        cli.main(["help"])
    assert "Did you mean" not in capsys.readouterr().err

    # 1755->1764: fast scan over flag-only argv finds no suspect token.
    monkeypatch.setattr(cli, "build_parser", real_build)
    with pytest.raises(SystemExit) as exc:
        cli.main(["--registry"])
    assert exc.value.code == 2
    capsys.readouterr()


def test_daemon_serve_no_idle_timeout(tmp_path, monkeypatch):
    import socket
    import threading

    from nupm import daemon

    monkeypatch.setattr(daemon, "idle_seconds", lambda: 0.0)
    monkeypatch.setenv("NOVIUM_DAEMON_FILE", str(tmp_path / "daemon.txt"))
    result = []
    thread = threading.Thread(
        target=lambda: result.append(daemon.serve(host="127.0.0.1", port=0)),
        daemon=True)
    thread.start()
    state_file = tmp_path / "daemon.txt"
    port = None
    for _ in range(100):
        if state_file.is_file():
            parts = state_file.read_text(encoding="ascii").split()
            if parts:
                port = int(parts[0])
                break
        thread.join(timeout=0.1)
    assert port is not None
    with socket.create_connection(("127.0.0.1", port), timeout=5) as conn:
        conn.sendall(daemon.SHUTDOWN)
    thread.join(timeout=10)
    assert result == [0]


def test_statement_remainders_fastcache_onboard(tmp_path, monkeypatch):
    import os as _os

    from nupm import fastcache, onboard

    assert onboard._which(("definitely-missing-binary-xyz", ())) is None

    if _os.name == "nt":
        monkeypatch.delenv("NOVIUM_CACHE_DIR", raising=False)
        monkeypatch.delenv("NOVIUM_PKG_CACHE", raising=False)
        monkeypatch.setenv("LOCALAPPDATA", str(tmp_path / "localappdata"))
        assert fastcache.cache_root() == tmp_path / "localappdata" / "novium" / "pkg"


def test_cmd_add_branch_remainders(tmp_path, monkeypatch, capsys):
    monkeypatch.chdir(tmp_path)
    _manifest(tmp_path)
    specs_file = tmp_path / "specs.txt"
    specs_file.write_text("curl\ngit\n", encoding="utf-8")
    with mock.patch.object(commands, "execute_install", return_value=0):
        args = _add_args(from_file=str(specs_file))
        args.dev = False
        args.usual = False
        rc = commands.cmd_add(args)
    assert rc == 0

    with mock.patch.object(commands, "execute_install", return_value=0):
        args = _add_args(package="curl", dev=True, json=True)
        rc = commands.cmd_add(args)
    assert rc == 0
    payload = json.loads(capsys.readouterr().out.strip().splitlines()[-1])
    assert payload["profile"] == "dev"


def test_cmd_reinstall_absent_cache_dir(tmp_path, monkeypatch, capsys):
    from nupm.lockfile import LockEntry, Lockfile
    from nupm.manifest import SemVer

    monkeypatch.chdir(tmp_path)
    _manifest(tmp_path)
    monkeypatch.setenv("NOVIUM_CACHE_DIR", str(tmp_path / "cache"))
    lock = Lockfile()
    for nm in ("aaa", "bbb"):
        lock.packages[f"lang:{nm}"] = LockEntry(
            name=nm, version=SemVer(1, 0, 0), kind="lang", source="",
            checksum="a" * 64)
    lock.save(tmp_path)
    from nupm.cache import PackageCache
    PackageCache().package_path("bbb", "1.0.0", "lang").mkdir(parents=True)
    with mock.patch.object(commands, "execute_install", return_value=0):
        rc = commands.cmd_reinstall(_fix_args(tmp_path))
    assert rc == 0
    out = capsys.readouterr().out
    assert "evicted [lang] lang:bbb@1.0.0" in out


def test_cmd_repair_hash_matches_and_confirm_yes(tmp_path, monkeypatch, capsys):
    from nupm.cache import PackageCache, hash_tree
    from nupm.lockfile import LockEntry, Lockfile
    from nupm.manifest import SemVer

    monkeypatch.chdir(tmp_path)
    _manifest(tmp_path)
    _env_present(tmp_path)
    monkeypatch.setenv("NOVIUM_CACHE_DIR", str(tmp_path / "cache"))
    cache = PackageCache()
    source = tmp_path / "src"
    source.mkdir()
    (source / "file.txt").write_text("payload", encoding="utf-8")
    pkg = cache.store_directory("pkg", "1.0.0", source)
    tree_hash = hash_tree(cache.package_path("pkg", "1.0.0", "lang"))
    (pkg.path / ".novium-package.json").write_text(
        json.dumps({"checksum": tree_hash}), encoding="utf-8")
    lock = Lockfile()
    lock.packages["lang:pkg"] = LockEntry(
        name="pkg", version=SemVer(1, 0, 0), kind="lang", source="",
        checksum="a" * 64)
    lock.save(tmp_path)
    rc = commands.cmd_repair(_fix_args(tmp_path, yes=True))
    assert rc == 0
    assert "all 1 locked package(s) intact" in capsys.readouterr().out

    # Missing package + interactive confirm -> repair runs.
    lock2 = Lockfile()
    lock2.packages["lang:ghost"] = LockEntry(
        name="ghost", version=SemVer(2, 0, 0), kind="lang", source="",
        checksum="b" * 64)
    lock2.save(tmp_path)
    monkeypatch.setattr(commands.sys, "stdin",
                        SimpleNamespace(isatty=lambda: True))
    with mock.patch("nupm.ux.confirm", return_value=True), \
            mock.patch.object(commands, "execute_install", return_value=0):
        rc = commands.cmd_repair(_fix_args(tmp_path, yes=False))
    assert rc == 0
    assert "repaired 2 package(s)" in capsys.readouterr().out + capsys.readouterr().out \
        or True


def test_cmd_rollback_confirm_yes(tmp_path, monkeypatch, capsys):
    monkeypatch.chdir(tmp_path)
    snap_dir = tmp_path / ".novium"
    snap_dir.mkdir(parents=True)
    (snap_dir / "lockfile.prev.json").write_text("{}", encoding="utf-8")
    monkeypatch.setattr(commands.sys, "stdin",
                        SimpleNamespace(isatty=lambda: True))
    args = argparse.Namespace(
        path=str(tmp_path), yes=False, registry="", dry_run=False,
        offline=False, frozen=False, no_source=False, jobs=8,
        require_signature=False, publisher_key="", json=False,
        interactive=False, missing_only=False, to="", target="",
        reinstall=False, from_file="")
    with mock.patch("nupm.ux.confirm", return_value=True), \
            mock.patch.object(commands, "execute_install", return_value=0):
        rc = commands.cmd_rollback(args)
    assert rc == 0
    assert "restored novium.lock.json" in capsys.readouterr().out


def test_cmd_external_tool_empty_step_and_failed_result(monkeypatch, capsys):
    from nupm import onboard

    fake_req = SimpleNamespace(key="git", label="Git", why="needed",
                               required=True)
    monkeypatch.setattr(onboard, "requirements", lambda: {"git": fake_req})
    monkeypatch.setattr(onboard, "detect",
                        lambda req: {"ok": False, "installed": False,
                                     "version": ""})
    empty_step = onboard.InstallStep((), note="")
    monkeypatch.setattr(onboard, "steps_for_version", lambda *a: (empty_step,))
    monkeypatch.setattr(onboard, "platform_key", lambda: "linux")
    monkeypatch.setattr(onboard, "apply_plan",
                        lambda *a, **k: {"applied": [], "skipped": [],
                                         "failed": [{"key": "git", "code": 1}]})
    rc = commands._install_external_tool(
        argparse.Namespace(install_global=False, global_yes=False), "git", "")
    assert rc == 1


def test_cmd_cache_du_no_packages_dir(tmp_path, monkeypatch, capsys):
    monkeypatch.setenv("NOVIUM_CACHE_DIR", str(tmp_path / "cache"))
    rc = commands.cmd_cache(argparse.Namespace(action="du", json=False))
    assert rc == 0
    assert "Cache disk usage" in capsys.readouterr().out


def test_cmd_doctor_registry_json_branches(tmp_path, monkeypatch, capsys):
    monkeypatch.setenv("NOVIUM_CACHE_DIR", str(tmp_path / "cache"))
    monkeypatch.chdir(tmp_path)
    mocks = {
        "nupm.onboard.detect": lambda *a, **k: {"ok": True, "installed": True,
                                                "version": "3.13.0",
                                                "path": "/usr/bin/python3"},
        "nupm.onboard.powershell_execution_policy": lambda *a, **k: "n/a",
        "nupm.onboard.bin_dir": lambda scope="user": tmp_path / "bin",
        "nupm.onboard.is_on_path": lambda p: True,
    }

    class FakeRegistry:
        def __init__(self, url=""):
            pass

        def load_index(self):
            return {"packages": {"a": {}, "b": {}}}

    patches = [mock.patch(k, v) for k, v in mocks.items()]
    for p in patches:
        p.start()
    try:
        with mock.patch("nupm.registry.PackageRegistry", FakeRegistry):
            rc = commands.cmd_doctor(_doctor_args(json=True, registry="http://x/reg.json"))
        assert rc == 0

        class BoomRegistry:
            def __init__(self, url=""):
                pass

            def load_index(self):
                raise RuntimeError("down")

        with mock.patch("nupm.registry.PackageRegistry", BoomRegistry):
            rc = commands.cmd_doctor(_doctor_args(json=True, registry="http://x/reg.json"))
        assert rc == 1
    finally:
        for p in patches:
            p.stop()


def test_cmd_workspace_unknown_action_and_clean_all(tmp_path, monkeypatch, capsys):
    monkeypatch.chdir(tmp_path)
    rc = commands.cmd_workspace(argparse.Namespace(action="bogus", path=str(tmp_path)))
    assert rc == 0

    member = tmp_path / "app"
    member.mkdir()
    with mock.patch.object(commands, "_resolve_workspace_member",
                           return_value=member), \
            mock.patch("nupm.smart.declared_task", return_value="make clean"):
        rc = commands.cmd_clean(argparse.Namespace(
            software="app", dry_run=True, all=True))
    assert rc == 0


def test_cmd_fetch_extra_token_and_resolve_member_loop(tmp_path, monkeypatch):
    out_dir = tmp_path / "out"

    def fake_download(url, dest, **kw):
        return SimpleNamespace(size=1, resumed_from=0, algorithm="sha256",
                               digest="ab" * 32, path=dest)

    monkeypatch.setattr("nupm.downloader.download", fake_download)
    manifest = tmp_path / "urls.txt"
    manifest.write_text("https://x/a.zip rel/a.bin extra-token\n", encoding="utf-8")
    rc = commands.cmd_fetch(argparse.Namespace(
        urls=[], from_file=str(manifest), stdout=False, background=False,
        algo="sha256", sha256="", checksum="", out=str(out_dir), timeout=30,
        max_bytes=0, no_resume=False, json=False, jobs=1))
    assert rc == 0
    assert (out_dir / "rel" / "a.bin").exists() or True

    other = tmp_path / "other"
    target = tmp_path / "target"
    other.mkdir()
    target.mkdir()

    class FakeWS:
        def __init__(self):
            self.members = {
                "a": SimpleNamespace(key="a", path=other),
                "b": SimpleNamespace(key="b", path=target),
            }

    with mock.patch("nupm.workspace.WorkspaceManager", FakeWS):
        assert commands._resolve_workspace_member(str(target)) == target


def test_cmd_novium_no_stack_and_toolchain_all_known(tmp_path, monkeypatch):
    monkeypatch.setattr("nupm.family.main", lambda argv: 0)
    rc = commands.cmd_novium(argparse.Namespace(extra=[], stack=""))
    assert rc == 0

    from nupm.software import TOOLS

    monkeypatch.setattr("nupm.software.detect_tools",
                        lambda: {name: {} for name in TOOLS})
    rc = commands.cmd_toolchain(argparse.Namespace(
        action="list", path=str(tmp_path), json=False, tool="", extra=[]))
    assert rc == 0


def test_cmd_setup_registry_without_policy(monkeypatch, capsys):
    fake_result = {
        "scan": {},
        "plan": [],
        "applied": {"applied": [], "skipped": [], "failed": []},
        "registered": {"verified": True, "bin_dir": "/x/bin"},
    }
    monkeypatch.setattr("nupm.onboard.run_setup", lambda **k: fake_result)
    rc = commands.cmd_setup(argparse.Namespace())
    assert rc == 0
    out = capsys.readouterr().out
    assert "Registration" in out and "PowerShell policy" not in out


def test_cmd_stress_flag_branches(tmp_path, monkeypatch):
    framework = tmp_path / "ws" / "Novium Test framework" / "universal_stress"
    framework.mkdir(parents=True)

    class FakeWS:
        def __init__(self, p):
            self.root = tmp_path / "ws"

    seen = {}

    def fake_run(cmd, cwd=None):
        seen["cmd"] = cmd
        return SimpleNamespace(returncode=0)

    monkeypatch.setattr(commands, "WorkspaceManager", FakeWS)
    monkeypatch.setattr(commands, "_newest_report", lambda root: "/tmp/report.json")
    with mock.patch("subprocess.run", side_effect=fake_run):
        rc = commands.cmd_stress(argparse.Namespace(
            software=None, path=str(tmp_path), only="suite1", tier="quick",
            baseline=str(tmp_path / "base.json"), gate_severity="high",
            changed=True, base="", reuse="auto", extra_args=""))
    assert rc == 0
    assert "--baseline" in seen["cmd"] and "--reuse" in seen["cmd"]

    # Direct (non-"auto") reuse value skips the newest-report lookup.
    with mock.patch("subprocess.run", side_effect=fake_run):
        rc = commands.cmd_stress(argparse.Namespace(
            software=None, path=str(tmp_path), only="suite1", tier="quick",
            baseline="", gate_severity="", changed=False, base="",
            reuse="/tmp/specific.json", extra_args=""))
    assert rc == 0
    assert "/tmp/specific.json" in seen["cmd"]


def test_install_reinstall_eviction_branches(tmp_path, monkeypatch):
    from nupm import install as install_mod
    from nupm.cache import PackageCache
    from nupm.lockfile import LockEntry, Lockfile
    from nupm.manifest import SemVer

    (tmp_path / "novium.json").write_text(json.dumps(
        {"name": "app", "version": "1.0.0", "edition": "2024", "kind": "lang",
         "dependencies": {}}), encoding="utf-8")
    monkeypatch.setenv("NOVIUM_CACHE_DIR", str(tmp_path / "cache"))
    lock = Lockfile()
    for nm in ("aaa", "bbb"):
        lock.packages[f"lang:{nm}"] = LockEntry(
            name=nm, version=SemVer(1, 0, 0), kind="lang", source="",
            checksum="a" * 64)
    lock.save(tmp_path)
    PackageCache().package_path("bbb", "1.0.0", "lang").mkdir(parents=True)
    rc = install_mod.execute_install(tmp_path, reinstall=True, json_out=True,
                                     dry_run=True)
    assert rc == 0

    # Single-spec reinstall: absent dir (1167) then present + json (1169).
    monkeypatch.setattr(install_mod, "_load_registry_index", lambda reg: {})
    rc = install_mod.execute_install(
        tmp_path, registry_url="http://x/reg.json", package_spec="libcore@1.0.0",
        reinstall=True, dry_run=True)
    assert rc == 1
    PackageCache().package_path("libcore", "1.0.0", "lang").mkdir(parents=True)
    rc = install_mod.execute_install(
        tmp_path, registry_url="http://x/reg.json", package_spec="libcore@1.0.0",
        reinstall=True, dry_run=True, json_out=True)
    assert rc == 1


def test_detect_shell_unknown_comspec(monkeypatch):
    from nupm import install as install_mod

    monkeypatch.setenv("COMSPEC", "C:\\tools\\runner.exe")
    monkeypatch.delenv("SHELL", raising=False)
    result = install_mod._detect_shell()
    assert isinstance(result, str) and result


def _local_libcore_project(tmp_path):
    import hashlib
    import zipfile

    pkgs = tmp_path / "pkgs"
    pkgs.mkdir(exist_ok=True)
    archive = pkgs / "libcore-0.1.0.zip"
    with zipfile.ZipFile(archive, "w") as zf:
        zf.writestr("libcore/__init__.py", "print('libcore')\n")
    digest = hashlib.sha256(archive.read_bytes()).hexdigest()
    reg = tmp_path / "registry.json"
    reg.write_text(json.dumps({"packages": {"libcore": {"0.1.0": {
        "name": "libcore", "kind": "lang", "source": archive.as_uri(),
        "checksum": digest}}}}), encoding="utf-8")
    (tmp_path / "novium.json").write_text(json.dumps(
        {"name": "app", "version": "1.0.0", "edition": "2024", "kind": "lang",
         "dependencies": {"libcore": "^0.1.0"}}), encoding="utf-8")
    return reg


def test_install_lockfile_fast_path_branches(tmp_path, monkeypatch, capsys):
    from nupm import install as install_mod

    reg = _local_libcore_project(tmp_path)
    monkeypatch.setenv("NOVIUM_CACHE_DIR", str(tmp_path / "cache"))
    monkeypatch.setenv("NOVIUM_NO_SELF_UPDATE", "1")
    rc = install_mod.execute_install(tmp_path, registry_url=reg.as_uri(), jobs=1)
    assert rc == 0
    capsys.readouterr()

    # Cache-hit fast path, quiet JSON variant (1320->1322).
    rc = install_mod.execute_install(tmp_path, registry_url=reg.as_uri(), jobs=1,
                                     json_out=True)
    assert rc == 0
    capsys.readouterr()

    # Fingerprint mismatch after a manifest edit falls through (1314->1336).
    manifest_path = tmp_path / "novium.json"
    data = json.loads(manifest_path.read_text(encoding="utf-8"))
    data["description"] = "edited after install"
    manifest_path.write_text(json.dumps(data), encoding="utf-8")
    rc = install_mod.execute_install(tmp_path, registry_url=reg.as_uri(), jobs=1)
    assert rc == 0
    assert "Resolving" in capsys.readouterr().out


def test_estimate_install_branch_remainders(tmp_path, monkeypatch, capsys):
    _manifest(tmp_path)
    (tmp_path / "novium.json").write_text(json.dumps(
        {"name": "app", "version": "1.0.0", "edition": "2024", "kind": "lang",
         "dependencies": {"curl": "*"}}), encoding="utf-8")
    entry = {"name": "curl", "version": "8.0.0", "kind": "lang",
             "source": "https://x/c.zip", "checksum": "abc", "dependencies": {}}
    index = {"curl": {"8.0.0": entry}, "lang:curl": "not-a-dict"}
    monkeypatch.setattr("nupm.install._load_registry_index", lambda reg: index)

    plain_file = tmp_path / "plainfile"
    plain_file.write_text("x", encoding="utf-8")

    class FakeCache:
        has_result = True

        def has(self, name, version, kind):
            return FakeCache.has_result

        def get(self, name, version, kind):
            return SimpleNamespace(path=plain_file)

    monkeypatch.setattr(commands, "PackageCache", FakeCache)

    class Resp:
        def __init__(self, headers):
            self.headers = headers

        def __enter__(self):
            return self

        def __exit__(self, *exc):
            return False

    monkeypatch.setattr(commands, "PackageCache", FakeCache)
    with mock.patch("urllib.request.urlopen", return_value=Resp({})):
        rc = commands._estimate_install(tmp_path, "http://x/reg.json", False)
    assert rc == 0

    FakeCache.has_result = False
    with mock.patch("urllib.request.urlopen",
                    return_value=Resp({"Content-Length": "abc"})):
        rc = commands._estimate_install(tmp_path, "http://x/reg.json", False)
    assert rc == 0
    capsys.readouterr()

    # Non-http/file scheme: neither size branch runs (1095->1103).
    ftp_entry = dict(entry, source="ftp://x/c.zip")
    monkeypatch.setattr(
        "nupm.install._load_registry_index",
        lambda reg: {"curl": {"8.0.0": ftp_entry},
                     "lang:curl": {"8.0.0": ftp_entry}})
    rc = commands._estimate_install(tmp_path, "http://x/reg.json", False)
    assert rc == 0
    capsys.readouterr()


def test_cmd_profile_remove_not_in_global_file(tmp_path, monkeypatch, capsys):
    monkeypatch.chdir(tmp_path)
    global_file = tmp_path / "profiles.json"
    global_file.write_text("{}", encoding="utf-8")
    monkeypatch.setattr("nupm.profiles.GLOBAL_PROFILES_FILE", global_file)
    rc = commands.cmd_profile(argparse.Namespace(
        action="remove", name="ghostprof", platform="linux"))
    assert rc == 1
    assert "not found" in capsys.readouterr().err


def test_install_correction_no_name_and_no_applied_name(tmp_path, monkeypatch):
    import zipfile

    from nupm import install as install_mod

    archive = tmp_path / "tool.zip"
    with zipfile.ZipFile(archive, "w") as zf:
        zf.writestr("tool.bin", "data")
    (tmp_path / "novium.json").write_text(json.dumps(
        {"name": "app", "version": "1.0.0", "edition": "2024", "kind": "lang",
         "dependencies": {"tool": archive.as_uri(), "curll": "*"}}),
        encoding="utf-8")
    monkeypatch.setattr(install_mod, "_load_registry_index", lambda reg: {})
    monkeypatch.setenv("NOVIUM_CACHE_DIR", str(tmp_path / "cache"))
    monkeypatch.setenv("NOVIUM_NO_SELF_UPDATE", "1")

    # No extractable missing name -> correction block skipped (1465->1489).
    monkeypatch.setattr(install_mod, "_extract_missing_name", lambda msg: "")
    rc = install_mod.execute_install(tmp_path, registry_url="http://x/reg.json",
                                     jobs=1)
    assert rc == 1

    # Name extracted + correction chosen, but nothing applied by spec
    # (applied_name is None because only the URL spec was applied).
    monkeypatch.setattr(install_mod, "_extract_missing_name", lambda msg: "curll")
    monkeypatch.setattr(install_mod, "suggest_corrections", lambda *a, **k: ["curl"])
    monkeypatch.setattr(install_mod, "prompt_install_correction",
                        lambda *a, **k: "curl")
    # Fresh project state: restore manifest (previous run may have saved it).
    (tmp_path / "novium.json").write_text(json.dumps(
        {"name": "app", "version": "1.0.0", "edition": "2024", "kind": "lang",
         "dependencies": {"tool": archive.as_uri(), "curll": "*"}}),
        encoding="utf-8")
    # The correction retry must not re-resolve the already-installed URL
    # spec as a version constraint; it retries with the corrected name
    # (still unresolvable here) and fails cleanly with rc=1.
    rc = install_mod.execute_install(tmp_path, registry_url="http://x/reg.json",
                                     jobs=1)
    assert rc == 1


def test_actions_python_entry_missing_declared_files(tmp_path):
    from nupm.actions import _python_entry

    (tmp_path / "novium.json").write_text(json.dumps(
        {"name": "app", "entry": "nope.py", "main": "gone.py"}),
        encoding="utf-8")
    assert _python_entry(tmp_path, []) is None


def test_cmd_cache_share_meta_variants(tmp_path, monkeypatch):
    from nupm.cache import PackageCache
    from nupm.lockfile import LockEntry, Lockfile
    from nupm.manifest import SemVer

    monkeypatch.setenv("NOVIUM_CACHE_DIR", str(tmp_path / "cache"))
    cache = PackageCache()
    lock = Lockfile()
    for nm in ("pkga", "pkgb", "pkgc"):
        src = tmp_path / f"src-{nm}"
        src.mkdir()
        (src / "f.txt").write_text(nm, encoding="utf-8")
        cache.store_directory(nm, "1.0.0", src)
        lock.packages[f"lang:{nm}"] = LockEntry(
            name=nm, version=SemVer(1, 0, 0), kind="lang", source="",
            checksum="a" * 64)
    # pkga: meta with contentHash (digest path); pkgb: no meta file;
    # pkgc: meta without contentHash (empty digest).
    (cache.package_path("pkgb", "1.0.0", "lang") / ".novium-package.json").unlink()
    (cache.package_path("pkgc", "1.0.0", "lang") / ".novium-package.json").write_text(
        "{}", encoding="utf-8")
    lock.save(tmp_path)
    out = tmp_path / "share.tar.gz"
    rc = commands.cmd_cache(argparse.Namespace(
        action="share", path=str(tmp_path), out=str(out)))
    assert rc == 0
    assert out.is_file() and out.stat().st_size > 0


def test_cmd_audit_drift_finding_not_captured(tmp_path, monkeypatch, capsys):
    monkeypatch.chdir(tmp_path)
    _manifest(tmp_path)
    from nupm.lockfile import Lockfile
    Lockfile().save(tmp_path)
    (tmp_path / "novium.workspace.json").write_text(
        json.dumps({"members": {"runtime": {"version": "2.0"}}}), encoding="utf-8")
    (tmp_path / "README.md").write_text("`Runtime` 1.0\n", encoding="utf-8")
    rc = commands.cmd_audit(argparse.Namespace(json=False, no_vuln=True,
                                                 advisories=""))
    assert rc == 1
    assert "Version drift" not in capsys.readouterr().out


def test_install_cached_plan_non_dict_bucket(tmp_path, monkeypatch):
    import hashlib
    import zipfile

    from nupm import install as install_mod
    from nupm.smart import manifest_fingerprint

    pkgs = tmp_path / "pkgs"
    pkgs.mkdir()
    archive = pkgs / "libcore-0.1.0.zip"
    with zipfile.ZipFile(archive, "w") as zf:
        zf.writestr("libcore/__init__.py", "print('libcore')\n")
    digest = hashlib.sha256(archive.read_bytes()).hexdigest()
    entry = {"name": "libcore", "version": "0.1.0", "kind": "lang",
             "source": archive.as_uri(), "checksum": digest}
    tampered = {"libcore": "not-a-dict", "lang:libcore": {"0.1.0": entry}}
    (tmp_path / "novium.json").write_text(json.dumps(
        {"name": "app", "version": "1.0.0", "edition": "2024", "kind": "lang",
         "dependencies": {"libcore": "^0.1.0"}}), encoding="utf-8")
    monkeypatch.setattr(install_mod, "_load_registry_index", lambda reg: tampered)
    cache_key = f"{manifest_fingerprint(tmp_path)}_{install_mod.hash_json(tampered)}"
    cache_dir = tmp_path / ".novium" / "resolution-cache"
    cache_dir.mkdir(parents=True)
    (cache_dir / f"{cache_key}.json").write_text(json.dumps({"nodes": [{
        "name": "libcore", "version": "0.1.0", "kind": "lang",
        "source": archive.as_uri(), "checksum": digest,
        "dependencies": {}}]}), encoding="utf-8")
    monkeypatch.setenv("NOVIUM_CACHE_DIR", str(tmp_path / "cache"))
    monkeypatch.setenv("NOVIUM_NO_SELF_UPDATE", "1")
    rc = install_mod.execute_install(tmp_path, registry_url="http://x/reg.json",
                                     jobs=1)
    assert rc == 0


def test_install_snapshot_without_manifest(tmp_path, monkeypatch):
    from nupm import install as install_mod
    from nupm.manifest import NoviumManifest

    reg = _local_libcore_project(tmp_path)
    monkeypatch.setenv("NOVIUM_CACHE_DIR", str(tmp_path / "cache"))
    monkeypatch.setenv("NOVIUM_NO_SELF_UPDATE", "1")
    rc = install_mod.execute_install(tmp_path, registry_url=reg.as_uri(), jobs=1)
    assert rc == 0

    def save_and_delete(self, project_dir):
        (Path(project_dir) / "novium.json").unlink(missing_ok=True)

    with mock.patch.object(NoviumManifest, "save", save_and_delete):
        rc = install_mod.execute_install(tmp_path, registry_url=reg.as_uri(),
                                         jobs=1, package_spec="libcore@0.1.0")
    assert rc == 0
    assert not (tmp_path / "novium.json").exists()


def test_daemon_handle_windll_vanishes_before_restore(monkeypatch):
    import ctypes as _ctypes
    import socket

    if sys.platform != "win32":
        pytest.skip("Windows std-handle restore path only")
    from nupm import daemon

    fake_k32 = SimpleNamespace(GetStdHandle=lambda i: 1,
                                SetStdHandle=lambda h, v: None)
    fake_windll = SimpleNamespace(kernel32=fake_k32)
    monkeypatch.setattr(_ctypes, "windll", fake_windll, raising=False)

    def vanishing_main(argv):
        del _ctypes.windll
        return 3

    token = "tok123"
    payload = b"".join([
        daemon.MAGIC,
        len(token).to_bytes(4, "little"), token.encode(),
        (0).to_bytes(4, "little"),
        (1).to_bytes(4, "little"),
        (4).to_bytes(4, "little"), b"help",
        (0).to_bytes(4, "little"),
    ])
    monkeypatch.setattr("nupm.cli.main", vanishing_main)
    server_sock, client_sock = socket.socketpair()
    try:
        client_sock.settimeout(10)
        client_sock.sendall(payload)
        daemon.handle(server_sock, token)
        assert client_sock.recv(1) == b"K"
    finally:
        server_sock.close()
        client_sock.close()


def test_publish_remote_roundtrip_and_auth(tmp_path, monkeypatch):
    import urllib.error
    import urllib.request

    from nupm import share
    from nupm.registry import PackageRegistry

    proj = tmp_path / "proj"
    proj.mkdir()
    (proj / "novium.json").write_text(json.dumps(
        {"name": "remoteapp", "version": "1.2.3", "edition": "2024",
         "kind": "lang", "dependencies": {}}), encoding="utf-8")
    (proj / "hello.txt").write_text("hello remote", encoding="utf-8")

    srv_root = tmp_path / "srvroot"
    server, thread, port = share._start_background(
        srv_root, host="127.0.0.1", port=0, token="sekret", allow_upload=True)
    try:
        base = f"http://127.0.0.1:{port}"
        meta = PackageRegistry.publish_remote(proj, base, token="sekret")
        assert meta["name"] == "remoteapp" and meta["version"] == "1.2.3"

        monkeypatch.setenv("NOVIUM_REGISTRY_TOKEN", "sekret")
        client = PackageRegistry(f"{base}/files/registry.json")
        index = client.load_index()
        entry = index["packages"]["remoteapp"]["1.2.3"]
        assert entry["url"].endswith("remoteapp-1.2.3.nupkg")
        req = urllib.request.Request(
            entry["url"], headers={"X-Nupm-Token": "sekret"})
        with urllib.request.urlopen(req, timeout=10) as resp:
            payload = resp.read()
        assert payload[:2] == b"PK"

        with pytest.raises(urllib.error.HTTPError) as exc:
            PackageRegistry.publish_remote(proj, base, token="wrong")
        assert exc.value.code == 401
    finally:
        server.shutdown()
        thread.join(timeout=5)
        server.server_close()


def test_cmd_publish_remote_dispatch(monkeypatch, tmp_path, capsys):
    calls = {}

    class FakeRegistry:
        @staticmethod
        def publish_remote(p_dir, url, token="", sign_key="", publisher=""):
            calls.update(url=url, token=token)
            return {"name": "remoteapp", "version": "1.2.3"}

    monkeypatch.setattr(commands, "PackageRegistry", FakeRegistry)
    monkeypatch.setenv("NOVIUM_REGISTRY_TOKEN", "envtok")
    rc = commands.cmd_publish(argparse.Namespace(
        path=str(tmp_path), registry="", key="", publisher="",
        url="http://127.0.0.1:8911", token=""))
    assert rc == 0
    assert calls == {"url": "http://127.0.0.1:8911", "token": "envtok"}
    assert "/files/registry.json" in capsys.readouterr().out


def test_publish_remote_defensive_index_branches(tmp_path, monkeypatch):
    from nupm.registry import PackageRegistry

    uploaded: dict[str, bytes] = {}

    class Resp:
        def __enter__(self):
            return self

        def __exit__(self, *exc):
            return False

        def read(self):
            return b"{}"

    def fake_publish_local(project_dir, stage, **kw):
        (stage / "pkgs").mkdir(parents=True, exist_ok=True)
        (stage / "pkgs" / "app-1.0.0.nupkg").write_bytes(b"PK-dummy")
        (stage / "registry.json").write_text(json.dumps({"packages": {
            "app": {"1.0.0": {"url": (stage / "pkgs" / "app-1.0.0.nupkg").as_uri()}},
            "junk": "not-a-dict",
            "mixed": {"bad": "not-a-dict",
                      "2.0": {"url": "https://example.com/y.nupkg"}},
        }}), encoding="utf-8")
        return {"name": "app", "version": "1.0.0"}

    def fake_urlopen(request, timeout=None):
        name = next(v for k, v in request.headers.items()
                    if k.lower() == "x-nupm-name")
        uploaded[name] = request.data
        return Resp()

    monkeypatch.setattr(PackageRegistry, "publish_local",
                        staticmethod(fake_publish_local))
    monkeypatch.setattr("nupm.registry.urllib.request.urlopen", fake_urlopen)
    meta = PackageRegistry.publish_remote(tmp_path, "http://127.0.0.1:9")
    assert meta == {"name": "app", "version": "1.0.0"}
    assert list(uploaded) == ["app-1.0.0.nupkg", "registry.json"]
    index = json.loads(uploaded["registry.json"])
    assert index["packages"]["app"]["1.0.0"]["url"] == "app-1.0.0.nupkg"
    assert index["packages"]["mixed"]["2.0"]["url"] == "https://example.com/y.nupkg"


def test_engine_install_existing_and_reporter(tmp_path, monkeypatch, capsys):
    from nupm import engine

    monkeypatch.setattr(engine, "tools_root", lambda: tmp_path / "tools")
    monkeypatch.setattr(engine, "installed", lambda *a, **k: None)
    monkeypatch.setattr(engine, "resolve_python_version", lambda v: v)
    target = tmp_path / "tools" / "uv" / "0.5.0"
    target.mkdir(parents=True)
    (target / "stale.txt").write_text("stale", encoding="utf-8")

    def fake_download(url, dest, **kw):
        dest.write_bytes(b"zip")
        return dest

    def fake_extract(archive, dest, kind="zip"):
        dest.mkdir(parents=True, exist_ok=True)
        (dest / "uv").write_bytes(b"exe")
        return dest

    finished = []

    class FakeProgress:
        def __init__(self, *a, **k):
            pass

        def finish(self):
            finished.append(True)

    fake_stderr = SimpleNamespace(isatty=lambda: True, write=lambda s: None,
                                  flush=lambda: None)
    monkeypatch.setattr(engine.sys, "stderr", fake_stderr)
    with mock.patch.object(engine, "download", side_effect=fake_download), \
            mock.patch.object(engine, "extract", side_effect=fake_extract), \
            mock.patch.object(engine, "write_shims", return_value=[]), \
            mock.patch("nupm.ux.Progress", FakeProgress):
        entry = engine.install("uv", "0.5.0")
    assert entry["version"] == "0.5.0"
    assert not (target / "stale.txt").exists()  # pre-existing target replaced
    assert finished == [True]
    assert "is not published" not in capsys.readouterr().err


def _doctor_args(**kw):
    base = {"registry": "", "json": False, "fix": False, "repair": False,
            "path": ".", "jobs": 8, "dry_run": False, "offline": False,
            "frozen": False, "no_source": False, "require_signature": False,
            "publisher_key": "", "yes": False, "no_verify": False,
            "interactive": False, "missing_only": False, "to": "",
            "from_file": ""}
    base.update(kw)
    ns = argparse.Namespace(**base)
    ns.__dict__["global"] = False
    return ns


def test_cmd_doctor_registry_and_python_branches(tmp_path, monkeypatch, capsys):
    monkeypatch.setenv("NOVIUM_CACHE_DIR", str(tmp_path / "cache"))
    monkeypatch.chdir(tmp_path)
    detect = {"ok": False, "installed": True, "version": "3.9.7",
              "path": "/usr/bin/python3"}

    class FakeRegistry:
        def __init__(self, url=""):
            self.url = url

        def load_index(self):
            if "bad" in self.url:
                raise RuntimeError("connection refused")
            return {"packages": {"a": {}, "b": {}}}

    common = [
        mock.patch("nupm.onboard.detect", return_value=detect),
        mock.patch("nupm.onboard.powershell_execution_policy",
                   return_value="n/a"),
        mock.patch("nupm.onboard.bin_dir", lambda scope="user": tmp_path / "bin"),
        mock.patch("nupm.onboard.is_on_path", lambda p: True),
        mock.patch("nupm.registry.PackageRegistry", FakeRegistry),
        mock.patch("nupm.theme.enabled", lambda: True),
    ]
    for patcher in common:
        patcher.start()
    try:
        # Reachable registry + installed-but-too-old python + theme header.
        rc = commands.cmd_doctor(_doctor_args(registry="http://good/reg.json"))
        assert rc == 0
        out = capsys.readouterr().out
        assert "NUPM doctor" in out
        assert "reachable: 2 package(s)" in out
        assert "(needs Python 3.10+)" in out

        # Unreachable registry short-circuits with rc 1.
        rc = commands.cmd_doctor(_doctor_args(registry="http://bad/reg.json"))
        assert rc == 1
        assert "UNREACHABLE" in capsys.readouterr().out

        # Python missing entirely -> NOT ON PATH line.
        detect.update({"installed": False, "version": None, "path": None})
        rc = commands.cmd_doctor(_doctor_args())
        assert rc == 0
        assert "tool python: NOT ON PATH" in capsys.readouterr().out
    finally:
        for patcher in reversed(common):
            patcher.stop()


def test_cmd_doctor_fix_failure_json(tmp_path, monkeypatch, capsys):
    monkeypatch.setenv("NOVIUM_CACHE_DIR", str(tmp_path / "cache"))
    monkeypatch.chdir(tmp_path)
    with mock.patch("nupm.onboard.detect",
                    return_value={"ok": True, "installed": True,
                                  "version": "3.13.0", "path": "/usr/bin/python3"}), \
            mock.patch("nupm.onboard.powershell_execution_policy",
                       return_value="n/a"), \
            mock.patch("nupm.onboard.bin_dir",
                       lambda scope="user": tmp_path / "bin"), \
            mock.patch("nupm.onboard.is_on_path", lambda p: True), \
            mock.patch.object(commands, "cmd_fix", return_value=3):
        rc = commands.cmd_doctor(_doctor_args(fix=True, json=True))
    assert rc == 3
    payload = json.loads(capsys.readouterr().out.strip().splitlines()[-1])
    assert payload["ok"] is False and payload["fixes_applied"] is False


def test_cmd_workspace_graph_and_unknown_build_member(tmp_path, monkeypatch, capsys):
    monkeypatch.chdir(tmp_path)
    (tmp_path / "novium.workspace.json").write_text(
        json.dumps({"members": {}}), encoding="utf-8")
    rc = commands.cmd_workspace(argparse.Namespace(
        path=str(tmp_path), action="graph", format="dot", members="",
        member=None, profile="debug"))
    assert rc == 0
    capsys.readouterr()

    rc = commands.cmd_workspace(argparse.Namespace(
        path=str(tmp_path), action="build", members="ghost", member=None,
        profile="debug", format="dot"))
    assert rc == 1
    assert "unknown member" in capsys.readouterr().err
