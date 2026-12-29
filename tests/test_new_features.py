"""Regression checks for the single Pi service and Jupyter upgrade path."""

import os
import sys
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock, patch

if __name__ == "__main__":
    sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from jupyterlab_llm_assistant.serverextension import load_jupyter_server_extension as old_loader
from pi_rpc.bridge import PiRpcBridge
from pi_rpc.serverextension import load_jupyter_server_extension as pi_loader


class ServiceTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.project = Path(tmp.name) / "project"
        self.project.mkdir()
        self.agent = Path(tmp.name) / "agent"

    def test_upgrade_registers_only_pi_routes_once_in_either_order(self):
        with patch.dict(os.environ, PI_RPC_CWD=str(self.project), PI_CODING_AGENT_DIR=str(self.agent)):
            for first, second in [(old_loader, pi_loader), (pi_loader, old_loader)]:
                web = SimpleNamespace(settings={"base_url": "/user/test/"}, add_handlers=Mock())
                app = SimpleNamespace(web_app=web, log=Mock())
                first(app)
                bridge = web.settings["pi_rpc_bridge"]
                second(app)
                self.assertIs(web.settings["pi_rpc_bridge"], bridge)
                web.add_handlers.assert_called_once()
                routes = web.add_handlers.call_args.args[1]
                paths = {path for path, _, _ in routes}
                self.assertIn("/user/test/pi-rpc/command", paths)
                self.assertIn("/user/test/pi-rpc/safety", paths)
                self.assertTrue(all(path.startswith("/user/test/pi-rpc/") for path in paths))
                self.assertTrue(all(opts["bridge"] is bridge for _, _, opts in routes))

    async def test_missing_pi_reports_setup_error_without_fallback(self):
        bridge = PiRpcBridge(command=[str(self.project / "no-pi")],
                             cwd=str(self.project), agent_dir=str(self.agent))
        self.assertFalse(bridge.status()["available"])
        with self.assertRaisesRegex(RuntimeError, "pi executable not found"):
            await bridge.ensure_started()
        self.assertFalse(bridge.status()["running"])


if __name__ == "__main__":
    unittest.main()
