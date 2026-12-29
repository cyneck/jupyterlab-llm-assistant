"""Short-lived per-process, authenticated loopback channel for Pi tool execution."""

import asyncio
import json
import os
import secrets
from pathlib import Path

from .safety import Denied, READ_TOOLS, TOOLS


class Channel:
    def __init__(self, guard, root, actor="主代理", task=None):
        self.guard = guard
        self.root = Path(root).resolve(strict=True)
        self.identity = self.root.stat()
        self.actor = actor
        self.task = task
        self.token = secrets.token_hex(32)
        self.clients = set()
        self.server = None

    async def start(self, env):
        self.guard.check()
        self.server = await asyncio.start_server(self.handle, "127.0.0.1", 0, limit=32 * 1024 * 1024)
        env["JLAB_PI_PORT"] = str(self.server.sockets[0].getsockname()[1])
        env["JLAB_PI_TOKEN"] = self.token
        names = READ_TOOLS if self.task else TOOLS
        return [
            "--no-builtin-tools",
            "--no-extensions",
            "--no-mcp",
            "-e",
            str(Path(__file__).with_name("guard.mjs")),
            "--tools",
            ",".join("workspace_" + n for n in names),
        ]

    def close(self):
        if self.server:
            self.server.close()
            self.server = None
        for client in list(self.clients):
            client.cancel()

    async def handle(self, reader, writer):
        current = asyncio.current_task()
        self.clients.add(current)
        pending = []
        try:
            request = json.loads(await asyncio.wait_for(reader.readline(), 10))
            if not secrets.compare_digest(request["token"], self.token) or not self.server:
                return
            if self.root.resolve(strict=True) != self.root or not os.path.samestat(
                self.identity, self.root.stat()
            ):
                raise Denied("工作区已更换")
            operation = asyncio.create_task(
                self.guard.tool(
                    self.root,
                    self.actor,
                    self.task or self.guard.main,
                    request["name"],
                    request["args"],
                    readonly=bool(self.task),
                )
            )
            disconnected = asyncio.create_task(reader.read(1))
            pending.extend([operation, disconnected])
            await asyncio.wait(pending, return_when=asyncio.FIRST_COMPLETED)
            if not operation.done():
                return
            try:
                answer = {"result": operation.result()}
            except Exception as exc:
                answer = {
                    "error": str(exc) if isinstance(exc, Denied) else "操作失败，请检查路径、权限或输入"
                }
            writer.write((json.dumps(answer) + "\n").encode())
            await writer.drain()
        except (ValueError, TypeError, KeyError, OSError, asyncio.TimeoutError):
            pass
        finally:
            for t in pending:
                t.cancel()
            self.clients.discard(current)
            writer.close()
