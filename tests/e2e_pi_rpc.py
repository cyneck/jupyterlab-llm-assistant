"""Optional end-to-end check: real pi RPC -> mock OpenAI-compatible SSE endpoint.

Requires pi installed in .pi-rpc-verify/ (or edit cli path below):
    npm install --prefix .pi-rpc-verify --ignore-scripts @earendil-works/pi-coding-agent@latest
Run:
    PYTHONPATH=. python tests/e2e_pi_rpc.py
"""

import asyncio
import json
import os
import sys
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

from pi_rpc.bridge import PiRpcBridge

CHUNKS = ["Hello", " from ", "pi RPC"]


class MockOpenAI(BaseHTTPRequestHandler):
    def log_message(self, fmt, *args):
        pass

    def do_GET(self):
        if self.path.endswith("/models"):
            body = json.dumps({
                "object": "list",
                "data": [{"id": "mock-model", "object": "model", "owned_by": "mock"}]
            }).encode()
            self.send_response(200)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)
        else:
            self.send_response(404)
            self.end_headers()

    def do_POST(self):
        length = int(self.headers.get("Content-Length", "0"))
        _ = self.rfile.read(length)
        self.send_response(200)
        self.send_header("Content-Type", "text/event-stream")
        self.send_header("Cache-Control", "no-cache")
        self.end_headers()
        for text in CHUNKS:
            chunk = {
                "id": "chatcmpl-mock",
                "object": "chat.completion.chunk",
                "created": 1,
                "model": "mock-model",
                "choices": [{"index": 0, "delta": {"role": "assistant", "content": text},
                             "finish_reason": None}],
            }
            self.wfile.write(("data: " + json.dumps(chunk) + "\n\n").encode())
            self.wfile.flush()
        final = {
            "id": "chatcmpl-mock",
            "object": "chat.completion.chunk",
            "created": 1,
            "model": "mock-model",
            "choices": [{"index": 0, "delta": {}, "finish_reason": "stop"}],
        }
        self.wfile.write(("data: " + json.dumps(final) + "\n\n").encode())
        self.wfile.write(b"data: [DONE]\n\n")
        self.wfile.flush()


def main():
    server = ThreadingHTTPServer(("127.0.0.1", 0), MockOpenAI)
    port = server.server_address[1]
    threading.Thread(target=server.serve_forever, daemon=True).start()

    verify_dir = Path(__file__).resolve().parent.parent / ".pi-rpc-verify"
    agent_dir = verify_dir / "agent-dir"
    agent_dir.mkdir(exist_ok=True)
    (agent_dir / "models.json").write_text(json.dumps({
        "$schema": "https://pi.dev/schemas/models.schema.json",
        "providers": {
            "mock": {
                "baseUrl": f"http://127.0.0.1:{port}/v1",
                "api": "openai-completions",
                "apiKey": "test-key",
                "models": [{"id": "mock-model"}]
            }
        }
    }), encoding="utf-8")

    cli = (verify_dir / "node_modules/@earendil-works/pi-coding-agent/dist/bundle/cli.js").resolve()
    os.environ["PI_CODING_AGENT_DIR"] = str(agent_dir)
    os.environ["PI_OFFLINE"] = "1"

    bridge = PiRpcBridge(
        command=["node", str(cli).replace("\\", "/"), "--mode", "rpc", "--no-session",
                 "--model", "mock-model"],
        cwd=str(verify_dir),
        agent_dir=str(agent_dir),
    )

    async def run():
        await bridge.ensure_started()
        q = bridge.subscribe()
        deltas = []
        types = []
        try:
            state = await bridge.send_command({"type": "get_state"}, wait_response=True, timeout=30)
            print("STATE_MODEL:", state.get("data", {}).get("model", {}).get("id"))
            models = await bridge.send_command({"type": "get_available_models"}, wait_response=True, timeout=30)
            print("MODELS:", models.get("data", {}).get("models"))
            await bridge.send_command({"type": "prompt", "message": "say hello"})
            for _ in range(80):
                try:
                    e = await asyncio.wait_for(q.get(), timeout=5)
                except asyncio.TimeoutError:
                    print("TIMEOUT")
                    break
                t = e.get("type")
                types.append(t)
                sub = e.get("assistantMessageEvent") or {}
                if t == "message_update" and sub.get("type") == "text_delta":
                    deltas.append(sub.get("delta", ""))
                if t in ("agent_settled", "pi_rpc_process_exit"):
                    break
                if t == "response" and e.get("success") is False:
                    print("RPC_ERROR:", e.get("error"))
                    break
            print("EVENT_TYPES:", types[:25])
            print("STREAM_TEXT:", "".join(deltas))
            assert "".join(deltas) == "Hello from pi RPC", "unexpected stream text"
            assert "agent_settled" in types, "missing agent_settled"
            print("E2E OK")
        finally:
            bridge.unsubscribe(q)
            await bridge.shutdown()

    try:
        asyncio.run(run())
    finally:
        server.shutdown()


if __name__ == "__main__":
    main()
