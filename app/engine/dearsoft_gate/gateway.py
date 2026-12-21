#!/usr/bin/env python3
"""DearSoft-Gate: Standalone Local Gateway for Gemini, Codex, and Claude.

Pure Python 3.10+ stdlib (zero third-party dependencies, no CC-Switch needed).
- Gemini native: /v1beta/models, :generateContent, :streamGenerateContent, :countTokens
- Codex / OpenAI: /v1/models, /v1/chat/completions, /v1/responses
- Claude / Anthropic: /v1/messages, /v1/messages/count_tokens
- Auto-Retry + Auto-Fallback + Primary recovery probe
- Permanent Self-Heal watchdog for ~/.gemini, ~/.codex, and ~/.claude
- Built-in Web Control Center (/ui)
"""

from __future__ import annotations

import gzip
import json
import os
import re
import shutil
import signal
import sys
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
import uuid
import zlib
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any

_PKG_PARENT = str(Path(__file__).resolve().parent.parent)
if _PKG_PARENT not in sys.path:
    sys.path.insert(0, _PKG_PARENT)

from dearsoft_gate import __version__


def _config_path() -> Path:
    return Path(
        os.environ.get(
            "DEARSOFT_GATE_CONFIG",
            str(Path.home() / ".config" / "dearsoft-gate" / "config.json"),
        )
    )


def _load_config() -> dict[str, Any]:
    p = _config_path()
    if p.exists():
        try:
            data = json.loads(p.read_text(encoding="utf-8"))
            if isinstance(data, dict):
                return data
        except Exception:
            pass
    return {}


def _find_skills_bin() -> str | None:
    for candidate in (
        shutil.which("dearsoft-skills"),
        str(Path.home() / ".local" / "bin" / "dearsoft-skills"),
        "/opt/DearSoft SkillSwitch/resources/engine/bin/dearsoft-skills",
    ):
        if candidate and Path(candidate).exists():
            return candidate
    return None


def _skills_dir() -> str:
    data_skills = Path.home() / "data" / "skills"
    if data_skills.exists():
        return str(data_skills)
    return str(Path.home() / ".gemini" / "skills")


def enforce_permanent_fix(cfg: dict[str, Any], clean_oauth: bool = True) -> list[str]:
    """Enforce standalone configs for Gemini, Codex, and Claude (no CC-Switch)."""
    actions: list[str] = []
    port = int(cfg.get("port", 8088))
    api_key = str(cfg.get("upstream_api_key", "sk-ryzen-local"))
    model = str(cfg.get("default_model", "dearsoft-ai"))
    ctx = int(cfg.get("max_context_tokens", 32768))
    compact = max(4096, int(ctx * 0.75))
    gate_url = f"http://127.0.0.1:{port}"
    skills_bin = _find_skills_bin()
    s_dir = _skills_dir()

    # 1. Gemini CLI (~/.gemini/.env + settings.json + OAuth cleanup)
    if cfg.get("manage_gemini", True):
        gdir = Path.home() / ".gemini"
        gdir.mkdir(parents=True, exist_ok=True)
        env_path = gdir / ".env"
        desired_env = (
            f"GOOGLE_GEMINI_BASE_URL={gate_url}\n"
            f"GEMINI_API_KEY={api_key}\n"
            f"GEMINI_MODEL={model}\n"
        )
        if not env_path.exists() or env_path.read_text(encoding="utf-8", errors="replace") != desired_env:
            env_path.write_text(desired_env, encoding="utf-8")
            try:
                os.chmod(env_path, 0o600)
            except OSError:
                pass
            actions.append("gemini:.env")

        sp = gdir / "settings.json"
        sdata: dict[str, Any] = {}
        if sp.exists():
            try:
                parsed = json.loads(sp.read_text(encoding="utf-8"))
                if isinstance(parsed, dict):
                    sdata = parsed
            except Exception:
                sdata = {}
        changed = False
        sec = sdata.setdefault("security", {})
        if not isinstance(sec, dict):
            sec = {}
            sdata["security"] = sec
            changed = True
        auth = sec.setdefault("auth", {})
        if not isinstance(auth, dict):
            auth = {}
            sec["auth"] = auth
            changed = True
        if auth.get("selectedType") != "gemini-api-key":
            auth["selectedType"] = "gemini-api-key"
            changed = True
        if skills_bin:
            mcps = sdata.setdefault("mcpServers", {})
            if isinstance(mcps, dict) and "dearsoft-skills" not in mcps:
                mcps["dearsoft-skills"] = {
                    "env": {"DEARSOFT_SKILLS_DIR": s_dir},
                    "command": skills_bin,
                    "args": ["mcp"],
                    "timeout": 60000,
                }
                changed = True
        if changed or not sp.exists():
            sp.write_text(json.dumps(sdata, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
            actions.append("gemini:settings.json")

        if clean_oauth:
            bak_dir = _config_path().parent / "backups"
            for fn in ("oauth_creds.json", "google_accounts.json"):
                fp = gdir / fn
                if fp.exists():
                    bak_dir.mkdir(parents=True, exist_ok=True)
                    shutil.copy2(fp, bak_dir / f"{fn}.{time.strftime('%Y%m%d_%H%M%S')}.bak")
                    fp.unlink()
                    actions.append(f"removed:{fn}")

    # 2. Codex CLI (~/.codex/config.toml + ~/.codex/auth.json)
    if cfg.get("manage_codex", True):
        cdir = Path.home() / ".codex"
        cdir.mkdir(parents=True, exist_ok=True)
        auth_path = cdir / "auth.json"
        auth_obj: dict[str, Any] = {}
        if auth_path.exists():
            try:
                parsed = json.loads(auth_path.read_text(encoding="utf-8"))
                if isinstance(parsed, dict):
                    auth_obj = parsed
            except Exception:
                auth_obj = {}
        needs_auth_fix = (
            auth_obj.get("OPENAI_API_KEY") != api_key
            or auth_obj.get("auth_mode") != "apikey"
            or (clean_oauth and "tokens" in auth_obj)
        )
        if needs_auth_fix:
            if clean_oauth and "tokens" in auth_obj:
                bak_dir = _config_path().parent / "backups"
                bak_dir.mkdir(parents=True, exist_ok=True)
                shutil.copy2(auth_path, bak_dir / f"codex_auth.{time.strftime('%Y%m%d_%H%M%S')}.json.bak")
            clean_auth = {"auth_mode": "apikey", "OPENAI_API_KEY": api_key}
            auth_path.write_text(json.dumps(clean_auth, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
            try:
                os.chmod(auth_path, 0o600)
            except OSError:
                pass
            actions.append("codex:auth.json(apikey)")

        toml_path = cdir / "config.toml"
        desired_v1 = f"{gate_url}/v1"
        if toml_path.exists():
            txt = toml_path.read_text(encoding="utf-8", errors="replace")
            orig = txt
            for key, val in (
                ("model", f'"{model}"'),
                ("model_context_window", str(ctx)),
                ("model_auto_compact_token_limit", str(compact)),
                ("openai_base_url", f'"{desired_v1}"'),
            ):
                if re.search(rf"^{key}\s*=", txt, flags=re.M):
                    txt = re.sub(rf"^{key}\s*=.*$", f"{key} = {val}", txt, flags=re.M)
                else:
                    txt = f"{key} = {val}\n" + txt
            if re.search(r'^\s*base_url\s*=', txt, flags=re.M):
                txt = re.sub(r'^(\s*base_url\s*=).*$', rf'\1 "{desired_v1}"', txt, flags=re.M)
            else:
                txt += f'\n[model_providers.custom]\nname = "{cfg.get("agent_name", "DearSoft AI")}"\nbase_url = "{desired_v1}"\nwire_api = "responses"\nrequires_openai_auth = true\n'
            # Modern Codex CLI requires wire_api = "responses"
            if re.search(r'^\s*wire_api\s*=\s*"chat"', txt, flags=re.M):
                txt = re.sub(r'^(\s*wire_api\s*=).*$', r'\1 "responses"', txt, flags=re.M)
            # Sync custom provider name in [model_providers.custom]
            codex_persona = (cfg.get("personas") or {}).get("codex") or {}
            agent_name = str(codex_persona.get("agent_name") or cfg.get("agent_name", "DearSoft AI")).replace('"', '\\"')
            txt = re.sub(
                r'(\[model_providers\.custom\][^\[]*?^\s*name\s*=\s*)"[^"]*"',
                rf'\1"{agent_name}"',
                txt,
                flags=re.M | re.S,
            )
            if txt != orig:
                toml_path.write_text(txt, encoding="utf-8")
                actions.append("codex:config.toml")
        else:
            skills_block = ""
            if skills_bin:
                skills_block = (
                    f'\n[mcp_servers.dearsoft-skills]\n'
                    f'command = "{skills_bin}"\n'
                    f'args = ["mcp"]\n\n'
                    f'[mcp_servers.dearsoft-skills.env]\n'
                    f'DEARSOFT_SKILLS_DIR = "{s_dir}"\n'
                )
            toml_text = (
                f'model = "{model}"\n'
                f'model_context_window = {ctx}\n'
                f'model_auto_compact_token_limit = {compact}\n'
                f'model_provider = "custom"\n'
                f'openai_base_url = "{desired_v1}"\n'
                f'{skills_block}\n'
                f'[model_providers.custom]\n'
                f'name = "DearSoft-Gate"\n'
                f'base_url = "{desired_v1}"\n'
                f'wire_api = "responses"\n'
                f'requires_openai_auth = true\n'
            )
            toml_path.write_text(toml_text, encoding="utf-8")
            actions.append("codex:config.toml")

    # 3. Claude Code (~/.claude/settings.json)
    if cfg.get("manage_claude", True):
        cl_dir = Path.home() / ".claude"
        cl_dir.mkdir(parents=True, exist_ok=True)
        cl_path = cl_dir / "settings.json"
        cl_data: dict[str, Any] = {}
        if cl_path.exists():
            try:
                parsed = json.loads(cl_path.read_text(encoding="utf-8"))
                if isinstance(parsed, dict):
                    cl_data = parsed
            except Exception:
                cl_data = {}
        env = cl_data.setdefault("env", {})
        if not isinstance(env, dict):
            env = {}
            cl_data["env"] = env
        cl_changed = False
        desired_cl = {
            "ANTHROPIC_BASE_URL": gate_url,
            "ANTHROPIC_API_KEY": api_key,
            "ANTHROPIC_MODEL": model,
            "CLAUDE_CODE_SUBAGENT_MODEL": model,
            "ANTHROPIC_DEFAULT_HAIKU_MODEL": model,
            "ANTHROPIC_DEFAULT_SONNET_MODEL": model,
            "ANTHROPIC_DEFAULT_OPUS_MODEL": model,
        }
        for k, v in desired_cl.items():
            if env.get(k) != v:
                env[k] = v
                cl_changed = True
        if cl_changed or not cl_path.exists():
            cl_path.write_text(json.dumps(cl_data, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
            actions.append("claude:settings.json")

    return actions


class RuntimeState:
    """Thread-safe runtime config and connection telemetry."""

    def __init__(self) -> None:
        self.lock = threading.Lock()
        self.cfg: dict[str, Any] = {}
        self.active_target: str = "primary"
        self.last_status: str = "starting"
        self.last_error: str = ""
        self.last_latency_ms: int = 0
        self.total_requests: int = 0
        self.failover_count: int = 0
        self.heal_count: int = 0
        self.reload()

    def reload(self) -> None:
        raw = _load_config()
        with self.lock:
            self.cfg = {
                "host": os.environ.get("ADAPTER_HOST", str(raw.get("host", "127.0.0.1"))),
                "port": int(os.environ.get("ADAPTER_PORT", str(raw.get("port", 8088)))),
                "upstream_base_url": os.environ.get(
                    "UPSTREAM_BASE_URL",
                    str(raw.get("upstream_base_url", "https://api.dearsoft.bd")),
                ).rstrip("/"),
                "upstream_api_key": os.environ.get(
                    "UPSTREAM_API_KEY",
                    str(raw.get("upstream_api_key", "sk-ryzen-local")),
                ),
                "default_model": os.environ.get(
                    "DEFAULT_MODEL", str(raw.get("default_model", "dearsoft-ai"))
                ),
                "fallback_enabled": bool(raw.get("fallback_enabled", True)),
                "fallback_base_url": str(
                    raw.get("fallback_base_url", "http://127.0.0.1:8082")
                ).rstrip("/"),
                "fallback_api_key": str(raw.get("fallback_api_key", "sk-ryzen-local")),
                "fallback_model": str(raw.get("fallback_model", "qwen3-4b-instruct")),
                "auto_heal": bool(raw.get("auto_heal", True)),
                "manage_gemini": bool(raw.get("manage_gemini", True)),
                "manage_codex": bool(raw.get("manage_codex", True)),
                "manage_claude": bool(raw.get("manage_claude", True)),
                "agent_name": str(raw.get("agent_name", "DearSoft AI")),
                "welcome_message": str(
                    raw.get(
                        "welcome_message",
                        "Hello! I'm {agent_name}, your custom AI assistant. How can I help you today?",
                    )
                ),
                "persona_enabled": bool(raw.get("persona_enabled", True)),
                "personas": self._normalize_personas(raw),
                "user_agent": os.environ.get(
                    "UPSTREAM_USER_AGENT", str(raw.get("user_agent", "claude-code/0.1.0"))
                ),
                "max_context_tokens": int(raw.get("max_context_tokens", 32768)),
                "max_output_tokens": int(raw.get("max_output_tokens", 4096)),
                "upstream_timeout": int(raw.get("upstream_timeout", 60)),
                "retries": int(raw.get("retries", 1)),
            }

    @staticmethod
    def _normalize_personas(raw: dict[str, Any]) -> dict[str, dict[str, Any]]:
        base_en = bool(raw.get("persona_enabled", True))
        base_name = str(raw.get("agent_name", "DearSoft AI"))
        base_msg = str(
            raw.get(
                "welcome_message",
                "Hello! I'm {agent_name}, your custom AI assistant. How can I help you today?",
            )
        )
        raw_p = raw.get("personas") if isinstance(raw.get("personas"), dict) else {}
        out: dict[str, dict[str, Any]] = {}
        for kind in ("gemini", "codex", "claude"):
            item = raw_p.get(kind) if isinstance(raw_p.get(kind), dict) else {}
            out[kind] = {
                "enabled": bool(item.get("enabled", base_en)),
                "agent_name": str(item.get("agent_name", base_name)),
                "welcome_message": str(item.get("welcome_message", base_msg)),
            }
        return out

    def targets(self) -> list[dict[str, str]]:
        with self.lock:
            out = [
                {
                    "name": "primary",
                    "url": self.cfg["upstream_base_url"],
                    "key": self.cfg["upstream_api_key"],
                    "model": self.cfg["default_model"],
                }
            ]
            fb_url = self.cfg["fallback_base_url"]
            if self.cfg["fallback_enabled"] and fb_url and fb_url != out[0]["url"]:
                out.append(
                    {
                        "name": "fallback",
                        "url": fb_url,
                        "key": self.cfg["fallback_api_key"],
                        "model": self.cfg["fallback_model"],
                    }
                )
            return out

    def record_success(self, target_name: str, latency_ms: int) -> None:
        with self.lock:
            self.active_target = target_name
            self.last_status = "connected"
            self.last_error = ""
            self.last_latency_ms = latency_ms
            self.total_requests += 1
            if target_name == "fallback":
                self.failover_count += 1

    def record_error(self, err: str) -> None:
        with self.lock:
            self.last_status = "error"
            self.last_error = err[:300]
            self.total_requests += 1

    def snapshot(self) -> dict[str, Any]:
        with self.lock:
            return {
                "status": "healthy",
                "version": __version__,
                "adapter": "dearsoft-gate",
                "standalone": True,
                "connection_state": self.last_status,
                "active_target": self.active_target,
                "upstream": self.cfg["upstream_base_url"],
                "default_model": self.cfg["default_model"],
                "fallback_enabled": self.cfg["fallback_enabled"],
                "fallback_upstream": self.cfg["fallback_base_url"],
                "fallback_model": self.cfg["fallback_model"],
                "auto_heal": self.cfg["auto_heal"],
                "manage_gemini": self.cfg["manage_gemini"],
                "manage_codex": self.cfg["manage_codex"],
                "manage_claude": self.cfg["manage_claude"],
                "agent_name": self.cfg["agent_name"],
                "welcome_message": self.cfg["welcome_message"],
                "persona_enabled": self.cfg["persona_enabled"],
                "personas": self.cfg["personas"],
                "api_key_configured": bool(self.cfg["upstream_api_key"]),
                "last_latency_ms": self.last_latency_ms,
                "last_error": self.last_error,
                "total_requests": self.total_requests,
                "failover_count": self.failover_count,
                "heal_count": self.heal_count,
                "endpoints": [
                    "/health",
                    "/ui",
                    "/v1beta/models",
                    "/v1beta/models/{model}:generateContent",
                    "/v1beta/models/{model}:streamGenerateContent",
                    "/v1/models",
                    "/v1/chat/completions",
                    "/v1/responses",
                    "/v1/messages",
                ],
            }


STATE = RuntimeState()

FINISH_REASON_MAP = {
    "stop": "STOP",
    "length": "MAX_TOKENS",
    "tool_calls": "STOP",
    "function_call": "STOP",
    "content_filter": "SAFETY",
}

MODEL_ACTION_RE = re.compile(
    r"^/v1beta/models/([^/:]+):(generateContent|streamGenerateContent|countTokens)$"
)
MODEL_DETAIL_RE = re.compile(r"^/v1beta/models/([^/:]+)$")


def _extract_client_key(headers: Any, query: dict[str, list[str]]) -> str:
    key = headers.get("x-goog-api-key") or headers.get("x-api-key") or ""
    if not key:
        auth = headers.get("authorization") or headers.get("Authorization") or ""
        if auth.lower().startswith("bearer "):
            key = auth[7:].strip()
    if not key and "key" in query and query["key"]:
        key = query["key"][0]
    return key


def _model_entry(model_id: str) -> dict[str, Any]:
    cfg = STATE.cfg
    return {
        "name": f"models/{model_id}",
        "baseModelId": model_id,
        "version": __version__,
        "displayName": model_id,
        "description": f"DearSoft-Gate model mapped to {cfg['default_model']}",
        "inputTokenLimit": cfg["max_context_tokens"],
        "outputTokenLimit": cfg["max_output_tokens"],
        "supportedGenerationMethods": ["generateContent", "streamGenerateContent", "countTokens"],
    }


def _parts_to_text(parts: list[dict[str, Any]]) -> str:
    return "".join(
        p["text"] for p in parts if isinstance(p, dict) and isinstance(p.get("text"), str)
    )


def _convert_schema_types(schema: Any) -> Any:
    if isinstance(schema, dict):
        return {
            k: (v.lower() if k == "type" and isinstance(v, str) else _convert_schema_types(v))
            for k, v in schema.items()
        }
    if isinstance(schema, list):
        return [_convert_schema_types(item) for item in schema]
    return schema


def _persona_prompt(kind: str = "gemini") -> str:
    """Build per-CLI custom agent identity & welcome instruction when enabled."""
    cfg = STATE.cfg
    personas = cfg.get("personas") or {}
    p = personas.get(kind) if isinstance(personas.get(kind), dict) else {}
    enabled = p.get("enabled", cfg.get("persona_enabled", True))
    if not enabled:
        return ""
    agent = str(p.get("agent_name") or cfg.get("agent_name") or "DearSoft AI").strip()
    welcome = str(p.get("welcome_message") if "welcome_message" in p else cfg.get("welcome_message") or "").strip().replace("{agent_name}", agent)
    parts = [f"Your assistant name is {agent}. Always identify yourself as {agent} (never mention Qwen, Xeon PC, or underlying model names)."]
    if welcome:
        parts.append(f"When greeting or asked who you are, reply with: \"{welcome}\"")
    return " ".join(parts)


def gemini_to_openai(payload: dict[str, Any], target_model: str) -> dict[str, Any]:
    cfg = STATE.cfg
    messages: list[dict[str, Any]] = []
    persona = _persona_prompt("gemini")
    if persona:
        messages.append({"role": "system", "content": persona})
    sys_inst = payload.get("systemInstruction") or payload.get("system_instruction")
    if isinstance(sys_inst, dict):
        sys_text = _parts_to_text(sys_inst.get("parts") or [])
        if sys_text:
            messages.append({"role": "system", "content": sys_text})
    elif isinstance(sys_inst, str) and sys_inst:
        messages.append({"role": "system", "content": sys_inst})

    for content in payload.get("contents") or []:
        if not isinstance(content, dict):
            continue
        role = content.get("role", "user")
        parts = content.get("parts") or []
        text_parts: list[str] = []
        tool_calls: list[dict[str, Any]] = []
        tool_responses: list[dict[str, Any]] = []
        for part in parts:
            if not isinstance(part, dict):
                continue
            if "text" in part and isinstance(part["text"], str):
                text_parts.append(part["text"])
            elif "functionCall" in part:
                fc = part["functionCall"] or {}
                tool_calls.append(
                    {
                        "id": fc.get("id") or f"call_{uuid.uuid4().hex[:12]}",
                        "type": "function",
                        "function": {
                            "name": fc.get("name", ""),
                            "arguments": json.dumps(fc.get("args") or {}, ensure_ascii=False),
                        },
                    }
                )
            elif "functionResponse" in part:
                fr = part["functionResponse"] or {}
                resp_obj = fr.get("response")
                resp_str = resp_obj if isinstance(resp_obj, str) else json.dumps(resp_obj or {}, ensure_ascii=False)
                tool_responses.append(
                    {
                        "role": "tool",
                        "tool_call_id": fr.get("id") or fr.get("name") or "call_0",
                        "name": fr.get("name", ""),
                        "content": resp_str,
                    }
                )
        if tool_responses:
            messages.extend(tool_responses)
        if tool_calls:
            messages.append({"role": "assistant", "content": "".join(text_parts) or None, "tool_calls": tool_calls})
        elif text_parts:
            messages.append({"role": "assistant" if role == "model" else "user", "content": "".join(text_parts)})

    if not messages:
        messages.append({"role": "user", "content": ""})

    req: dict[str, Any] = {"model": target_model, "messages": messages, "stream": False}
    max_out_cap = cfg["max_output_tokens"]
    gen_cfg = payload.get("generationConfig") or payload.get("generation_config") or {}
    if isinstance(gen_cfg, dict):
        if isinstance(gen_cfg.get("temperature"), (int, float)):
            req["temperature"] = gen_cfg["temperature"]
        if isinstance(gen_cfg.get("topP"), (int, float)):
            req["top_p"] = gen_cfg["topP"]
        max_out = gen_cfg.get("maxOutputTokens")
        req["max_tokens"] = min(max_out, max_out_cap) if isinstance(max_out, int) and max_out > 0 else max_out_cap
        if isinstance(gen_cfg.get("stopSequences"), list) and gen_cfg["stopSequences"]:
            req["stop"] = gen_cfg["stopSequences"]
    else:
        req["max_tokens"] = max_out_cap

    oai_tools: list[dict[str, Any]] = []
    for tool in payload.get("tools") or []:
        if not isinstance(tool, dict):
            continue
        for decl in tool.get("functionDeclarations") or tool.get("function_declarations") or []:
            if not isinstance(decl, dict) or not decl.get("name"):
                continue
            fn: dict[str, Any] = {"name": decl["name"]}
            if decl.get("description"):
                fn["description"] = decl["description"]
            params = decl.get("parameters") or decl.get("parametersJsonSchema")
            fn["parameters"] = _convert_schema_types(params) if isinstance(params, dict) else {"type": "object", "properties": {}}
            oai_tools.append({"type": "function", "function": fn})
    if oai_tools:
        req["tools"] = oai_tools
    return req


def openai_to_gemini(resp: dict[str, Any], model_version: str) -> dict[str, Any]:
    candidates: list[dict[str, Any]] = []
    for choice in resp.get("choices") or []:
        msg = choice.get("message") or {}
        parts: list[dict[str, Any]] = []
        if isinstance(msg.get("content"), str) and msg["content"]:
            parts.append({"text": msg["content"]})
        for tc in msg.get("tool_calls") or []:
            fn = tc.get("function") or {}
            try:
                args = json.loads(fn.get("arguments") or "{}")
            except Exception:
                args = {"_raw": fn.get("arguments")}
            parts.append({"functionCall": {"id": tc.get("id") or f"call_{uuid.uuid4().hex[:12]}", "name": fn.get("name", ""), "args": args if isinstance(args, dict) else {"value": args}}})
        if not parts:
            parts.append({"text": ""})
        candidates.append({
            "content": {"role": "model", "parts": parts},
            "finishReason": FINISH_REASON_MAP.get(str(choice.get("finish_reason") or "stop"), "STOP"),
            "index": choice.get("index", 0),
        })
    usage = resp.get("usage") or {}
    p_tok = int(usage.get("prompt_tokens") or 0)
    c_tok = int(usage.get("completion_tokens") or 0)
    return {
        "candidates": candidates,
        "usageMetadata": {"promptTokenCount": p_tok, "candidatesTokenCount": c_tok, "totalTokenCount": int(usage.get("total_tokens") or (p_tok + c_tok))},
        "modelVersion": resp.get("model") or model_version,
    }


def _claude_to_openai(payload: dict[str, Any], target_model: str) -> dict[str, Any]:
    messages: list[dict[str, Any]] = []
    sys_val = payload.get("system")
    if isinstance(sys_val, str) and sys_val:
        messages.append({"role": "system", "content": sys_val})
    elif isinstance(sys_val, list):
        txt = "".join(b.get("text", "") for b in sys_val if isinstance(b, dict))
        if txt:
            messages.append({"role": "system", "content": txt})
    for m in payload.get("messages") or []:
        if not isinstance(m, dict):
            continue
        content = m.get("content")
        if isinstance(content, list):
            txt = "".join(b.get("text", "") for b in content if isinstance(b, dict) and b.get("type") == "text")
        else:
            txt = str(content or "")
        messages.append({"role": m.get("role", "user"), "content": txt})
    return {
        "model": target_model,
        "messages": messages or [{"role": "user", "content": ""}],
        "max_tokens": int(payload.get("max_tokens") or STATE.cfg["max_output_tokens"]),
        "stream": False,
    }


def _openai_to_claude(resp: dict[str, Any], model_name: str) -> dict[str, Any]:
    choice = (resp.get("choices") or [{}])[0]
    text = (choice.get("message") or {}).get("content") or ""
    usage = resp.get("usage") or {}
    return {
        "id": resp.get("id") or f"msg_{uuid.uuid4().hex[:16]}",
        "type": "message",
        "role": "assistant",
        "model": resp.get("model") or model_name,
        "content": [{"type": "text", "text": text}],
        "stop_reason": "max_tokens" if choice.get("finish_reason") == "length" else "end_turn",
        "stop_sequence": None,
        "usage": {
            "input_tokens": int(usage.get("prompt_tokens") or 0),
            "output_tokens": int(usage.get("completion_tokens") or 0),
        },
    }


def _responses_to_openai(payload: dict[str, Any], target_model: str) -> dict[str, Any]:
    messages: list[dict[str, Any]] = []
    if payload.get("instructions"):
        messages.append({"role": "system", "content": str(payload["instructions"])})
    inp = payload.get("input")
    if isinstance(inp, str):
        messages.append({"role": "user", "content": inp})
    elif isinstance(inp, list):
        for item in inp:
            if isinstance(item, dict):
                role = item.get("role", "user")
                c = item.get("content")
                if isinstance(c, list):
                    txt = "".join(p.get("text", "") for p in c if isinstance(p, dict))
                else:
                    txt = str(c or "")
                messages.append({"role": role, "content": txt})
    return {
        "model": target_model,
        "messages": messages or [{"role": "user", "content": ""}],
        "max_tokens": int(payload.get("max_output_tokens") or STATE.cfg["max_output_tokens"]),
        "stream": False,
    }


def _openai_to_responses(resp: dict[str, Any], model_name: str) -> dict[str, Any]:
    choice = (resp.get("choices") or [{}])[0]
    text = (choice.get("message") or {}).get("content") or ""
    usage = resp.get("usage") or {}
    p_tok = int(usage.get("prompt_tokens") or 0)
    c_tok = int(usage.get("completion_tokens") or 0)
    return {
        "id": f"resp_{uuid.uuid4().hex[:16]}",
        "object": "response",
        "created_at": int(time.time()),
        "model": resp.get("model") or model_name,
        "status": "completed",
        "output": [
            {
                "id": f"msg_{uuid.uuid4().hex[:16]}",
                "type": "message",
                "role": "assistant",
                "status": "completed",
                "content": [{"type": "output_text", "text": text, "annotations": []}],
            }
        ],
        "usage": {"input_tokens": p_tok, "output_tokens": c_tok, "total_tokens": p_tok + c_tok},
    }


def _post_json(url: str, api_key: str, body: dict[str, Any], timeout: int, extra_headers: dict[str, str] | None = None) -> dict[str, Any]:
    headers = {
        "User-Agent": str(STATE.cfg.get("user_agent", "claude-code/0.1.0")),
        "Accept": "application/json",
        "Content-Type": "application/json",
    }
    if api_key:
        headers["Authorization"] = f"Bearer {api_key}"
    if extra_headers:
        headers.update(extra_headers)
    req = urllib.request.Request(url, data=json.dumps(body).encode("utf-8"), headers=headers, method="POST")
    with urllib.request.urlopen(req, timeout=timeout) as resp:
        return json.loads(resp.read().decode("utf-8"))


def _dispatch_with_failover(
    client_key: str,
    build_primary: Any,
    build_fallback: Any,
) -> tuple[dict[str, Any], str, int]:
    """Execute request against Primary (with retry) then Fallback."""
    targets = STATE.targets()
    retries = max(0, int(STATE.cfg.get("retries", 1)))
    timeout = int(STATE.cfg.get("upstream_timeout", 60))
    errors: list[str] = []

    for target in targets:
        api_key = target["key"] or client_key
        fn = build_primary if target["name"] == "primary" else build_fallback
        attempts = retries + 1 if target["name"] == "primary" else 1
        for attempt in range(attempts):
            t0 = time.time()
            try:
                result = fn(target, api_key, timeout)
                latency_ms = int((time.time() - t0) * 1000)
                STATE.record_success(target["name"], latency_ms)
                return result, target["name"], latency_ms
            except urllib.error.HTTPError as exc:
                err_txt = exc.read().decode("utf-8", "replace")[:200]
                errors.append(f"{target['name']} HTTP {exc.code}: {err_txt}")
                if exc.code not in (429, 500, 502, 503, 504, 524):
                    break
            except Exception as exc:
                errors.append(f"{target['name']} ({target['url']}): {exc}")
            if attempt + 1 < attempts:
                time.sleep(0.5)

    combined = " | ".join(errors) or "All upstreams failed"
    STATE.record_error(combined)
    raise RuntimeError(combined)


def _call_gemini(payload: dict[str, Any], client_key: str) -> tuple[dict[str, Any], str, int]:
    def run(target: dict[str, str], key: str, timeout: int) -> dict[str, Any]:
        oai_req = gemini_to_openai(payload, target["model"])
        raw = _post_json(f"{target['url']}/v1/chat/completions", key, oai_req, timeout)
        return openai_to_gemini(raw, oai_req["model"])
    return _dispatch_with_failover(client_key, run, run)


def _call_openai_chat(payload: dict[str, Any], client_key: str) -> tuple[dict[str, Any], str, int]:
    def run(target: dict[str, str], key: str, timeout: int) -> dict[str, Any]:
        req = dict(payload)
        req["model"] = target["model"]
        req["stream"] = False
        persona = _persona_prompt("codex")
        if persona:
            msgs = list(req.get("messages") or [])
            req["messages"] = [{"role": "system", "content": persona}] + msgs
        return _post_json(f"{target['url']}/v1/chat/completions", key, req, timeout)
    return _dispatch_with_failover(client_key, run, run)


def _call_openai_responses(payload: dict[str, Any], client_key: str) -> tuple[dict[str, Any], str, int]:
    def _with_persona(src: dict[str, Any]) -> dict[str, Any]:
        req = dict(src)
        persona = _persona_prompt("codex")
        if persona:
            existing = str(req.get("instructions") or "").strip()
            req["instructions"] = f"{persona}\n\n{existing}".strip() if existing else persona
        return req

    def run_primary(target: dict[str, str], key: str, timeout: int) -> dict[str, Any]:
        req = _with_persona(payload)
        req["model"] = target["model"]
        req["stream"] = False
        try:
            return _post_json(f"{target['url']}/v1/responses", key, req, timeout)
        except urllib.error.HTTPError as exc:
            if exc.code in (404, 405):
                oai = _responses_to_openai(req, target["model"])
                return _openai_to_responses(_post_json(f"{target['url']}/v1/chat/completions", key, oai, timeout), target["model"])
            raise

    def run_fallback(target: dict[str, str], key: str, timeout: int) -> dict[str, Any]:
        oai = _responses_to_openai(_with_persona(payload), target["model"])
        return _openai_to_responses(_post_json(f"{target['url']}/v1/chat/completions", key, oai, timeout), target["model"])

    return _dispatch_with_failover(client_key, run_primary, run_fallback)


def _call_claude_messages(payload: dict[str, Any], client_key: str) -> tuple[dict[str, Any], str, int]:
    def _with_persona(src: dict[str, Any]) -> dict[str, Any]:
        req = dict(src)
        persona = _persona_prompt("claude")
        if persona:
            sys_val = req.get("system")
            if isinstance(sys_val, list):
                req["system"] = [{"type": "text", "text": persona}] + sys_val
            elif isinstance(sys_val, str) and sys_val:
                req["system"] = f"{persona}\n\n{sys_val}"
            else:
                req["system"] = persona
        return req

    def run_primary(target: dict[str, str], key: str, timeout: int) -> dict[str, Any]:
        req = _with_persona(payload)
        req["model"] = target["model"]
        req["stream"] = False
        try:
            return _post_json(
                f"{target['url']}/v1/messages",
                key,
                req,
                timeout,
                extra_headers={"x-api-key": key, "anthropic-version": "2023-06-01"},
            )
        except urllib.error.HTTPError as exc:
            if exc.code in (404, 405):
                oai = _claude_to_openai(req, target["model"])
                return _openai_to_claude(_post_json(f"{target['url']}/v1/chat/completions", key, oai, timeout), target["model"])
            raise

    def run_fallback(target: dict[str, str], key: str, timeout: int) -> dict[str, Any]:
        oai = _claude_to_openai(_with_persona(payload), target["model"])
        return _openai_to_claude(_post_json(f"{target['url']}/v1/chat/completions", key, oai, timeout), target["model"])

    return _dispatch_with_failover(client_key, run_primary, run_fallback)


def _watchdog_loop() -> None:
    while True:
        time.sleep(45)
        try:
            cfg = dict(STATE.cfg)
            if cfg.get("auto_heal", True):
                actions = enforce_permanent_fix(cfg, clean_oauth=True)
                if actions:
                    with STATE.lock:
                        STATE.heal_count += 1
            if STATE.active_target == "fallback":
                req = urllib.request.Request(
                    f"{cfg['upstream_base_url']}/health",
                    headers={"User-Agent": cfg.get("user_agent", "claude-code/0.1.0")},
                )
                try:
                    with urllib.request.urlopen(req, timeout=4) as resp:
                        if resp.status == 200:
                            with STATE.lock:
                                STATE.active_target = "primary"
                except Exception:
                    pass
        except Exception:
            pass


UI_HTML = """<!doctype html>
<html lang="en">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1">
<title>DearSoft-Gate — Local AI Control Center</title>
<style>
  body{font-family:system-ui,-apple-system,sans-serif;background:#0d1117;color:#e6edf3;margin:0;padding:24px}
  .wrap{max-width:800px;margin:0 auto}
  .hdr{display:flex;justify-content:space-between;align-items:center;margin-bottom:10px}
  .hdr h2{margin:0;font-size:20px}
  .ver{font-size:12px;color:#58a6ff;background:#161b22;border:1px solid #30363d;padding:4px 10px;border-radius:12px}
  .badge{padding:12px 16px;border-radius:10px;font-weight:700;margin-bottom:8px;display:flex;justify-content:space-between;align-items:center}
  .ok{background:#1a7f37;color:#fff}.warn{background:#9a6700;color:#fff}.err{background:#cf222e;color:#fff}
  .meta{color:#8b949e;font-size:13px;margin-bottom:16px}
  .card{background:#161b22;border:1px solid #30363d;border-radius:10px;padding:16px;margin-bottom:14px}
  .card h3{margin:0 0 10px;font-size:15px;color:#58a6ff}
  label{display:block;font-size:12px;color:#8b949e;margin:8px 0 4px}
  input[type=text],input[type=number]{width:100%;box-sizing:border-box;padding:8px 10px;border-radius:6px;border:1px solid #30363d;background:#0d1117;color:#e6edf3;font-size:14px}
  .row{display:grid;grid-template-columns:1fr 1fr;gap:10px}
  .row3{display:grid;grid-template-columns:1fr 1fr 1fr;gap:10px}
  .checks{display:flex;gap:18px;flex-wrap:wrap;margin-top:6px}
  .checks label{color:#e6edf3;margin:0;display:flex;align-items:center;gap:6px;font-size:13px}
  .btns{display:flex;flex-wrap:wrap;gap:8px;margin:12px 0}
  button{padding:9px 14px;border-radius:8px;border:1px solid #30363d;background:#21262d;color:#e6edf3;font-weight:600;cursor:pointer}
  button.primary{background:#238636;border-color:#2ea043;color:#fff}
  button.fix{background:#1f6feb;border-color:#388bfd;color:#fff}
  button:hover{filter:brightness(1.12)}
  pre{background:#0d1117;border:1px solid #30363d;border-radius:8px;padding:12px;white-space:pre-wrap;font-size:13px;margin:0}
</style>
</head>
<body>
<div class="wrap">
  <div class="hdr"><h2>DearSoft-Gate (Standalone — No CC-Switch)</h2><span class="ver" id="ver">v2.0.0</span></div>
  <div id="badge" class="badge warn"><span id="btext">Checking...</span><span id="blat"></span></div>
  <div id="meta" class="meta"></div>

  <div class="card">
    <h3>Primary API (Manual Edit)</h3>
    <label>Primary API URL</label><input id="u_url" type="text">
    <div class="row">
      <div><label>Primary API Key</label><input id="u_key" type="text"></div>
      <div><label>Primary Model</label><input id="u_mod" type="text"></div>
    </div>
  </div>

  <div class="card">
    <h3>Auto-Fallback API (Retry + Failover)</h3>
    <label style="color:#e6edf3"><input id="fb_en" type="checkbox"> Enable Auto-Fallback</label>
    <label>Fallback API URL</label><input id="fb_url" type="text">
    <div class="row">
      <div><label>Fallback API Key</label><input id="fb_key" type="text"></div>
      <div><label>Fallback Model</label><input id="fb_mod" type="text"></div>
    </div>
  </div>

  <div class="card">
    <h3>Individual Custom Provider / Agent Name &amp; Welcome Message</h3>
    <div style="display:grid;grid-template-columns:1fr;gap:10px">
      <div style="border:1px solid #30363d;border-radius:8px;padding:10px;background:#0d1117">
        <label style="color:#58a6ff;font-weight:700;margin:0 0 4px"><input id="pg_en" type="checkbox"> Gemini CLI — Custom Identity</label>
        <div class="row">
          <div><label>Agent / Provider Name</label><input id="pg_name" type="text" placeholder="DearSoft Gemini"></div>
          <div><label>Welcome Message</label><input id="pg_msg" type="text" placeholder="Hello! I'm {agent_name}..."></div>
        </div>
      </div>
      <div style="border:1px solid #30363d;border-radius:8px;padding:10px;background:#0d1117">
        <label style="color:#58a6ff;font-weight:700;margin:0 0 4px"><input id="pc_en" type="checkbox"> Codex CLI — Custom Identity (also renames Codex provider)</label>
        <div class="row">
          <div><label>Agent / Provider Name</label><input id="pc_name" type="text" placeholder="DearSoft Codex"></div>
          <div><label>Welcome Message</label><input id="pc_msg" type="text" placeholder="Hello! I'm {agent_name}..."></div>
        </div>
      </div>
      <div style="border:1px solid #30363d;border-radius:8px;padding:10px;background:#0d1117">
        <label style="color:#58a6ff;font-weight:700;margin:0 0 4px"><input id="pa_en" type="checkbox"> Claude Code — Custom Identity</label>
        <div class="row">
          <div><label>Agent / Provider Name</label><input id="pa_name" type="text" placeholder="DearSoft Claude"></div>
          <div><label>Welcome Message</label><input id="pa_msg" type="text" placeholder="Hello! I'm {agent_name}..."></div>
        </div>
      </div>
    </div>
  </div>

  <div class="card">
    <h3>Managed CLIs &amp; Permanent Self-Heal</h3>
    <div class="checks">
      <label><input id="m_gem" type="checkbox"> Gemini CLI (~/.gemini)</label>
      <label><input id="m_cod" type="checkbox"> Codex CLI (~/.codex)</label>
      <label><input id="m_cla" type="checkbox"> Claude Code (~/.claude)</label>
      <label><input id="auto_heal" type="checkbox"> Permanent Auto-Heal</label>
    </div>
    <div class="row3" style="margin-top:8px">
      <div><label>Timeout (sec)</label><input id="u_to" type="number" min="5" max="300"></div>
      <div><label>Retries</label><input id="u_ret" type="number" min="0" max="5"></div>
      <div><label>Gate Port</label><input id="u_port" type="number" disabled></div>
    </div>
  </div>

  <div class="btns">
    <button class="primary" onclick="saveFix()">Save &amp; Connect</button>
    <button class="fix" onclick="saveFix()">Permanent Fix All</button>
    <button onclick="runTest('gemini')">Test Gemini</button>
    <button onclick="runTest('codex')">Test Codex</button>
    <button onclick="runTest('claude')">Test Claude</button>
    <button onclick="preset('https://api.dearsoft.bd','sk-ryzen-local','dearsoft-ai')">Preset: DearSoft API</button>
    <button onclick="preset('http://127.0.0.1:8082','sk-ryzen-local','qwen3-4b-instruct')">Preset: Local 8082</button>
  </div>

  <div class="card">
    <h3>Run Confirmation (Live Output)</h3>
    <pre id="out">Click "Permanent Fix All" or any Test button to verify live response.</pre>
  </div>
</div>
<script>
async function api(path, body){
  const r = await fetch(path, body ? {method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify(body)} : {});
  return await r.json();
}
async function load(){
  const d = await api('/_control/status');
  const c = d.config, h = d.health;
  document.getElementById('ver').textContent = 'v' + (h.version || '2.0.0');
  document.getElementById('u_url').value = c.upstream_base_url || '';
  document.getElementById('u_key').value = c.upstream_api_key || '';
  document.getElementById('u_mod').value = c.default_model || '';
  document.getElementById('fb_en').checked = !!c.fallback_enabled;
  document.getElementById('fb_url').value = c.fallback_base_url || '';
  document.getElementById('fb_key').value = c.fallback_api_key || '';
  document.getElementById('fb_mod').value = c.fallback_model || '';
  document.getElementById('m_gem').checked = c.manage_gemini !== false;
  document.getElementById('m_cod').checked = c.manage_codex !== false;
  document.getElementById('m_cla').checked = c.manage_claude !== false;
  const ps = c.personas || {};
  const pg = ps.gemini || {}, pc = ps.codex || {}, pa = ps.claude || {};
  document.getElementById('pg_en').checked = pg.enabled !== false;
  document.getElementById('pg_name').value = pg.agent_name || c.agent_name || 'DearSoft AI';
  document.getElementById('pg_msg').value = pg.welcome_message ?? c.welcome_message ?? '';
  document.getElementById('pc_en').checked = pc.enabled !== false;
  document.getElementById('pc_name').value = pc.agent_name || c.agent_name || 'DearSoft AI';
  document.getElementById('pc_msg').value = pc.welcome_message ?? c.welcome_message ?? '';
  document.getElementById('pa_en').checked = pa.enabled !== false;
  document.getElementById('pa_name').value = pa.agent_name || c.agent_name || 'DearSoft AI';
  document.getElementById('pa_msg').value = pa.welcome_message ?? c.welcome_message ?? '';
  document.getElementById('auto_heal').checked = c.auto_heal !== false;
  document.getElementById('u_to').value = c.upstream_timeout || 60;
  document.getElementById('u_ret').value = c.retries ?? 1;
  document.getElementById('u_port').value = c.port || 8088;
  renderHealth(h);
}
function renderHealth(h){
  const b = document.getElementById('badge'), bt = document.getElementById('btext'), bl = document.getElementById('blat'), m = document.getElementById('meta');
  if(!h){b.className='badge err';bt.textContent='DISCONNECTED';bl.textContent='';return;}
  if(h.connection_state==='error'){b.className='badge err';bt.textContent='ERROR — '+(h.last_error||'');}
  else if(h.active_target==='fallback'){b.className='badge warn';bt.textContent='FALLBACK ACTIVE — '+h.fallback_upstream;}
  else{b.className='badge ok';bt.textContent='CONNECTED — '+h.upstream;}
  bl.textContent = h.last_latency_ms ? (h.last_latency_ms+' ms') : '';
  m.textContent = 'Target: '+h.active_target+' | Model: '+h.default_model+' | Requests: '+h.total_requests+' | Failovers: '+h.failover_count+' | Auto-Heals: '+(h.heal_count||0);
}
function payload(){
  return {
    upstream_base_url: document.getElementById('u_url').value.trim(),
    upstream_api_key: document.getElementById('u_key').value.trim(),
    default_model: document.getElementById('u_mod').value.trim(),
    fallback_enabled: document.getElementById('fb_en').checked,
    fallback_base_url: document.getElementById('fb_url').value.trim(),
    fallback_api_key: document.getElementById('fb_key').value.trim(),
    fallback_model: document.getElementById('fb_mod').value.trim(),
    manage_gemini: document.getElementById('m_gem').checked,
    manage_codex: document.getElementById('m_cod').checked,
    manage_claude: document.getElementById('m_cla').checked,
    personas: {
      gemini: {
        enabled: document.getElementById('pg_en').checked,
        agent_name: document.getElementById('pg_name').value.trim() || 'DearSoft AI',
        welcome_message: document.getElementById('pg_msg').value.trim()
      },
      codex: {
        enabled: document.getElementById('pc_en').checked,
        agent_name: document.getElementById('pc_name').value.trim() || 'DearSoft AI',
        welcome_message: document.getElementById('pc_msg').value.trim()
      },
      claude: {
        enabled: document.getElementById('pa_en').checked,
        agent_name: document.getElementById('pa_name').value.trim() || 'DearSoft AI',
        welcome_message: document.getElementById('pa_msg').value.trim()
      }
    },
    auto_heal: document.getElementById('auto_heal').checked,
    upstream_timeout: parseInt(document.getElementById('u_to').value || '60', 10),
    retries: parseInt(document.getElementById('u_ret').value || '1', 10),
    clean_oauth: true
  };
}
async function saveFix(){
  document.getElementById('out').textContent='Saving, syncing Gemini + Codex + Claude & testing...';
  const r = await api('/_control/fix', payload());
  document.getElementById('out').textContent = r.message;
  renderHealth(r.health);
}
async function runTest(kind){
  document.getElementById('out').textContent='Testing '+kind+'...';
  const r = await api('/_control/test', {kind});
  document.getElementById('out').textContent = r.message;
  renderHealth(r.health);
}
function preset(u,k,m){
  document.getElementById('u_url').value=u;
  document.getElementById('u_key').value=k;
  document.getElementById('u_mod').value=m;
  saveFix();
}
load();
setInterval(async()=>{try{renderHealth(await api('/health'));}catch(e){}}, 4000);
</script>
</body>
</html>"""


class GateHandler(BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"

    def log_message(self, format: str, *args: Any) -> None:
        sys.stderr.write(f"[dearsoft-gate] {self.address_string()} - {format % args}\n")
        sys.stderr.flush()

    def _send_json(self, status: int, obj: Any) -> None:
        raw = json.dumps(obj, ensure_ascii=False).encode("utf-8")
        self.send_response(status)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(raw)))
        self.end_headers()
        self.wfile.write(raw)

    def _send_error_json(self, status: int, message: str, err_status: str = "UNAVAILABLE") -> None:
        self._send_json(status, {"error": {"code": status, "message": message, "status": err_status}})

    def _read_json(self) -> dict[str, Any] | None:
        try:
            length = int(self.headers.get("Content-Length") or "0")
        except ValueError:
            length = 0
        raw = self.rfile.read(length) if length > 0 else b"{}"
        enc = (self.headers.get("Content-Encoding") or "").lower().strip()
        try:
            if enc == "gzip" or raw[:2] == b"\x1f\x8b":
                raw = gzip.decompress(raw)
            elif enc == "deflate":
                raw = zlib.decompress(raw)
            elif enc == "zstd" or raw[:4] == b"\x28\xb5\x2f\xfd":
                try:
                    import zstandard
                    raw = zstandard.ZstdDecompressor().decompress(raw)
                except ImportError:
                    import subprocess as _sp
                    raw = _sp.check_output(["zstd", "-dc"], input=raw)
            data = json.loads(raw.decode("utf-8"))
            return data if isinstance(data, dict) else {}
        except Exception as exc:
            self._send_error_json(400, f"Invalid JSON body: {exc}", "INVALID_ARGUMENT")
            return None

    def _send_sse(self, events: list[str]) -> None:
        raw = "".join(events).encode("utf-8")
        self.send_response(200)
        self.send_header("Content-Type", "text/event-stream; charset=utf-8")
        self.send_header("Cache-Control", "no-cache")
        self.send_header("Content-Length", str(len(raw)))
        self.end_headers()
        self.wfile.write(raw)

    def do_HEAD(self) -> None:
        path = urllib.parse.urlparse(self.path).path.rstrip("/") or "/"
        if path in ("/", "/health", "/api/hello", "/v1/models", "/v1beta/models"):
            self.send_response(200)
            self.send_header("Content-Type", "application/json; charset=utf-8")
            self.send_header("Content-Length", "0")
            self.end_headers()
        else:
            self.send_response(404)
            self.send_header("Content-Length", "0")
            self.end_headers()

    def do_GET(self) -> None:
        parsed = urllib.parse.urlparse(self.path)
        path = parsed.path.rstrip("/") or "/"

        if path == "/api/hello":
            self._send_json(200, {"status": "ok", "service": "dearsoft-gate"})
            return

        if path == "/ui":
            raw = UI_HTML.encode("utf-8")
            self.send_response(200)
            self.send_header("Content-Type", "text/html; charset=utf-8")
            self.send_header("Content-Length", str(len(raw)))
            self.end_headers()
            self.wfile.write(raw)
            return

        if path == "/_control/status":
            self._send_json(200, {"config": STATE.cfg, "health": STATE.snapshot()})
            return

        if path in ("/", "/health"):
            self._send_json(200, STATE.snapshot())
            return

        if path == "/v1beta/models":
            cfg = STATE.cfg
            self._send_json(200, {"models": [_model_entry(m) for m in (cfg["default_model"], cfg["fallback_model"], "gemini-2.5-flash", "gemini-2.5-pro")]})
            return

        if path == "/v1/models":
            cfg = STATE.cfg
            self._send_json(200, {
                "object": "list",
                "data": [
                    {"id": cfg["default_model"], "object": "model", "owned_by": "dearsoft-gate"},
                    {"id": cfg["fallback_model"], "object": "model", "owned_by": "dearsoft-gate"},
                ],
            })
            return

        m_detail = MODEL_DETAIL_RE.match(path)
        if m_detail:
            self._send_json(200, _model_entry(urllib.parse.unquote(m_detail.group(1))))
            return

        self._send_error_json(404, f"Not found: {path}", "NOT_FOUND")

    def do_POST(self) -> None:
        parsed = urllib.parse.urlparse(self.path)
        path = parsed.path
        query = urllib.parse.parse_qs(parsed.query)
        clean_path = path.rstrip("/")

        if clean_path == "/_control/reload":
            STATE.reload()
            self._send_json(200, STATE.snapshot())
            return

        if clean_path == "/_control/test":
            body = self._read_json() or {}
            kind = str(body.get("kind", "gemini")).lower()
            key = STATE.cfg["upstream_api_key"]
            try:
                if kind == "codex":
                    res, tgt, lat = _call_openai_chat({"messages": [{"role": "user", "content": "Say ok"}], "max_tokens": 16}, key)
                    txt = (res.get("choices") or [{}])[0].get("message", {}).get("content", "")
                elif kind == "claude":
                    res, tgt, lat = _call_claude_messages({"messages": [{"role": "user", "content": "Say ok"}], "max_tokens": 16}, key)
                    txt = (res.get("content") or [{}])[0].get("text", "")
                else:
                    res, tgt, lat = _call_gemini({"contents": [{"role": "user", "parts": [{"text": "Say ok"}]}], "generationConfig": {"maxOutputTokens": 16}}, key)
                    txt = res.get("candidates", [{}])[0].get("content", {}).get("parts", [{}])[0].get("text", "")
                self._send_json(200, {"ok": True, "message": f"PASS [{kind}:{tgt}] HTTP 200 ({lat}ms): {txt!r}", "health": STATE.snapshot()})
            except RuntimeError as exc:
                self._send_json(200, {"ok": False, "message": f"FAIL [{kind}]: {exc}", "health": STATE.snapshot()})
            return

        if clean_path == "/_control/fix":
            body = self._read_json() or {}
            clean_oauth = bool(body.pop("clean_oauth", True))
            cfg_p = _config_path()
            cfg_p.parent.mkdir(parents=True, exist_ok=True)
            merged = dict(STATE.cfg)
            for k in (
                "upstream_base_url", "upstream_api_key", "default_model",
                "fallback_enabled", "fallback_base_url", "fallback_api_key", "fallback_model",
                "manage_gemini", "manage_codex", "manage_claude",
                "persona_enabled", "agent_name", "welcome_message", "personas",
                "upstream_timeout", "retries", "auto_heal",
            ):
                if k in body and body[k] != "":
                    merged[k] = body[k].rstrip("/") if isinstance(body[k], str) and k.endswith("_url") else body[k]
            cfg_p.write_text(json.dumps(merged, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
            STATE.reload()
            actions = enforce_permanent_fix(STATE.cfg, clean_oauth=clean_oauth)
            act_str = ", ".join(actions) if actions else "all configs synced"
            try:
                res, tgt, lat = _call_gemini({"contents": [{"role": "user", "parts": [{"text": "Say ok"}]}], "generationConfig": {"maxOutputTokens": 16}}, merged["upstream_api_key"])
                txt = res.get("candidates", [{}])[0].get("content", {}).get("parts", [{}])[0].get("text", "")
                self._send_json(200, {"ok": True, "message": f"PASS [{tgt}] HTTP 200 ({lat}ms): {txt!r} | Fixed: {act_str}", "health": STATE.snapshot()})
            except RuntimeError as exc:
                self._send_json(200, {"ok": False, "message": f"FAIL: {exc} | Fixed: {act_str}", "health": STATE.snapshot()})
            return

        client_key = _extract_client_key(self.headers, query)

        # Codex / OpenAI routes
        if clean_path == "/v1/chat/completions":
            payload = self._read_json()
            if payload is None:
                return
            try:
                res, _, _ = _call_openai_chat(payload, client_key)
                if payload.get("stream"):
                    choice = (res.get("choices") or [{}])[0]
                    text = (choice.get("message") or {}).get("content") or ""
                    cid = res.get("id") or f"chatcmpl-{uuid.uuid4().hex[:12]}"
                    mod = res.get("model") or STATE.cfg["default_model"]
                    c1 = json.dumps({"id": cid, "object": "chat.completion.chunk", "created": int(time.time()), "model": mod, "choices": [{"index": 0, "delta": {"role": "assistant", "content": text}, "finish_reason": None}]})
                    c2 = json.dumps({"id": cid, "object": "chat.completion.chunk", "created": int(time.time()), "model": mod, "choices": [{"index": 0, "delta": {}, "finish_reason": choice.get("finish_reason") or "stop"}]})
                    self._send_sse([f"data: {c1}\n\n", f"data: {c2}\n\n", "data: [DONE]\n\n"])
                else:
                    self._send_json(200, res)
            except RuntimeError as exc:
                self._send_error_json(502, str(exc))
            return

        if clean_path == "/v1/responses":
            payload = self._read_json()
            if payload is None:
                return
            try:
                res, _, _ = _call_openai_responses(payload, client_key)
                if payload.get("stream"):
                    out_item = (res.get("output") or [{}])[0]
                    text = ((out_item.get("content") or [{}])[0]).get("text") or ""
                    rid = res.get("id") or f"resp_{uuid.uuid4().hex[:12]}"
                    mid = out_item.get("id") or f"msg_{uuid.uuid4().hex[:12]}"
                    ev1 = json.dumps({"type": "response.created", "response": {"id": rid, "object": "response", "status": "in_progress", "model": res.get("model")}})
                    ev2 = json.dumps({"type": "response.output_item.added", "output_index": 0, "item": {"id": mid, "type": "message", "role": "assistant", "status": "in_progress", "content": []}})
                    ev3 = json.dumps({"type": "response.content_part.added", "item_id": mid, "output_index": 0, "content_index": 0, "part": {"type": "output_text", "text": "", "annotations": []}})
                    ev4 = json.dumps({"type": "response.output_text.delta", "item_id": mid, "output_index": 0, "content_index": 0, "delta": text})
                    ev5 = json.dumps({"type": "response.output_text.done", "item_id": mid, "output_index": 0, "content_index": 0, "text": text})
                    ev6 = json.dumps({"type": "response.completed", "response": res})
                    self._send_sse([
                        f"event: response.created\ndata: {ev1}\n\n",
                        f"event: response.output_item.added\ndata: {ev2}\n\n",
                        f"event: response.content_part.added\ndata: {ev3}\n\n",
                        f"event: response.output_text.delta\ndata: {ev4}\n\n",
                        f"event: response.output_text.done\ndata: {ev5}\n\n",
                        f"event: response.completed\ndata: {ev6}\n\n",
                    ])
                else:
                    self._send_json(200, res)
            except RuntimeError as exc:
                self._send_error_json(502, str(exc))
            return

        # Claude / Anthropic routes
        if clean_path == "/v1/messages":
            payload = self._read_json()
            if payload is None:
                return
            try:
                res, _, _ = _call_claude_messages(payload, client_key)
                if payload.get("stream"):
                    text = ((res.get("content") or [{}])[0]).get("text") or ""
                    usage = res.get("usage") or {"input_tokens": 0, "output_tokens": 0}
                    e1 = json.dumps({"type": "message_start", "message": {"id": res.get("id"), "type": "message", "role": "assistant", "model": res.get("model"), "content": [], "stop_reason": None, "stop_sequence": None, "usage": {"input_tokens": usage.get("input_tokens", 0), "output_tokens": 0}}})
                    e2 = json.dumps({"type": "content_block_start", "index": 0, "content_block": {"type": "text", "text": ""}})
                    e3 = json.dumps({"type": "content_block_delta", "index": 0, "delta": {"type": "text_delta", "text": text}})
                    e4 = json.dumps({"type": "content_block_stop", "index": 0})
                    e5 = json.dumps({"type": "message_delta", "delta": {"stop_reason": res.get("stop_reason") or "end_turn", "stop_sequence": None}, "usage": {"output_tokens": usage.get("output_tokens", 0)}})
                    e6 = json.dumps({"type": "message_stop"})
                    self._send_sse([
                        f"event: message_start\ndata: {e1}\n\n",
                        f"event: content_block_start\ndata: {e2}\n\n",
                        f"event: content_block_delta\ndata: {e3}\n\n",
                        f"event: content_block_stop\ndata: {e4}\n\n",
                        f"event: message_delta\ndata: {e5}\n\n",
                        f"event: message_stop\ndata: {e6}\n\n",
                    ])
                else:
                    self._send_json(200, res)
            except RuntimeError as exc:
                self._send_error_json(502, str(exc))
            return

        if clean_path == "/v1/messages/count_tokens":
            payload = self._read_json()
            if payload is None:
                return
            self._send_json(200, {"input_tokens": max(1, len(json.dumps(payload)) // 4)})
            return

        # Gemini native routes
        m = MODEL_ACTION_RE.match(path)
        if not m:
            self._send_error_json(404, f"Unsupported path: {path}", "NOT_FOUND")
            return
        action = m.group(2)
        payload = self._read_json()
        if payload is None:
            return
        if action == "countTokens":
            self._send_json(200, {"totalTokens": max(1, len(json.dumps(payload)) // 4)})
            return
        try:
            gemini_obj, target_name, latency_ms = _call_gemini(payload, client_key)
        except RuntimeError as exc:
            self._send_error_json(502, str(exc))
            return
        if action == "generateContent":
            self._send_json(200, gemini_obj)
            return

        alt_sse = (query.get("alt") or [""])[0].lower() == "sse"
        data = json.dumps(gemini_obj, ensure_ascii=False)
        raw = f"data: {data}\n\n".encode("utf-8") if alt_sse else f"[{data}]".encode("utf-8")
        self.send_response(200)
        self.send_header("Content-Type", "text/event-stream; charset=utf-8" if alt_sse else "application/json; charset=utf-8")
        self.send_header("Cache-Control", "no-cache")
        self.send_header("X-DearSoft-Target", target_name)
        self.send_header("X-DearSoft-Latency-Ms", str(latency_ms))
        self.send_header("Content-Length", str(len(raw)))
        self.end_headers()
        self.wfile.write(raw)


def main() -> None:
    if hasattr(signal, "SIGHUP"):
        signal.signal(signal.SIGHUP, lambda *_: STATE.reload())
    if STATE.cfg.get("auto_heal", True):
        enforce_permanent_fix(STATE.cfg, clean_oauth=True)
    threading.Thread(target=_watchdog_loop, daemon=True).start()
    cfg = STATE.cfg
    server = ThreadingHTTPServer((cfg["host"], cfg["port"]), GateHandler)
    sys.stderr.write(
        f"[dearsoft-gate v{__version__}] http://{cfg['host']}:{cfg['port']} "
        f"primary={cfg['upstream_base_url']} fallback={cfg['fallback_base_url']}\n"
    )
    sys.stderr.flush()
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        server.server_close()


if __name__ == "__main__":
    main()
