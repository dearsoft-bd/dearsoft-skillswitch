"""Authenticated loopback OpenAI/Anthropic-compatible provider gateway."""

from __future__ import annotations

import json
import secrets
import urllib.parse
import urllib.error
import urllib.request
from typing import Any, Dict, Optional, Tuple

from ..auth_vault import AuthVault
from ..store import Store
from .router import budget_allows


class ProviderGateway:
    def __init__(self, store: Store, vault: AuthVault) -> None:
        self.store = store
        self.vault = vault
        self._token = secrets.token_urlsafe(32)

    def token(self) -> str:
        return self._token

    def authorized(self, authorization: str, api_key: str = "") -> bool:
        token = self._token
        return authorization in ("Bearer " + token, "ApiKey " + token, token) or api_key == token

    @staticmethod
    def _client_protocol(path: str) -> Optional[str]:
        if path == "/v1/messages":
            return "anthropic-compatible"
        if path == "/v1/chat/completions":
            return "openai-compatible"
        return None

    @staticmethod
    def _upstream_url(base_url: str, path: str) -> str:
        base = base_url.rstrip("/")
        if base.endswith("/v1") and path.startswith("/v1/"):
            return base + path[3:]
        return base + path

    def models(self) -> Dict[str, Any]:
        config = self.store.routing_config()
        providers = {p["id"]: p for p in config["providers"]}
        if config["mode"] == "aggregation":
            ids = config["aggregation"]
        elif config["mode"] == "direct":
            ids = [config["default_provider_id"]] if config["default_provider_id"] else []
        else:
            ids = config["queue"][:1]
        result = []
        for provider_id in ids:
            provider = providers.get(provider_id)
            if not provider:
                continue
            if provider["protocol"] not in ("openai-compatible", "anthropic-compatible", "custom"):
                continue
            models = list(provider.get("models", []))
            if provider.get("default_model") and provider["default_model"] not in models:
                models.insert(0, provider["default_model"])
            for model in models:
                model_id = (
                    "dearsoft/" + provider_id + "/" + model
                    if config["mode"] == "aggregation"
                    else model
                )
                result.append({
                    "id": model_id,
                    "object": "model",
                    "owned_by": provider_id,
                    "display_name": provider["display_name"],
                })
        return {"object": "list", "data": result}

    def forward(
        self,
        path: str,
        payload: Dict[str, Any],
        headers_in: Dict[str, str],
    ) -> Tuple[int, Dict[str, str], bytes, Optional[str]]:
        config = self.store.routing_config()
        mode = config["mode"]
        protocol = self._client_protocol(path)
        if protocol is None:
            return 404, {"Content-Type": "application/json"}, b'{"error":"unsupported_gateway_path"}', None

        providers = {p["id"]: p for p in self.store.list_providers() if p["enabled"]}
        request_data = dict(payload)
        selected_model = str(request_data.get("model") or "")
        selected_id = None
        upstream_model = selected_model
        if mode == "aggregation":
            if selected_model.startswith("dearsoft/"):
                _, selected_id, upstream_model = (selected_model.split("/", 2) + [None])[:3]
                if selected_id not in config["aggregation"]:
                    return 400, {"Content-Type": "application/json"}, b'{"error":"model_not_in_aggregation_roster"}', None
            else:
                selected_id = config["default_provider_id"]
                if selected_id not in config["aggregation"]:
                    selected_id = next(iter(config["aggregation"]), None)
                if not selected_id:
                    return 503, {"Content-Type": "application/json"}, b'{"error":"aggregation_roster_empty"}', None
                provider = providers.get(selected_id)
                upstream_model = (provider or {}).get("default_model") or selected_model
        elif mode == "direct":
            selected_id = config["default_provider_id"]
            if not selected_id:
                return 503, {"Content-Type": "application/json"}, b'{"error":"select_a_provider_first"}', None

        if mode in ("direct", "aggregation"):
            ids = [selected_id] if selected_id else []
        else:
            ids = config["queue"]

        candidates = [
            providers[provider_id] for provider_id in ids
            if provider_id in providers and providers[provider_id]["protocol"] in (protocol, "custom")
        ]
        if not candidates:
            return 503, {"Content-Type": "application/json"}, b'{"error":"no_compatible_provider"}', None

        for provider in candidates:
            outgoing = dict(request_data)
            known_models = provider.get("models") or []
            selected = outgoing.get("model")
            if mode == "aggregation":
                outgoing["model"] = upstream_model or provider.get("default_model") or selected or ""
            elif not selected:
                outgoing["model"] = provider.get("default_model") or ""
            elif mode == "routing" and selected not in known_models:
                outgoing["model"] = provider.get("default_model") or selected
            body = json.dumps(outgoing, separators=(",", ":")).encode("utf-8")
            request_headers = {
                "Content-Type": "application/json",
                "Accept": headers_in.get("Accept", "application/json"),
            }
            for header in ("anthropic-version", "anthropic-beta", "openai-organization", "openai-project"):
                if headers_in.get(header):
                    request_headers[header] = headers_in[header]
            key_ref = provider.get("api_key_keyring_ref")
            key = self.vault.get_secret(key_ref) if key_ref else None
            if provider.get("tier") in ("paid", "paid-fallback"):
                if not budget_allows(provider):
                    if mode == "routing":
                        continue
                    return 402, {"Content-Type": "application/json"}, b'{"error":"provider_budget_exhausted"}', provider["id"]
                estimate = int(outgoing.get("max_tokens") or outgoing.get("max_completion_tokens") or 512)
                if not self._request_paid_permission(provider["display_name"], estimate):
                    return 403, {"Content-Type": "application/json"}, b'{"error":"paid_provider_permission_denied"}', provider["id"]
            if key:
                if protocol == "anthropic-compatible":
                    request_headers["x-api-key"] = key
                    request_headers.setdefault("anthropic-version", "2023-06-01")
                else:
                    request_headers["Authorization"] = "Bearer " + key
            request = urllib.request.Request(
                self._upstream_url(provider["base_url"], path),
                data=body,
                headers=request_headers,
                method="POST",
            )
            try:
                response = urllib.request.urlopen(request, timeout=provider.get("timeout_seconds", 60))
                self.store.record_metric("provider_call", provider_id=provider["id"])
                return response.status, dict(response.headers.items()), response.read(), provider["id"]
            except urllib.error.HTTPError as exc:
                status = exc.code
                response_headers = dict(exc.headers.items()) if exc.headers else {}
                response_body = exc.read()
                exc.close()
                if mode == "routing" and (status in (401, 403, 408, 429) or status >= 500):
                    continue
                return status, response_headers, response_body, provider["id"]
            except Exception:
                if mode != "routing":
                    return 502, {"Content-Type": "application/json"}, b'{"error":"upstream_unavailable"}', provider["id"]
        return 503, {"Content-Type": "application/json"}, b'{"error":"all_queued_providers_unavailable"}', None

    @staticmethod
    def _request_paid_permission(provider_name: str, estimate: int) -> bool:
        body = json.dumps({
            "app": "DearSoft provider gateway",
            "reason": "Send this request to " + provider_name,
            "est_tokens": min(max(estimate, 1), 100000),
        }).encode("utf-8")
        request = urllib.request.Request(
            "http://127.0.0.1:8766/api/permission/request?wait=1",
            data=body,
            headers={"Content-Type": "application/json", "Accept": "application/json"},
            method="POST",
        )
        try:
            with urllib.request.urlopen(request, timeout=125) as response:
                decision = json.loads(response.read())
            return decision.get("status") == "approved"
        except Exception:
            return False
