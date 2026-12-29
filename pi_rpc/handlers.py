"""Tornado handlers exposing the pi RPC bridge under the Jupyter base_url.

All routes live under `<base_url>/pi-rpc/*`, deliberately avoiding
`<base_url>/api/*` which is owned by Jupyter Server itself.
"""

import asyncio
import json
import logging
import os
from pathlib import Path
from typing import Any, Dict, Optional

from jupyter_server.base.handlers import APIHandler
from jupyter_server.utils import url_path_join
from tornado import web
from tornado.iostream import StreamClosedError

from .bridge import PiRpcBridge
from . import preferences
from .work import Work
from .config import (
    ConfigError,
    delete_provider,
    detect_ollama,
    get_config,
    resolve_agent_dir,
    save_provider,
    test_provider,
)
from .resources import (
    delete_mcp_server,
    delete_plugin,
    delete_skill,
    get_resources,
    save_mcp_server,
    save_plugin,
    save_skill,
)
from .sessions import delete_session, list_sessions
from .workspace import (
    WorkspaceError,
    git_diff,
    git_status,
    list_tree,
    parse_worktrees,
    read_file,
    worktree_add,
    worktree_remove,
    worktree_paths,
)

logger = logging.getLogger("pi_rpc.handlers")

# Commands exposed to the JupyterLab client. Keeps arbitrary code execution out
# of the HTTP command channel while covering the pi RPC session/model surface.
ALLOWED_COMMANDS = frozenset({
    "prompt", "steer", "follow_up", "abort", "clear_queue", "new_session",
    "get_state", "get_messages", "get_commands", "get_last_assistant_text",
    "set_model", "cycle_model", "get_available_models",
    "set_thinking_level", "cycle_thinking_level", "get_available_thinking_levels",
    "set_steering_mode", "set_follow_up_mode",
    "compact", "set_auto_compaction", "set_auto_retry", "abort_retry",
    "get_session_stats", "export_html", "switch_session",
    "fork", "clone", "get_fork_messages", "get_entries", "get_tree",
    "set_session_name",
})


class PiRpcBaseHandler(APIHandler):
    def initialize(self, bridge: PiRpcBridge):
        self.bridge = bridge

    def _write_json(self, payload: Dict[str, Any]) -> None:
        self.set_header("Content-Type", "application/json")
        self.finish(json.dumps(payload, ensure_ascii=False))

    def _write_error(self, status: int, message: str) -> None:
        self.set_status(status)
        self._write_json({"error": message})


class PiStatusHandler(PiRpcBaseHandler):
    """GET <base_url>/pi-rpc/status"""

    @web.authenticated
    async def get(self):
        self._write_json(self.bridge.status())


class PiStateHandler(PiRpcBaseHandler):
    """GET <base_url>/pi-rpc/state -> pi RPC get_state response data"""

    @web.authenticated
    async def get(self):
        try:
            response = await self.bridge.send_command(
                {"type": "get_state"}, wait_response=True, timeout=30
            )
        except Exception as exc:
            logger.warning("get_state failed: %s", exc)
            self._write_error(503, str(exc))
            return
        if not response.get("success"):
            self._write_error(502, str(response.get("error", "get_state failed")))
            return
        self._write_json({"state": response.get("data", {})})


class PiModelsHandler(PiRpcBaseHandler):
    """GET <base_url>/pi-rpc/models -> pi RPC get_available_models response data"""

    @web.authenticated
    async def get(self):
        try:
            response = await self.bridge.send_command(
                {"type": "get_available_models"}, wait_response=True, timeout=60
            )
        except Exception as exc:
            logger.warning("get_available_models failed: %s", exc)
            self._write_error(503, str(exc))
            return
        if not response.get("success"):
            self._write_error(502, str(response.get("error", "get_available_models failed")))
            return
        self._write_json({"models": response.get("data", {})})


class PiEventsHandler(PiRpcBaseHandler):
    """GET <base_url>/pi-rpc/events -> SSE stream of pi RPC JSONL records"""

    HEARTBEAT_SECONDS = 15

    @web.authenticated
    async def get(self):
        self.set_header("Content-Type", "text/event-stream")
        self.set_header("Cache-Control", "no-cache")
        self.set_header("Connection", "keep-alive")
        self.set_header("X-Accel-Buffering", "no")
        self._closed = False

        queue = self.bridge.subscribe()
        try:
            while not self._closed:
                try:
                    record = await asyncio.wait_for(
                        queue.get(), timeout=self.HEARTBEAT_SECONDS
                    )
                except asyncio.TimeoutError:
                    self.write(": ping\n\n")
                    await self.flush()
                    continue

                self.write("data: " + json.dumps(record, ensure_ascii=False) + "\n\n")
                await self.flush()
        except (asyncio.CancelledError, ConnectionResetError, StreamClosedError):
            pass
        finally:
            self.bridge.unsubscribe(queue)
            if not self._finished:
                self.finish()

    def on_connection_close(self):
        self._closed = True


class PiPromptHandler(PiRpcBaseHandler):
    """POST <base_url>/pi-rpc/prompt {message: string}"""

    @web.authenticated
    async def post(self):
        try:
            data = json.loads(self.request.body.decode("utf-8"))
        except (json.JSONDecodeError, UnicodeDecodeError):
            self._write_error(400, "Invalid JSON")
            return

        message = data.get("message")
        if not isinstance(message, str) or not message.strip():
            self._write_error(400, "Non-empty 'message' is required")
            return

        try:
            sent = await self.bridge.send_command({"type": "prompt", "message": message})
        except Exception as exc:
            logger.exception("Failed to send prompt to pi")
            self._write_error(503, str(exc))
            return
        self._write_json({"ok": True, **sent})


class PiAbortHandler(PiRpcBaseHandler):
    """POST <base_url>/pi-rpc/abort"""

    @web.authenticated
    async def post(self):
        try:
            sent = await self.bridge.send_command({"type": "abort"})
        except Exception as exc:
            self._write_error(503, str(exc))
            return
        self._write_json({"ok": True, **sent})


class PiResetHandler(PiRpcBaseHandler):
    """POST <base_url>/pi-rpc/reset -> restart pi RPC process (new session)"""

    @web.authenticated
    async def post(self):
        try:
            await self.bridge.shutdown()
        except Exception as exc:
            self._write_error(500, str(exc))
            return
        self._write_json({"ok": True, "status": self.bridge.status()})


class PiSessionsHandler(PiRpcBaseHandler):
    """GET/DELETE <base_url>/pi-rpc/sessions"""

    @web.authenticated
    async def get(self):
        try:
            sessions = list_sessions(
                cwd=self.bridge.cwd,
                agent_dir=self.bridge.agent_dir,
            )
            active = None
            if self.bridge.status()["running"]:
                response = await self.bridge.send_command(
                    {"type": "get_state"}, wait_response=True, timeout=30
                )
                active = (response.get("data") or {}).get("sessionFile")
        except Exception as exc:
            logger.warning("list_sessions failed: %s", exc)
            self._write_error(503, str(exc))
            return
        self._write_json({"sessions": sessions, "activeSessionFile": active})

    @web.authenticated
    async def delete(self):
        try:
            data = json.loads(self.request.body.decode("utf-8"))
        except (json.JSONDecodeError, UnicodeDecodeError):
            self._write_error(400, "Invalid JSON")
            return
        try:
            active = None
            if self.bridge.status()["running"]:
                response = await self.bridge.send_command(
                    {"type": "get_state"}, wait_response=True, timeout=30
                )
                active = (response.get("data") or {}).get("sessionFile")
            if active and os.path.normcase(os.path.normpath(active)) == os.path.normcase(
                os.path.normpath(str(data.get("sessionPath", "")))
            ):
                await self.bridge.shutdown()
            delete_session(
                data.get("sessionPath", ""),
                agent_dir=self.bridge.agent_dir,
            )
        except ValueError as exc:
            self._write_error(400, str(exc))
            return
        except Exception as exc:
            logger.exception("delete_session failed")
            self._write_error(503, str(exc))
            return
        self._write_json({"ok": True})


class PiCommandHandler(PiRpcBaseHandler):
    """POST <base_url>/pi-rpc/command -> whitelisted pi RPC command"""

    @web.authenticated
    async def post(self):
        try:
            command = json.loads(self.request.body.decode("utf-8"))
        except (json.JSONDecodeError, UnicodeDecodeError):
            self._write_error(400, "Invalid JSON")
            return
        if not isinstance(command, dict) or command.get("type") not in ALLOWED_COMMANDS:
            self._write_error(400, "Unsupported pi RPC command")
            return
        if command["type"] == "export_html":
            command = {"type": "export_html"}
        command.pop("id", None)
        try:
            response = await self.bridge.send_command(
                command, wait_response=True, timeout=120
            )
        except Exception as exc:
            logger.exception("pi RPC command failed: %s", command.get("type"))
            self._write_error(503, str(exc))
            return
        self._write_json({"ok": bool(response.get("success", True)), "response": response})


class PiExtensionUiResponseHandler(PiRpcBaseHandler):
    """POST <base_url>/pi-rpc/extension-ui-response -> answer extension dialogs"""

    @web.authenticated
    async def post(self):
        try:
            payload = json.loads(self.request.body.decode("utf-8"))
        except (json.JSONDecodeError, UnicodeDecodeError):
            self._write_error(400, "Invalid JSON")
            return
        if not isinstance(payload, dict) or not isinstance(payload.get("id"), str):
            self._write_error(400, "Extension UI response requires 'id'")
            return
        allowed_keys = {"id", "value", "confirmed", "cancelled"}
        clean = {k: v for k, v in payload.items() if k in allowed_keys}
        try:
            await self.bridge.send_extension_ui_response(clean)
        except Exception as exc:
            self._write_error(503, str(exc))
            return
        self._write_json({"ok": True})


class PiConfigHandler(PiRpcBaseHandler):
    """GET/POST/DELETE <base_url>/pi-rpc/config -> provider credentials & endpoints"""

    @web.authenticated
    async def get(self):
        try:
            self._write_json(get_config(resolve_agent_dir(self.bridge)))
        except (ConfigError, OSError) as exc:
            self._write_error(400, str(exc))

    @web.authenticated
    async def post(self):
        try:
            payload = json.loads(self.request.body.decode("utf-8"))
        except (json.JSONDecodeError, UnicodeDecodeError):
            self._write_error(400, "Invalid JSON")
            return
        if not isinstance(payload, dict):
            self._write_error(400, "JSON object required")
            return
        try:
            detected = await asyncio.get_running_loop().run_in_executor(None, detect_ollama, payload)
            config = save_provider(resolve_agent_dir(self.bridge), payload, detected)
        except ConfigError as exc:
            self._write_error(400, str(exc))
            return
        except OSError as exc:
            self._write_error(500, str(exc))
            return
        # Restart pi so the new models.json / auth.json are loaded immediately.
        try:
            await self.bridge.shutdown()
        except Exception as exc:
            logger.warning("Failed to restart pi after config update: %s", exc)
        self._write_json({"ok": True, "config": config, "restarted": True})

    @web.authenticated
    async def delete(self):
        try:
            payload = json.loads(self.request.body.decode("utf-8"))
        except (json.JSONDecodeError, UnicodeDecodeError):
            self._write_error(400, "Invalid JSON")
            return
        provider_id = str(payload.get("providerId", "")) if isinstance(payload, dict) else ""
        try:
            config = delete_provider(resolve_agent_dir(self.bridge), provider_id)
        except ConfigError as exc:
            self._write_error(400, str(exc))
            return
        except OSError as exc:
            self._write_error(500, str(exc))
            return
        try:
            await self.bridge.shutdown()
        except Exception as exc:
            logger.warning("Failed to restart pi after config deletion: %s", exc)
        self._write_json({"ok": True, "config": config, "restarted": True})


class PiConfigTestHandler(PiRpcBaseHandler):
    """POST <base_url>/pi-rpc/config/test -> verify endpoint without saving"""

    @web.authenticated
    async def post(self):
        try:
            payload = json.loads(self.request.body.decode("utf-8"))
        except (json.JSONDecodeError, UnicodeDecodeError):
            self._write_error(400, "Invalid JSON")
            return
        if not isinstance(payload, dict):
            self._write_error(400, "JSON object required")
            return
        try:
            result = await asyncio.to_thread(
                test_provider, resolve_agent_dir(self.bridge), payload
            )
        except ConfigError as exc:
            self._write_error(400, str(exc))
            return
        except OSError as exc:
            self._write_error(500, str(exc))
            return
        self._write_json(result)


class PiResourcesHandler(PiRpcBaseHandler):
    """GET <base_url>/pi-rpc/resources -> skills, MCP servers and plugins"""

    @web.authenticated
    async def get(self):
        try:
            self._write_json(get_resources(resolve_agent_dir(self.bridge)))
        except (ConfigError, OSError) as exc:
            self._write_error(400, str(exc))


class PiResourcesMutationHandler(PiRpcBaseHandler):
    """Base class for resource mutations that restart pi to reload them."""

    async def _restart(self) -> None:
        try:
            await self.bridge.shutdown()
        except Exception as exc:
            logger.warning("Failed to restart pi after resource update: %s", exc)

    def _body(self) -> Optional[Dict[str, Any]]:
        try:
            data = json.loads(self.request.body.decode("utf-8"))
        except (json.JSONDecodeError, UnicodeDecodeError):
            self._write_error(400, "Invalid JSON")
            return None
        if not isinstance(data, dict):
            self._write_error(400, "JSON object required")
            return None
        return data


class PiSafetyHandler(PiResourcesMutationHandler):
    @web.authenticated
    async def get(self):
        self.set_header("Cache-Control", "no-store")
        self._write_json(self.bridge.safety.view())

    @web.authenticated
    async def post(self):
        data = self._body()
        if data is None:
            return
        guard = self.bridge.safety
        try:
            action = data.get("action")
            if action == "stop":
                await guard.stop()
            elif action == "resume":
                guard.resume()
            elif action == "save":
                guard.configure(data["policy"])
                self.bridge.initialize_workspace(refresh=True)
            elif action == "decide":
                guard.decide(data["id"], data["allow"])
                await asyncio.sleep(0)
            elif action == "restore":
                await guard.restore(data["id"], data["kind"], data.get("name"))
            else:
                raise ValueError("未知安全操作")
            self._write_json(guard.view())
        except (ValueError, KeyError, TypeError, RuntimeError, OSError) as exc:
            self._write_error(400, str(exc))


class PiWorkHandler(PiResourcesMutationHandler):
    def manager(self):
        work = self.bridge.work
        if work is None or work.cwd != self.bridge.cwd:
            self.bridge.work = Work(self.bridge)
        return self.bridge.work

    @web.authenticated
    async def get(self):
        self._write_json(self.manager().snapshot())

    @web.authenticated
    async def post(self):
        data = self._body()
        if data is None:
            return
        try:
            self._write_json(await self.manager().change(data))
        except (ValueError, KeyError, TypeError, RuntimeError, OSError) as exc:
            self._write_error(400, str(exc))


class PiPreferencesHandler(PiResourcesMutationHandler):
    @web.authenticated
    async def get(self):
        try:
            scope = self.get_argument("scope", "global")
            root = preferences.directory(self.bridge, scope)
            data = preferences.preferences(root)
            query = self.get_argument("query", None)
            if query is not None:
                data["results"] = await preferences.search(query)
            self._write_json(data)
        except Exception as exc:
            self._write_error(400, str(exc))

    @web.authenticated
    async def post(self):
        payload = self._body()
        if payload is None:
            return
        try:
            scope = payload.get("scope")
            root = preferences.directory(self.bridge, scope)
            action = payload.get("action")
            state = await self.bridge.send_command({"type": "get_state"}, wait_response=True, timeout=15)
            state = state["data"]
            if state.get("isStreaming") or state.get("isCompacting"):
                raise ConfigError("请等待当前任务结束")
            if action == "retry":
                preferences.save_retry(root, payload.get("retry"))
            elif action == "rules":
                preferences.save_rules(root, payload)
            elif action == "compaction":
                preferences.save_compaction(root, state, payload.get("enabled"))
            elif action in ("install", "remove"):
                await preferences.change_package(self.bridge, scope, action, payload.get("source"))
            else:
                raise ConfigError("未知配置操作")
            await self.bridge.shutdown()
            if state.get("sessionFile"):
                result = await self.bridge.send_command(
                    {"type": "switch_session", "sessionPath": state["sessionFile"]},
                    wait_response=True, timeout=60)
                if not result.get("success"):
                    raise ConfigError("配置已保存，但恢复会话失败")
            self._write_json(preferences.preferences(root))
        except Exception as exc:
            self._write_error(400, str(exc))


class PiSkillHandler(PiResourcesMutationHandler):
    """POST/DELETE <base_url>/pi-rpc/resources/skill"""

    @web.authenticated
    async def post(self):
        payload = self._body()
        if payload is None:
            return
        try:
            resources = save_skill(resolve_agent_dir(self.bridge), payload)
        except ConfigError as exc:
            self._write_error(400, str(exc))
            return
        except OSError as exc:
            self._write_error(500, str(exc))
            return
        await self._restart()
        self._write_json({"ok": True, "resources": resources, "restarted": True})

    @web.authenticated
    async def delete(self):
        payload = self._body()
        if payload is None:
            return
        try:
            resources = delete_skill(resolve_agent_dir(self.bridge), str(payload.get("name", "")))
        except ConfigError as exc:
            self._write_error(400, str(exc))
            return
        except OSError as exc:
            self._write_error(500, str(exc))
            return
        await self._restart()
        self._write_json({"ok": True, "resources": resources, "restarted": True})


class PiMcpHandler(PiResourcesMutationHandler):
    """POST/DELETE <base_url>/pi-rpc/resources/mcp"""

    @web.authenticated
    async def post(self):
        payload = self._body()
        if payload is None:
            return
        try:
            resources = save_mcp_server(resolve_agent_dir(self.bridge), payload)
        except ConfigError as exc:
            self._write_error(400, str(exc))
            return
        except OSError as exc:
            self._write_error(500, str(exc))
            return
        await self._restart()
        self._write_json({"ok": True, "resources": resources, "restarted": True})

    @web.authenticated
    async def delete(self):
        payload = self._body()
        if payload is None:
            return
        try:
            resources = delete_mcp_server(resolve_agent_dir(self.bridge), str(payload.get("name", "")))
        except ConfigError as exc:
            self._write_error(400, str(exc))
            return
        except OSError as exc:
            self._write_error(500, str(exc))
            return
        await self._restart()
        self._write_json({"ok": True, "resources": resources, "restarted": True})


class PiPluginHandler(PiResourcesMutationHandler):
    """POST/DELETE <base_url>/pi-rpc/resources/plugin"""

    @web.authenticated
    async def post(self):
        payload = self._body()
        if payload is None:
            return
        try:
            resources = save_plugin(resolve_agent_dir(self.bridge), payload)
        except ConfigError as exc:
            self._write_error(400, str(exc))
            return
        except OSError as exc:
            self._write_error(500, str(exc))
            return
        await self._restart()
        self._write_json({"ok": True, "resources": resources, "restarted": True})

    @web.authenticated
    async def delete(self):
        payload = self._body()
        if payload is None:
            return
        try:
            resources = delete_plugin(resolve_agent_dir(self.bridge), payload)
        except ConfigError as exc:
            self._write_error(400, str(exc))
            return
        except OSError as exc:
            self._write_error(500, str(exc))
            return
        await self._restart()
        self._write_json({"ok": True, "resources": resources, "restarted": True})


class PiFileTreeHandler(PiRpcBaseHandler):
    """GET <base_url>/pi-rpc/files/tree?path=&depth=2"""

    @web.authenticated
    async def get(self):
        try:
            depth = int(self.get_argument("depth", "2"))
        except ValueError:
            self._write_error(400, "Invalid depth")
            return
        try:
            self._write_json(list_tree(self.bridge.cwd, self.get_argument("path", ""), depth))
        except WorkspaceError as exc:
            self._write_error(400, str(exc))


class PiFileReadHandler(PiRpcBaseHandler):
    """GET <base_url>/pi-rpc/files/read?path=..."""

    @web.authenticated
    async def get(self):
        try:
            self._write_json(read_file(self.bridge.cwd, self.get_argument("path", "")))
        except WorkspaceError as exc:
            self._write_error(400, str(exc))


class PiGitStatusHandler(PiRpcBaseHandler):
    """GET <base_url>/pi-rpc/git/status"""

    @web.authenticated
    async def get(self):
        try:
            self._write_json(git_status(self.bridge.cwd))
        except WorkspaceError as exc:
            self._write_error(400, str(exc))


class PiGitDiffHandler(PiRpcBaseHandler):
    """GET <base_url>/pi-rpc/git/diff?path=..."""

    @web.authenticated
    async def get(self):
        try:
            self._write_json(git_diff(self.bridge.cwd, self.get_argument("path", "")))
        except WorkspaceError as exc:
            self._write_error(400, str(exc))


class PiGitWorktreesHandler(PiRpcBaseHandler):
    """GET/POST/DELETE <base_url>/pi-rpc/git/worktrees"""

    @web.authenticated
    async def get(self):
        try:
            self._write_json({"worktrees": parse_worktrees(self.bridge.cwd)})
        except WorkspaceError as exc:
            self._write_error(400, str(exc))

    @web.authenticated
    async def post(self):
        try:
            payload = json.loads(self.request.body.decode("utf-8"))
        except (json.JSONDecodeError, UnicodeDecodeError):
            self._write_error(400, "Invalid JSON")
            return
        if not isinstance(payload, dict):
            self._write_error(400, "JSON object required")
            return
        try:
            self.bridge.safety.check_worktree(self.bridge.cwd, str(payload.get("path", "")))
            result = worktree_add(
                self.bridge.cwd,
                str(payload.get("path", "")),
                str(payload.get("branch", "")),
                bool(payload.get("createBranch", True)),
            )
            if payload.get("activate"):
                self.bridge.cwd = result["activatedPath"]
                await self.bridge.shutdown()
            self._write_json({"ok": True, **result, "status": self.bridge.status()})
        except ValueError as exc:
            self._write_error(400, str(exc))
        except Exception as exc:
            logger.exception("worktree_add failed")
            self._write_error(503, str(exc))

    @web.authenticated
    async def delete(self):
        try:
            payload = json.loads(self.request.body.decode("utf-8"))
        except (json.JSONDecodeError, UnicodeDecodeError):
            self._write_error(400, "Invalid JSON")
            return
        try:
            path = str(payload.get("path", "")) if isinstance(payload, dict) else ""
            self.bridge.safety.check_worktree(self.bridge.cwd, path, removing=True)
            result = worktree_remove(self.bridge.cwd, path)
            if path and os.path.normcase(os.path.normpath(path)) == os.path.normcase(
                os.path.normpath(str(self.bridge.cwd))
            ):
                self.bridge.cwd = str(self._root_worktree())
                await self.bridge.shutdown()
            self._write_json({"ok": True, **result, "status": self.bridge.status()})
        except ValueError as exc:
            self._write_error(400, str(exc))
        except Exception as exc:
            logger.exception("worktree_remove failed")
            self._write_error(503, str(exc))

    def _root_worktree(self) -> Path:
        return Path(worktree_paths(self.bridge.cwd)[0])


class PiGitActivateHandler(PiRpcBaseHandler):
    """POST <base_url>/pi-rpc/git/activate {path} -> set pi cwd to a worktree"""

    @web.authenticated
    async def post(self):
        try:
            payload = json.loads(self.request.body.decode("utf-8"))
        except (json.JSONDecodeError, UnicodeDecodeError):
            self._write_error(400, "Invalid JSON")
            return
        try:
            path = str(payload.get("path", "")) if isinstance(payload, dict) else ""
            allowed = worktree_paths(self.bridge.cwd)
            resolved = os.path.normcase(os.path.normpath(os.path.abspath(path)))
            if resolved not in {os.path.normcase(os.path.normpath(p)) for p in allowed}:
                raise WorkspaceError("Path is not a registered git worktree")
            self.bridge.cwd = path
            await self.bridge.shutdown()
            self._write_json({"ok": True, "status": self.bridge.status()})
        except WorkspaceError as exc:
            self._write_error(400, str(exc))
        except Exception as exc:
            logger.exception("worktree activate failed")
            self._write_error(503, str(exc))


def setup_handlers(web_app, bridge: PiRpcBridge) -> None:
    """Register all pi RPC routes under the configured base_url."""
    base_url = web_app.settings["base_url"]
    routes = [
        (url_path_join(base_url, "/pi-rpc/safety"), PiSafetyHandler),
        (url_path_join(base_url, "/pi-rpc/work"), PiWorkHandler),
        (url_path_join(base_url, "/pi-rpc/preferences"), PiPreferencesHandler),
        (url_path_join(base_url, "/pi-rpc/status"), PiStatusHandler),
        (url_path_join(base_url, "/pi-rpc/state"), PiStateHandler),
        (url_path_join(base_url, "/pi-rpc/models"), PiModelsHandler),
        (url_path_join(base_url, "/pi-rpc/events"), PiEventsHandler),
        (url_path_join(base_url, "/pi-rpc/sessions"), PiSessionsHandler),
        (url_path_join(base_url, "/pi-rpc/command"), PiCommandHandler),
        (url_path_join(base_url, "/pi-rpc/extension-ui-response"), PiExtensionUiResponseHandler),
        (url_path_join(base_url, "/pi-rpc/config"), PiConfigHandler),
        (url_path_join(base_url, "/pi-rpc/config/test"), PiConfigTestHandler),
        (url_path_join(base_url, "/pi-rpc/resources"), PiResourcesHandler),
        (url_path_join(base_url, "/pi-rpc/resources/skill"), PiSkillHandler),
        (url_path_join(base_url, "/pi-rpc/resources/mcp"), PiMcpHandler),
        (url_path_join(base_url, "/pi-rpc/resources/plugin"), PiPluginHandler),
        (url_path_join(base_url, "/pi-rpc/files/tree"), PiFileTreeHandler),
        (url_path_join(base_url, "/pi-rpc/files/read"), PiFileReadHandler),
        (url_path_join(base_url, "/pi-rpc/git/status"), PiGitStatusHandler),
        (url_path_join(base_url, "/pi-rpc/git/diff"), PiGitDiffHandler),
        (url_path_join(base_url, "/pi-rpc/git/worktrees"), PiGitWorktreesHandler),
        (url_path_join(base_url, "/pi-rpc/git/activate"), PiGitActivateHandler),
        (url_path_join(base_url, "/pi-rpc/prompt"), PiPromptHandler),
        (url_path_join(base_url, "/pi-rpc/abort"), PiAbortHandler),
        (url_path_join(base_url, "/pi-rpc/reset"), PiResetHandler),
    ]
    web_app.add_handlers(".*", [(pattern, handler, {"bridge": bridge}) for pattern, handler in routes])
