"""Workspace audit/sync tests (self-contained; no machine-specific paths)."""
from __future__ import annotations

import json
import tempfile
import unittest
from pathlib import Path

from nupm.workspace import WorkspaceManager

MEMBERS = {
    "runtime": {"path": "runtime"},
    "emulator": {"path": "emulator"},
    "language": {"path": "language"},
}


def _make_workspace(root: Path) -> None:
    (root / "novium.workspace.json").write_text(
        json.dumps({"name": "test-stack", "members": MEMBERS}, indent=2),
        encoding="utf-8")
    for key in MEMBERS:
        member = root / key
        member.mkdir(parents=True, exist_ok=True)
        (member / "novium.json").write_text(
            json.dumps({"name": key, "version": "1.0.0", "kind": "lang"}),
            encoding="utf-8")


class TestWorkspace(unittest.TestCase):
    def test_workspace_audit_and_sync(self):
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            _make_workspace(root)
            ws = WorkspaceManager(root)

            self.assertTrue((ws.root / "novium.workspace.json").is_file())
            self.assertIn("runtime", ws.members)
            self.assertIn("emulator", ws.members)
            self.assertIn("language", ws.members)

            findings = ws.audit()
            self.assertIsInstance(findings, list)

            res = ws.sync()
            self.assertEqual(res["status"], "synchronized")
            self.assertTrue((root / ".novium-cdeps.json").is_file())


if __name__ == "__main__":
    unittest.main()
