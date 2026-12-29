"""Read-only discovery and safe deletion of pi JSONL session files.

Pi stores sessions under `<agent-dir>/sessions/<encoded-cwd>/<timestamp>_<id>.jsonl`
(see `packages/coding-agent/docs/sessions.md`). Entries are an append-only tree:
the first line is a `session` header, `session_info` carries the display name,
and `message` entries carry `message.role` and `message.content`.
"""

import json
import logging
import os
from pathlib import Path
from typing import Any, Dict, List, Optional

logger = logging.getLogger("pi_rpc.sessions")


def resolve_agent_dir(agent_dir: Optional[str] = None) -> Path:
    """Resolve pi's agent directory (PI_CODING_AGENT_DIR > ~/.pi/agent)."""
    configured = agent_dir or os.environ.get("PI_CODING_AGENT_DIR") or ""
    if configured.strip():
        return Path(configured.strip()).expanduser().resolve()
    return (Path.home() / ".pi" / "agent").resolve()


def resolve_sessions_dir(
    agent_dir: Optional[str] = None, sessions_dir: Optional[str] = None
) -> Path:
    """Resolve pi's sessions root (PI_CODING_AGENT_SESSION_DIR > <agent-dir>/sessions)."""
    configured = sessions_dir or os.environ.get("PI_CODING_AGENT_SESSION_DIR") or ""
    if configured.strip():
        return Path(configured.strip()).expanduser().resolve()
    return resolve_agent_dir(agent_dir) / "sessions"


def _same_path(left: Optional[str], right: Optional[str]) -> bool:
    if not left or not right:
        return False
    return os.path.normcase(os.path.normpath(left)) == os.path.normcase(os.path.normpath(right))


def _text_from_content(content: Any) -> str:
    if isinstance(content, str):
        return content.strip()
    if isinstance(content, list):
        parts = []
        for block in content:
            if isinstance(block, dict) and block.get("type") == "text":
                text = block.get("text")
                if isinstance(text, str):
                    parts.append(text)
        return " ".join(parts).strip()
    return ""


def describe_session(path: Path) -> Optional[Dict[str, Any]]:
    """Extract summary metadata from one pi session JSONL file."""
    header: Dict[str, Any] = {}
    name = ""
    title = ""
    timestamp = ""
    cwd = ""
    message_count = 0
    user_messages = 0
    parent_counts: Dict[str, int] = {}

    try:
        with path.open("r", encoding="utf-8", errors="replace") as handle:
            for line in handle:
                line = line.strip()
                if not line:
                    continue
                try:
                    entry = json.loads(line)
                except json.JSONDecodeError:
                    continue
                if not isinstance(entry, dict):
                    continue

                entry_type = entry.get("type")
                if entry_type == "session":
                    header = entry
                    timestamp = str(entry.get("timestamp") or "")
                    cwd = str(entry.get("cwd") or "")
                elif entry_type == "session_info":
                    candidate = entry.get("name")
                    if isinstance(candidate, str) and candidate.strip():
                        name = candidate.strip()
                elif entry_type == "message":
                    message_count += 1
                    message = entry.get("message") or {}
                    if isinstance(message, dict):
                        role = message.get("role")
                        if role == "user":
                            user_messages += 1
                            if not title:
                                title = _text_from_content(message.get("content"))[:120]
                    if not title:
                        title = _text_from_content(message.get("content"))[:120]

                parent_id = entry.get("parentId")
                if isinstance(parent_id, str) and parent_id:
                    parent_counts[parent_id] = parent_counts.get(parent_id, 0) + 1
    except OSError as exc:
        logger.warning("Failed to read session file %s: %s", path, exc)
        return None

    session_id = str(header.get("id") or path.stem.split("_")[-1])
    branch_count = sum(count - 1 for count in parent_counts.values() if count > 1)
    stat = path.stat()

    return {
        "id": session_id,
        "name": name,
        "title": title or name or session_id[:12],
        "timestamp": timestamp,
        "cwd": cwd,
        "sessionFile": str(path.resolve()),
        "messageCount": message_count,
        "userMessages": user_messages,
        "branchCount": branch_count,
        "mtime": stat.st_mtime,
    }


def list_sessions(
    cwd: Optional[str] = None,
    agent_dir: Optional[str] = None,
    sessions_dir: Optional[str] = None,
) -> List[Dict[str, Any]]:
    """List pi sessions, optionally restricted to one working directory."""
    root = resolve_sessions_dir(agent_dir, sessions_dir)
    if not root.is_dir():
        return []

    sessions: List[Dict[str, Any]] = []
    for path in root.rglob("*.jsonl"):
        info = describe_session(path)
        if info is None:
            continue
        if cwd and info["cwd"] and not _same_path(info["cwd"], cwd):
            continue
        sessions.append(info)

    sessions.sort(key=lambda item: (item["timestamp"], item["mtime"]), reverse=True)
    return sessions


def validate_session_path(
    session_path: str,
    agent_dir: Optional[str] = None,
    sessions_dir: Optional[str] = None,
) -> Path:
    """Ensure a session path is a .jsonl file inside the sessions root."""
    if not isinstance(session_path, str) or not session_path.strip():
        raise ValueError("sessionPath is required")
    root = resolve_sessions_dir(agent_dir, sessions_dir)
    target = Path(session_path).expanduser().resolve()
    root_resolved = root.resolve()
    try:
        target.relative_to(root_resolved)
    except ValueError as exc:
        raise ValueError("sessionPath must be inside the pi sessions directory") from exc
    if target.suffix.lower() != ".jsonl":
        raise ValueError("sessionPath must be a .jsonl session file")
    return target


def delete_session(
    session_path: str,
    agent_dir: Optional[str] = None,
    sessions_dir: Optional[str] = None,
) -> None:
    """Delete one validated session file."""
    target = validate_session_path(session_path, agent_dir, sessions_dir)
    target.unlink(missing_ok=True)
