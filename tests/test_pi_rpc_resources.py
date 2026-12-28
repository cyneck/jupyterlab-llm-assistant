"""Unit tests for pi_rpc.resources (skills, MCP servers, plugins)."""

import json
import stat
import tempfile
import unittest
from pathlib import Path

from pi_rpc.config import ConfigError
from pi_rpc.resources import (
    delete_mcp_server,
    delete_plugin,
    delete_skill,
    get_resources,
    save_mcp_server,
    save_plugin,
    save_skill,
)


class ResourcesTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.agent_dir = Path(self.tmp.name)

    def tearDown(self):
        self.tmp.cleanup()

    def test_skill_create_update_and_delete(self):
        save_skill(
            self.agent_dir,
            {
                "name": "pdf-tools",
                "description": 'Extract "text" and tables from PDFs: useful for reports',
                "instructions": "# PDF tools\n\nUse scripts/extract.sh.",
                "disableModelInvocation": True,
            },
        )
        skill_md = self.agent_dir / "skills" / "pdf-tools" / "SKILL.md"
        self.assertTrue(skill_md.is_file())
        raw = skill_md.read_text(encoding="utf-8")
        self.assertIn('name: "pdf-tools"', raw)
        self.assertIn("disable-model-invocation: true", raw)
        self.assertIn("Use scripts/extract.sh.", raw)

        view = get_resources(self.agent_dir)
        self.assertEqual(len(view["skills"]), 1)
        self.assertEqual(view["skills"][0]["description"], 'Extract "text" and tables from PDFs: useful for reports')
        self.assertTrue(view["skills"][0]["disableModelInvocation"])

        save_skill(
            self.agent_dir,
            {"name": "pdf-tools", "description": "Updated", "instructions": "New body"},
        )
        view = get_resources(self.agent_dir)
        self.assertEqual(view["skills"][0]["description"], "Updated")
        self.assertIn("New body", view["skills"][0]["instructions"])
        self.assertFalse(view["skills"][0]["disableModelInvocation"])

        delete_skill(self.agent_dir, "pdf-tools")
        self.assertEqual(get_resources(self.agent_dir)["skills"], [])
        self.assertFalse((self.agent_dir / "skills" / "pdf-tools").exists())

    def test_skill_rejects_unsafe_names(self):
        for name in ("../escape", "Upper", "has_underscore", "-lead", "a/b", ""):
            with self.assertRaises(ConfigError):
                save_skill(
                    self.agent_dir,
                    {"name": name, "description": "desc", "instructions": "body"},
                )

    def test_mcp_stdio_and_http_with_secret_masking(self):
        save_mcp_server(
            self.agent_dir,
            {
                "name": "filesystem",
                "transport": "stdio",
                "command": "npx",
                "args": ["-y", "@modelcontextprotocol/server-filesystem", "."],
                "description": "Local files",
                "enabled": True,
                "exposure": "direct",
            },
        )
        save_mcp_server(
            self.agent_dir,
            {
                "name": "docs",
                "transport": "http",
                "url": "https://mcp.example.com/mcp",
                "headers": {"Authorization": "Bearer super-secret-token", "X-Team": "platform"},
                "description": "Docs search",
                "timeout": 30,
            },
        )
        view = get_resources(self.agent_dir)
        by_name = {item["name"]: item for item in view["mcp"]}
        self.assertEqual(set(by_name), {"filesystem", "docs"})
        self.assertEqual(by_name["filesystem"]["command"], "npx")
        self.assertEqual(by_name["docs"]["exposure"], "codemode")
        self.assertEqual(by_name["docs"]["headers"]["X-Team"], "platform")
        self.assertEqual(by_name["docs"]["headers"]["Authorization"], "****oken")
        self.assertNotIn("super-secret-token", json.dumps(view))

        # Editing with an empty secret keeps the already stored Authorization header.
        save_mcp_server(
            self.agent_dir,
            {
                "name": "docs",
                "transport": "http",
                "url": "https://mcp.example.com/mcp",
                "headers": {"Authorization": "", "X-Team": "ml"},
                "enabled": False,
            },
        )
        stored = json.loads((self.agent_dir / "mcp.json").read_text(encoding="utf-8"))
        self.assertEqual(stored["mcpServers"]["docs"]["headers"]["Authorization"], "Bearer super-secret-token")
        self.assertEqual(stored["mcpServers"]["docs"]["headers"]["X-Team"], "ml")
        self.assertFalse(stored["mcpServers"]["docs"]["enabled"])

        delete_mcp_server(self.agent_dir, "filesystem")
        self.assertEqual([item["name"] for item in get_resources(self.agent_dir)["mcp"]], ["docs"])

    def test_mcp_rejects_invalid_transport_and_name(self):
        with self.assertRaises(ConfigError):
            save_mcp_server(self.agent_dir, {"name": "bad name", "command": "npx"})
        with self.assertRaises(ConfigError):
            save_mcp_server(self.agent_dir, {"name": "bad", "transport": "sse", "url": "https://x.test/mcp"})
        with self.assertRaises(ConfigError):
            save_mcp_server(self.agent_dir, {"name": "bad", "transport": "http", "url": "ftp://x.test/mcp"})
        with self.assertRaises(ConfigError):
            save_mcp_server(self.agent_dir, {"name": "bad", "transport": "stdio", "command": "npx; rm -rf /"})

    def test_plugins_packages_extensions_and_builtin_toggle(self):
        save_plugin(self.agent_dir, {"kind": "package", "source": "npm:@example/pi-tools@1.0.0"})
        save_plugin(self.agent_dir, {"kind": "extension", "source": "extensions/review.ts"})
        save_plugin(self.agent_dir, {"kind": "builtin", "name": "builtin:mcp", "enabled": False})
        view = get_resources(self.agent_dir)
        self.assertIn("npm:@example/pi-tools@1.0.0", view["plugins"]["packages"])
        self.assertIn("extensions/review.ts", view["plugins"]["extensions"])
        self.assertIn("-builtin:mcp", view["plugins"]["extensions"])
        builtins = {b["name"]: b["enabled"] for b in view["plugins"]["builtins"]}
        self.assertFalse(builtins["builtin:mcp"])
        self.assertTrue(builtins["builtin:codemode"])

        save_plugin(self.agent_dir, {"kind": "builtin", "name": "builtin:mcp", "enabled": True})
        builtins = {b["name"]: b["enabled"] for b in get_resources(self.agent_dir)["plugins"]["builtins"]}
        self.assertTrue(builtins["builtin:mcp"])

        delete_plugin(self.agent_dir, {"kind": "package", "source": "npm:@example/pi-tools@1.0.0"})
        delete_plugin(self.agent_dir, {"kind": "extension", "source": "extensions/review.ts"})
        view = get_resources(self.agent_dir)
        self.assertEqual(view["plugins"]["packages"], [])
        self.assertEqual(view["plugins"]["extensions"], [])

    def test_plugin_rejects_path_escape_and_invalid_source(self):
        with self.assertRaises(ConfigError):
            save_plugin(self.agent_dir, {"kind": "package", "source": "rm -rf /"})
        with self.assertRaises(ConfigError):
            save_plugin(self.agent_dir, {"kind": "extension", "source": "../outside.ts"})
        with self.assertRaises(ConfigError):
            save_plugin(self.agent_dir, {"kind": "extension", "source": "extensions/../../outside.ts"})
        with self.assertRaises(ConfigError):
            save_plugin(self.agent_dir, {"kind": "builtin", "name": "builtin:unknown", "enabled": False})

    def test_private_file_permissions(self):
        save_skill(self.agent_dir, {"name": "demo", "description": "d", "instructions": "b"})
        save_mcp_server(self.agent_dir, {"name": "srv", "command": "npx", "args": []})
        save_plugin(self.agent_dir, {"kind": "package", "source": "npm:@example/demo"})
        for path in (
            self.agent_dir / "skills" / "demo" / "SKILL.md",
            self.agent_dir / "mcp.json",
            self.agent_dir / "settings.json",
        ):
            mode = stat.S_IMODE(path.stat().st_mode)
            self.assertTrue(mode & stat.S_IRUSR)
            self.assertTrue(mode & stat.S_IWUSR)


if __name__ == "__main__":
    unittest.main()
