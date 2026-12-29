"""Safety regression tests use disposable workspaces and no model credentials."""

import asyncio
import json
import os
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock

from pi_rpc.experts import apply_report
from pi_rpc.safety import Denied, Safety, digest
from pi_rpc.tool_channel import Channel
from pi_rpc.work import Work


class SafetyTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name).resolve() / "repo"
        self.root.mkdir()
        self.file = self.root / "sample"
        self.file.write_text("old")
        self.bridge = SimpleNamespace(
            cwd=str(self.root),
            agent_dir=str(self.root.parent / "agent"),
            _broadcast=Mock(),
            shutdown=AsyncMock(),
        )
        self.bridge.safety = self.guard = Safety(self.bridge)

    async def call(self, tool, task="test", **kwargs):
        return await self.guard.tool(self.root, "main", task, tool, kwargs)

    async def pending(self, task):
        for _ in range(50):
            await asyncio.sleep(0.01)
            if self.guard.pending:
                return next(iter(self.guard.pending))
            if task.done():
                self.fail(str(task.exception()))
        self.fail("No pending card")

    async def test_paths_links_and_commands(self):
        (self.root / "link").symlink_to(self.file)
        os.link(self.file, self.root / "hard")
        self.guard.configure(dict(protected=["private"]))
        for name in [
            ".env.dev",
            ".git/config",
            "../outside",
            "/etc",
            "data/file",
            "link",
            "hard",
            "private/log",
            "x/a.db",
            "x/.ssh/key",
            "./file",
            "x/../file",
        ]:
            with self.assertRaises(Denied):
                self.guard.read(self.root, name)
        for command in ["rm -rf test", "git status && echo test", "python task.py", "git reset --hard"]:
            with self.assertRaises(Denied):
                await self.call("command", task=command, command=command)
        self.assertFalse(self.guard.pending)
        self.assertEqual(self.file.read_text(), "old")

    async def test_atomic_approval_redaction_locks_and_conflict(self):
        task = asyncio.create_task(self.call("write", path="sample", content="password = 'private-value'"))
        key = await self.pending(task)
        self.assertNotIn("private-value", json.dumps(self.guard.view()))
        with self.assertRaisesRegex(Denied, "锁定"):
            await self.call("edit", path="sample", old="old", new="other")
        self.file.write_text("manual")
        self.guard.decide(key, True)
        with self.assertRaises(Denied):
            self.guard.decide(key, True)
        with self.assertRaisesRegex(Denied, "改变"):
            await task
        self.assertEqual(self.file.read_text(), "manual")
        self.assertFalse(self.guard.locks)
        self.assertFalse(self.guard.view()["history"])

    async def test_recycle_restore_conflict_and_undo(self):
        task = asyncio.create_task(self.call("trash", path="sample"))
        self.guard.decide(await self.pending(task), True)
        await task
        self.assertFalse(self.file.exists())
        key = self.guard.view()["history"][0]["id"]
        self.file.write_text("recreated")
        with self.assertRaises(Denied):
            await self.guard.restore(key, "file", "sample")
        self.file.unlink()
        await self.guard.restore(key, "checkpoint")
        self.assertEqual(self.file.read_text(), "old")
        self.assertEqual(len(Safety(self.bridge).view()["history"]), 2)

    async def test_task_restore_preserves_unrelated_files(self):
        await self.call("write", path="first", content="a")
        await self.call("edit", path="first", old="a", new="b")
        await self.call("edit", path="sample", old="old", new="new")
        await self.call("write", task="other", path="other", content="mine")
        key = self.guard.view()["history"][1]["id"]
        await self.guard.restore(key, "task")
        self.assertFalse((self.root / "first").exists())
        self.assertEqual((self.root / "other").read_text(), "mine")
        self.assertEqual(self.file.read_text(), "old")

    async def test_actor_restore_scope_and_batch_delete(self):
        await self.guard.change(
            self.root, "backend", "group", "patch", {"sample": b"new"}, {"sample": digest(b"old")}
        )
        await self.guard.change(self.root, "frontend", "group", "patch", {"ui": b"new"}, {"ui": None})
        key = self.guard.view()["history"][0]["id"]
        await self.guard.restore(key, "agent")
        self.assertFalse((self.root / "ui").exists())
        self.assertEqual(self.file.read_text(), "new")
        with self.assertRaisesRegex(Denied, "批量删除"):
            await self.guard.change(
                self.root, "main", "group", "patch", dict(sample=None, ui=None), dict(sample=None, ui=None)
            )

    async def test_policy_invalidates_approval(self):
        self.guard.configure({"mode": "review"})
        task = asyncio.create_task(self.call("write", path="new", content="ok"))
        key = await self.pending(task)
        self.guard.configure({"mode": "readonly"})
        with self.assertRaises(Denied):
            await task
        with self.assertRaises(Denied):
            self.guard.decide(key, True)
        with self.assertRaises(Denied):
            await self.call("write", path="new", content="ok")
        self.assertFalse((self.root / "new").exists())

    async def test_expired_and_rejected(self):
        task = asyncio.create_task(
            self.call("write", path="task.py", content="import shutil\nshutil.rmtree(target)")
        )
        key = await self.pending(task)
        card = self.guard.pending[key][0]
        self.assertIn("删除", card["reason"])
        card["expires"] = 0
        with self.assertRaises(Denied):
            self.guard.decide(key, True)
        self.guard.invalidate()
        with self.assertRaises(Denied):
            await task
        task = asyncio.create_task(self.call("trash", path="sample"))
        self.guard.decide(await self.pending(task), False)
        with self.assertRaises(Denied):
            await task
        self.assertTrue(self.file.exists())

    async def test_worktree_scope_and_readonly(self):
        patch = "```diff\n--- a/sample\n+++ b/sample\n@@ -1 +1 @@\n-old\n+new\n```"
        self.file.write_text("old\n")
        with self.assertRaisesRegex(Denied, "范围"):
            await apply_report(self.root, patch, self.guard, "agent", "job", "src")
        with self.assertRaises(Denied):
            await self.guard.tool(
                self.root, "expert", "job", "write", dict(path="sample", content="new"), True
            )
        self.assertEqual(self.file.read_text(), "old\n")
        self.assertFalse(self.guard.pending)

    async def test_stop_pauses_queue_and_rejects_pending(self):
        work = Work(self.bridge)
        work.queue.append(dict(id="a", text="paused", count=0))
        worker = work.tasks["job"] = asyncio.create_task(asyncio.sleep(60))
        task = asyncio.create_task(self.call("trash", path="sample"))
        await self.pending(task)
        await self.guard.stop()
        self.assertTrue(worker.cancelled())
        self.assertTrue(Safety(self.bridge).stopped)
        self.bridge.shutdown.assert_awaited_once()
        with self.assertRaises(Denied):
            await task
        with self.assertRaises(Denied):
            await work.change(dict(action="resume"))
        self.guard.resume()
        self.assertTrue(work.paused)
        self.assertEqual(self.file.read_text(), "old")
        self.assertFalse(Safety(self.bridge).stopped)

    async def test_budgets(self):
        self.guard.configure(dict(maxOps=1, failures=1))
        await self.call("list")
        with self.assertRaisesRegex(Denied, "熔断"):
            await self.call("list")
        with self.assertRaises(Denied):
            await self.call("bash", task="bad")
        self.assertTrue(self.guard.counts["bad"]["tripped"])
        with self.assertRaises(Denied):
            self.guard.configure(dict(minutes=0))
        self.assertEqual(self.guard.policy["minutes"], 60)

    async def test_replaced_root_is_not_a_restore_target(self):
        await self.call("write", path="created", content="new")
        key = self.guard.view()["history"][0]["id"]
        self.root.rename(self.root.parent / "moved")
        self.root.mkdir()
        path = self.root / "created"
        path.write_text("new")
        with self.assertRaisesRegex(Denied, "工作区"):
            await self.guard.restore(key, "checkpoint")
        self.assertTrue(path.exists())

    async def test_unrecoverable_bytes_rejected(self):
        self.file.write_bytes(b"\xff\xff")
        with self.assertRaises(Denied):
            await self.call("trash", path="sample")
        self.assertFalse(self.guard.pending)
        self.assertTrue(self.file.exists())

    async def test_failed_batch_reverts_first_change(self):
        original = self.guard.put

        def fail_second(path, data, mode):
            if path.name == "second":
                raise OSError("no space")
            original(path, data, mode)

        self.guard.put = fail_second
        task = asyncio.create_task(
            self.guard.change(
                self.root,
                "main",
                "batch",
                "patch",
                {"sample": b"new", "second": b"two"},
                {"sample": digest(b"old"), "second": None},
            )
        )
        self.guard.decide(await self.pending(task), True)
        with self.assertRaises(OSError):
            await task
        self.assertEqual(self.file.read_text(), "old")
        self.assertFalse(self.guard.view()["history"])
        self.assertFalse(self.guard.locks)

    async def test_channel_auth_and_disconnect(self):
        channel = Channel(self.guard, self.root)
        env = {}
        flags = await channel.start(env)
        self.addCleanup(channel.close)
        self.assertTrue({"--no-builtin-tools", "--no-mcp", "--no-extensions"}.issubset(flags))
        for token in ("not-valid", env["JLAB_PI_TOKEN"]):
            reader, writer = await asyncio.open_connection("127.0.0.1", int(env["JLAB_PI_PORT"]))
            writer.write(
                (json.dumps(dict(token=token, name="trash", args=dict(path="sample"))) + "\n").encode()
            )
            await writer.drain()
            if token == "not-valid":
                self.assertEqual(await reader.read(), b"")
            else:
                await asyncio.sleep(0.05)
                self.assertTrue(self.guard.pending)
            writer.close()
            await writer.wait_closed()
        await asyncio.sleep(0.05)
        self.assertFalse(self.guard.pending)
        self.assertFalse(self.guard.locks)
        self.assertTrue(self.file.exists())
