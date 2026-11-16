"""Exercise the read-only / maintenance command handlers on a valid project.

These are real handler invocations (not just argparse `--help`) so the linear
body of each command is covered, and they double as a no-crash regression net.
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

CASES = [
    ["manifest"],
    ["manifest", "--json"],
    ["audit", "--no-vuln"],
    ["audit", "--no-vuln", "--json"],
    ["doctor"],
    ["list"],
    ["tree"],
    ["verify"],
    ["info", "missing-pkg"],
    ["outdated", "--json"],
    ["sbom"],
    ["licenses"],
    ["licenses", "--json"],
    ["export-c-deps"],
    ["config", "list"],
    ["config", "list", "--json"],
    ["cache", "list"],
    ["lock", "show"],
    ["lock", "verify"],
    ["env", "show"],
    ["profile", "list"],
    ["workspace", "status"],
    ["workspace", "graph", "--format", "json"],
    ["workspace", "audit"],
    ["runtime", "list"],
    ["runtime", "current"],
    ["bundle", "list"],
    ["register", "list"],
    ["job", "list"],
    ["completion", "bash"],
    ["completion", "zsh"],
    ["completion", "powershell"],
    ["joke"],
    ["harden", "--no-workspace"],
    ["ci", "--json", "--no-build", "--no-test", "--no-workspace",
     "--no-audit", "--no-sbom", "--no-harden"],
    ["lint"],
    ["fix"],
    ["repair", "--check"],
    ["clean"],
    ["prune", "--dry-run"],
    ["export", "--dry-run", "--json"],
    ["git", "status"],
    ["why-not", "missing@1.0.0", "--json"],
    ["fetch", "--help"],
    ["index", "--help"],
]


class TestHandlerSmoke(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp(prefix="nupm-handler-smoke-")
        proj = Path(self.tmp)
        (proj / "novium.json").write_text(json.dumps({
            "name": "smoke", "version": "1.0.0", "kind": "lang",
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

    def test_handlers_do_not_crash(self):
        out, err = io.StringIO(), io.StringIO()
        env = {"NOVIUM_NO_SELF_UPDATE": "1", "NOVIUM_OFFLINE": "1",
               "NOVIUM_CACHE_DIR": str(Path(self.tmp) / "cache")}
        with mock.patch.dict(os.environ, env, clear=False), \
             contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            for argv in CASES:
                with self.subTest(command=" ".join(argv)):
                    out.seek(0), out.truncate(0)
                    err.seek(0), err.truncate(0)
                    try:
                        rc = main(argv)
                    except SystemExit as exc:
                        rc = int(exc.code or 0)
                    self.assertIn(rc, (0, 1, 2), f"{argv}: {err.getvalue()[:300]}")
                    self.assertNotIn("Traceback (most recent call last)",
                                     err.getvalue())


if __name__ == "__main__":
    unittest.main()
