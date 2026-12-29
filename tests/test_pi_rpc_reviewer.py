"""Development safety policies without credentials or a running model."""

import asyncio
import json
import shutil
import subprocess
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock, patch

from pi_rpc import reviewer
from pi_rpc.safety import Denied, Safety
from pi_rpc.work import Work
from pi_rpc.workspace import initialize_repository


class ReviewerTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        parent = Path(tmp.name).resolve()
        self.root = parent / "project"
        self.root.mkdir()
        self.bridge = SimpleNamespace(
            cwd=str(self.root), agent_dir=str(parent / "agent"), _broadcast=Mock()
        )
        self.guard = Safety(self.bridge)
        self.config = dict(
            reviewer.DEFAULT_REVIEWER, enabled=True, provider="local", model="auditor", prompt="复核部署"
        )
        self.guard.configure({"reviewer": self.config})

    async def call(self, tool, **args):
        return await self.guard.tool(self.root, "main", tool, tool, args)

    async def manual(self):
        for _ in range(100):
            for key, (card, _) in self.guard.pending.items():
                if not card["reviewing"]:
                    return key, card
            await asyncio.sleep(0.005)
        self.fail("未转人工")

    async def main_command(self):
        return await self.guard.tool(self.root, "主代理", self.guard.main, "command", {"command": "pwd"})

    async def test_follow_model_changes_without_persisting_resolved_model(self):
        follow = dict(reviewer.DEFAULT_REVIEWER, enabled=True, prompt="复核部署")
        self.guard.configure({"reviewer": follow})
        self.bridge.safety = self.guard
        work = Work(self.bridge)
        with patch.object(reviewer, "review", AsyncMock(return_value=("allow", "ok"))) as audit:
            for provider, model in [("local", "first"), ("other", "second")]:
                self.guard.main_started()
                try:
                    message = dict(role="assistant", provider=provider, model=model)
                    work.event(dict(type="message_end", message=message))
                    await self.main_command()
                    self.assertEqual(audit.await_args.args[1], dict(follow, provider=provider, model=model))
                    self.assertIn("审批代理 · " + provider + "/" + model, [e["actor"] for e in self.guard.events])
                finally:
                    self.guard.main_finished()
                self.assertNotIn(self.guard.main, self.guard.task_models)
        self.assertEqual(self.guard.policy["reviewer"], follow)
        self.assertEqual(Safety(self.bridge).policy["reviewer"], follow)

    async def test_follow_state_only_when_no_message_and_fail_closed(self):
        self.guard.configure({"reviewer": dict(reviewer.DEFAULT_REVIEWER, enabled=True)})
        self.bridge.send_command = AsyncMock(side_effect=[
            dict(success=True, data=dict(model=dict(provider="local", id="main"))),
            dict(success=True, data={}),
        ])
        with patch.object(reviewer, "review", AsyncMock(return_value=("allow", "ok"))) as audit:
            await self.main_command()
            self.assertEqual(audit.await_args.args[1]["model"], "main")
            task = asyncio.create_task(self.main_command())
            key, card = await self.manual()
            self.assertIn("无法确定主任务模型", card["reviewNote"])
            self.guard.decide(key, False)
            with self.assertRaises(Denied):
                await task
            self.assertEqual(audit.await_count, 1)

    async def test_pinned_reviewer_overrides_main(self):
        self.guard.task_models[self.guard.main] = ("other", "main")
        with patch.object(reviewer, "review", AsyncMock(return_value=("allow", "ok"))) as audit:
            await self.main_command()
            self.assertEqual(audit.await_args.args[1], self.config)

    async def test_unresolved_model_never_starts_reviewer(self):
        with self.assertRaisesRegex(ValueError, "未确定审批模型"):
            await reviewer.review(self.bridge, dict(reviewer.DEFAULT_REVIEWER, enabled=True), "payload")

    async def test_read_only_paths_are_readable_before_review(self):
        self.guard.configure({"readOnlyPaths": ["assets/", str(self.root / "config")]})
        for folder in ("assets", "config"):
            item = self.root / folder / "a.txt"
            item.parent.mkdir()
            item.write_text("original")
            self.assertEqual(await self.call("read", path=folder + "/a.txt"), "original")
            for op in ("write", "trash", "edit"):
                with self.assertRaisesRegex(Denied, "只读"):
                    await self.call(op, path=folder + "/a.txt", content="new", old="original", new="new")
            self.assertEqual(item.read_text(), "original")
        with self.assertRaisesRegex(Denied, "只读"):
            await self.guard.change(
                self.root, "dev", "patch", "patch", {"assets/new": b"ok"}, {"assets/new": None}
            )
        self.guard.check_writable(self.root, self.root / "assets-other" / "file")
        self.assertFalse(self.guard.pending)
        with self.assertRaises(Denied):
            self.guard.configure({"readOnlyPaths": ["../bad"]})
        self.assertEqual(Safety(self.bridge).policy["reviewer"], self.config)

    async def test_restore_protected_after_snapshot(self):
        with patch.object(reviewer, "review", AsyncMock(return_value=("allow", "安全"))):
            await self.call("write", path="src/main.py", content="print(1)")
        self.guard.configure({"readOnlyPaths": ["src"]})
        with self.assertRaisesRegex(Denied, "只读"):
            await self.guard.restore(self.guard.view()["history"][0]["id"], "checkpoint")
        self.assertTrue((self.root / "src/main.py").exists())

    async def test_full_file_review_auto_approval_and_command(self):
        with patch.object(reviewer, "review", AsyncMock(return_value=("allow", "无副作用"))) as audit:
            content = "# example\n" * 400 + "print('end')"
            await self.call("write", path="demo.py", content=content)
            _, cfg, request = audit.await_args.args
            self.assertEqual(cfg["prompt"], "复核部署")
            self.assertEqual(json.loads(request)["files"][0]["after"], content)
            self.assertEqual(await self.call("command", command="pwd"), str(self.root))
            with self.assertRaises(Denied):
                await self.call("command", command="arbitrary")
            self.assertEqual(audit.await_count, 2)
        self.assertTrue(any("自动允许" in e["outcome"] for e in self.guard.events))
        self.assertNotIn("print('end')", self.guard.audit_file.read_text())

    async def test_deny_without_side_effect(self):
        with patch.object(reviewer, "review", AsyncMock(return_value=("deny", "不允许"))):
            with self.assertRaisesRegex(Denied, "审批代理拒绝"):
                await self.call("write", path="deploy.sh", content="echo test")
        self.assertFalse((self.root / "deploy.sh").exists())
        self.assertFalse(self.guard.locks)
        self.assertFalse(self.guard.pending)

    async def test_model_cannot_override_deletion_or_strict_mode(self):
        (self.root / "keep").write_text("mine")
        with patch.object(reviewer, "review", AsyncMock(return_value=("allow", "ok"))):
            task = asyncio.create_task(self.call("trash", path="keep"))
            key, card = await self.manual()
            self.assertIn("人工", card["reviewNote"])
            self.guard.decide(key, False)
            with self.assertRaises(Denied):
                await task
            self.guard.configure({"mode": "review"})
            task = asyncio.create_task(self.call("write", path="demo.py", content="print(1)"))
            key, _ = await self.manual()
            self.assertFalse((self.root / "demo.py").exists())
            self.guard.decide(key, True)
            await task
        self.assertTrue((self.root / "keep").exists())

    async def test_timeout_and_secret_fall_back(self):
        with patch.object(reviewer, "review", AsyncMock(side_effect=asyncio.TimeoutError)) as audit:
            for value in ("echo ok", "password=hidden", "x" * 13000):
                task = asyncio.create_task(self.call("write", path="example.sh", content=value))
                key, _ = await self.manual()
                self.guard.decide(key, False)
                with self.assertRaises(Denied):
                    await task
            self.assertEqual(audit.await_count, 1)

    async def test_policy_change_cancels_outstanding_review(self):
        started = asyncio.Event()
        cancelled = asyncio.Event()

        async def wait(*args):
            started.set()
            try:
                await asyncio.sleep(30)
            finally:
                cancelled.set()

        with patch.object(reviewer, "review", wait):
            task = asyncio.create_task(self.call("write", path="example.sh", content="echo ok"))
            await asyncio.wait_for(started.wait(), 1)
            with self.assertRaises(Denied):
                self.guard.decide(next(iter(self.guard.pending)), True)
            self.guard.configure({"mode": "readonly"})
            with self.assertRaises(Denied):
                await task
            self.assertTrue(cancelled.is_set())
        self.assertFalse((self.root / "example.sh").exists())

    def test_invalid_review_response_and_config(self):
        for value in [
            "ok",
            "{}",
            '{"decision":"allow","decision":"deny","reason":"x"}',
            '{"decision":"yes","reason":"ok"}',
        ]:
            with self.assertRaises(ValueError):
                reviewer.verdict(value)
        for value in [
            dict(self.config, model=""),
            dict(self.config, provider=""),
            dict(self.config, model=" "),
            dict(self.config, timeout=0),
            dict(self.config, prompt="x" * 4001),
        ]:
            with self.assertRaises(ValueError):
                self.guard.configure({"reviewer": value})

    @unittest.skipUnless(shutil.which("git"), "git required")
    def test_init_only_when_needed(self):
        (self.root / ".env").write_text("secret")
        self.assertTrue(initialize_repository(self.root, self.guard))
        self.assertFalse(initialize_repository(self.root, self.guard))
        child = self.root / "child"
        child.mkdir()
        self.assertFalse(initialize_repository(child, self.guard))
        for args in [["ls-files"], ["remote"]]:
            self.assertEqual(subprocess.check_output(["git", *args], cwd=self.root), b"")
        self.assertFalse((child / ".git").exists())
        ignored = subprocess.check_output(
            ["git", "check-ignore", ".env", ".pi/agent/auth.json"], cwd=self.root
        )
        self.assertEqual(ignored.splitlines(), [b".env", b".pi/agent/auth.json"])

    def test_init_respects_explicit_protection(self):
        for policy in [
            {"autoInitGit": False},
            {"autoInitGit": True, "readOnlyPaths": ["."]},
            {"readOnlyPaths": [], "mode": "readonly"},
        ]:
            self.guard.configure(policy)
            self.assertFalse(initialize_repository(self.root, self.guard))
        self.assertFalse((self.root / ".git").exists())
