"""Manage pi skills, MCP servers and plugin packages from JupyterLab.

All files are confined to the pi agent directory:
- skills/<name>/SKILL.md   Agent Skills spec frontmatter + instructions
- mcp.json                 {"mcpServers": {<name>: {...}}}
- settings.json            {"packages": [...], "extensions": [...]}
- extensions/              auto-discovered extension files/directories

Handlers restart the pi RPC process after every mutation so resources take
effect immediately. Secrets in mcp.json are masked before reaching the browser.
"""

import json
import os
import re
import shutil
import stat
from pathlib import Path
from typing import Any, Dict, List, Optional

from .config import ConfigError, _mask_secret, _read_json, _write_json_private

SKILL_NAME_RE = re.compile(r"^[a-z0-9]+(-[a-z0-9]+)*$")
MCP_NAME_RE = re.compile(r"^[A-Za-z0-9_-]+$")
ENV_NAME_RE = re.compile(r"^[A-Za-z_][A-Za-z0-9_]*$")
HEADER_NAME_RE = re.compile(r"^[A-Za-z0-9-]{1,64}$")
COMMAND_RE = re.compile(r"^[A-Za-z0-9._/\\:~@+-]+$")
SECRET_KEY_RE = re.compile(r"(?i)(token|key|secret|auth|password|credential|cookie)")
BUILTIN_EXTENSIONS = (
    "builtin:mcp",
    "builtin:codemode",
    "builtin:tool-search",
    "builtin:llama.cpp",
)
EXPOSURES = frozenset({"codemode", "deferred", "direct", "hidden"})
MCP_TYPES = frozenset({"stdio", "http", "streamable-http"})
MAX_TEXT = 128 * 1024
SECRET_HINT_PREFIX = "****"


def _yaml_quote(value: str) -> str:
    """Emit a JSON (valid YAML) double-quoted scalar."""
    return json.dumps(value, ensure_ascii=False)


def _safe_child(root: Path, name: str) -> Path:
    """Resolve a single path component strictly inside root."""
    if not name or name in (".", "..") or "/" in name or "\\" in name or "\x00" in name:
        raise ConfigError("Invalid resource name")
    target = (root / name).resolve()
    if target == root.resolve() or not target.is_relative_to(root.resolve()):
        raise ConfigError("Path escapes agent directory")
    return target


def _parse_skill_file(path: Path) -> Dict[str, Any]:
    """Read SKILL.md frontmatter and body without requiring PyYAML."""
    raw = path.read_text(encoding="utf-8", errors="replace")
    meta: Dict[str, Any] = {}
    body = raw
    lines = raw.splitlines()
    if lines and lines[0].strip() == "---":
        end = next((i for i in range(1, len(lines)) if lines[i].strip() == "---"), None)
        if end is not None:
            for line in lines[1:end]:
                if ":" not in line:
                    continue
                key, value = line.split(":", 1)
                value = value.strip()
                if value.startswith('"') and value.endswith('"'):
                    try:
                        value = json.loads(value)
                    except json.JSONDecodeError:
                        value = value.strip('"')
                meta[key.strip()] = value
            body = "\n".join(lines[end + 1:]).lstrip("\n")
    return {"meta": meta, "body": body}


def _mask_map(values: Any, sensitive_names: bool = False) -> Dict[str, str]:
    if not isinstance(values, dict):
        return {}
    result: Dict[str, str] = {}
    for name, value in values.items():
        if not isinstance(name, str) or not isinstance(value, str):
            continue
        result[name] = (
            _mask_secret(value) if sensitive_names or SECRET_KEY_RE.search(name) else value
        )
    return result


def _merge_masked(incoming: Dict[str, str], existing: Dict[str, str]) -> Dict[str, str]:
    """Keep stored secrets when the browser submits empty or masked hints."""
    result = dict(existing)
    for name, value in incoming.items():
        if not value:
            continue
        if value.startswith(SECRET_HINT_PREFIX):
            if name in existing:
                continue
            raise ConfigError("Provider a real value instead of a masked hint")
        result[name] = value
    return result


def _list_skills(agent_dir: Path) -> List[Dict[str, Any]]:
    skills_dir = agent_dir / "skills"
    items: List[Dict[str, Any]] = []
    if skills_dir.is_dir() and not skills_dir.is_symlink():
        for child in sorted(skills_dir.iterdir(), key=lambda p: p.name):
            if not child.is_dir() or child.is_symlink():
                continue
            skill_md = child / "SKILL.md"
            if not skill_md.is_file() or skill_md.is_symlink():
                continue
            parsed = _parse_skill_file(skill_md)
            meta = parsed["meta"]
            items.append({
                "name": str(meta.get("name") or child.name),
                "description": str(meta.get("description") or ""),
                "disableModelInvocation": str(
                    meta.get("disable-model-invocation", "false")
                ).lower() == "true",
                "instructions": parsed["body"][:MAX_TEXT],
                "source": "user",
            })
    return items


def _list_mcp(agent_dir: Path) -> List[Dict[str, Any]]:
    data = _read_json(agent_dir / "mcp.json")
    servers = data.get("mcpServers")
    if not isinstance(servers, dict):
        return []
    items: List[Dict[str, Any]] = []
    for name in sorted(servers.keys()):
        cfg = servers.get(name)
        if not isinstance(cfg, dict):
            continue
        transport = "http" if cfg.get("url") else "stdio"
        if cfg.get("type") in MCP_TYPES:
            transport = str(cfg["type"])
        items.append({
            "name": name,
            "transport": transport,
            "command": str(cfg.get("command") or ""),
            "args": [str(a) for a in (cfg.get("args") or []) if isinstance(a, (str, int))],
            "env": _mask_map(cfg.get("env"), sensitive_names=True),
            "url": str(cfg.get("url") or ""),
            "headers": _mask_map(cfg.get("headers"), sensitive_names=False),
            "description": str(cfg.get("description") or ""),
            "enabled": cfg.get("enabled", True) is not False,
            "exposure": str(cfg.get("exposure") or "codemode"),
            "timeout": cfg.get("timeout"),
        })
    return items


def _list_plugins(agent_dir: Path) -> Dict[str, Any]:
    settings = _read_json(agent_dir / "settings.json")
    packages = settings.get("packages") or []
    extensions = settings.get("extensions") or []
    if not isinstance(packages, list):
        packages = []
    if not isinstance(extensions, list):
        extensions = []

    ext_strings = [str(item) for item in extensions if isinstance(item, str)]
    builtins = [
        {"name": name, "enabled": f"-{name}" not in ext_strings}
        for name in BUILTIN_EXTENSIONS
    ]

    discovered: List[Dict[str, Any]] = []
    ext_dir = agent_dir / "extensions"
    if ext_dir.is_dir() and not ext_dir.is_symlink():
        for child in sorted(ext_dir.iterdir(), key=lambda p: p.name):
            if child.is_dir() and not child.is_symlink():
                discovered.append({"name": child.name, "path": str(child)})
            elif child.is_file() and child.suffix in (".ts", ".js", ".mjs"):
                discovered.append({"name": child.name, "path": str(child)})
    return {
        "packages": packages,
        "extensions": ext_strings,
        "builtins": builtins,
        "discovered": discovered,
    }


def get_resources(agent_dir: Path) -> Dict[str, Any]:
    """Return a browser-safe view of skills, MCP servers and plugins."""
    return {
        "agentDir": str(agent_dir),
        "skills": _list_skills(agent_dir),
        "mcp": _list_mcp(agent_dir),
        "plugins": _list_plugins(agent_dir),
    }


def save_skill(agent_dir: Path, payload: Dict[str, Any]) -> Dict[str, Any]:
    """Create or update a user-level skill in <agent-dir>/skills/<name>/SKILL.md."""
    name = str(payload.get("name", "")).strip()
    if not SKILL_NAME_RE.match(name) or len(name) > 64:
        raise ConfigError("Skill name must be lowercase letters, digits and hyphens (<=64)")

    description = str(payload.get("description", "")).strip()
    if not description or len(description) > 1024:
        raise ConfigError("Skill description is required (<=1024 chars)")
    instructions = str(payload.get("instructions", ""))
    if len(instructions) > MAX_TEXT:
        raise ConfigError("Skill instructions are too long")
    disable_invocation = bool(payload.get("disableModelInvocation", False))

    skills_dir = agent_dir / "skills"
    skills_dir.mkdir(parents=True, exist_ok=True)
    target = _safe_child(skills_dir, name)
    if target.is_symlink():
        raise ConfigError("Refusing to write through a symlink")
    target.mkdir(parents=True, exist_ok=True)
    try:
        os.chmod(target, stat.S_IRWXU)
    except OSError:
        pass

    lines = [
        "---",
        f"name: {_yaml_quote(name)}",
        f"description: {_yaml_quote(description)}",
    ]
    if disable_invocation:
        lines.append("disable-model-invocation: true")
    lines.extend(["---", "", instructions.rstrip("\n"), ""])
    content = "\n".join(lines)
    skill_md = target / "SKILL.md"
    if skill_md.is_symlink():
        raise ConfigError("Refusing to write through a symlink")
    tmp = target / "SKILL.md.tmp"
    tmp.write_text(content, encoding="utf-8")
    try:
        os.chmod(tmp, stat.S_IRUSR | stat.S_IWUSR)
    except OSError:
        pass
    os.replace(tmp, skill_md)
    return get_resources(agent_dir)


def delete_skill(agent_dir: Path, name: str) -> Dict[str, Any]:
    """Delete one managed user skill directory."""
    if not SKILL_NAME_RE.match(name) or len(name) > 64:
        raise ConfigError("Invalid skill name")
    skills_dir = agent_dir / "skills"
    target = _safe_child(skills_dir, name)
    if target.is_symlink():
        raise ConfigError("Refusing to delete a symlink")
    if target.is_dir():
        shutil.rmtree(target)
    return get_resources(agent_dir)


def _validate_string_map(raw: Any, label: str, max_len: int = 2048) -> Dict[str, str]:
    if raw is None or raw == "":
        return {}
    if not isinstance(raw, dict):
        raise ConfigError(f"{label} must be an object")
    result: Dict[str, str] = {}
    for name, value in raw.items():
        if not isinstance(name, str) or len(name) > 128 or "\x00" in name:
            raise ConfigError(f"Invalid {label} key")
        if not isinstance(value, str) or len(value) > max_len or "\x00" in value:
            raise ConfigError(f"Invalid {label} value")
        result[name] = value
    return result


def save_mcp_server(agent_dir: Path, payload: Dict[str, Any]) -> Dict[str, Any]:
    """Create or update one entry in <agent-dir>/mcp.json mcpServers."""
    name = str(payload.get("name", "")).strip()
    if not MCP_NAME_RE.match(name) or len(name) > 64:
        raise ConfigError("MCP server name may contain only letters, digits, _ and -")

    mcp_path = agent_dir / "mcp.json"
    data = _read_json(mcp_path)
    servers = data.get("mcpServers")
    if not isinstance(servers, dict):
        servers = {}
    existing = servers.get(name)
    if not isinstance(existing, dict):
        existing = {}

    command = str(payload.get("command") or existing.get("command") or "").strip()
    url = str(payload.get("url") or existing.get("url") or "").strip()
    transport = str(payload.get("transport") or "").strip()
    if not transport:
        transport = "http" if url else "stdio"
    if transport not in MCP_TYPES:
        raise ConfigError(f"Unsupported MCP transport: {transport}")

    entry: Dict[str, Any] = {"type": transport}
    if transport == "stdio":
        if not command or not COMMAND_RE.match(command) or len(command) > 512:
            raise ConfigError("MCP stdio command is missing or invalid")
        args = payload.get("args")
        if args is None:
            args = existing.get("args") or []
        if isinstance(args, str):
            args = [part for part in args.split() if part]
        if not isinstance(args, list) or len(args) > 128:
            raise ConfigError("MCP args must be a list (<=128)")
        clean_args: List[str] = []
        for arg in args:
            text = str(arg)
            if len(text) > 512 or "\x00" in text:
                raise ConfigError("Invalid MCP argument")
            clean_args.append(text)
        env = _validate_string_map(payload.get("env"), "env")
        entry["command"] = command
        entry["args"] = clean_args
        merged_env = _merge_masked(env, existing.get("env") if isinstance(existing.get("env"), dict) else {})
        if merged_env:
            entry["env"] = merged_env
        entry.pop("url", None)
    else:
        if not (url.startswith("http://") or url.startswith("https://")) or len(url) > 512:
            raise ConfigError("MCP HTTP url must start with http:// or https://")
        headers = _validate_string_map(payload.get("headers"), "headers")
        for hname in headers:
            if not HEADER_NAME_RE.match(hname):
                raise ConfigError(f"Invalid MCP header name: {hname[:64]}")
        entry["url"] = url
        merged_headers = _merge_masked(
            headers, existing.get("headers") if isinstance(existing.get("headers"), dict) else {}
        )
        if merged_headers:
            entry["headers"] = merged_headers
        entry.pop("command", None)
        entry.pop("args", None)
        entry.pop("env", None)

    description = str(payload.get("description") or "").strip()
    if len(description) > 1024:
        raise ConfigError("MCP description is too long")
    if description:
        entry["description"] = description
    elif isinstance(existing.get("description"), str):
        entry["description"] = existing["description"]

    exposure = str(payload.get("exposure") or existing.get("exposure") or "codemode")
    if exposure not in EXPOSURES:
        raise ConfigError(f"Unsupported MCP exposure: {exposure}")
    entry["exposure"] = exposure
    entry["enabled"] = bool(payload.get("enabled", existing.get("enabled", True)))

    if payload.get("timeout") not in (None, ""):
        try:
            timeout = float(payload["timeout"])
        except (TypeError, ValueError) as exc:
            raise ConfigError("MCP timeout must be a number") from exc
        if not 1 <= timeout <= 3600:
            raise ConfigError("MCP timeout must be between 1 and 3600 seconds")
        entry["timeout"] = int(timeout) if timeout.is_integer() else timeout
    elif isinstance(existing.get("timeout"), (int, float)):
        entry["timeout"] = existing["timeout"]

    servers[name] = entry
    data["$schema"] = "https://pi.dev/schemas/mcp.schema.json"
    data["mcpServers"] = servers
    _write_json_private(mcp_path, data)
    return get_resources(agent_dir)


def delete_mcp_server(agent_dir: Path, name: str) -> Dict[str, Any]:
    """Remove one MCP server from <agent-dir>/mcp.json."""
    if not MCP_NAME_RE.match(name) or len(name) > 64:
        raise ConfigError("Invalid MCP server name")
    mcp_path = agent_dir / "mcp.json"
    data = _read_json(mcp_path)
    servers = data.get("mcpServers")
    if isinstance(servers, dict) and name in servers:
        del servers[name]
        data["mcpServers"] = servers
        _write_json_private(mcp_path, data)
    return get_resources(agent_dir)


def _load_settings(agent_dir: Path) -> Dict[str, Any]:
    return _read_json(agent_dir / "settings.json")


def _validate_package_source(source: str) -> str:
    value = source.strip()
    if not value or len(value) > 512 or any(ord(ch) < 32 for ch in value):
        raise ConfigError("Invalid package source")
    if not value.startswith(("npm:", "git:", "https://", "http://", "./", "../", "/", "~")):
        raise ConfigError("Package source must start with npm:, git:, http(s):// or a path")
    return value


def _validate_extension_source(source: str, agent_dir: Path) -> str:
    value = source.strip()
    if not value or len(value) > 512 or "\x00" in value:
        raise ConfigError("Invalid extension source")
    if value.startswith(("+builtin:", "-builtin:")):
        name = value[1:]
        if name not in BUILTIN_EXTENSIONS:
            raise ConfigError(f"Unknown built-in extension: {name}")
        return value
    if ".." in Path(value).parts:
        raise ConfigError("Extension path must stay inside the agent directory")
    if value.startswith(("/", "~")):
        resolved = Path(value).expanduser().resolve()
        if not resolved.is_relative_to(agent_dir.resolve()):
            raise ConfigError("Extension path must stay inside the agent directory")
        return str(resolved)
    return value


def save_plugin(agent_dir: Path, payload: Dict[str, Any]) -> Dict[str, Any]:
    """Add/update a Pi package, extension path, or built-in extension toggle."""
    kind = str(payload.get("kind", "")).strip()
    settings_path = agent_dir / "settings.json"
    settings = _load_settings(agent_dir)

    if kind == "builtin":
        name = str(payload.get("name", "")).strip()
        if name not in BUILTIN_EXTENSIONS:
            raise ConfigError("Unknown built-in extension")
        enabled = bool(payload.get("enabled", True))
        extensions = [str(x) for x in (settings.get("extensions") or []) if isinstance(x, str)]
        extensions = [x for x in extensions if x not in (f"-{name}", f"+{name}")]
        if not enabled:
            extensions.append(f"-{name}")
        settings["extensions"] = extensions
    elif kind == "package":
        source = _validate_package_source(str(payload.get("source", "")))
        packages = settings.get("packages")
        if not isinstance(packages, list):
            packages = []
        cleaned = [p for p in packages if p != source]
        cleaned.append(source)
        settings["packages"] = cleaned
    elif kind == "extension":
        source = _validate_extension_source(str(payload.get("source", "")), agent_dir)
        extensions = [str(x) for x in (settings.get("extensions") or []) if isinstance(x, str)]
        cleaned = [x for x in extensions if x != source]
        cleaned.append(source)
        settings["extensions"] = cleaned
    else:
        raise ConfigError("Plugin kind must be package, extension or builtin")

    _write_json_private(settings_path, settings)
    return get_resources(agent_dir)


def delete_plugin(agent_dir: Path, payload: Dict[str, Any]) -> Dict[str, Any]:
    """Remove a package or extension declaration from settings.json."""
    kind = str(payload.get("kind", "")).strip()
    source = str(payload.get("source", "")).strip()
    settings_path = agent_dir / "settings.json"
    settings = _load_settings(agent_dir)
    if kind == "package":
        items = settings.get("packages")
        if isinstance(items, list):
            settings["packages"] = [p for p in items if p != source]
    elif kind == "extension":
        items = settings.get("extensions")
        if isinstance(items, list):
            settings["extensions"] = [x for x in items if x != source]
    else:
        raise ConfigError("Plugin kind must be package or extension")
    _write_json_private(settings_path, settings)
    return get_resources(agent_dir)
