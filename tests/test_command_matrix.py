"""Exercise every command handler branch on a valid temp project.

The goal is real coverage of ``nupm.commands``: each case below is a parsed
argv dispatched through ``nupm.cli.main``, with only the expensive leaf calls
(network, subprocess, self-update) mocked out. Assertions check the documented
exit-code contract and that no handler leaks a traceback.
"""
from __future__ import annotations

import contextlib
import io
import json
import os
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from nupm.cli import main

# (argv, extra env). Shared mocks are applied for every case below.
CASES: list[tuple[list[str], dict[str, str]]] = [
    (["init", "demo", "--force", "--kind", "lang"], {}),
    (["init", "demo", "--force", "--kind", "cabi"], {}),
    (["init", "demo", "--force", "--kind", "workspace"], {}),
    (["add", "foo@^1.0", "--dry-run", "--json"], {}),
    (["add", "cabi:bar@1.0", "--dry-run", "--dev"], {}),
    (["add", "foo@^1.0", "--dry-run", "--usual"], {}),
    (["add", "foo@^1.0", "--dry-run", "--editable"], {}),
    (["add", "foo@^1.0", "--yes", "--json"], {}),
    (["remove", "foo", "--dry-run"], {}),
    (["uninstall", "foo", "--kind", "lang"], {}),
    (["rollback", "--yes"], {}),
    (["reinstall", "--dry-run", "--json"], {}),
    (["repair", "--check"], {}),
    (["repair", "--yes", "--no-verify"], {}),
    (["bundle", "create", "b1", "foo@^1.0", "--force"], {}),
    (["bundle", "list"], {}),
    (["bundle", "install", "b1", "--yes"], {}),
    (["bundle", "remove", "b1", "--yes"], {}),
    (["fix", "--yes"], {}),
    (["install", "--dry-run", "--json"], {}),
    (["install", "--dev", "--dry-run"], {}),
    (["install", "--usual", "--dry-run"], {}),
    (["install", "--no-dev", "--dry-run"], {}),
    (["install", "--no-usual", "--dry-run"], {}),
    (["install", "--pin", "--dry-run"], {}),
    (["install", "--frozen", "--dry-run"], {}),
    (["install", "--offline", "--dry-run"], {}),
    (["install", "--missing-only", "--dry-run"], {}),
    (["install", "--platform", "windows", "--dry-run"], {}),
    (["search", "foo", "--json"], {}),
    (["list", "--json"], {}),
    (["pack", "."], {}),
    (["publish", "."], {}),
    (["vendor", "--dry-run", "--json"], {}),
    (["vendor", "--offline", "--dry-run"], {}),
    (["prune", "--dry-run", "--json"], {}),
    (["prune", "--yes"], {}),
    (["config", "get", "jobs"], {}),
    (["config", "set", "jobs", "4"], {}),
    (["config", "list", "--json"], {}),
    (["export", "--dry-run", "--json"], {}),
    (["import", "missing.tar.gz", "--dry-run", "--json"], {}),
    (["cache", "list"], {}),
    (["cache", "verify"], {}),
    (["cache", "objects"], {}),
    (["cache", "gc", "--dry-run"], {}),
    (["outdated", "--json"], {}),
    (["audit", "--no-vuln", "--json"], {}),
    (["doctor", "--repair", "--yes"], {}),
    (["manifest", "--json"], {}),
    (["stress", "--tier", "quick", "--only", "none"], {}),
    (["workspace", "status"], {}),
    (["workspace", "audit"], {}),
    (["workspace", "graph", "--format", "mermaid"], {}),
    (["workspace", "build", "--members", "nope"], {}),
    (["workspace", "install", "--members", "nope"], {}),
    (["export-c-deps"], {}),
    (["info", "foo"], {}),
    (["tree"], {}),
    (["why", "foo"], {}),
    (["verify"], {}),
    (["clean", "--all"], {}),
    (["git", "ignore"], {}),
    (["git", "status"], {}),
    (["runtime", "list"], {}),
    (["runtime", "current"], {}),
    (["runtime", "install", "rt", "1.0.0", ".", "--active"], {}),
    (["runtime", "use", "rt", "1.0.0"], {}),
    (["runtime", "remove", "rt", "1.0.0"], {}),
    (["x", "foo", "--help"], {}),
    (["update", "--bump", "major", "--dry-run", "--json"], {}),
    (["update", "foo", "--dry-run"], {}),
    (["b", "--no-sync"], {}),
    (["build", "--no-sync", "--profile", "debug"], {}),
    (["r", "--no-sync", "--no-env"], {}),
    (["t", "--tier", "quick"], {}),
    (["lint"], {}),
    (["self-update"], {}),
    (["harden", "--no-workspace"], {}),
    (["lock", "verify"], {}),
    (["lock", "hash"], {}),
    (["lock", "show"], {}),
    (["sbom", "--format", "spdx"], {}),
    (["sbom", "--format", "cyclonedx", "--json"], {}),
    (["licenses", "--strict", "--allow", "MIT"], {}),
    (["completion", "bash"], {}),
    (["ci", "--json", "--no-build", "--no-test", "--no-workspace",
      "--no-audit", "--no-sbom", "--no-harden"], {}),
    (["env", "create", "--dry-run"], {}),
    (["env", "show"], {}),
    (["env", "clean", "--dry-run"], {}),
    (["keygen", "--out", "keys"], {}),
    (["trust", "list"], {}),
    (["register-local", "src", "."], {}),
    (["register-cloud", "cloud", "https://example.com/src"], {}),
    (["register", "list"], {}),
    (["register", "sync", "--json"], {}),
    (["register", "remove", "src"], {}),
    (["why-not", "foo@1.0.0", "--json"], {}),
    # --- edge / error branches -------------------------------------------
    (["add", "foo@1.0", "--dev", "--usual", "--dry-run"], {}),
    (["add", "foo@1.0", "--from-file", "missing.txt", "--dry-run"], {}),
    (["remove", "nonexistent", "--dry-run", "--json"], {}),
    (["uninstall", "nonexistent", "--kind", "cabi"], {}),
    (["rollback"], {}),
    (["reinstall", "--yes"], {}),
    (["repair", "--check", "--json"], {}),
    (["bundle", "create", "b2"], {}),
    (["bundle", "install", "missing", "--yes"], {}),
    (["bundle", "remove", "missing", "--yes"], {}),
    (["fix"], {}),
    (["install", "--dev", "--usual", "--dry-run"], {}),
    (["install", "--from-file", "missing.txt", "--dry-run"], {}),
    (["install", "--no-source", "--dry-run"], {}),
    (["search", "--kind", "cabi", "--json"], {}),
    (["list", "--kind", "model", "--json"], {}),
    (["pack", "missing-dir"], {}),
    (["publish", "missing-dir"], {}),
    (["vendor", "--out", "vendor2", "--dry-run"], {}),
    (["prune", "--json"], {}),
    (["config", "get", "nonexistent"], {}),
    (["config", "set", "jobs", "not-an-int"], {}),
    (["export", "--out", "bundle.tar.gz", "--dry-run"], {}),
    (["import", "missing.tar.gz", "--dry-run"], {}),
    (["cache", "export", "--out", "cache.tar.gz", "--dry-run"], {}),
    (["cache", "import", "missing.tar.gz", "--dry-run"], {}),
    (["outdated", "--workspace", "--json"], {}),
    (["audit", "--advisories", "missing.json", "--no-vuln"], {}),
    (["doctor"], {}),
    (["manifest", "--path", "missing-dir"], {}),
    (["stress", "--tier", "apocalypse", "--only", "none", "--changed"], {}),
    (["stress", "--tier", "quick", "--only", "none", "--reuse", "missing.json"], {}),
    (["workspace", "graph", "--format", "json"], {}),
    (["workspace", "build", "runtime", "--profile", "debug"], {}),
    (["workspace", "install", "runtime", "--frozen", "--offline"], {}),
    (["serve", "--port", "0", "--dir", "srv"], {}),
    (["fetch", "file:///nonexistent", "--dry-run"], {}),
    (["index", "pypi", "nonexistent-pkg-xyz", "--no-deps", "--json"], {}),
    (["info", "nonexistent", "--registry", "missing.json"], {}),
    (["tree", "--json"], {}),
    (["why", "nonexistent"], {}),
    (["verify", "--json"], {}),
    (["clean", "--software", "runtime"], {}),
    (["git", "init"], {}),
    (["runtime", "list", "--active"], {}),
    (["runtime", "install", "rt", "1.0.0", "missing-src"], {}),
    (["runtime", "use", "missing", "1.0.0"], {}),
    (["runtime", "remove", "missing", "1.0.0"], {}),
    (["x", "nonexistent-pkg"], {}),
    (["update", "--all", "--bump", "patch", "--dry-run"], {}),
    (["b", "--software", "runtime", "--no-sync"], {}),
    (["r", "--software", "runtime", "--no-sync", "--no-env"], {}),
    (["t", "--software", "runtime", "--tier", "quick"], {}),
    (["lint", "--software", "runtime"], {}),
    (["harden"], {}),
    (["lock", "show", "--json"], {}),
    (["sbom", "--workspace", "--format", "spdx"], {}),
    (["licenses", "--deny", "GPL", "--strict"], {}),
    (["ci", "--no-audit", "--no-sbom", "--no-workspace", "--json"], {}),
    (["env", "run", "echo", "hello"], {}),
    (["env", "create", "--venv", "--dry-run"], {}),
    (["keygen", "--out", "keys2"], {}),
    (["trust", "add", "pub", "AAAA"], {}),
    (["trust", "rotate", "pub", "BBBB"], {}),
    (["trust", "remove", "pub"], {}),
    (["register", "watch", "--interval", "1"], {}),
    (["why-not", "foo", "--json"], {}),
    # --- third pass: --json / leaf branches --------------------------------
    (["manifest"], {}),
    (["audit", "--no-vuln"], {}),
    (["doctor", "--json"], {}),
    (["list"], {}),
    (["tree"], {}),
    (["outdated"], {}),
    (["info", "foo"], {}),
    (["verify"], {}),
    (["bundle", "list", "--json"], {}),
    (["cache", "list", "--json"], {}),
    (["config", "list"], {}),
    (["profile", "list"], {}),
    (["register", "list", "--json"], {}),
    (["runtime", "list", "--json"], {}),
    (["job", "list", "--json"], {}),
    (["sbom"], {}),
    (["licenses"], {}),
    (["ci", "--no-build", "--no-test", "--no-harden", "--no-audit",
      "--no-sbom", "--no-workspace"], {}),
    (["ci", "--no-test", "--no-harden", "--no-audit", "--no-sbom",
      "--no-workspace"], {}),
    (["ci", "--no-build", "--no-harden", "--no-audit", "--no-sbom",
      "--no-workspace"], {}),
    (["ci", "--no-build", "--no-test", "--no-audit", "--no-sbom",
      "--no-workspace"], {}),
    (["ci", "--no-build", "--no-test", "--no-harden", "--no-sbom",
      "--no-workspace"], {}),
    (["ci", "--no-build", "--no-test", "--no-harden", "--no-audit",
      "--no-workspace"], {}),
    (["env", "show", "--json"], {}),
    (["env", "clean"], {}),
    (["git", "status", "--json"], {}),
    (["workspace", "status", "--path", "."], {}),
    (["workspace", "audit", "--path", "."], {}),
    (["stress", "--tier", "standard", "--only", "none", "--extra-args", "-v"], {}),
    (["stress", "--tier", "ruthless", "--only", "none", "--reuse", "auto"], {}),
    (["fetch", "file:///nonexistent --out d", "--json"], {}),
    (["index", "crates", "nonexistent-crate-xyz", "--all", "--json"], {}),
    (["runtime", "install", "rt", "1.0.0", ".", "--kind", "lang",
      "--no-active"], {}),
    (["update", "foo", "--bump", "patch", "--dry-run"], {}),
    (["update", "--workspace", "--dry-run"], {}),
    (["clean"], {}),
    (["prune", "--dry-run"], {}),
    (["vendor", "--dry-run"], {}),
    (["export", "--dry-run"], {}),
    (["import", "missing.tar.gz", "--dry-run"], {}),
    (["add", "foo@^1.0", "--dry-run"], {}),
    (["remove", "foo", "--dry-run"], {}),
    (["install", "--dry-run"], {}),
    (["reinstall", "--dry-run"], {}),
    (["repair", "--check"], {}),
    (["fix", "--path", "."], {}),
    (["why-not", "foo@1.0.0"], {}),
]


class TestCommandMatrix(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp(prefix="nupm-matrix-")
        proj = Path(self.tmp)
        (proj / "novium.json").write_text(json.dumps({
            "name": "matrix", "version": "1.0.0", "kind": "lang",
        }), encoding="utf-8")
        (proj / "novium.lock.json").write_text(json.dumps({
            "lockfileVersion": 2, "packages": {}, "contentHash": "0" * 64,
        }), encoding="utf-8")
        self._old_cwd = Path.cwd()
        os.chdir(self.tmp)

    def tearDown(self):
        os.chdir(str(self._old_cwd))
        import shutil
        shutil.rmtree(self.tmp, ignore_errors=True)

    def test_matrix(self):
        out, err = io.StringIO(), io.StringIO()
        base_env = {"NOVIUM_NO_SELF_UPDATE": "1", "NOVIUM_OFFLINE": "1",
                    "NOVIUM_CACHE_DIR": str(Path(self.tmp) / "cache"),
                    "NOVIUM_RUNTIMES_DIR": str(Path(self.tmp) / "runtimes")}
        patchers = [
            mock.patch("nupm.commands.execute_install", return_value=0),
            mock.patch("nupm.install.check_for_updates", return_value=0),
            mock.patch("nupm.selfupdate.maybe_self_update"),
            mock.patch("nupm.selfupdate.check_self_update",
                       return_value=(False, "1.0.0", "1.0.0")),
            mock.patch("nupm.actions.do_build", return_value=0),
            mock.patch("nupm.actions.do_run", return_value=0),
            mock.patch("nupm.smart._run_shell", return_value=0),
            mock.patch("nupm.commands.PackageRegistry.serve"),
            mock.patch("nupm.commands.sync_sources", return_value=0),
            mock.patch("nupm.commands.time.sleep", side_effect=KeyboardInterrupt),
            mock.patch("subprocess.run", return_value=mock.Mock(returncode=0)),
        ]
        with contextlib.ExitStack() as stack, \
             mock.patch.dict(os.environ, base_env, clear=False), \
             contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            for patcher in patchers:
                stack.enter_context(patcher)
            for argv, extra_env in CASES:
                with self.subTest(command=" ".join(argv)), \
                     mock.patch.dict(os.environ, extra_env, clear=False):
                    out.seek(0), out.truncate(0)
                    err.seek(0), err.truncate(0)
                    try:
                        rc = main(argv)
                    except SystemExit as exc:
                        rc = int(exc.code or 0)
                    self.assertIn(rc, (0, 1, 2), f"{argv}: {err.getvalue()[:300]}")
                    self.assertNotIn("Traceback (most recent call last)",
                                     err.getvalue(), f"{argv}")


if __name__ == "__main__":
    unittest.main()
