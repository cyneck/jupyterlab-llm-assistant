"""Queue ownership, recovery, bounded delegation and retry settings."""
import asyncio
import json
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock

from pi_rpc.work import Work
from pi_rpc.preferences import save_retry
from pi_rpc.config import ConfigError


class WorkTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.path = Path(tmp.name)
        self.state = dict(sessionId="one", isStreaming=True, model=dict(provider="mock", id="test"))
        self.sent = []

        async def rpc(payload, **kwargs):
            if payload["type"] == "get_state":
                return dict(success=True, data=self.state)
            self.sent.append(payload)
            return dict(success=True, data={"disposition": "started"})

        self.bridge = SimpleNamespace(cwd=tmp.name, agent_dir=tmp.name, send_command=rpc, _broadcast=Mock())
        self.work = Work(self.bridge)

    async def enqueue(self, text):
        payload = dict(text=text, message=text, files=[{"image":{"data":"example"}}])
        result = await self.work.change(dict(action="enqueue", payload=payload))
        await asyncio.sleep(0)
        return result["queue"][-1]["id"]

    async def test_steer_and_fifo(self):
        await self.enqueue("a")
        b = await self.enqueue("b")
        await self.work.change(dict(action="insert", id=b))
        self.assertEqual(self.sent[0]["streamingBehavior"], "steer")
        self.assertEqual(self.sent[0]["images"][0]["data"], "example")
        self.state["isStreaming"] = False
        self.work.event({"type":"agent_settled"})
        await asyncio.sleep(0)
        self.assertEqual([p["message"] for p in self.sent], ["b","a"])
        self.assertFalse(self.work.queue)

    async def test_recovery_does_not_cross_session(self):
        a = await self.enqueue("a")
        self.state.update(sessionId="two", isStreaming=False)
        restored = Work(self.bridge)
        self.assertTrue(restored.paused)
        await restored.change({"action":"resume"})
        await asyncio.sleep(0)
        self.assertTrue(restored.paused)
        self.assertEqual(self.sent, [])
        result = await restored.change(dict(action="withdraw", id=a))
        self.assertEqual(result["restored"]["files"][0]["image"]["data"], "example")

    async def test_pause_reorder_and_resume(self):
        await self.enqueue("a")
        b = await self.enqueue("b")
        await self.work.change({"action":"pause"})
        await self.work.change(dict(action="first",id=b))
        self.state["isStreaming"] = False
        self.work.event(dict(type="agent_settled"))
        await asyncio.sleep(0)
        self.assertFalse(self.sent)
        await self.work.change({"action":"resume"})
        await asyncio.sleep(0)
        self.assertEqual([p["message"] for p in self.sent], ["b"])

    async def test_checkpoint_skips_completed_jobs(self):
        prompts = []
        async def worker(team, prompt):
            prompts.append(prompt)
            if len(prompts) == 2:
                raise ValueError("temporary")
            return "done"
        self.work.worker = worker
        await self.work.change(dict(action="team", goal="test", parts="one\ntwo"))
        team = self.work.teams[0]
        await self.work.tasks[team["id"]]
        self.assertEqual(team["status"], "failed")
        restored = Work(self.bridge)
        restored.worker = worker
        await restored.change(dict(action="restart",id=team["id"]))
        await restored.tasks[team["id"]]
        self.assertEqual(restored.teams[0]["status"],"done")
        self.assertEqual(len(prompts), 4)
        self.assertTrue(prompts[2].endswith("two"))

    def test_retry_limits_and_provider(self):
        path = self.path / "settings.json"
        path.write_text('{"retry":{"provider":{"maxRetries":0}}}')
        retry = dict(enabled=True,maxRetries=5,baseDelayMs=200,maxAgentDelayMs=2000)
        save_retry(self.path, retry)
        data = json.loads(path.read_text())["retry"]
        self.assertEqual(data["provider"]["maxRetries"],0)
        self.assertEqual(data["maxRetries"],5)
        with self.assertRaises(ConfigError):
            save_retry(self.path, dict(retry,maxRetries=100))
