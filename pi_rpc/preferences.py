"""Pi-native rules, compaction settings and npm package management."""
import asyncio
import json
import os
import re
import tempfile
from pathlib import Path
from urllib.parse import urlencode

from urllib.request import urlopen

from .config import ConfigError, _read_json, resolve_agent_dir

PACKAGE = re.compile(r"(?:@[a-z0-9][a-z0-9_.-]*/)?[a-z0-9][a-z0-9_.-]{0,213}")
VERSION = re.compile(r"\d+\.\d+\.\d+(?:-[a-zA-Z0-9.-]+)?(?:\+[a-zA-Z0-9.-]+)?")


def directory(bridge, scope):
    if scope == "global":
        root = resolve_agent_dir(bridge)
    elif scope == "project":
        root = Path(bridge.cwd).resolve() / ".pi"
    else:
        raise ConfigError("无效的配置范围")
    if any(path.is_symlink() for path in (root, root / "settings.json", root / "APPEND_SYSTEM.md")):
        raise ConfigError("不支持通过符号链接编辑 Pi 配置")
    return root


def atomic_write(path, text):
    path.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.NamedTemporaryFile(mode="w", dir=path.parent, encoding="utf8", delete=False) as temp:
        temp.write(text)
    os.replace(temp.name, path)


def preferences(root):
    settings = _read_json(root / "settings.json")
    rules = root / "APPEND_SYSTEM.md"
    packages = settings.get("packages", [])
    return {"path": str(root), "rules": rules.read_text("utf8") if rules.exists() else "",
            "packages": [p if isinstance(p, str) else p.get("source", "") for p in packages
                         if isinstance(p, (str, dict))]}


def save_rules(root, payload):
    text = payload.get("rules")
    if not isinstance(text, str) or len(text.encode()) > 131072:
        raise ConfigError("规则必须为 128 KB 以内的文本")
    if preferences(root)["rules"] != payload.get("original"):
        raise ConfigError("规则已在其他位置更改，请重新加载")
    atomic_write(root / "APPEND_SYSTEM.md", text)


def save_compaction(root, state, enabled):
    model = state.get("model") or {}
    window = model.get("contextWindow")
    if not isinstance(enabled, bool) or not window or not model.get("provider") or not model.get("id"):
        raise ConfigError("请先选择有效模型")
    path = root / "settings.json"
    settings = _read_json(path)
    compaction = settings.setdefault("compaction", {})
    compaction["enabled"] = enabled
    if enabled:
        key = f"{model['provider']}/{model['id']}"
        override = compaction.setdefault("modelOverrides", {}).setdefault(key, {})
        override.update(reserveTokens=window // 4, keepRecentTokens=window // 4)
    atomic_write(path, json.dumps(settings, ensure_ascii=False, indent=2) + "\n")


async def search(query):
    params = urlencode({"text": ("pi-package " + query[:100]).strip(), "size": 80})
    def fetch():
        with urlopen("https://registry.npmjs.org/-/v1/search?" + params, timeout=15) as response:
            return json.load(response)["objects"]

    results = []
    for obj in await asyncio.get_running_loop().run_in_executor(None, fetch):
        pkg = obj["package"]
        if "pi-package" not in (pkg.get("keywords") or []):
            continue
        if not PACKAGE.fullmatch(pkg["name"]) or not VERSION.fullmatch(pkg["version"]):
            continue
        results.append({"name": pkg["name"], "version": pkg["version"],
                        "description": (pkg.get("description") or "")[:350],
                        "author": (pkg.get("publisher") or {}).get("username", "")})
    return results


async def change_package(bridge, scope, action, source):
    if not isinstance(source, str) or not source.startswith("npm:"):
        raise ConfigError("仅支持 npm 包")
    name, _, version = source[4:].rpartition("@")
    if not PACKAGE.fullmatch(name) or not VERSION.fullmatch(version):
        raise ConfigError("请选择带明确版本的 npm 包")
    if action not in ("install", "remove"):
        raise ConfigError("无效操作")
    directory(bridge, scope)
    env = dict(os.environ, PI_CODING_AGENT_DIR=str(resolve_agent_dir(bridge)))
    args = [bridge.command[0], action, source]
    if scope == "project":
        args.append("--local")
    proc = await asyncio.create_subprocess_exec(
        *args, cwd=bridge.cwd, env=env, stdin=asyncio.subprocess.DEVNULL,
        stdout=asyncio.subprocess.DEVNULL, stderr=asyncio.subprocess.DEVNULL)
    try:
        await asyncio.wait_for(proc.wait(), 120)
    except asyncio.TimeoutError:
        proc.kill()
        await proc.wait()
        raise ConfigError("操作超时，请检查 npm 网络连接")
    if proc.returncode:
        raise ConfigError("Pi 包操作失败，请检查 npm 连接与安装权限")
