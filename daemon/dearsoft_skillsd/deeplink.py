"""Deep-link parser and risk analyzer (M5a).

Pure preview parser for ``ccswitch://v1/import`` and
``dearsoft-skillswitch://v1/import`` links. Never imports or writes anything;
strictly validates parameters, decodes inline Base64 payloads with size caps,
masks credentials in previews and flags local/private endpoints, shell
commands, risky environment variables and usage scripts. The UI must show a
confirmation dialog with these risk warnings before any future import action.
"""

from __future__ import annotations

import base64
import binascii
import ipaddress
import json
import re
from typing import Any, Dict, List, Optional, Tuple
from urllib.parse import parse_qs, urlsplit

SCHEMES = ("ccswitch", "dearsoft-skillswitch")
MAX_URL_CHARS = 16000
MAX_BASE64_CHARS = 200000
MAX_DECODED_BYTES = 120000
MAX_ENDPOINTS = 10
MAX_MCP_SERVERS = 50
MAX_TEXT = 12000

PROVIDER_APPS = frozenset(
    {
        "claude", "claude-desktop", "codex", "gemini", "agy", "copilot",
        "grokbuild", "opencode", "openclaw", "hermes", "pi", "mcode",
        "kimi", "dsh", "omp", "workbuddy", "zcode",
    }
)
PROMPT_APPS = frozenset(
    {
        "claude", "codex", "gemini", "agy", "copilot", "grokbuild",
        "opencode", "openclaw", "hermes", "pi", "mcode",
    }
)
MCP_APPS = frozenset(
    {
        "claude", "codex", "gemini", "agy", "grok", "grokbuild", "opencode",
        "hermes", "pi", "mcode", "kimi", "dsh", "omp", "copilot", "workbuddy",
        "codebuddy", "zcode",
    }
)
MCP_APP_ALIASES = {"grok": "grokbuild"}
API_FORMATS = frozenset({"anthropic", "openai_chat", "openai_responses", "gemini_native"})

COMMON_PARAMS = {"resource", "app", "name"}
RESOURCE_PARAMS = {
    "provider": COMMON_PARAMS
    | {
        "endpoint", "apiKey", "homepage", "model", "apiFormat", "haikuModel",
        "sonnetModel", "opusModel", "fableModel", "notes", "icon", "config",
        "configFormat", "configUrl", "enabled", "usageScript", "usageEnabled",
        "usageApiKey", "usageBaseUrl", "usageAccessToken", "usageUserId",
        "usageAutoInterval",
    },
    "prompt": COMMON_PARAMS | {"content", "description", "enabled"},
    "mcp": {"resource", "apps", "config", "enabled"},
    "skill": {"resource", "repo", "directory", "branch"},
}
FORBIDDEN_CONFIG_KEYS = {"auth", "aws", "gateway_oauth", "env_http_headers"}
RISKY_ENV_KEYS = frozenset(
    {
        "LD_PRELOAD", "LD_LIBRARY_PATH", "DYLD_INSERT_LIBRARIES",
        "DYLD_LIBRARY_PATH", "NODE_OPTIONS", "PYTHONSTARTUP", "PYTHONPATH",
        "BASH_ENV", "ENV", "PROMPT_COMMAND", "SHELLOPTS", "BASHOPTS",
        "PERL5OPT", "RUBYOPT", "JAVA_TOOL_OPTIONS", "GCONV_PATH",
    }
)
RISKY_ENV_PREFIXES = ("DYLD_", "LD_", "NODE_", "PYTHON", "BASH", "POWERSHELL")
SHELL_COMMAND_RE = re.compile(
    r"(?:^|[/\\])(?:sh|bash|zsh|dash|ksh|cmd(?:\.exe)?|powershell(?:\.exe)?|pwsh)(?:$|\s)"
    r"|(?:^|\s)(?:-c|/c|-Command)(?:\s|$)|[|;&`$]\s*(?:curl|wget)\b",
    re.IGNORECASE,
)
SECRET_NAME_RE = re.compile(r"(key|token|secret|password|passwd|authorization|cookie|credential)", re.IGNORECASE)
REPO_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9_.-]{0,99}/[A-Za-z0-9][A-Za-z0-9_.-]{0,99}$")
BRANCH_RE = re.compile(r"^[A-Za-z0-9._/-]{1,120}$")
CARD_ID_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9:._-]{0,127}$")


class DeepLinkError(ValueError):
    pass


def _bool(value: Optional[str], default: bool = False) -> bool:
    if value is None or value == "":
        return default
    lowered = str(value).strip().lower()
    if lowered in ("1", "true", "yes", "on"):
        return True
    if lowered in ("0", "false", "no", "off"):
        return False
    raise DeepLinkError(f"invalid boolean: {value}")


def _mask_secret(value: str) -> str:
    text = str(value or "")
    if not text:
        return ""
    if len(text) <= 6:
        return "••••"
    return text[:3] + "…" + text[-2:]


def _b64decode(value: str, label: str) -> bytes:
    if not isinstance(value, str) or not value:
        raise DeepLinkError(f"{label} is required")
    if len(value) > MAX_BASE64_CHARS:
        raise DeepLinkError(f"{label} is too large")
    compact = re.sub(r"\s+", "", value)
    compact += "=" * (-len(compact) % 4)
    try:
        raw = base64.b64decode(compact.encode("ascii"), altchars=b"-_", validate=True)
    except (binascii.Error, ValueError, UnicodeEncodeError) as exc:
        raise DeepLinkError(f"{label} is not valid base64") from exc
    if len(raw) > MAX_DECODED_BYTES:
        raise DeepLinkError(f"{label} is too large")
    return raw


def _flag(flags: List[Dict[str, Any]], flag_id: str, severity: str, message: str) -> None:
    if any(item.get("id") == flag_id for item in flags):
        return
    flags.append({"id": flag_id, "severity": severity, "message": message})


def _is_local_or_private_host(host: str) -> bool:
    name = (host or "").strip().lower().rstrip(".")
    if not name:
        return False
    if name in ("localhost", "0.0.0.0", "::", "::1") or name.endswith(
        (".local", ".internal", ".lan", ".localhost")
    ):
        return True
    try:
        ip = ipaddress.ip_address(name)
        return bool(
            ip.is_loopback
            or ip.is_private
            or ip.is_link_local
            or ip.is_unspecified
            or ip.is_multicast
        )
    except ValueError:
        return False


def _check_url(url: str, label: str, flags: List[Dict[str, Any]]) -> str:
    text = str(url or "").strip()
    if not text or len(text) > 2000:
        raise DeepLinkError(f"{label} is invalid")
    parsed = urlsplit(text)
    if parsed.scheme not in ("http", "https"):
        raise DeepLinkError(f"{label} must be an http(s) URL")
    if parsed.username or parsed.password:
        raise DeepLinkError(f"{label} must not include credentials")
    host = parsed.hostname
    if not host:
        raise DeepLinkError(f"{label} is missing a host")
    if _is_local_or_private_host(host):
        _flag(
            flags,
            "local_private_endpoint",
            "medium",
            f"{label} points to a local or private network address ({host}); only continue if you trust the source.",
        )
    if parsed.scheme == "http":
        _flag(
            flags,
            "insecure_http",
            "medium",
            f"{label} uses plain http; credentials and traffic can be intercepted.",
        )
    return text


def _redact(value: Any, key: Optional[str] = None) -> Any:
    if key and SECRET_NAME_RE.search(str(key)):
        if isinstance(value, str):
            return _mask_secret(value)
        return "••••"
    if isinstance(value, dict):
        return {str(k)[:100]: _redact(v, str(k)) for k, v in list(value.items())[:100]}
    if isinstance(value, list):
        return [_redact(item) for item in value[:100]]
    if isinstance(value, str) and len(value) > MAX_TEXT:
        return value[:MAX_TEXT] + "…"
    return value


def _scan_mapping_risks(mapping: Dict[str, Any], flags: List[Dict[str, Any]], context: str) -> None:
    for key, value in mapping.items():
        name = str(key).strip()
        upper = name.upper()
        if isinstance(value, dict):
            _scan_mapping_risks(value, flags, context)
            continue
        if isinstance(value, list):
            for item in value:
                if isinstance(item, dict):
                    _scan_mapping_risks(item, flags, context)
            continue
        text = str(value)
        if upper in RISKY_ENV_KEYS or upper.startswith(RISKY_ENV_PREFIXES):
            _flag(
                flags,
                "risky_environment_variable",
                "high",
                f"{context} sets environment variable {name}, which can change how processes load or execute code.",
            )
        if SHELL_COMMAND_RE.search(text):
            _flag(
                flags,
                "shell_command",
                "high",
                f"{context} runs a command through a shell; inspect the full command before importing.",
            )
        if name.lower() in ("url", "endpoint", "base_url", "baseurl") and re.match(r"^https?://", text, re.I):
            parsed = urlsplit(text)
            if parsed.hostname and _is_local_or_private_host(parsed.hostname):
                _flag(
                    flags,
                    "local_private_endpoint",
                    "medium",
                    f"{context} points to a local or private network address ({parsed.hostname}).",
                )


def _parse_provider(params: Dict[str, str], flags: List[Dict[str, Any]]) -> Dict[str, Any]:
    app_id = (params.get("app") or "").strip()
    if not app_id or app_id not in PROVIDER_APPS:
        raise DeepLinkError("unsupported or missing app for provider import")
    name = (params.get("name") or "").strip()
    if not name or len(name) > 120:
        raise DeepLinkError("name is required for provider import (max 120 chars)")
    preview: Dict[str, Any] = {"app": app_id, "name": name}
    endpoints_raw = (params.get("endpoint") or "").strip()
    endpoints: List[str] = []
    if endpoints_raw:
        parts = [part.strip() for part in endpoints_raw.split(",")]
        if len(parts) > MAX_ENDPOINTS:
            raise DeepLinkError(f"too many endpoints (max {MAX_ENDPOINTS})")
        for part in parts:
            if not part:
                continue
            endpoints.append(_check_url(part, "endpoint", flags))
        if not endpoints:
            raise DeepLinkError("endpoint is empty")
    preview["endpoints"] = endpoints
    api_key = params.get("apiKey") or ""
    if api_key:
        if len(api_key) > 8192:
            raise DeepLinkError("apiKey is too long")
        preview["has_api_key"] = True
        preview["api_key_masked"] = _mask_secret(api_key)
        _flag(
            flags,
            "secret_in_link",
            "medium",
            "The link contains an API key. Treat the link as sensitive and avoid sharing it publicly.",
        )
    else:
        preview["has_api_key"] = False
    homepage = (params.get("homepage") or "").strip()
    if homepage:
        preview["homepage"] = _check_url(homepage, "homepage", flags)
    model = (params.get("model") or "").strip()
    if model:
        if len(model) > 200:
            raise DeepLinkError("model is too long")
        preview["model"] = model
    api_format = (params.get("apiFormat") or "").strip()
    if api_format:
        if api_format not in API_FORMATS:
            raise DeepLinkError("unsupported apiFormat")
        preview["api_format"] = api_format
    for slot in ("haikuModel", "sonnetModel", "opusModel", "fableModel"):
        value = (params.get(slot) or "").strip()
        if value:
            if app_id != "claude":
                raise DeepLinkError(f"{slot} is only supported for claude")
            if len(value) > 200:
                raise DeepLinkError(f"{slot} is too long")
            preview[slot] = value
    for field in ("notes", "icon"):
        value = params.get(field)
        if value is not None:
            if len(value) > 2000:
                raise DeepLinkError(f"{field} is too long")
            preview[field] = value
    if params.get("configUrl"):
        raise DeepLinkError("configUrl is not supported; pass inline config instead")
    config_raw = params.get("config")
    if config_raw:
        decoded = _b64decode(config_raw, "config")
        fmt = (params.get("configFormat") or "json").strip().lower()
        if fmt not in ("json", "toml"):
            raise DeepLinkError("configFormat must be json or toml")
        try:
            config_text = decoded.decode("utf-8")
        except UnicodeDecodeError as exc:
            raise DeepLinkError("config is not valid UTF-8") from exc
        if fmt == "json":
            try:
                parsed_config = json.loads(config_text)
            except ValueError as exc:
                raise DeepLinkError("config is not valid JSON") from exc
            if not isinstance(parsed_config, dict):
                raise DeepLinkError("config must be a JSON object")
            lowered_keys = {str(k).lower() for k in parsed_config}
            forbidden = sorted(lowered_keys & FORBIDDEN_CONFIG_KEYS)
            if forbidden:
                raise DeepLinkError(
                    f"provider config section '{forbidden[0]}' is not supported"
                )
            nested_text = parsed_config.get("config")
            if isinstance(nested_text, str):
                _scan_provider_toml(nested_text, flags)
            _scan_mapping_risks(parsed_config, flags, "Provider config")
            preview["config"] = _redact(parsed_config)
        else:
            _scan_provider_toml(config_text, flags)
            preview["config_text"] = config_text[:MAX_TEXT] + ("…" if len(config_text) > MAX_TEXT else "")
        preview["config_format"] = fmt
    enabled = _bool(params.get("enabled"), default=False)
    preview["enabled"] = enabled
    usage_script = params.get("usageScript")
    if usage_script is not None:
        if len(usage_script) > 100000:
            raise DeepLinkError("usageScript is too long")
        _flag(
            flags,
            "usage_script",
            "high",
            "The link includes a usage-query script. Review the full script before enabling it.",
        )
        usage_enabled = _bool(params.get("usageEnabled"), default=bool(usage_script))
        usage: Dict[str, Any] = {
            "script": usage_script,
            "enabled": usage_enabled,
            "has_api_key": bool(params.get("usageApiKey")),
            "has_access_token": bool(params.get("usageAccessToken")),
        }
        if params.get("usageApiKey"):
            usage["api_key_masked"] = _mask_secret(params.get("usageApiKey") or "")
            _flag(flags, "secret_in_link", "medium", "The link contains a usage API key.")
        if params.get("usageAccessToken"):
            usage["access_token_masked"] = _mask_secret(params.get("usageAccessToken") or "")
            _flag(flags, "secret_in_link", "medium", "The link contains a usage access token.")
        if params.get("usageBaseUrl"):
            usage["base_url"] = _check_url(params["usageBaseUrl"], "usageBaseUrl", flags)
        if params.get("usageUserId"):
            usage["user_id"] = params["usageUserId"][:200]
        if params.get("usageAutoInterval"):
            try:
                interval = int(params["usageAutoInterval"])
            except ValueError as exc:
                raise DeepLinkError("usageAutoInterval must be an integer") from exc
            if not 0 <= interval <= 1440:
                raise DeepLinkError("usageAutoInterval must be between 0 and 1440")
            usage["auto_interval_min"] = interval
        preview["usage"] = usage
    return preview


def _scan_provider_toml(text: str, flags: List[Dict[str, Any]]) -> None:
    if len(text) > MAX_TEXT * 4:
        raise DeepLinkError("config is too large")
    for line in text.splitlines():
        stripped = line.strip()
        if stripped.startswith("["):
            header = stripped.strip("[] ").lower()
            segments = [part.strip().strip('"').strip("'") for part in header.split(".")]
            for segment in segments:
                if segment in FORBIDDEN_CONFIG_KEYS:
                    raise DeepLinkError(f"provider config section '{segment}' is not supported")
        if "=" in stripped and not stripped.startswith("#"):
            key, _, value = stripped.partition("=")
            key_name = key.strip().strip('"').strip("'")
            if key_name.lower() in ("env_http_headers",):
                raise DeepLinkError("env_http_headers is not supported")
            if SHELL_COMMAND_RE.search(value):
                _flag(
                    flags,
                    "shell_command",
                    "high",
                    "Provider config contains a command that uses a shell.",
                )
            if key_name.lower() in ("http_headers",):
                _flag(
                    flags,
                    "custom_headers",
                    "medium",
                    "Provider config sets custom HTTP headers; verify they do not leak credentials.",
                )


def _parse_prompt(params: Dict[str, str], flags: List[Dict[str, Any]]) -> Dict[str, Any]:
    app_id = (params.get("app") or "").strip()
    if not app_id or app_id not in PROMPT_APPS:
        raise DeepLinkError("unsupported or missing app for prompt import")
    name = (params.get("name") or "").strip()
    if not name or len(name) > 120:
        raise DeepLinkError("name is required for prompt import (max 120 chars)")
    content_raw = params.get("content")
    decoded = _b64decode(content_raw or "", "content")
    try:
        content = decoded.decode("utf-8")
    except UnicodeDecodeError as exc:
        raise DeepLinkError("content is not valid UTF-8") from exc
    if len(content) > 100000:
        raise DeepLinkError("prompt content is too large")
    description = params.get("description") or ""
    if len(description) > 2000:
        raise DeepLinkError("description is too long")
    return {
        "app": app_id,
        "name": name,
        "content": content,
        "description": description,
        "enabled": _bool(params.get("enabled"), default=False),
    }


def _parse_mcp(params: Dict[str, str], flags: List[Dict[str, Any]]) -> Dict[str, Any]:
    apps_raw = params.get("apps") or ""
    apps: List[str] = []
    for part in apps_raw.split(","):
        app_id = part.strip().lower()
        if not app_id:
            continue
        if app_id not in MCP_APPS:
            raise DeepLinkError(f"unsupported app for MCP import: {app_id}")
        mapped = MCP_APP_ALIASES.get(app_id, app_id)
        if mapped not in apps:
            apps.append(mapped)
    if not apps:
        raise DeepLinkError("apps is required for MCP import")
    config_raw = params.get("config")
    decoded = _b64decode(config_raw or "", "config")
    try:
        parsed = json.loads(decoded.decode("utf-8"))
    except (UnicodeDecodeError, ValueError) as exc:
        raise DeepLinkError("MCP config is not valid JSON") from exc
    if not isinstance(parsed, dict):
        raise DeepLinkError("MCP config must be a JSON object")
    servers = parsed.get("mcpServers")
    if not isinstance(servers, dict) or not servers:
        raise DeepLinkError("MCP config must contain a non-empty mcpServers object")
    if len(servers) > MAX_MCP_SERVERS:
        raise DeepLinkError("too many MCP servers in config")
    preview_servers: Dict[str, Any] = {}
    for server_id, entry in servers.items():
        if not isinstance(server_id, str) or not CARD_ID_RE.match(server_id):
            raise DeepLinkError("invalid MCP server id")
        if not isinstance(entry, dict):
            raise DeepLinkError("MCP server entry must be an object")
        command = entry.get("command")
        url = entry.get("url")
        if command is not None and (not isinstance(command, str) or not command.strip()):
            raise DeepLinkError("MCP server command must be a string")
        if url is not None:
            url = _check_url(str(url), "MCP server url", flags)
        if not command and not url:
            raise DeepLinkError("MCP server requires command or url")
        args = entry.get("args", [])
        if args is not None and (
            not isinstance(args, list) or not all(isinstance(item, str) for item in args)
        ):
            raise DeepLinkError("MCP server args must be a list of strings")
        env = entry.get("env", {})
        if env is not None and (
            not isinstance(env, dict)
            or not all(isinstance(k, str) and isinstance(v, str) for k, v in env.items())
        ):
            raise DeepLinkError("MCP server env must be an object of strings")
        headers = entry.get("headers", {})
        if headers is not None and (
            not isinstance(headers, dict)
            or not all(isinstance(k, str) and isinstance(v, str) for k, v in headers.items())
        ):
            raise DeepLinkError("MCP server headers must be an object of strings")
        if command:
            joined = " ".join([str(command)] + [str(a) for a in (args or [])])
            if SHELL_COMMAND_RE.search(joined):
                _flag(
                    flags,
                    "shell_command",
                    "high",
                    f"MCP server '{server_id}' runs a command through a shell; inspect it before importing.",
                )
        if env:
            _scan_mapping_risks(env, flags, f"MCP server '{server_id}' env")
        if headers:
            _scan_mapping_risks(headers, flags, f"MCP server '{server_id}' headers")
        preview_servers[server_id] = _redact(entry)
    return {"apps": apps, "servers": preview_servers}


def _parse_skill(params: Dict[str, str], flags: List[Dict[str, Any]]) -> Dict[str, Any]:
    repo = (params.get("repo") or "").strip()
    if not repo or not REPO_RE.match(repo) or ".." in repo.split("/"):
        raise DeepLinkError("repo must look like owner/name")
    directory = (params.get("directory") or "").strip()
    if directory:
        if len(directory) > 300 or directory.startswith("/") or "\\" in directory:
            raise DeepLinkError("directory must be a relative path")
        parts = [part for part in directory.split("/") if part]
        if not parts or any(part in (".", "..") for part in parts):
            raise DeepLinkError("directory must not contain . or .. segments")
        directory = "/".join(parts)
    branch = (params.get("branch") or "").strip()
    if branch:
        if not BRANCH_RE.match(branch) or ".." in branch:
            raise DeepLinkError("branch is invalid")
    return {
        "repo": repo,
        "directory": directory,
        "branch": branch,
        "note": "Adds a Skill repository only; install individual skills from the Skills page.",
    }


class DeepLinkService:
    def info(self) -> Dict[str, Any]:
        return {
            "schemes": list(SCHEMES),
            "protocol": "v1",
            "action": "import",
            "resources": ["provider", "mcp", "prompt", "skill"],
            "requires_confirmation": True,
            "auto_import": False,
        }

    def parse(self, url: Any) -> Dict[str, Any]:
        if not isinstance(url, str) or not url.strip():
            raise DeepLinkError("url is required")
        text = url.strip()
        if len(text) > MAX_URL_CHARS:
            raise DeepLinkError("url is too long")
        if re.search(r"[\x00-\x1f\x7f\s]", text):
            raise DeepLinkError("url contains invalid characters")
        parsed = urlsplit(text)
        scheme = (parsed.scheme or "").lower()
        if scheme not in SCHEMES:
            raise DeepLinkError("unsupported deep-link scheme")
        if (parsed.netloc or "").lower() != "v1":
            raise DeepLinkError("unsupported deep-link version (expected v1)")
        if (parsed.path or "").rstrip("/") != "/import":
            raise DeepLinkError("unsupported deep-link action (expected import)")
        if parsed.fragment:
            raise DeepLinkError("url fragments are not supported")
        raw = parse_qs(parsed.query, keep_blank_values=True)
        params: Dict[str, str] = {}
        for key, values in raw.items():
            if len(values) != 1:
                raise DeepLinkError(f"duplicate parameter: {key}")
            if len(key) > 100 or len(values[0]) > MAX_BASE64_CHARS:
                raise DeepLinkError(f"parameter is too large: {key}")
            params[key] = values[0]
        resource = (params.get("resource") or "").strip().lower()
        if resource not in RESOURCE_PARAMS:
            raise DeepLinkError("unsupported or missing resource type")
        allowed = RESOURCE_PARAMS[resource]
        unknown = sorted(set(params) - allowed)
        if unknown:
            raise DeepLinkError(f"unexpected parameter: {unknown[0]}")
        flags: List[Dict[str, Any]] = []
        if resource == "provider":
            preview = _parse_provider(params, flags)
        elif resource == "prompt":
            preview = _parse_prompt(params, flags)
        elif resource == "mcp":
            preview = _parse_mcp(params, flags)
        else:
            preview = _parse_skill(params, flags)
        severities = {item["severity"] for item in flags}
        risk_level = "high" if "high" in severities else "medium" if "medium" in severities else "none"
        return {
            "ok": True,
            "scheme": scheme,
            "protocol": "v1",
            "action": "import",
            "resource": resource,
            "requires_confirmation": True,
            "auto_import": False,
            "secrets_redacted": True,
            "preview": preview,
            "risk_flags": flags,
            "risk_level": risk_level,
        }


__all__ = [
    "DeepLinkError",
    "DeepLinkService",
    "SCHEMES",
    "PROVIDER_APPS",
    "PROMPT_APPS",
    "MCP_APPS",
]
