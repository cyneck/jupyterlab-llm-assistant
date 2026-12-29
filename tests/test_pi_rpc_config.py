"""Unit tests for pi_rpc.config (credential storage, masking, endpoint test)."""

import json
import os
import stat
import tempfile
import threading
import unittest
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

from pi_rpc.config import (
    ConfigError,
    delete_provider,
    get_config,
    save_provider,
    test_provider as check_provider,
)


class _MockEndpoint(BaseHTTPRequestHandler):
    def do_POST(self):
        length = int(self.headers.get("Content-Length", "0"))
        body = json.loads(self.rfile.read(length).decode("utf-8") or "{}")
        auth = self.headers.get("Authorization", "")
        api_key = self.headers.get("x-api-key", "")
        if auth != "Bearer good-key" and api_key != "good-key":
            self.send_response(401)
            self.end_headers()
            self.wfile.write(b'{"error":"bad key good-key"}')
            return
        if "ping" not in json.dumps(body):
            self.send_response(400)
            self.end_headers()
            self.wfile.write(b'{"error":"bad request"}')
            return
        self.send_response(200)
        self.send_header("Content-Type", "application/json")
        self.end_headers()
        self.wfile.write(b'{"id":"chatcmpl-test","choices":[]}')

    def log_message(self, *args):
        pass


class ConfigTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.agent_dir = Path(self.tmp.name)

    def tearDown(self):
        self.tmp.cleanup()

    def test_save_api_key_goes_to_auth_json_and_is_masked(self):
        result = save_provider(
            self.agent_dir,
            {
                "providerId": "custom-openai",
                "api": "openai-completions",
                "baseUrl": "https://llm.example.com/v1/",
                "apiKey": "sk-super-secret-1234",
                "models": "model-a, model-b",
                "setDefault": True,
                "custom": True,
            },
        )
        auth = json.loads((self.agent_dir / "auth.json").read_text(encoding="utf-8"))
        models = json.loads((self.agent_dir / "models.json").read_text(encoding="utf-8"))
        settings = json.loads((self.agent_dir / "settings.json").read_text(encoding="utf-8"))

        self.assertEqual(auth["custom-openai"], {"type": "api_key", "key": "sk-super-secret-1234"})
        self.assertNotIn("apiKey", models["providers"]["custom-openai"])
        self.assertEqual(models["providers"]["custom-openai"]["baseUrl"], "https://llm.example.com/v1")
        self.assertEqual(len(models["providers"]["custom-openai"]["models"]), 2)
        self.assertEqual(settings["defaultModel"], "model-a")

        provider = result["providers"][0]
        self.assertEqual(provider["apiKeyHint"], "****1234")
        self.assertEqual(provider["hasKey"], True)
        self.assertNotIn("sk-super-secret-1234", json.dumps(result))

        if os.name == "posix":
            mode = stat.S_IMODE((self.agent_dir / "auth.json").stat().st_mode)
            self.assertEqual(mode, stat.S_IRUSR | stat.S_IWUSR)

        # Empty key on update preserves existing credential
        save_provider(
            self.agent_dir,
            {"providerId": "custom-openai", "api": "openai-completions", "models": "model-c"},
        )
        auth2 = json.loads((self.agent_dir / "auth.json").read_text(encoding="utf-8"))
        self.assertEqual(auth2["custom-openai"]["key"], "sk-super-secret-1234")

    def test_env_reference_and_validation(self):
        save_provider(
            self.agent_dir,
            {
                "providerId": "proxy",
                "api": "openai-completions",
                "baseUrl": "https://proxy.example.com/v1",
                "apiKey": "$MY_API_KEY",
                "models": ["m1"],
            },
        )
        models = json.loads((self.agent_dir / "models.json").read_text(encoding="utf-8"))
        self.assertEqual(models["providers"]["proxy"]["apiKey"], "$MY_API_KEY")
        self.assertFalse((self.agent_dir / "auth.json").exists())

        with self.assertRaises(ConfigError):
            save_provider(self.agent_dir, {"providerId": "../escape", "apiKey": "x"})
        with self.assertRaises(ConfigError):
            save_provider(self.agent_dir, {"providerId": "p", "baseUrl": "file:///etc/passwd"})
        with self.assertRaises(ConfigError):
            save_provider(self.agent_dir, {"providerId": "p", "api": "unknown-api"})
        with self.assertRaises(ConfigError):
            save_provider(self.agent_dir, {"providerId": "p", "custom": True, "apiKey": "x"})

    def test_delete_provider_clears_all_files(self):
        save_provider(
            self.agent_dir,
            {
                "providerId": "p1",
                "api": "openai-completions",
                "baseUrl": "https://p1.example.com/v1",
                "apiKey": "secret-9999",
                "models": "m1",
                "setDefault": True,
            },
        )
        view = delete_provider(self.agent_dir, "p1")
        self.assertEqual(view["providers"], [])
        self.assertEqual(view["defaults"]["defaultProvider"], "")
        self.assertEqual(json.loads((self.agent_dir / "auth.json").read_text(encoding="utf-8")), {})
        self.assertEqual(
            json.loads((self.agent_dir / "models.json").read_text(encoding="utf-8"))["providers"],
            {},
        )

    def test_connection_test_scrubs_secret_from_errors(self):
        srv = ThreadingHTTPServer(("127.0.0.1", 0), _MockEndpoint)
        port = srv.server_address[1]
        threading.Thread(target=srv.serve_forever, daemon=True).start()
        try:
            base = f"http://127.0.0.1:{port}/v1"
            save_provider(
                self.agent_dir,
                {
                    "providerId": "mock",
                    "baseUrl": base,
                    "api": "openai-completions",
                    "apiKey": "good-key",
                    "models": "mock-model",
                },
            )
            ok = check_provider(
                self.agent_dir,
                {
                    "providerId": "mock",
                    "baseUrl": base,
                    "api": "openai-completions",
                    "apiKey": "good-key",
                    "models": "mock-model",
                },
            )
            self.assertTrue(ok["ok"])
            self.assertEqual(ok["status"], 200)
            self.assertGreaterEqual(ok["latencyMs"], 0)

            bad = check_provider(
                self.agent_dir,
                {
                    "providerId": "mock",
                    "baseUrl": base,
                    "api": "openai-completions",
                    "apiKey": "wrong-key",
                    "models": "mock-model",
                },
            )
            self.assertFalse(bad["ok"])
            self.assertEqual(bad["status"], 401)
            self.assertNotIn("good-key", bad["message"])
        finally:
            srv.shutdown()
            srv.server_close()


if __name__ == "__main__":
    unittest.main()
