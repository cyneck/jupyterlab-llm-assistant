"""Tests for the pi RPC bridge using a fake JSONL pi subprocess."""

import asyncio
import json
import sys
import unittest
from unittest.mock import patch

from pi_rpc.bridge import PiRpcBridge

FAKE_PI = r"""
import json, sys
for raw in sys.stdin:
    raw = raw.strip()
    if not raw:
        continue
    cmd = json.loads(raw)
    cid = cmd.get("id")
    ctype = cmd.get("type")
    if ctype == "get_state":
        print(json.dumps({"id": cid, "type": "response", "command": ctype,
                          "success": True, "data": {"cwd": "fake"}}), flush=True)
    elif ctype == "prompt":
        print(json.dumps({"type": "message_update", "assistantMessageEvent":
                          {"type": "text_delta", "contentIndex": 0, "delta": "hello "}}), flush=True)
        print(json.dumps({"type": "message_update", "assistantMessageEvent":
                          {"type": "text_delta", "contentIndex": 0, "delta": "world"}}), flush=True)
        print(json.dumps({"type": "tool_execution_start", "toolCallId": "c1",
                          "toolName": "bash", "args": {"command": "ls"}}), flush=True)
        print(json.dumps({"type": "tool_execution_end", "toolCallId": "c1",
                          "toolName": "bash", "result": {"content": [{"type": "text", "text": "ok"}]},
                          "isError": False}), flush=True)
        print(json.dumps({"type": "agent_settled", "aborted": False}), flush=True)
        print(json.dumps({"id": cid, "type": "response", "command": ctype,
                          "success": True, "data": {"disposition": "started"}}), flush=True)
    elif ctype == "abort":
        print(json.dumps({"id": cid, "type": "response", "command": ctype,
                          "success": True, "data": {}}), flush=True)
    elif ctype == "extension_ui_response":
        print(json.dumps({"type": "extension_ui_echo", "id": cmd.get("id"),
                          "value": cmd.get("value")}), flush=True)
    print("stderr diagnostic", file=sys.stderr, flush=True)
"""


class TestPiRpcBridge(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.bridge = PiRpcBridge(
            command=[sys.executable, "-u", "-c", FAKE_PI],
            cwd=".",
        )

    async def asyncTearDown(self):
        await self.bridge.shutdown()

    async def test_prompt_streams_events(self):
        await self.bridge.ensure_started()
        queue = self.bridge.subscribe()
        try:
            sent = await self.bridge.send_command({"type": "prompt", "message": "hi"})
            self.assertTrue(sent["sent"])

            events = []
            for _ in range(20):
                event = await asyncio.wait_for(queue.get(), timeout=5)
                events.append(event)
                if event.get("type") == "agent_settled":
                    break

            types = [e.get("type") for e in events]
            self.assertIn("message_update", types)
            self.assertIn("tool_execution_start", types)
            self.assertIn("tool_execution_end", types)
            self.assertIn("agent_settled", types)
            deltas = [
                e["assistantMessageEvent"]["delta"]
                for e in events
                if e.get("type") == "message_update"
            ]
            self.assertEqual("".join(deltas), "hello world")
        finally:
            self.bridge.unsubscribe(queue)

    async def test_without_asyncio_subprocess_support(self):
        with patch("asyncio.create_subprocess_exec", side_effect=NotImplementedError):
            response = await self.bridge.send_command(
                {"type": "get_state"}, wait_response=True, timeout=5
            )
            self.assertEqual(response["data"]["cwd"], "fake")
            await self.bridge.shutdown()
            self.assertFalse(self.bridge.status()["running"])

    async def test_wait_response(self):
        response = await self.bridge.send_command(
            {"type": "get_state"}, wait_response=True, timeout=5
        )
        self.assertTrue(response["success"])
        self.assertEqual(response["data"]["cwd"], "fake")

    async def test_shutdown_is_clean(self):
        await self.bridge.ensure_started()
        await self.bridge.shutdown()
        status = self.bridge.status()
        self.assertFalse(status["running"])

    async def test_extension_ui_response(self):
        queue = self.bridge.subscribe()
        try:
            await self.bridge.send_extension_ui_response({"id": "dlg-1", "value": "Allow"})
            event = await asyncio.wait_for(queue.get(), timeout=5)
            self.assertEqual(event["type"], "extension_ui_echo")
            self.assertEqual(event["value"], "Allow")
        finally:
            self.bridge.unsubscribe(queue)


class TestSessionDiscovery(unittest.TestCase):
    def setUp(self):
        import tempfile
        from pathlib import Path

        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)
        self.sessions_dir = self.root / "sessions"
        self.cwd_dir = self.sessions_dir / "--opt--ml--code--"
        self.cwd_dir.mkdir(parents=True)
        self.other_dir = self.sessions_dir / "--opt--other--"
        self.other_dir.mkdir(parents=True)

        lines = [
            {"type": "session", "version": 3, "id": "sess-1",
             "timestamp": "2026-12-28T12:00:00.000Z", "cwd": "/opt/ml/code"},
            {"type": "session_info", "id": "e1", "parentId": None, "name": "my task"},
            {"type": "message", "id": "e2", "parentId": "e1",
             "message": {"role": "user", "content": [{"type": "text", "text": "first prompt"}]}},
            {"type": "message", "id": "e3", "parentId": "e2",
             "message": {"role": "assistant", "content": [{"type": "text", "text": "ok"}]}},
            {"type": "message", "id": "e4", "parentId": "e2",
             "message": {"role": "user", "content": [{"type": "text", "text": "branch prompt"}]}},
        ]
        self.session_path = self.cwd_dir / "2026-12-28T12-00-00-000Z_sess-1.jsonl"
        self.session_path.write_text(
            "\n".join(json.dumps(x) for x in lines) + "\n", encoding="utf-8"
        )
        self.other_path = self.other_dir / "2026-12-28T13-00-00-000Z_sess-2.jsonl"
        self.other_path.write_text(
            json.dumps({"type": "session", "version": 3, "id": "sess-2",
                        "timestamp": "2026-12-28T13:00:00.000Z", "cwd": "/opt/other"}) + "\n",
            encoding="utf-8",
        )

    def tearDown(self):
        self.tmp.cleanup()

    def test_list_sessions_filters_by_cwd_and_reads_metadata(self):
        from pi_rpc.sessions import list_sessions

        sessions = list_sessions(cwd="/opt/ml/code", sessions_dir=str(self.sessions_dir))
        self.assertEqual(len(sessions), 1)
        info = sessions[0]
        self.assertEqual(info["id"], "sess-1")
        self.assertEqual(info["name"], "my task")
        self.assertEqual(info["title"], "first prompt")
        self.assertEqual(info["messageCount"], 3)
        self.assertEqual(info["userMessages"], 2)
        self.assertEqual(info["branchCount"], 1)
        self.assertEqual(len(list_sessions(sessions_dir=str(self.sessions_dir))), 2)

    def test_delete_session_rejects_path_outside_sessions_root(self):
        from pi_rpc.sessions import delete_session

        with self.assertRaises(ValueError):
            delete_session(str(self.root / "outside.jsonl"), sessions_dir=str(self.sessions_dir))
        with self.assertRaises(ValueError):
            delete_session(str(self.session_path.with_suffix(".txt")), sessions_dir=str(self.sessions_dir))

        delete_session(str(self.session_path), sessions_dir=str(self.sessions_dir))
        self.assertFalse(self.session_path.exists())


if __name__ == "__main__":
    unittest.main()
