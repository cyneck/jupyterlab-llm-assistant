"""Offline regressions for Pi project preferences."""
import json
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock, patch

from pi_rpc import preferences as prefs
from pi_rpc.config import ConfigError


class PreferencesTest(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.bridge = SimpleNamespace(cwd=tmp.name, agent_dir=str(self.root / "global"), command=["pi"])
        self.project = prefs.directory(self.bridge, "project")

    def test_rules_are_scoped_and_check_for_concurrent_edits(self):
        prefs.save_rules(self.project, {"original": "", "rules": "中文回复"})
        self.assertEqual(prefs.preferences(self.project)["rules"], "中文回复")
        self.assertEqual(prefs.preferences(prefs.directory(self.bridge, "global"))["rules"], "")
        with self.assertRaises(ConfigError):
            prefs.save_rules(self.project, {"original": "", "rules": "overwrite"})

    def test_no_project_symlink(self):
        self.project.symlink_to(self.root)
        with self.assertRaises(ConfigError):
            prefs.directory(self.bridge, "project")

    def test_model_threshold_preserves_packages(self):
        path = self.root / "settings.json"
        path.write_text('{"packages":["npm:test"]}')
        state = {"model": {"contextWindow": 16384, "provider": "ollama", "id": "test"}}
        prefs.save_compaction(self.root, state, True)
        settings = json.loads(path.read_text())
        self.assertEqual(settings["packages"], ["npm:test"])
        self.assertEqual(settings["compaction"]["modelOverrides"]["ollama/test"],
                         {"reserveTokens": 4096, "keepRecentTokens": 4096})
        prefs.save_compaction(self.root, state, False)
        self.assertFalse(json.loads(path.read_text())["compaction"]["enabled"])

    async def test_only_pinned_npm_sources(self):
        for source in ("git:example", "npm:foo", "npm:../example@1.0.0", "npm:pkg@1.0.0 --local"):
            with self.assertRaises(ConfigError):
                await prefs.change_package(self.bridge, "global", "install", source)

    async def test_scoped_install(self):
        with patch("pi_rpc.preferences.asyncio.create_subprocess_exec", new_callable=AsyncMock) as spawn:
            spawn.return_value.returncode = 0
            await prefs.change_package(self.bridge, "project", "install", "npm:@org/test@1.2.3")
            self.assertEqual(spawn.call_args.args, ("pi", "install", "npm:@org/test@1.2.3", "--local"))
