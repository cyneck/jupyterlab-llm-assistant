"""Async bridge between Jupyter Server and pi's JSONL RPC subprocess.

Pi RPC protocol reference:
    https://github.com/earendil-works/pi/blob/main/packages/coding-agent/docs/rpc.md

Key protocol constraints honored here:
- Records are strict JSONL terminated by LF. Split only on LF (Python's
  StreamReader.readline() splits on LF), never on Unicode line separators.
- stdout is reserved for protocol records; stderr must be drained continuously
  so the child never blocks on a full stderr pipe.
- Subscribe to events before sending a prompt; this bridge fans out every
  record to active SSE subscribers.
"""

import asyncio
import json
import logging
import os
import shutil
import subprocess
import threading
from typing import Any, Dict, Optional, Set, Union

logger = logging.getLogger("pi_rpc.bridge")

# Persist sessions by default so the session workspace can list, resume and
# branch conversations. PI_RPC_COMMAND can override this for ephemeral runs.
DEFAULT_COMMAND = ("pi", "--mode", "rpc")
DEFAULT_CWD = "/opt/ml/code"
QUEUE_MAXSIZE = 1000


Process = Union[asyncio.subprocess.Process, subprocess.Popen]


async def _lines(proc: Process, stream):
    if not isinstance(proc, subprocess.Popen):
        async for line in stream:
            yield line
        return

    # A blocking pipe read in the default executor would keep Jupyter alive
    # on exit while Pi waits for its stdin to close.
    loop = asyncio.get_running_loop()
    queue = asyncio.Queue()

    def pump():
        try:
            with stream:
                for line in stream:
                    if loop.is_closed():
                        return
                    loop.call_soon_threadsafe(queue.put_nowait, line)
        finally:
            if not loop.is_closed():
                loop.call_soon_threadsafe(queue.put_nowait, None)

    threading.Thread(target=pump, daemon=True).start()
    while True:
        line = await queue.get()
        if line is None:
            return
        yield line


async def _wait(proc: Process) -> int:
    if isinstance(proc, subprocess.Popen):
        return await asyncio.get_running_loop().run_in_executor(None, proc.wait)
    return await proc.wait()


def _stdin_closed(proc: Process) -> bool:
    if isinstance(proc, subprocess.Popen):
        return proc.stdin.closed
    return proc.stdin.is_closing()


async def _write(proc: Process, data: bytes) -> None:
    if isinstance(proc, subprocess.Popen):
        def write_line():
            proc.stdin.write(data)
            proc.stdin.flush()

        await asyncio.get_running_loop().run_in_executor(None, write_line)
    else:
        proc.stdin.write(data)
        await proc.stdin.drain()


class PiRpcBridge:
    """Manage a single long-lived `pi --mode rpc` child process."""

    def __init__(
        self,
        command: Optional[list] = None,
        cwd: Optional[str] = None,
        agent_dir: Optional[str] = None,
    ) -> None:
        env_command = os.environ.get("PI_RPC_COMMAND", "").strip()
        if command is not None:
            self.command = list(command)
        elif env_command:
            self.command = env_command.split()
        else:
            self.command = list(DEFAULT_COMMAND)

        if cwd is not None:
            self.cwd = cwd
        else:
            configured = os.environ.get("PI_RPC_CWD", "").strip()
            if configured:
                self.cwd = configured
            elif os.path.isdir(DEFAULT_CWD):
                self.cwd = DEFAULT_CWD
            else:
                self.cwd = os.getcwd()

        self.agent_dir = agent_dir or os.environ.get("PI_CODING_AGENT_DIR") or None

        self._proc: Optional[Process] = None
        self._lock = asyncio.Lock()
        self._subscribers: Set[asyncio.Queue] = set()
        self._pending: Dict[str, asyncio.Future] = {}
        self.work = None
        self.channel = None
        self._safety = None
        self._initialized_root = None
        self._counter = 0
        self._tasks: list = []
        self._last_error: Optional[str] = None

    # -- status ------------------------------------------------------------

    @property
    def safety(self):
        if self._safety is None:
            from .safety import Safety
            self._safety = Safety(self)
        return self._safety

    def initialize_workspace(self, *, refresh=False):
        if refresh or self._initialized_root != self.cwd:
            from .workspace import initialize_repository
            initialize_repository(self.cwd, self.safety)
            self._initialized_root = self.cwd

    def close_channel(self):
        if self.channel:
            self.safety.main_finished()
            self.channel.close()
            self.channel = None

    def status(self) -> Dict[str, Any]:
        """Return non-sensitive runtime status."""
        return {
            "available": shutil.which(self.command[0]) is not None,
            "running": self._proc is not None and self._proc.returncode is None,
            "command": self.command[0],
            "cwd": self.cwd,
            "agentDir": self.agent_dir,
            "error": self._last_error,
        }

    # -- lifecycle ---------------------------------------------------------

    async def ensure_started(self) -> None:
        """Start the pi RPC child process if it is not already running."""
        async with self._lock:
            self.safety.check()
            self.initialize_workspace()
            if self._proc is not None and self._proc.returncode is None:
                return

            executable = shutil.which(self.command[0])
            if executable is None:
                raise RuntimeError(
                    f"pi executable not found: {self.command[0]}. "
                    "Install Node.js >= 22.19 and @earendil-works/pi-coding-agent."
                )

            env = os.environ.copy()
            if self.agent_dir:
                env["PI_CODING_AGENT_DIR"] = self.agent_dir

            logger.info("Starting pi RPC process: %s (cwd=%s)", self.command, self.cwd)
            try:
                command = list(self.command)
                if tuple(command) == DEFAULT_COMMAND:
                    from .work import HANDOFF
                    agent = self.agent_dir or os.path.expanduser("~/.pi/agent")
                    # Explicit CLI append suppresses Pi's file discovery, so preserve user rules.
                    if not any(os.path.exists(os.path.join(base, "APPEND_SYSTEM.md"))
                               for base in (agent, os.path.join(self.cwd, ".pi"))):
                        command.extend(["--append-system-prompt", HANDOFF])
                from .tool_channel import Channel
                self.close_channel()
                self.channel = Channel(self.safety, self.cwd)
                command.extend(await self.channel.start(env))
                self.safety.check()
                options = dict(
                    stdin=asyncio.subprocess.PIPE,
                    stdout=asyncio.subprocess.PIPE,
                    stderr=asyncio.subprocess.PIPE,
                    cwd=self.cwd,
                    env=env,
                )
                command[0] = executable
                try:
                    self._proc = await asyncio.create_subprocess_exec(
                        *command, limit=64 * 1024 * 1024, **options
                    )
                except NotImplementedError:
                    # Windows Jupyter servers can run a SelectorEventLoop,
                    # which has no asyncio subprocess transport.
                    self._proc = await asyncio.get_running_loop().run_in_executor(
                        None, lambda: subprocess.Popen(command, **options)
                    )
            except Exception as exc:
                self._last_error = str(exc)
                self.close_channel()
                logger.exception("Failed to start pi RPC process")
                raise

            self._last_error = None
            self._tasks = [
                asyncio.create_task(self._read_stdout(), name="pi-rpc-stdout"),
                asyncio.create_task(self._read_stderr(), name="pi-rpc-stderr"),
            ]

    async def shutdown(self) -> None:
        """Close stdin for orderly shutdown, then terminate if needed."""
        async with self._lock:
            self.close_channel()
            proc = self._proc
            self._proc = None
            if proc is None:
                return

            logger.info("Shutting down pi RPC process (pid=%s)", proc.pid)
            if self.safety.stopped and proc.returncode is None:
                proc.kill()
            if proc.stdin is not None and not _stdin_closed(proc):
                proc.stdin.close()
            try:
                await asyncio.wait_for(_wait(proc), timeout=5)
            except asyncio.TimeoutError:
                proc.terminate()
                try:
                    await asyncio.wait_for(_wait(proc), timeout=3)
                except asyncio.TimeoutError:
                    proc.kill()
                    await _wait(proc)
            for task in self._tasks:
                task.cancel()
            self._tasks = []
            if self.work:
                self.work.event({"type": "pi_rpc_process_exit"})
            self._broadcast({"type": "pi_rpc_process_exit"})
            self._fail_pending("Pi RPC process shut down")

    # -- event fan-out -----------------------------------------------------

    def subscribe(self) -> asyncio.Queue:
        """Register a new SSE subscriber queue."""
        queue: asyncio.Queue = asyncio.Queue(maxsize=QUEUE_MAXSIZE)
        self._subscribers.add(queue)
        return queue

    def unsubscribe(self, queue: asyncio.Queue) -> None:
        self._subscribers.discard(queue)

    def _broadcast(self, record: Dict[str, Any]) -> None:
        for queue in list(self._subscribers):
            if queue.full():
                try:
                    queue.get_nowait()
                except asyncio.QueueEmpty:
                    pass
            try:
                queue.put_nowait(record)
            except asyncio.QueueFull:
                pass

    def _fail_pending(self, message: str) -> None:
        for future in list(self._pending.values()):
            if not future.done():
                future.set_exception(RuntimeError(message))
        self._pending.clear()

    # -- stdout / stderr readers -------------------------------------------

    async def _read_stdout(self) -> None:
        proc = self._proc
        if proc is None or proc.stdout is None:
            return
        try:
            async for line in _lines(proc, proc.stdout):
                text = line.decode("utf-8", errors="replace").rstrip("\r\n")
                if not text:
                    continue
                try:
                    record = json.loads(text)
                except json.JSONDecodeError:
                    logger.warning("Ignoring non-JSON pi stdout record: %s", text[:300])
                    continue
                if not isinstance(record, dict):
                    continue

                command_id = record.get("id")
                if record.get("type") == "response" and isinstance(command_id, str):
                    future = self._pending.pop(command_id, None)
                    if future is not None and not future.done():
                        future.set_result(record)

                if record.get("type") == "agent_start":
                    self.safety.main_started()
                elif record.get("type") == "agent_settled":
                    self.safety.main_finished()
                if self.work is not None:
                    self.work.event(record)
                self._broadcast(record)
        except asyncio.CancelledError:
            raise
        except Exception as exc:
            self._last_error = str(exc)
            logger.exception("Error reading pi RPC stdout")
        finally:
            if isinstance(proc, subprocess.Popen):
                proc.poll()
                if proc.stdin and not proc.stdin.closed:
                    proc.stdin.close()
            self._fail_pending("Pi RPC process exited")
            if self._proc is proc:
                self.close_channel()
                self._proc = None
                if self.work is not None:
                    self.work.event({"type": "pi_rpc_process_exit"})
                self._broadcast(
                    {
                        "type": "pi_rpc_process_exit",
                        "returncode": proc.returncode,
                        "error": self._last_error,
                    }
                )

    async def _read_stderr(self) -> None:
        proc = self._proc
        if proc is None or proc.stderr is None:
            return
        try:
            async for line in _lines(proc, proc.stderr):
                logger.warning("pi stderr: %s", line.decode("utf-8", errors="replace").rstrip())
        except asyncio.CancelledError:
            raise
        except Exception:
            logger.exception("Error reading pi RPC stderr")

    # -- commands ----------------------------------------------------------

    async def send_command(
        self,
        command: Dict[str, Any],
        wait_response: bool = False,
        timeout: float = 60.0,
    ) -> Dict[str, Any]:
        """Write one JSONL command to pi stdin, optionally await its response."""
        await self.ensure_started()
        proc = self._proc
        if proc is None or proc.stdin is None or _stdin_closed(proc):
            raise RuntimeError("Pi RPC process is not running")

        self._counter += 1
        command_id = command.get("id") or f"jupyter-{self._counter}"
        payload = dict(command)
        payload["id"] = command_id

        future: Optional[asyncio.Future] = None
        if wait_response:
            loop = asyncio.get_running_loop()
            future = loop.create_future()
            self._pending[command_id] = future

        try:
            data = (json.dumps(payload, ensure_ascii=False) + "\n").encode("utf-8")
            await _write(proc, data)
        except Exception:
            self._pending.pop(command_id, None)
            raise

        if future is None:
            return {"id": command_id, "sent": True}

        try:
            return await asyncio.wait_for(future, timeout=timeout)
        finally:
            self._pending.pop(command_id, None)

    async def send_extension_ui_response(self, payload: Dict[str, Any]) -> None:
        """Reply to an `extension_ui_request` dialog (select/confirm/input/editor)."""
        await self.ensure_started()
        proc = self._proc
        if proc is None or proc.stdin is None or _stdin_closed(proc):
            raise RuntimeError("Pi RPC process is not running")
        record = {"type": "extension_ui_response", **payload}
        data = (json.dumps(record, ensure_ascii=False) + "\n").encode("utf-8")
        await _write(proc, data)
