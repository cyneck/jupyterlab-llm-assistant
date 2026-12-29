"""Upgrade checks for existing .llm-assistant projects opened with Pi."""

import json
import sys
import tempfile
import unittest
from pathlib import Path

if __name__ == "__main__":
    sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from pi_rpc.bridge import PiRpcBridge
from pi_rpc.config import get_config
from pi_rpc.safety import Denied
from pi_rpc.sessions import list_sessions
from pi_rpc.workspace import WorkspaceError, list_tree, read_file


class WorkspaceUpgradeTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name).resolve() / "repo"
        self.agent = self.root.parent / "agent"
        self.old = self.root / ".llm-assistant"
        (self.old / "sessions").mkdir(parents=True)
        self.config = self.old / "config.json"
        self.config.write_text('{"apiKey":"legacy-secret"}')
        self.session = self.old / "sessions" / "original.json"
        self.session.write_text('{"messages":["original"]}')
        self.bridge = PiRpcBridge(cwd=str(self.root), agent_dir=str(self.agent))
        self.bridge.initialize_workspace()

    def test_no_implicit_credentials_or_session_migration(self):
        self.assertNotIn("legacy-secret", json.dumps(get_config(self.agent)))
        self.assertFalse((self.agent / "auth.json").exists())
        self.assertEqual(list_sessions(sessions_dir=str(self.agent / "sessions")), [])
        self.assertEqual(self.config.read_text(), '{"apiKey":"legacy-secret"}')
        self.assertEqual(self.session.read_text(), '{"messages":["original"]}')

    async def test_previous_config_is_not_a_context_attachment_or_tool_target(self):
        entries = list_tree(self.root)["entries"]
        self.assertNotIn(".llm-assistant", {entry["name"] for entry in entries})
        path = ".llm-assistant/config.json"
        with self.assertRaises(WorkspaceError):
            read_file(self.root, path)
        guard = self.bridge.safety
        for tool in ("read", "write", "trash"):
            with self.assertRaises(Denied):
                await guard.tool(self.root, "main", guard.main, tool, {"path": path, "content": ""})
        self.assertEqual(self.config.read_text(), '{"apiKey":"legacy-secret"}')


if __name__ == "__main__":
    unittest.main()
