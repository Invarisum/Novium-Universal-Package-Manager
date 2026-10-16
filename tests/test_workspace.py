import json
import tempfile
import unittest
from pathlib import Path

from nupm.workspace import WorkspaceManager


class TestWorkspace(unittest.TestCase):
    def test_workspace_audit_and_sync(self):
        # Point WorkspaceManager at the actual workspace root
        ws_root = Path(r"c:\Users\uchih\Novium software stack")
        ws = WorkspaceManager(ws_root)

        self.assertTrue((ws.root / "novium.workspace.json").is_file())
        self.assertIn("runtime", ws.members)
        self.assertIn("emulator", ws.members)
        self.assertIn("language", ws.members)

        # Run audit
        findings = ws.audit()
        self.assertIsInstance(findings, list)

        # Run sync
        res = ws.sync()
        self.assertEqual(res["status"], "synchronized")


if __name__ == "__main__":
    unittest.main()
