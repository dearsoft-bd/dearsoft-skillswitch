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


def budget_allows(provider: Dict[str, Any]) -> bool:
    """Return whether a paid provider is eligible under its configured caps.

    Cost telemetry is not implemented yet, so a configured cap fails closed
    instead of pretending spend is zero.
    """
    try:
        daily = float(provider.get("daily_budget_usd") or 0)
        monthly = float(provider.get("monthly_budget_usd") or 0)
    except (TypeError, ValueError):
        return False

    if daily < 0 or monthly < 0:
        return False

    # No spending caps configured.
    if daily == 0 and monthly == 0:
        return True

    # Fail closed until real cost tracking is implemented.
    return False


class FallbackRouter:
    def __init__(self, index: IndexCache, store: Store, vault: AuthVault,
                 local_llm_url: str = "http://127.0.0.1:8081/v1") -> None:
        self.index = index
        self.store = store
        self.vault = vault
        self.local_llm_url = local_llm_url

    def route(self, task: str, model: Optional[str] = None) -> RouteResult:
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

        config = self.store.routing_config()
        mode = config.get("mode", "routing")
        active = self.store.active_provider()
        active_id = active["id"] if active else None
        providers = {p["id"]: p for p in self.store.list_providers() if p["enabled"]}

        if mode == "direct":
            candidates = [providers[active_id]] if active_id in providers else []
        elif mode == "aggregation":
            # Aggregated model IDs use the explicit dearsoft/<provider>/<model> form.
            selected_id = None
            selected_model = None
            if isinstance(model, str) and model.startswith("dearsoft/"):
                _, selected_id, selected_model = (model.split("/", 2) + [None])[:3]
            roster = config.get("aggregation", [])
            if selected_id in roster and selected_id in providers:
                candidates = [providers[selected_id]]
            elif active_id in roster and active_id in providers:
                candidates = [providers[active_id]]
            else:
                candidates = [providers[pid] for pid in roster if pid in providers][:1]
            if selected_model and candidates:
                candidates[0] = {**candidates[0], "default_model": selected_model}
        else:
            ordered_ids = config.get("queue") or [p["id"] for p in self._ordered()]
            candidates = [providers[pid] for pid in ordered_ids if pid in providers]

        # Direct and Aggregation deliberately make one selected attempt; Routing
        # follows the user's priority queue and falls over on provider errors.
        for prov in candidates:
            if prov["tier"] in ("paid-fallback", "paid") and not self._budget_ok(prov):
                continue
            out = self._chat(prov["base_url"], task, prov)
            if out is not None:
                self.store.record_metric("provider_call", task=task, provider_id=prov["id"])
                tier = 3 if prov["tier"] == "free" else 4
                return RouteResult(tier, prov["id"], f"{mode} mode", output=out)

        # Tier 5 — safe error
        return RouteResult(5, "error", "provider_unavailable")

    # -- helpers ---------------------------------------------------------
    def _ordered(self) -> List[Dict[str, Any]]:
        return sorted(self.store.list_providers(), key=lambda p: p.get("priority", 100))

    def _budget_ok(self, prov: Dict[str, Any]) -> bool:
        return budget_allows(prov)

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
