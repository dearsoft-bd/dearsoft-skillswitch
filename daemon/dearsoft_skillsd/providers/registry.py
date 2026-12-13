"""Provider registry: CRUD + presets. API keys live only in the Keyring.

Wraps :class:`dearsoft_skillsd.store.Store` for persistence and
:class:`dearsoft_skillsd.auth_vault.AuthVault` for secret storage. No plaintext
keys ever touch SQLite or exported config files.
"""

from __future__ import annotations

import time
import math
import re
import urllib.request
from urllib.parse import urlsplit
from typing import Any, Dict, List, Optional

from ..store import Store
from ..auth_vault import AuthVault

_PROVIDER_ID = re.compile(r"^[a-z0-9][a-z0-9._-]{0,63}$")
_PROTOCOLS = {"openai-compatible", "anthropic-compatible", "gemini", "custom"}
_TIERS = {"local", "free", "paid-fallback", "paid", "custom"}
_APPS = {"vscode", "claude", "codex", "gemini", "copilot", "opencode", "hermes", "cc-switch", "dearsoft-ai"}

# Built-in presets from the blueprint (keyless / BYOK).
PRESETS: Dict[str, Dict[str, Any]] = {
    "local-llamacpp": {
        "display_name": "Local llama.cpp", "protocol": "openai-compatible", "tier": "local",
        "base_url": "http://127.0.0.1:8081/v1", "default_model": "dearsoft-local-qwen2.5-3b",
        "models": ["dearsoft-local-qwen2.5-3b"], "priority": 10,
    },
    "openrouter-free": {
        "display_name": "OpenRouter Free", "protocol": "openai-compatible", "tier": "free",
        "base_url": "https://openrouter.ai/api/v1", "default_model": "meta-llama/llama-3.3-70b-instruct:free",
        "models": [], "priority": 30,
    },
    "nvidia-nim": {
        "display_name": "NVIDIA NIM", "protocol": "openai-compatible", "tier": "free",
        "base_url": "https://integrate.api.nvidia.com/v1", "default_model": "meta/llama-3.1-8b-instruct",
        "models": [], "priority": 30,
    },
    "deepseek": {
        "display_name": "DeepSeek", "protocol": "openai-compatible", "tier": "paid-fallback",
        "base_url": "https://api.deepseek.com/v1", "default_model": "deepseek-chat",
        "models": ["deepseek-chat", "deepseek-reasoner"], "priority": 40,
    },
    "openai": {
        "display_name": "OpenAI", "protocol": "openai-compatible", "tier": "paid-fallback",
        "base_url": "https://api.openai.com/v1", "default_model": "gpt-4o-mini",
        "models": ["gpt-4o-mini", "gpt-4o"], "priority": 50,
    },
}


class ProviderRegistry:
    def __init__(self, store: Store, vault: AuthVault) -> None:
        self.store = store
        self.vault = vault

    @staticmethod
    def normalize(spec: Dict[str, Any]) -> Dict[str, Any]:
        """Validate and normalize a profile before it reaches SQLite or Keyring."""
        if not isinstance(spec, dict):
            raise ValueError("provider profile must be an object")
        raw_id = spec.get("id")
        if raw_id is not None and not isinstance(raw_id, str):
            raise ValueError("provider id must be a string")
        pid = (raw_id if raw_id is not None else f"{spec.get('protocol', 'custom')}-{int(time.time())}").strip().lower()
        if not _PROVIDER_ID.fullmatch(pid):
            raise ValueError("provider id must use 1-64 lowercase letters, numbers, dots, underscores, or hyphens")
        raw_name = spec.get("display_name")
        if raw_name is not None and not isinstance(raw_name, str):
            raise ValueError("provider name must be a string")
        name = (raw_name if raw_name is not None else pid).strip()
        if not name or len(name) > 100:
            raise ValueError("provider name must be 1-100 characters")
        protocol = str(spec.get("protocol") or "openai-compatible")
        if protocol not in _PROTOCOLS:
            raise ValueError("unsupported provider protocol")
        tier = str(spec.get("tier") or "custom")
        if tier not in _TIERS:
            raise ValueError("unsupported provider tier")
        base_url = str(spec.get("base_url") or "").strip().rstrip("/")
        parsed = urlsplit(base_url)
        local_host = parsed.hostname in {"localhost", "127.0.0.1", "::1"}
        if (parsed.scheme != "https" and not (parsed.scheme == "http" and local_host)) or not parsed.hostname:
            raise ValueError("provider URL must use HTTPS, or HTTP on localhost")
        if parsed.username or parsed.password or parsed.query or parsed.fragment:
            raise ValueError("provider URL cannot contain credentials, query parameters, or a fragment")
        models = spec.get("models", [])
        if not isinstance(models, list) or len(models) > 100 or any(not isinstance(m, str) or not m.strip() or len(m) > 200 for m in models):
            raise ValueError("models must be a list of up to 100 non-empty names (200 characters max)")
        apps = spec.get("enabled_apps", [])
        if not isinstance(apps, list) or any(app not in _APPS for app in apps):
            raise ValueError("enabled_apps contains an unsupported application")
        def amount(key: str) -> float:
            value = spec.get(key, 0)
            try:
                number = float(value)
            except (TypeError, ValueError, OverflowError):
                raise ValueError(f"{key} must be a finite number between 0 and 1000000") from None
            if isinstance(value, bool) or not isinstance(value, (int, float)) or not math.isfinite(number) or number < 0 or number > 1_000_000:
                raise ValueError(f"{key} must be a finite number between 0 and 1000000")
            return number
        timeout = spec.get("timeout_seconds", 60)
        priority = spec.get("priority", 100)
        if isinstance(timeout, bool) or not isinstance(timeout, int) or not 1 <= timeout <= 180:
            raise ValueError("timeout_seconds must be an integer between 1 and 180")
        if isinstance(priority, bool) or not isinstance(priority, int) or not 0 <= priority <= 10000:
            raise ValueError("priority must be an integer between 0 and 10000")
        model = spec.get("default_model")
        if model is not None and (not isinstance(model, str) or len(model.strip()) > 200):
            raise ValueError("default_model must be at most 200 characters")
        if "enabled" in spec and not isinstance(spec["enabled"], bool):
            raise ValueError("enabled must be a boolean")
        return {
            "id": pid, "display_name": name, "protocol": protocol, "tier": tier,
            "base_url": base_url, "default_model": model.strip() if model else None,
            "models": list(dict.fromkeys(m.strip() for m in models)), "enabled_apps": list(dict.fromkeys(apps)),
            "timeout_seconds": timeout, "daily_budget_usd": amount("daily_budget_usd"),
            "monthly_budget_usd": amount("monthly_budget_usd"), "priority": priority,
            "enabled": bool(spec.get("enabled", True)),
        }

    @staticmethod
    def validate_api_key(api_key: Any) -> str:
        if not isinstance(api_key, str) or not api_key.strip() or len(api_key) > 4096 or "\n" in api_key or "\r" in api_key:
            raise ValueError("api_key must be a non-empty single-line value under 4096 characters")
        return api_key.strip()

    def add(self, spec: Dict[str, Any], api_key: Optional[str] = None) -> Dict[str, Any]:
        normalized = self.normalize(spec)
        pid = normalized["id"]
        keyring_ref = f"provider/{pid}"
        existing = next((p for p in self.store.list_providers() if p["id"] == pid), None)
        old_key = self.vault.get_secret(keyring_ref) if existing and existing.get("api_key_keyring_ref") else None
        clear_key = spec.get("clear_api_key", False)
        if not isinstance(clear_key, bool):
            raise ValueError("clear_api_key must be a boolean")
        if clear_key and api_key is not None:
            raise ValueError("api_key and clear_api_key cannot be used together")
        if api_key is not None:
            self.vault.set_secret(keyring_ref, self.validate_api_key(api_key))
        normalized["keyring_ref"] = keyring_ref if api_key is not None or (existing and existing.get("api_key_keyring_ref") and not clear_key) else None
        record = dict(normalized)
        try:
            self.store.upsert_provider(record)
        except Exception:
            if api_key is not None:
                if old_key is not None:
                    self.vault.set_secret(keyring_ref, old_key)
                else:
                    self.vault.delete_secret(keyring_ref)
            raise
        if clear_key:
            self.vault.delete_secret(keyring_ref)
        return dict(normalized)

    def add_preset(self, preset: str, api_key: Optional[str] = None) -> Dict[str, Any]:
        if preset not in PRESETS:
            raise KeyError(f"unknown preset: {preset}")
        spec = dict(PRESETS[preset])
        spec["id"] = preset
        return self.add(spec, api_key=api_key)

    def list(self) -> List[Dict[str, Any]]:
        return self.store.list_providers()

    def delete(self, provider_id: str) -> None:
        self.store.delete_provider(provider_id)
        self.vault.delete_secret(f"provider/{provider_id}")

    def test(self, provider_id: str) -> Dict[str, Any]:
        """Live probe: /v1/models with the stored key. Records latency + status."""
        prov = next((p for p in self.store.list_providers() if p["id"] == provider_id), None)
        if prov is None:
            return {"id": provider_id, "status": "not_found"}
        key = self.vault.get_secret(prov["api_key_keyring_ref"]) if prov.get("api_key_keyring_ref") else None
        url = prov["base_url"].rstrip("/") + "/models"
        headers = {"Accept": "application/json"}
        if key:
            if prov["protocol"] == "anthropic-compatible":
                headers["x-api-key"] = key
                headers["anthropic-version"] = "2023-06-01"
            elif prov["protocol"] == "gemini":
                headers["x-goog-api-key"] = key
            else:
                headers["Authorization"] = f"Bearer {key}"
        req = urllib.request.Request(url, headers=headers)
        start = time.time()
        try:
            with urllib.request.urlopen(req, timeout=prov.get("timeout_seconds", 60)) as resp:
                body = resp.read()
            latency = int((time.time() - start) * 1000)
            models = []
            try:
                import json

                catalog = json.loads(body)
                values = catalog.get("data", catalog.get("models", []))
                models = [m.get("id") or m.get("name", "").removeprefix("models/") for m in values if isinstance(m, dict)][:50]
            except Exception:
                pass
            return {"id": provider_id, "status": "ready", "latency_ms": latency, "models": models}
        except urllib.error.HTTPError as exc:
            status = "auth_error" if exc.code in (401, 403) else "http_error"
            return {"id": provider_id, "status": status, "code": exc.code}
        except Exception as exc:
            return {"id": provider_id, "status": "unreachable", "detail": str(exc)}
