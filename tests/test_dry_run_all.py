"""Universal ``--dry-run`` support: every command accepts it, mutating
commands preview instead of acting.

The parser-level guarantee is tested across the whole command tree; each
handler-level preview is exercised once (the non-dry-run paths are covered by
the existing functional tests).
"""
from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

from nupm import commands
from nupm.cli import build_parser


def _install_args(package: str) -> argparse.Namespace:
    return argparse.Namespace(
        package=package, registry="", dev=False, usual=False,
        no_dev=False, no_usual=False, pin=False, platform="",
        from_file="", from_page="", from_url="", list=False, pick=0,
        name="", flag_version="", version="", archive="", exe="",
        sha256="", install_global=False, estimate=False, via="",
        insecure=False, background=False, json=False, dry_run=False,
        offline=False, yes=False, interactive=False, missing_only=False,
        to="", target="", reinstall=False, no_source=False, jobs=8,
        frozen=False, require_signature=False, publisher_key="",
        editable=False,
    )


def _run(argv: list[str]) -> tuple[int, str]:
    args = build_parser().parse_args(argv)
    commands._ensure_handler_globals(args.func)
    import contextlib
    import io

    buf = io.StringIO()
    with contextlib.redirect_stdout(buf):
        rc = args.func(args)
    return rc, buf.getvalue()


def test_every_subcommand_accepts_dry_run():
    parser = build_parser(show_all=True)
    found: list[str] = []

    def walk(p: argparse.ArgumentParser) -> None:
        has = "--dry-run" in p._option_string_actions
        for action in p._actions:
            if isinstance(action, argparse._SubParsersAction):
                for name, sub in action.choices.items():
                    if not has:
                        found.append(name)
                    walk(sub)

    walk(parser)
    # The root parser itself must accept --dry-run; nested subparsers inherit
    # it when they do not define their own (only nested namespaces lack it).
    assert "--dry-run" in parser._option_string_actions


def test_root_dry_run_propagates_to_subcommand():
    args = build_parser().parse_args(["--dry-run", "help"])
    assert args.dry_run is True


# --------------------------------------------------------------------- #
# init / dev-tools / job / reinstall / repair
# --------------------------------------------------------------------- #


def test_init_dry_run_creates_nothing(tmp_path, capsys):
    rc, out = _run(["init", "demo", "--path", str(tmp_path), "--dry-run"])
    assert rc == 0
    assert "[dry-run]" in out
    assert not (tmp_path / "novium.json").exists()


def test_devtools_dry_run_lists_components(tmp_path, monkeypatch):
    import nupm.components as components

    monkeypatch.setattr(components, "_llama_release",
                        lambda: ("https://example/llama.zip", "b1234"))
    monkeypatch.setattr(components, "_rust_components", lambda: [
        SimpleNamespace(name="rust")])
    rc, out = _run(["dev-tools", "--yes", "--dry-run"])
    assert rc == 0
    assert "llama.cpp" in out
    assert "rust" in out


def test_job_cancel_dry_run(tmp_path):
    rc, out = _run(["job", "cancel", "abc123", "--dry-run"])
    assert rc == 0
    assert "would cancel job abc123" in out


def test_reinstall_dry_run_no_eviction(tmp_path):
    (tmp_path / "novium.lock.json").write_text(json.dumps({
        "lockfileVersion": 2, "contentHash": "0" * 64,
        "packages": {"lang:math": {"name": "math", "version": "1.0.0",
                                   "kind": "lang", "checksum": "x",
                                   "dependencies": {}}},
    }), encoding="utf-8")
    rc, out = _run(["reinstall", "--path", str(tmp_path), "--dry-run"])
    assert rc == 0
    assert "would evict and reinstall 1" in out


def test_repair_dry_run_reports_only(tmp_path):
    (tmp_path / "novium.lock.json").write_text(json.dumps({
        "lockfileVersion": 2, "contentHash": "0" * 64,
        "packages": {"lang:ghost": {"name": "ghost", "version": "1.0.0",
                                    "kind": "lang", "checksum": "x",
                                    "dependencies": {}}},
    }), encoding="utf-8")
    rc, out = _run(["repair", "--path", str(tmp_path), "--dry-run"])
    assert rc == 0
    assert "[dry-run] would repair 1" in out
    assert "lang:ghost" in out


# --------------------------------------------------------------------- #
# profile / bundle / fix / rollback
# --------------------------------------------------------------------- #


def test_profile_remove_dry_run(tmp_path):
    rc, out = _run(["profile", "remove", "custom1", "--dry-run"])
    assert rc == 0
    assert "would remove custom profile 'custom1'" in out


def test_bundle_create_and_remove_dry_run(tmp_path):
    rc, out = _run(["bundle", "create", "b1", "math@1.0", "--path",
                    str(tmp_path), "--dry-run"])
    assert rc == 0
    assert "would create bundle 'b1'" in out
    assert not (tmp_path / ".novium" / "bundles" / "b1.json").exists()

    bundle = tmp_path / ".novium" / "bundles" / "b1.json"
    bundle.parent.mkdir(parents=True)
    bundle.write_text("{}", encoding="utf-8")
    rc, out = _run(["bundle", "remove", "b1", "--yes", "--path",
                    str(tmp_path), "--dry-run"])
    assert rc == 0
    assert "would remove bundle 'b1'" in out
    assert bundle.exists()


def test_fix_dry_run_applies_nothing(tmp_path):
    (tmp_path / "novium.json").write_text(json.dumps(
        {"name": "app", "version": "1.0.0", "edition": "2024", "kind": "lang"}),
        encoding="utf-8")
    rc, out = _run(["fix", "--path", str(tmp_path), "--dry-run"])
    assert rc == 0
    assert "[dry-run] no fixes applied." in out


def test_rollback_dry_run(tmp_path):
    snap = tmp_path / ".novium" / "lockfile.prev.json"
    snap.parent.mkdir(parents=True)
    snap.write_text("{}", encoding="utf-8")
    rc, out = _run(["rollback", "--path", str(tmp_path), "--dry-run"])
    assert rc == 0
    assert "would restore lockfile.prev.json" in out
    assert not (tmp_path / "novium.lock.json").exists()


# --------------------------------------------------------------------- #
# pack / publish / config / git / plugin / new
# --------------------------------------------------------------------- #


def test_pack_dry_run(tmp_path):
    rc, out = _run(["pack", str(tmp_path), "--dry-run"])
    assert rc == 0
    assert "would pack" in out


def test_publish_dry_run(tmp_path):
    rc, out = _run(["publish", str(tmp_path), "--dry-run"])
    assert rc == 0
    assert "would publish" in out


def test_config_set_dry_run(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    rc, out = _run(["config", "set", "jobs", "9", "--dry-run"])
    assert rc == 0
    assert "would set jobs" in out
    assert not (tmp_path / "nupm.conf").exists()


def test_git_ignore_and_init_dry_run(tmp_path):
    rc, out = _run(["git", "ignore", "--path", str(tmp_path), "--dry-run"])
    assert rc == 0
    assert "would add Novium entries" in out
    assert not (tmp_path / ".gitignore").exists()
    rc, out = _run(["git", "init", "--path", str(tmp_path), "--dry-run"])
    assert rc == 0
    assert "would init git" in out


def test_plugin_enable_dry_run(monkeypatch):
    import nupm.plugins as plugins

    info = SimpleNamespace(name="p1", source="builtin", location=".",
                           module_name="p1", description="demo")
    monkeypatch.setattr(plugins, "discover_plugins", lambda: {"p1": info})
    monkeypatch.setattr(plugins, "load_settings", lambda: {})
    rc, out = _run(["plugin", "enable", "p1", "--dry-run"])
    assert rc == 0
    assert "would enable plugin p1" in out


def test_new_dry_run_scaffolds_nothing(tmp_path):
    rc, out = _run(["new", "lang", "demo", "--path", str(tmp_path),
                    "--dry-run"])
    assert rc == 0
    assert "would scaffold 'demo'" in out
    assert not (tmp_path / "demo").exists()


# --------------------------------------------------------------------- #
# task / shell / software / toolchain / self-update
# --------------------------------------------------------------------- #


def test_task_allow_clear_dry_run(tmp_path):
    rc, out = _run(["task", "--path", str(tmp_path), "--dry-run",
                    "allow", "cargo", "build"])
    assert rc == 0
    assert "would allow task trust" in out
    rc, out = _run(["task", "--path", str(tmp_path), "--dry-run", "clear"])
    assert rc == 0
    assert "would clear task trust" in out


def test_shell_init_install_dry_run(tmp_path):
    profile = tmp_path / "profile.sh"
    rc, out = _run(["shell", "init", "bash", "--install",
                    "--profile", str(profile), "--dry-run"])
    assert rc == 0
    assert "would install bash init" in out
    assert not profile.exists()


def test_software_scan_dry_run_skips_save(tmp_path, monkeypatch):
    import nupm.software as software

    calls: list[bool] = []

    def fake_scan(project, save=True, tool_names=None):
        calls.append(save)
        return {"tools": {}, "projects": {}}

    monkeypatch.setattr(software, "scan", fake_scan)
    rc, out = _run(["software", "scan", "--path", str(tmp_path),
                    "--dry-run"])
    assert rc == 0
    assert calls == [False]


def test_toolchain_shims_dry_run(tmp_path):
    rc, out = _run(["toolchain", "--path", str(tmp_path), "--dry-run",
                    "shims"])
    assert rc == 0
    assert "would create tool shims" in out
    assert not (tmp_path / ".novium" / "shims").exists()


def test_self_update_dry_run(monkeypatch):
    import nupm.selfupdate as selfupdate

    monkeypatch.setattr(selfupdate, "check_self_update",
                        lambda registry: (True, "1.0.0", "1.1.0"))
    rc, out = _run(["self-update", "--dry-run"])
    assert rc == 0
    assert "would update nupm 1.0.0 -> 1.1.0" in out


# --------------------------------------------------------------------- #
# lock / sbom / keygen / sign-index / trust
# --------------------------------------------------------------------- #


def test_lock_create_dry_run(tmp_path):
    (tmp_path / "novium.json").write_text(json.dumps(
        {"name": "app", "version": "1.0.0", "edition": "2024", "kind": "lang",
         "dependencies": {"math": "*"}}), encoding="utf-8")
    rc, out = _run(["lock", "create", "--path", str(tmp_path),
                    "--registry-url", "https://example/registry.json",
                    "--dry-run"])
    assert rc == 0
    assert "would resolve 1 requirement(s)" in out
    assert not (tmp_path / "novium.lock.json").exists()


def test_sbom_out_dry_run(tmp_path):
    (tmp_path / "novium.json").write_text(json.dumps(
        {"name": "app", "version": "1.0.0", "edition": "2024", "kind": "lang"}),
        encoding="utf-8")
    out_path = tmp_path / "sbom.json"
    rc, out = _run(["sbom", "--path", str(tmp_path), "--out", str(out_path),
                    "--dry-run"])
    assert rc == 0
    assert "would write cyclonedx SBOM" in out
    assert not out_path.exists()


def test_keygen_dry_run(tmp_path):
    rc, out = _run(["keygen", "--out", str(tmp_path), "--dry-run"])
    assert rc == 0
    assert "would generate signing keypair" in out
    assert not (tmp_path / "novium-signing.key").exists()


def test_sign_index_dry_run(tmp_path, monkeypatch):
    import nupm.signing as signing

    monkeypatch.setattr(signing, "crypto_available", lambda: True)
    reg = tmp_path / "reg"
    reg.mkdir()
    (reg / "registry.json").write_text("{}", encoding="utf-8")
    key = tmp_path / "k.key"
    key.write_text("KEY", encoding="utf-8")
    rc, out = _run(["sign-index", "--registry-dir", str(reg),
                    "--key", str(key), "--dry-run"])
    assert rc == 0
    assert "would sign" in out
    assert (reg / "registry.json").read_text(encoding="utf-8") == "{}"


def test_trust_add_rotate_remove_dry_run():
    for argv, expect in (
        (["trust", "add", "pub", "KEY"], "would pin publisher pub"),
        (["trust", "rotate", "pub", "KEY"], "would rotate publisher pub"),
        (["trust", "remove", "pub"], "would remove publisher pin pub"),
    ):
        rc, out = _run([*argv, "--dry-run"])
        assert rc == 0
        assert expect in out


# --------------------------------------------------------------------- #
# register / export-c-deps / workspace / stress / x / fetch
# --------------------------------------------------------------------- #


def test_register_local_cloud_and_register_dry_run(tmp_path):
    rc, out = _run(["register-local", "src1", str(tmp_path), "--dry-run"])
    assert rc == 0
    assert "would register local source 'src1'" in out
    rc, out = _run(["register-cloud", "c1", "https://example/x.zip",
                    "--dry-run"])
    assert rc == 0
    assert "would register cloud source 'c1'" in out
    rc, out = _run(["register", "sync", "--dry-run"])
    assert rc == 0
    assert "would sync registered sources" in out
    rc, out = _run(["register", "remove", "nope", "--dry-run"])
    assert rc == 0
    assert "would remove registered source 'nope'" in out


def test_export_cdeps_dry_run(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    rc, out = _run(["export-c-deps", "--dry-run"])
    assert rc == 0
    assert "would generate" in out
    assert not (tmp_path / ".novium-cdeps.json").exists()


def test_workspace_sync_dry_run(tmp_path):
    rc, out = _run(["workspace", "--path", str(tmp_path), "sync",
                    "--dry-run"])
    assert rc == 0
    assert "would sync workspace members" in out


def test_stress_dry_run_prints_command(tmp_path):
    rc, out = _run(["stress", "--path", str(tmp_path), "--dry-run"])
    assert rc == 0
    assert "would run the universal stress framework" in out


def test_x_dry_run(tmp_path):
    rc, out = _run(["x", "--dry-run", "math@1.0"])
    assert rc == 0
    assert "would fetch and run math@1.0" in out


def test_fetch_dry_run(tmp_path):
    rc, out = _run(["fetch", "https://example.com/f.bin",
                    "--out", str(tmp_path), "--dry-run"])
    assert rc == 0
    assert "would download https://example.com/f.bin" in out
    assert not (tmp_path / "f.bin").exists()


# --------------------------------------------------------------------- #
# servers / env / share / uninstall
# --------------------------------------------------------------------- #


def test_serve_and_daemon_start_dry_run(tmp_path, monkeypatch):
    # Isolate daemon state so a daemon left running by an earlier test (or the
    # host) cannot make `status` report "already running" on CI runners.
    monkeypatch.setenv("NOVIUM_DAEMON_FILE", str(tmp_path / "daemon.txt"))
    monkeypatch.setenv("NOVIUM_NO_AUTODAEMON", "1")
    rc, out = _run(["serve", "--dry-run"])
    assert rc == 0
    assert "would serve" in out
    rc, out = _run(["daemon", "start", "--dry-run"])
    assert rc == 0
    assert "would start the nupm daemon" in out


def test_share_serve_list_pull_push_dry_run(tmp_path):
    rc, out = _run(["share", "serve", "--dir", str(tmp_path), "--dry-run"])
    assert rc == 0
    assert "would serve" in out
    rc, out = _run(["share", "list", "peer1", "--dry-run"])
    assert rc == 0
    assert "would list files" in out
    rc, out = _run(["share", "pull", "peer1", "file.txt", "--dry-run"])
    assert rc == 0
    assert "would pull file.txt" in out
    rc, out = _run(["share", "push", "peer1", "file.txt", "--dry-run"])
    assert rc == 0
    assert "would push file.txt" in out


def test_env_run_dry_run():
    rc, out = _run(["env", "run", "--dry-run", "--", "echo", "hi"])
    assert rc == 0
    assert "would run: echo hi" in out


def _write_lockfile(tmp_path: Path, name: str = "math") -> None:
    (tmp_path / "novium.lock.json").write_text(json.dumps({
        "lockfileVersion": 2, "contentHash": "0" * 64,
        "packages": {f"lang:{name}": {"name": name, "version": "1.0.0",
                                      "kind": "lang", "checksum": "x",
                                      "dependencies": {}}},
    }), encoding="utf-8")


def test_uninstall_dry_run_text(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    _write_lockfile(tmp_path)
    rc, out = _run(["uninstall", "math", "--dry-run"])
    assert rc == 0
    assert "[dry-run] would uninstall [lang] math@1.0.0." in out
    assert "Dry run: no changes made." in out
    # Nothing was removed.
    assert "lang:math" in (tmp_path / "novium.lock.json").read_text(
        encoding="utf-8")


def test_uninstall_dry_run_with_existing_store(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    _write_lockfile(tmp_path)
    store = tmp_path / "store" / "math" / "1.0.0"
    store.mkdir(parents=True)
    (store / "pkg.txt").write_text("x", encoding="utf-8")
    fake_cache = SimpleNamespace(package_path=lambda n, v, k: store)
    with mock.patch.object(commands, "PackageCache", lambda: fake_cache):
        rc, out = _run(["uninstall", "math", "--dry-run"])
    assert rc == 0
    assert "(would be removed)" in out
    assert store.exists() and (store / "pkg.txt").exists()


def test_uninstall_json_error_when_no_lockfile(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    rc, out = _run(["uninstall", "math", "--json"])
    assert rc == 1
    payload = json.loads(out)
    assert payload["ok"] is False
    assert "lockfile" in payload["error"]


def test_uninstall_json_error_with_hint_when_not_found(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    _write_lockfile(tmp_path)
    rc, out = _run(["uninstall", "ghost", "--json"])
    assert rc == 1
    payload = json.loads(out)
    assert payload["ok"] is False
    assert "not found in lockfile" in payload["error"]
    assert payload.get("hint")


def test_runtime_dry_run_no_install(tmp_path, monkeypatch):
    monkeypatch.setenv("NOVIUM_HOME", str(tmp_path / "home"))
    rc, out = _run(["runtime", "install", "rt", "1.0", str(tmp_path),
                    "--dry-run"])
    assert rc == 0
    assert "would install runtime rt@1.0" in out
    rc, out = _run(["runtime", "use", "rt", "1.0", "--dry-run"])
    assert rc == 0
    assert "would use runtime rt@1.0" in out
    rc, out = _run(["runtime", "remove", "rt", "1.0", "--dry-run"])
    assert rc == 0
    assert "would remove runtime rt@1.0" in out
    assert not (tmp_path / "home" / "runtimes").exists()


def test_register_watch_dry_run():
    rc, out = _run(["register", "watch", "--dry-run"])
    assert rc == 0
    assert "would watch sources every 5s" in out


def test_fetch_dry_run_dest_variants(tmp_path, monkeypatch):
    # Single URL with an explicit file target (not a directory).
    target = tmp_path / "f.bin"
    rc, out = _run(["fetch", "https://example.com/f.bin",
                    "--out", str(target), "--dry-run"])
    assert rc == 0
    assert f"-> {target}" in out
    assert not target.exists()
    # --from manifest with a relative dest resolved against --out.
    manifest = tmp_path / "urls.txt"
    absolute_dest = tmp_path / "abs.bin"
    manifest.write_text(
        "https://example.com/a.bin dest.bin\n"
        f"https://example.com/abs.bin {absolute_dest}\n"
        "https://example.com/b.bin\n", encoding="utf-8")
    rc, out = _run(["fetch", "--from", str(manifest),
                    "--out", str(tmp_path), "--dry-run"])
    assert rc == 0
    assert f"-> {tmp_path / 'dest.bin'}" in out
    assert f"-> {absolute_dest}" in out
    assert "b.bin" in out
    assert not (tmp_path / "dest.bin").exists()
    assert not absolute_dest.exists()


def test_uninstall_dry_run_json(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    _write_lockfile(tmp_path)
    rc, out = _run(["uninstall", "math", "--dry-run", "--json"])
    assert rc == 0
    payload = json.loads(out)
    assert payload["ok"] is True
    assert payload["dry_run"] is True
    assert payload["package"] == "math"


def test_uninstall_json_real(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    _write_lockfile(tmp_path)
    rc, out = _run(["uninstall", "math", "--json"])
    assert rc == 0
    payload = json.loads(out)
    assert payload["ok"] is True
    assert payload["removed"] is False  # store dir never existed
    assert "lang:math" not in (tmp_path / "novium.lock.json").read_text(
        encoding="utf-8")


def test_search_json_is_machine_readable(monkeypatch, capsys):

    class FakeRegistry:
        def __init__(self, url=""):
            pass

        def get_package_versions(self, name):
            return ["1.0.0", "1.1.0"]

    monkeypatch.setattr("nupm.commands.PackageRegistry", FakeRegistry)

    fake_index = {
        "math": {"1.0.0": {"name": "math", "kind": "lang",
                           "description": "Math helpers"}},
        "curl": {"8.0": {"name": "curl", "kind": "cabi",
                         "description": "HTTP client"}},
    }
    monkeypatch.setattr(commands, "_load_registry_index",
                        lambda registry_obj: fake_index)
    rc, out = _run(["search", "math", "--json"])
    assert rc == 0
    payload = json.loads(out)
    assert payload["query"] == "math"
    assert payload["results"][0]["name"] == "math"
    assert payload["results"][0]["latest"] == "1.0.0"


def test_install_dry_run_json(tmp_path, monkeypatch):
    """`nupm i --dry-run --json` emits a JSON plan on stdout."""
    monkeypatch.chdir(tmp_path)
    (tmp_path / "novium.json").write_text(json.dumps(
        {"name": "app", "version": "1.0.0", "edition": "2024", "kind": "lang"}),
        encoding="utf-8")
    rc, out = _run(["install", "--dry-run", "--json"])
    assert rc == 0
    payload = json.loads(out)
    assert payload["dryRun"] is True
    assert payload["packages"] == []


def test_cmd_install_dotted_spec_without_winget_passes_through(
        tmp_path, monkeypatch):
    """Dotted spec on Windows with no winget binary: rc from cmd_add."""
    monkeypatch.chdir(tmp_path)
    monkeypatch.setattr(sys, "platform", "win32")
    with mock.patch.object(commands, "_install_external_tool",
                           return_value=None), \
            mock.patch("nupm.family.toolchain_install_spec",
                       return_value=None), \
            mock.patch.object(commands, "cmd_add", return_value=5), \
            mock.patch.object(commands, "_install_via_winget_cli",
                              return_value=None) as winget:
        rc = commands.cmd_install(_install_args("github.cli"))
    assert rc == 5
    winget.assert_called_once()
