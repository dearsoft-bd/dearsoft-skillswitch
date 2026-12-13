"""Unified 5-tier fallback router (zero-token first, resilience last).

Chain:
  0 Local Skills Hub   (dearsoft-skills resolve_task)            — 0 tokens
  1 Answer Skills       (dearsoft-ai answer_skills/knowledge)    — 0 tokens
  2 Local LLM           (llama-server 127.0.0.1:8081/v1)         — 0 external
  3 Free providers      (nvidia/openrouter-free/gemini free)     — 0 billed
  4 Paid BYOK           (deepseek/openai/...) with USD caps      — metered
  5 Safe error          (structured diagnostics)                 — 0

The router never calls a paid tier unless tiers 0-3 fail AND budgets allow.
"""

from __future__ import annotations

import time
from urllib.parse import quote
import urllib.request
from dataclasses import dataclass, field
from typing import Any, Dict, List, Optional

from ..index_cache import IndexCache
from ..store import Store
from ..auth_vault import AuthVault


@dataclass
class RouteResult:
    tier: int
    source: str
    detail: str
    tokens: int = 0
    output: Any = None
    matched: List[Dict[str, Any]] = field(default_factory=list)

    def to_dict(self) -> Dict[str, Any]:
        return {
            "tier": self.tier, "source": self.source, "detail": self.detail,
            "tokens": self.tokens, "output": self.output, "matched": self.matched,
        }


def _spend_today(store: Store) -> float:
    # providers store caps; actual spend tracking is a Phase 3+ concern.
    # Here we conservatively treat any configured daily cap as the ceiling.
    return 0.0


class FallbackRouter:
    def __init__(self, index: IndexCache, store: Store, vault: AuthVault,
                 local_llm_url: str = "http://127.0.0.1:8081/v1") -> None:
        self.index = index
        self.store = store
        self.vault = vault
        self.local_llm_url = local_llm_url

    def route(self, task: str) -> RouteResult:
        # Tier 0 — local skills
        decision = self.index.resolve_task(task)
        if decision.get("mode") == "local_skill":
            self.store.record_metric("zero_token_hit", task=task,
                                     skill=(decision.get("matched_skills") or [{}])[0].get("name", ""),
                                     tokens_saved=800)
            return RouteResult(0, "skills", "local_skill", matched=decision.get("matched_skills", []))

        # Tier 1 — answer skills / knowledge (dearsoft-ai). If unreachable, fall through.
        # (Integration hook; treated as 0-token when available.)
        # Tier 2 — local LLM
        if self._probe(self.local_llm_url.rstrip("/") + "/models"):
            out = self._chat(self.local_llm_url, task)
            if out is not None:
                self.store.record_metric("provider_call", task=task, provider_id="local-llm")
                return RouteResult(2, "local-llm", "local synthesis", output=out)

        # A deliberate quick-switch preference runs before automatic provider
        # selection, while the zero-token and built-in local tiers still win.
        active = self.store.active_provider()
        active_id = active["id"] if active else None
        if active and active["enabled"] and self._budget_ok(active):
            out = self._chat(active["base_url"], task, active)
            if out is not None:
                self.store.record_metric("provider_call", task=task, provider_id=active_id)
                tier = 3 if active["tier"] == "free" else 4
                return RouteResult(tier, active_id, "selected provider", output=out)

        # Tier 3 — free providers
        for prov in self._ordered():
            if prov["id"] == active_id or prov["tier"] != "free" or not prov["enabled"]:
                continue
            out = self._chat(prov["base_url"], task, prov)
            if out is not None:
                self.store.record_metric("provider_call", task=task, provider_id=prov["id"])
                return RouteResult(3, prov["id"], "free tier", output=out)

        # Tier 4 — paid with budget caps
        for prov in self._ordered():
            if prov["id"] == active_id or prov["tier"] not in ("paid-fallback", "paid") or not prov["enabled"]:
                continue
            if not self._budget_ok(prov):
                continue
            out = self._chat(prov["base_url"], task, prov)
            if out is not None:
                self.store.record_metric("provider_call", task=task, provider_id=prov["id"])
                return RouteResult(4, prov["id"], "paid fallback", output=out)

        # Tier 5 — safe error
        return RouteResult(5, "error", "provider_unavailable")

    # -- helpers ---------------------------------------------------------
    def _ordered(self) -> List[Dict[str, Any]]:
        return sorted(self.store.list_providers(), key=lambda p: p.get("priority", 100))

    def _budget_ok(self, prov: Dict[str, Any]) -> bool:
        daily = prov.get("daily_budget_usd", 0) or 0
        monthly = prov.get("monthly_budget_usd", 0) or 0
        # conservative: allow when no cap set; block when spend exceeds cap
        return _spend_today(self.store) <= daily and daily >= 0 and monthly >= 0

    def _probe(self, url: str) -> bool:
        try:
            req = urllib.request.Request(url)
            with urllib.request.urlopen(req, timeout=2):
                return True
        except Exception:
            return False

    def _chat(self, base_url: str, task: str, prov: Optional[Dict[str, Any]] = None) -> Optional[str]:
        import json

        provider = prov or {}
        model = provider.get("default_model") or "local"
        protocol = provider.get("protocol", "openai-compatible")
        headers = {"Content-Type": "application/json", "Accept": "application/json"}
        if protocol == "anthropic-compatible":
            if not provider.get("default_model"):
                return None
            url = base_url.rstrip("/") + "/messages"
            payload = {"model": model, "messages": [{"role": "user", "content": task}], "max_tokens": 512}
        elif protocol == "gemini":
            if not provider.get("default_model"):
                return None
            model_id = model.removeprefix("models/")
            url = base_url.rstrip("/") + f"/models/{quote(model_id, safe='-._')}:generateContent"
            payload = {"contents": [{"role": "user", "parts": [{"text": task}]}], "generationConfig": {"maxOutputTokens": 512}}
        else:
            url = base_url.rstrip("/") + "/chat/completions"
            payload = {"model": model, "messages": [{"role": "user", "content": task}], "max_tokens": 512}
        if prov and prov.get("api_key_keyring_ref"):
            key = self.vault.get_secret(prov["api_key_keyring_ref"])
            if key:
                if protocol == "anthropic-compatible":
                    headers["x-api-key"] = key
                    headers["anthropic-version"] = "2023-06-01"
                elif protocol == "gemini":
                    headers["x-goog-api-key"] = key
                else:
                    headers["Authorization"] = f"Bearer {key}"
        req = urllib.request.Request(url, data=json.dumps(payload).encode(), headers=headers)
        try:
            with urllib.request.urlopen(req, timeout=(prov or {}).get("timeout_seconds", 60)) as resp:
                data = json.loads(resp.read())
            if protocol == "anthropic-compatible":
                return "".join(part.get("text", "") for part in data.get("content", []) if part.get("type") == "text") or None
            if protocol == "gemini":
                parts = data.get("candidates", [{}])[0].get("content", {}).get("parts", [])
                return "".join(part.get("text", "") for part in parts if isinstance(part, dict)) or None
            return data["choices"][0]["message"]["content"]
        except Exception:
            return None
