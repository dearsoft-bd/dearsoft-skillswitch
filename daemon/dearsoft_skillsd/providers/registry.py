"""Provider registry: CRUD + presets. API keys live only in the Keyring.

Wraps :class:`dearsoft_skillsd.store.Store` for persistence and
:class:`dearsoft_skillsd.auth_vault.AuthVault` for secret storage. No plaintext
keys ever touch SQLite or exported config files.
"""

from __future__ import annotations

import time
import urllib.request
from typing import Any, Dict, List, Optional

from ..store import Store
from ..auth_vault import AuthVault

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

    def add(self, spec: Dict[str, Any], api_key: Optional[str] = None) -> Dict[str, Any]:
        pid = spec.get("id") or f"{spec.get('protocol', 'custom')}-{int(time.time())}"
        keyring_ref = f"provider/{pid}"
        if api_key:
            self.vault.set_secret(keyring_ref, api_key)
        record = {
            "id": pid,
            "display_name": spec.get("display_name", pid),
            "protocol": spec.get("protocol", "openai-compatible"),
            "tier": spec.get("tier", "custom"),
            "base_url": spec["base_url"],
            "default_model": spec.get("default_model"),
            "models": spec.get("models", []),
            "keyring_ref": keyring_ref if api_key else None,
            "timeout_seconds": spec.get("timeout_seconds", 60),
            "daily_budget_usd": spec.get("daily_budget_usd", 0),
            "monthly_budget_usd": spec.get("monthly_budget_usd", 0),
            "enabled_apps": spec.get("enabled_apps", []),
            "priority": spec.get("priority", 100),
            "enabled": spec.get("enabled", True),
        }
        self.store.upsert_provider(record)
        return record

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
        req = urllib.request.Request(url)
        if key:
            req.add_header("Authorization", f"Bearer {key}")
        start = time.time()
        try:
            with urllib.request.urlopen(req, timeout=prov.get("timeout_seconds", 60)) as resp:
                body = resp.read()
            latency = int((time.time() - start) * 1000)
            models = []
            try:
                import json

                models = [m.get("id") for m in json.loads(body).get("data", [])][:50]
            except Exception:
                pass
            return {"id": provider_id, "status": "ready", "latency_ms": latency, "models": models}
        except urllib.error.HTTPError as exc:
            status = "auth_error" if exc.code in (401, 403) else "http_error"
            return {"id": provider_id, "status": status, "code": exc.code}
        except Exception as exc:
            return {"id": provider_id, "status": "unreachable", "detail": str(exc)}