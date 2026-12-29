"""Manage pi model credentials and compatible endpoints from JupyterLab.

Files written inside the agent directory:
- auth.json:     {"<provider>": {"type": "api_key", "key": "..."}}
- models.json:   {"$schema": ..., "providers": {"<provider>": {...}}}
- settings.json: {"defaultProvider": ..., "defaultModel": ...}

Secrets are never echoed back to the browser: GET /pi-rpc/config returns only
masked hints, and saving an empty key preserves the existing credential.
"""

import json
import os
import re
import stat
import time
import urllib.error
import urllib.request
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

PROVIDER_ID_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]{0,63}$")
MODEL_ID_RE = re.compile(r"^[A-Za-z0-9._:/-]{1,128}$")
HEADER_NAME_RE = re.compile(r"^[A-Za-z0-9-]{1,64}$")
ENV_REF_RE = re.compile(r"^\$\{?[A-Za-z_][A-Za-z0-9_]*\}?$")

ALLOWED_APIS = frozenset({
    "openai-completions",
    "openai-responses",
    "anthropic-messages",
    "azure-openai-responses",
    "google-generative-ai",
    "bedrock-converse-stream",
})


class ConfigError(ValueError):
    """Invalid or disallowed configuration request."""


def resolve_agent_dir(bridge: Any) -> Path:
    """Resolve and create the pi agent directory for this notebook session."""
    raw = bridge.agent_dir or os.environ.get("PI_CODING_AGENT_DIR") or ""
    if raw:
        path = Path(raw).expanduser().resolve()
    else:
        path = (Path.home() / ".pi" / "agent").resolve()
    path.mkdir(parents=True, exist_ok=True)
    try:
        os.chmod(path, stat.S_IRWXU)
    except OSError:
        pass
    return path


def _read_json(path: Path) -> Dict[str, Any]:
    if not path.is_file():
        return {}
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (json.JSONDecodeError, UnicodeDecodeError) as exc:
        raise ConfigError(f"Invalid JSON in {path.name}: {exc}") from exc
    if not isinstance(data, dict):
        raise ConfigError(f"{path.name} must contain a JSON object")
    return data


def _write_json_private(path: Path, data: Dict[str, Any]) -> None:
    """Atomically write a JSON file with 0600 permissions."""
    tmp = path.with_name(path.name + ".tmp")
    tmp.write_text(json.dumps(data, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    try:
        os.chmod(tmp, stat.S_IRUSR | stat.S_IWUSR)
    except OSError:
        pass
    os.replace(tmp, path)


def _mask_secret(value: str) -> str:
    if not isinstance(value, str) or not value:
        return ""
    if ENV_REF_RE.match(value):
        return value
    if value.startswith("!"):
        return "!command"
    if len(value) <= 4:
        return "****"
    return "****" + value[-4:]


def _provider_summary(
    provider_id: str,
    provider_cfg: Dict[str, Any],
    auth_cfg: Dict[str, Any],
) -> Dict[str, Any]:
    cred = auth_cfg.get(provider_id)
    key = ""
    if isinstance(cred, dict) and cred.get("type") == "api_key" and isinstance(cred.get("key"), str):
        key = cred["key"]
    if not key and isinstance(provider_cfg.get("apiKey"), str):
        key = provider_cfg["apiKey"]

    models = []
    for entry in provider_cfg.get("models", []) or []:
        if isinstance(entry, str):
            models.append(entry)
        elif isinstance(entry, dict) and isinstance(entry.get("id"), str):
            models.append(entry["id"])

    return {
        "id": provider_id,
        "baseUrl": provider_cfg.get("baseUrl", ""),
        "api": provider_cfg.get("api", ""),
        "apiKeyHint": _mask_secret(key),
        "hasKey": bool(key),
        "models": models,
        "reasoning": {
            item["id"]: item["reasoning"]
            for item in provider_cfg.get("models") or []
            if isinstance(item, dict) and item.get("id") and isinstance(item.get("reasoning"), bool)
        },
        "authType": cred.get("type") if isinstance(cred, dict) else "",
    }


def get_config(agent_dir: Path) -> Dict[str, Any]:
    """Return non-sensitive view of configured providers and defaults."""
    models_data = _read_json(agent_dir / "models.json")
    auth_data = _read_json(agent_dir / "auth.json")
    settings_data = _read_json(agent_dir / "settings.json")

    providers = models_data.get("providers", {})
    auth_providers = auth_data if isinstance(auth_data, dict) else {}
    ids = sorted(set(providers.keys()) | set(auth_providers.keys()))

    return {
        "agentDir": str(agent_dir),
        "providers": [
            _provider_summary(pid, providers.get(pid, {}) or {}, auth_providers)
            for pid in ids
            if PROVIDER_ID_RE.match(pid)
        ],
        "defaults": {
            "defaultProvider": settings_data.get("defaultProvider", ""),
            "defaultModel": settings_data.get("defaultModel", ""),
        },
    }


def _validate_url(url: str) -> str:
    value = url.strip().rstrip("/")
    if not value:
        return ""
    if not (value.startswith("http://") or value.startswith("https://")):
        raise ConfigError("baseUrl must start with http:// or https://")
    if len(value) > 512:
        raise ConfigError("baseUrl is too long")
    return value


def _validate_models(raw: Any) -> List[Dict[str, Any]]:
    if raw is None or raw == "":
        return []
    if isinstance(raw, str):
        ids = [part.strip() for part in re.split(r"[,;\s]+", raw) if part.strip()]
    elif isinstance(raw, list):
        ids = []
        for item in raw:
            if isinstance(item, str):
                ids.append(item.strip())
            elif isinstance(item, dict) and isinstance(item.get("id"), str):
                ids.append(item["id"].strip())
    else:
        raise ConfigError("models must be a string or a list")

    result: List[Dict[str, Any]] = []
    for model_id in ids:
        if not MODEL_ID_RE.match(model_id):
            raise ConfigError(f"Invalid model id: {model_id[:64]}")
        result.append({"id": model_id})
    return result


def detect_ollama(payload):
    """Probe only the local Ollama endpoint, without forwarding credentials or following redirects."""
    import http.client

    if str(payload.get("baseUrl", "")).rstrip("/") not in (
        "http://127.0.0.1:11434/v1", "http://localhost:11434/v1"
    ):
        return {}
    detected = {}
    for model in _validate_models(payload.get("models"))[:16]:
        name = model["id"]
        conn = http.client.HTTPConnection("127.0.0.1", 11434, timeout=0.7)
        try:
            conn.request("POST", "/api/show", json.dumps({"model": name}), {"Content-Type": "application/json"})
            response = conn.getresponse()
            if response.status == 200:
                info = json.loads(response.read(2**20))
                if isinstance(info, dict) and "thinking" in (info.get("capabilities") or []):
                    detected[name] = True
        except (OSError, ValueError, TypeError, http.client.HTTPException):
            break
        finally:
            conn.close()
    return detected


def save_provider(agent_dir: Path, payload: Dict[str, Any], detected=None) -> Dict[str, Any]:
    """Save one provider's key and/or compatible endpoint configuration."""
    provider_id = str(payload.get("providerId", "")).strip()
    if not PROVIDER_ID_RE.match(provider_id):
        raise ConfigError("providerId must match [A-Za-z0-9][A-Za-z0-9._-]*")

    base_url = _validate_url(str(payload.get("baseUrl", "")))
    api = str(payload.get("api", "")).strip()
    if api and api not in ALLOWED_APIS:
        raise ConfigError(f"Unsupported api type: {api}")
    models = _validate_models(payload.get("models"))

    is_custom = bool(payload.get("custom", False))
    if is_custom and (not base_url or not api):
        raise ConfigError("Custom provider requires both baseUrl and api")

    headers_raw = payload.get("headers") or {}
    headers: Dict[str, str] = {}
    if isinstance(headers_raw, dict):
        for name, value in headers_raw.items():
            if not isinstance(name, str) or not HEADER_NAME_RE.match(name):
                raise ConfigError(f"Invalid header name: {str(name)[:64]}")
            if not isinstance(value, str) or len(value) > 1024:
                raise ConfigError(f"Invalid header value for {name}")
            headers[name] = value
    elif headers_raw:
        raise ConfigError("headers must be an object")

    models_path = agent_dir / "models.json"
    auth_path = agent_dir / "auth.json"
    settings_path = agent_dir / "settings.json"
    models_data = _read_json(models_path)
    auth_data = _read_json(auth_path)
    settings_data = _read_json(settings_path)

    providers = models_data.get("providers")
    if not isinstance(providers, dict):
        providers = {}
    existing = providers.get(provider_id)
    if not isinstance(existing, dict):
        existing = {}

    updated = dict(existing)
    if base_url:
        updated["baseUrl"] = base_url
    if api:
        updated["api"] = api
    if models:
        choices = payload.get("reasoning", {})
        if not isinstance(choices, dict) or any(type(v) is not bool for v in choices.values()):
            raise ConfigError("reasoning must map model IDs to booleans")
        merged = list(updated.get("models") or [])
        indexes = {(m.get("id") if isinstance(m, dict) else m): i for i, m in enumerate(merged)}
        for entry in models:
            name = entry["id"]
            if name not in indexes:
                indexes[name] = len(merged)
                merged.append(entry)
            index = indexes[name]
            old = merged[index]
            model = dict(old) if isinstance(old, dict) else entry
            if name in choices:
                model["reasoning"] = choices[name]
            elif (detected or {}).get(name):
                model.setdefault("reasoning", True)
            if "reasoning" in model:
                merged[index] = model
        updated["models"] = merged
    if headers:
        updated["headers"] = headers

    # Remove a previously stored plaintext apiKey from models.json when moving
    # to auth.json; auth.json takes precedence in pi's credential resolution.
    if updated:
        if str(payload.get("apiKey") or "").strip():
            updated.pop("apiKey", None)
        providers[provider_id] = updated
        models_data["$schema"] = "https://pi.dev/schemas/models.schema.json"
        models_data["providers"] = providers
        _write_json_private(models_path, models_data)

    api_key = payload.get("apiKey")
    if api_key is not None and str(api_key).strip():
        key = str(api_key).strip()
        if len(key) > 4096:
            raise ConfigError("apiKey is too long")
        if ENV_REF_RE.match(key) or key.startswith("!"):
            # Environment interpolation / credential command stays in models.json
            updated["apiKey"] = key
            providers[provider_id] = updated
            models_data["providers"] = providers
            _write_json_private(models_path, models_data)
        else:
            auth_data[provider_id] = {"type": "api_key", "key": key}
            _write_json_private(auth_path, auth_data)

    if payload.get("setDefault"):
        if models:
            settings_data["defaultProvider"] = provider_id
            settings_data["defaultModel"] = models[0]["id"]
        elif isinstance(existing.get("models"), list) and existing["models"]:
            first = existing["models"][0]
            settings_data["defaultProvider"] = provider_id
            settings_data["defaultModel"] = first.get("id") if isinstance(first, dict) else first
        else:
            settings_data["defaultProvider"] = provider_id
            settings_data.pop("defaultModel", None)
        _write_json_private(settings_path, settings_data)

    return get_config(agent_dir)


def delete_provider(agent_dir: Path, provider_id: str) -> Dict[str, Any]:
    """Remove a provider's endpoint and stored credential."""
    if not PROVIDER_ID_RE.match(provider_id):
        raise ConfigError("Invalid providerId")

    models_path = agent_dir / "models.json"
    auth_path = agent_dir / "auth.json"
    settings_path = agent_dir / "settings.json"

    models_data = _read_json(models_path)
    providers = models_data.get("providers")
    if isinstance(providers, dict) and provider_id in providers:
        del providers[provider_id]
        _write_json_private(models_path, models_data)

    auth_data = _read_json(auth_path)
    if provider_id in auth_data:
        del auth_data[provider_id]
        _write_json_private(auth_path, auth_data)

    settings_data = _read_json(settings_path)
    if settings_data.get("defaultProvider") == provider_id:
        settings_data.pop("defaultProvider", None)
        settings_data.pop("defaultModel", None)
        _write_json_private(settings_path, settings_data)

    return get_config(agent_dir)


def _collect_secrets(agent_dir: Path, payload: Dict[str, Any]) -> List[str]:
    """Collect all credential literals that must never appear in HTTP errors."""
    secrets: List[str] = []
    for key in ("apiKey",):
        value = payload.get(key)
        if isinstance(value, str) and len(value) >= 4 and not ENV_REF_RE.match(value) and not value.startswith("!"):
            secrets.append(value)
    for filename in ("auth.json", "models.json"):
        try:
            data = _read_json(agent_dir / filename)
        except ConfigError:
            continue
        if filename == "auth.json":
            for cred in data.values():
                if isinstance(cred, dict):
                    for field in ("key", "access", "refresh"):
                        value = cred.get(field)
                        if isinstance(value, str) and len(value) >= 4:
                            secrets.append(value)
        else:
            for provider in (data.get("providers") or {}).values():
                if not isinstance(provider, dict):
                    continue
                value = provider.get("apiKey")
                if isinstance(value, str) and len(value) >= 4 and not ENV_REF_RE.match(value) and not value.startswith("!"):
                    secrets.append(value)
                headers = provider.get("headers")
                if isinstance(headers, dict):
                    for value in headers.values():
                        if isinstance(value, str) and len(value) >= 4:
                            secrets.append(value)
    return secrets


def _scrub(text: str, secrets: List[str]) -> str:
    for secret in sorted(set(secrets), key=len, reverse=True):
        text = text.replace(secret, "****")
    return text[:400]


def test_provider(agent_dir: Path, payload: Dict[str, Any]) -> Dict[str, Any]:
    """Make a minimal real request to verify endpoint reachability and auth."""
    provider_id = str(payload.get("providerId", "")).strip()
    if not PROVIDER_ID_RE.match(provider_id):
        raise ConfigError("Invalid providerId")

    models_data = _read_json(agent_dir / "models.json")
    auth_data = _read_json(agent_dir / "auth.json")
    saved = (models_data.get("providers") or {}).get(provider_id) or {}
    if not isinstance(saved, dict):
        saved = {}

    base_url = _validate_url(str(payload.get("baseUrl") or saved.get("baseUrl") or ""))
    if not base_url:
        return {
            "ok": False,
            "status": 0,
            "latencyMs": 0,
            "message": "该 provider 未配置 baseUrl；保存后可通过模型列表验证内置认证。"
        }
    api = str(payload.get("api") or saved.get("api") or "openai-completions").strip()
    if api not in ALLOWED_APIS:
        raise ConfigError(f"Unsupported api type: {api}")

    models = _validate_models(payload.get("models")) or list(saved.get("models") or [])
    model_id = models[0]["id"] if models and isinstance(models[0], dict) else (
        models[0] if models else "test"
    )

    key = str(payload.get("apiKey") or "").strip()
    if not key:
        cred = auth_data.get(provider_id)
        if isinstance(cred, dict) and cred.get("type") == "api_key":
            key = str(cred.get("key") or "")
        elif isinstance(saved.get("apiKey"), str):
            key = saved["apiKey"]
    if ENV_REF_RE.match(key):
        env_name = key.strip("${}")
        key = os.environ.get(env_name, "")
    elif key.startswith("!"):
        return {
            "ok": False,
            "status": 0,
            "latencyMs": 0,
            "message": "使用外部凭据命令，无法在此直接测试，请保存后通过模型列表验证。"
        }

    headers = {"Content-Type": "application/json"}
    if api == "anthropic-messages":
        url = base_url + ("" if base_url.endswith("/v1") else "/v1") + "/messages"
        body = {
            "model": model_id,
            "max_tokens": 1,
            "messages": [{"role": "user", "content": "ping"}]
        }
        if key:
            headers["x-api-key"] = key
        headers["anthropic-version"] = "2023-06-01"
    elif api == "openai-responses":
        url = base_url + "/responses"
        body = {"model": model_id, "input": "ping", "max_output_tokens": 1}
        if key:
            headers["Authorization"] = "Bearer " + key
    elif api == "openai-completions":
        url = base_url + "/chat/completions"
        body = {
            "model": model_id,
            "messages": [{"role": "user", "content": "ping"}],
            "max_tokens": 1,
            "stream": False
        }
        if key:
            headers["Authorization"] = "Bearer " + key
    else:
        return {
            "ok": False,
            "status": 0,
            "latencyMs": 0,
            "message": f"暂不支持直接测试 {api}，请保存后通过模型列表验证。"
        }

    saved_headers = saved.get("headers")
    if isinstance(saved_headers, dict):
        for name, value in saved_headers.items():
            if isinstance(name, str) and isinstance(value, str) and HEADER_NAME_RE.match(name):
                headers[name] = value

    secrets = _collect_secrets(agent_dir, payload)
    started = time.monotonic()
    try:
        req = urllib.request.Request(
            url,
            data=json.dumps(body).encode("utf-8"),
            headers=headers,
            method="POST"
        )
        with urllib.request.urlopen(req, timeout=12) as resp:
            latency = int((time.monotonic() - started) * 1000)
            resp.read(512)
            return {
                "ok": 200 <= resp.status < 300,
                "status": resp.status,
                "latencyMs": latency,
                "message": f"连接成功（HTTP {resp.status}，{latency} ms）"
            }
    except urllib.error.HTTPError as exc:
        latency = int((time.monotonic() - started) * 1000)
        detail = _scrub(exc.read(400).decode("utf-8", errors="replace"), secrets)
        return {
            "ok": False,
            "status": exc.code,
            "latencyMs": latency,
            "message": f"HTTP {exc.code}: {detail or exc.reason}"
        }
    except Exception as exc:  # noqa: BLE001 - surface network failures to the UI
        latency = int((time.monotonic() - started) * 1000)
        return {
            "ok": False,
            "status": 0,
            "latencyMs": latency,
            "message": _scrub(str(exc), secrets)
        }
