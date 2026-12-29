"""Queue ownership, recovery, bounded delegation and retry settings."""
import asyncio
import json
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock, patch

from pi_rpc import reviewer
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
            if payload["type"] == "get_available_models":
                return dict(success=True, data={"models":[self.state["model"], dict(provider="local", id="expert")]})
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

    async def test_pipeline_blocks_then_resumes_with_context(self):
        seen = []
        async def worker(team, prompt):
            seen.append(prompt)
            if len(seen) == 2:
                raise ValueError("temporary")
            return "checkpoint-" + str(len(seen))
        self.work.worker = worker
        await self.work.change(dict(action="team", mode="pipeline", goal="test", parts="A\nB\nC"))
        team = self.work.teams[0]
        await self.work.tasks[team["id"]]
        self.assertEqual([j["status"] for j in team["jobs"]], ["done", "failed", "blocked"])
        await self.work.change(dict(action="restart", id=team["id"]))
        await self.work.tasks[team["id"]]
        self.assertIn("checkpoint-1", seen[2])
        self.assertIn("checkpoint-3", seen[3])
        self.assertEqual(team["status"], "done")

    async def test_lead_plans_then_fans_out(self):
        seen = []
        async def worker(team, prompt):
            seen.append(prompt)
            return "plan" if len(seen) == 1 else "expert-delivery"
        self.work.worker = worker
        members = [dict(role=role, task=role) for role in ("lead", "client", "server")]
        await self.work.change(dict(action="team", mode="lead", goal="test", experts=members))
        team = self.work.teams[0]
        await self.work.tasks[team["id"]]
        self.assertIn("client", seen[0])
        self.assertIn("server", seen[0])
        for prompt in seen[1:3]:
            self.assertIn("plan", prompt)
            self.assertNotIn("expert-delivery", prompt)
        self.assertIn("expert-delivery", seen[-1])

    async def test_invalid_rosters(self):
        for mode in ("unknown", "lead", "worktree"):
            with self.assertRaises(ValueError):
                await self.work.change(dict(action="team", mode=mode, goal="test", parts="one"))
        with self.assertRaises(ValueError):
            await self.work.change(dict(action="team", goal="test",
                                        experts=[dict(role="test", task="test", model="other", provider="fake")]))

    async def test_worktree_patch_isolated(self):
        await self.check_worktree_patch()

    async def test_worktree_review_follows_original_team_lead(self):
        with patch.object(reviewer, "review", AsyncMock(return_value=("allow", "ok"))) as audit:
            await self.check_worktree_patch(follow=True)
            self.assertEqual(audit.await_count, 2)
            for call in audit.await_args_list:
                settings = call.args[1]
                self.assertEqual((settings["provider"], settings["model"]), ("mock", "test"))

    async def check_worktree_patch(self, follow=False):
        from pi_rpc.experts import git
        repo = self.path / "repo"
        repo.mkdir()
        self.bridge.cwd = str(repo)
        self.work = Work(self.bridge)
        await git(repo, "init", "-q")
        (repo / "sample").write_text("old\n")
        await git(repo, "add", "sample")
        await git(repo, "-c", "user.name=Team", "-c", "user.email=test@example.org",
                  "commit", "-qm", "base")
        async def worker(agent, prompt):
            if "directory" not in agent:
                return "summary"
            return "```diff\n--- a/sample\n+++ b/sample\n@@ -1 +1 @@\n-old\n+new\n```"
        self.work.worker = worker
        members = [dict(role="dev", task=task) for task in ("one", "two")]
        if follow:
            self.work.guard.configure({"reviewer": dict(reviewer.DEFAULT_REVIEWER, enabled=True)})
            members[0].update(provider="local", model="expert")
        await self.work.change(dict(action="team", mode="worktree", goal="test",
                                    experts=members, confirmWorktree=True))
        team = self.work.teams[0]
        self.state["model"] = dict(provider="other", id="switched")
        await asyncio.wait_for(self.work.tasks[team["id"]], 15)
        self.assertNotIn(team["id"], self.work.guard.task_models)
        self.assertEqual(team["status"], "done", team)
        self.assertEqual(len({j["branch"] for j in team["jobs"]}), 2)
        for job in team["jobs"]:
            self.assertEqual((Path(job["worktree"]) / "sample").read_text(), "new\n")
        self.assertEqual((repo / "sample").read_text(), "old\n")
