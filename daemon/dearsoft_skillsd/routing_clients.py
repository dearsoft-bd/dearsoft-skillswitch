"""Client config routing writers (M2d).

Points app client configs at the local routing gateway (mount path + gateway
access key + placeholder model) through the existing surgical writers, tracks
applied routing clients in daemon_settings, records crash-safe routing intents
and can restore every routed app back to direct card config.
"""

from __future__ import annotations

import json
import time
import uuid
from typing import Any, Dict, Optional
from urllib.parse import urlsplit

from .app_switching import AppSwitchService, restart_notice
from .gateway.aggregation import AggregationService
from .gateway.pipeline import RoutingConfigStore
from .writers import ProviderTarget, WriterError

ROUTING_APP_MOUNTS: Dict[str, str] = {
    "claude": "/claude",
    "claude-desktop": "/claude-desktop",
    "codex": "/codex/v1",
    "gemini": "/gemini",
    "grokbuild": "/grokbuild/v1",
    "agy": "/agy",
}
ROUTING_APPS = tuple(ROUTING_APP_MOUNTS)

ROUTING_APP_FORMATS: Dict[str, str] = {
    "claude": "anthropic_messages",
    "claude-desktop": "anthropic_messages",
    "codex": "openai_responses",
    "gemini": "gemini_native",
    "grokbuild": "openai_responses",
    "agy": "gemini_native",
}

ROUTING_PLACEHOLDER_MODELS: Dict[str, str] = {
    "claude": "claude-sonnet-4-5",
    "claude-desktop": "claude-sonnet-4-5",
    "codex": "gpt-5",
    "gemini": "gemini-2.5-pro",
    "grokbuild": "grok-4",
    "agy": "gemini-2.5-pro",
}

ROUTED_CLIENTS_KEY = "gateway.routing_clients"
LOOPBACK_HOSTS = ("127.0.0.1", "localhost", "::1")


def validate_loopback_address(address: Any) -> str:
    if not isinstance(address, str) or not address.strip():
        raise ValueError("address is required")
    parsed = urlsplit(address.strip())
    if parsed.scheme != "http":
        raise ValueError("address must use http://")
    if parsed.hostname not in LOOPBACK_HOSTS:
        raise ValueError("address must be a loopback URL")
    if parsed.username or parsed.password:
        raise ValueError("address cannot include credentials")
    if parsed.query or parsed.fragment:
        raise ValueError("address cannot include query parameters or fragments")
    if parsed.path not in ("", "/"):
        raise ValueError("address must not include a path")
    try:
        port = parsed.port
    except ValueError:
        raise ValueError("address port is invalid") from None
    if port is not None and not 1024 <= port <= 65535:
        raise ValueError("address port must be between 1024 and 65535")
    return f"http://{parsed.netloc}"


def build_routing_target(
    app_id: str,
    address: str,
    access_key: str,
    model: Optional[str] = None,
) -> ProviderTarget:
    if app_id not in ROUTING_APP_MOUNTS:
        raise ValueError(f"app_does_not_support_routing: {app_id}")
    if not isinstance(access_key, str) or not access_key.strip():
        raise ValueError("gateway access key is required")
    clean_address = address.rstrip("/")
    base_url = clean_address + ROUTING_APP_MOUNTS[app_id]
    chosen_model = (
        str(model).strip()
        if isinstance(model, str) and model.strip()
        else ROUTING_PLACEHOLDER_MODELS[app_id]
    )
    settings: Dict[str, Any] = {
        "upstream_format": ROUTING_APP_FORMATS[app_id],
    }
    if app_id == "claude-desktop":
        settings["claude_desktop_models"] = [chosen_model]
    return ProviderTarget(
        app_id=app_id,
        name="DearSoft Local Routing",
        kind="api_key",
        card_id=None,
        base_url=base_url,
        api_key=access_key.strip(),
        default_model=chosen_model,
        settings=settings,
    )


def _sanitize_result(result: Any) -> Dict[str, Any]:
    if not isinstance(result, dict):
        return {"ok": bool(result)}
    safe = dict(result)
    preview = safe.get("preview")
    if isinstance(preview, list):
        cleaned = []
        for item in preview:
            if isinstance(item, dict):
                cleaned.append(
                    {
                        key: item.get(key)
                        for key in ("path", "label", "changed", "fingerprint")
                        if key in item
                    }
                )
        safe["preview"] = cleaned
    elif "preview" in safe:
        safe["preview"] = None
    files = safe.get("files")
    if isinstance(files, list):
        cleaned_files = []
        for item in files:
            if isinstance(item, dict):
                cleaned_files.append(
                    {
                        key: item.get(key)
                        for key in ("path", "label", "changed", "fingerprint")
                        if key in item
                    }
                )
        safe["files"] = cleaned_files
    return safe


class RoutingClientService:
    def __init__(
        self,
        store: Any,
        cards: Any,
        vault: Any = None,
        *,
        switcher: Optional[AppSwitchService] = None,
        home: Optional[Any] = None,
        platform: Optional[str] = None,
        env: Optional[Dict[str, str]] = None,
    ) -> None:
        self.store = store
        self.cards = cards
        self.vault = vault
        self.routes = RoutingConfigStore(store, cards=cards)
        self._aggregation = AggregationService(cards, routes=self.routes)
        self.switcher = switcher or AppSwitchService(
            store,
            vault=vault,
            cards=cards,
            home=home,
            platform=platform,
            env=env,
        )

    # -- routing client registry ----------------------------------------

    def _read_routed(self) -> Dict[str, Dict[str, Any]]:
        with self.store._lock:
            row = self.store._conn.execute(
                "SELECT value FROM daemon_settings WHERE key=?",
                (ROUTED_CLIENTS_KEY,),
            ).fetchone()
        if row is None:
            return {}
        try:
            value = json.loads(row["value"] or "{}")
        except (TypeError, ValueError):
            value = {}
        return value if isinstance(value, dict) else {}

    def _write_routed(self, routed: Dict[str, Dict[str, Any]]) -> None:
        with self.store._lock:
            self.store._conn.execute(
                "INSERT INTO daemon_settings (key, value) VALUES (?,?) "
                "ON CONFLICT(key) DO UPDATE SET value=excluded.value",
                (ROUTED_CLIENTS_KEY, json.dumps(routed, ensure_ascii=False)),
            )
            self.store._conn.commit()

    def routed_apps(self) -> Dict[str, Dict[str, Any]]:
        return self._read_routed()

    def status(self) -> Dict[str, Any]:
        routed = self._read_routed()
        return {"routed": routed, "apps": sorted(routed.keys())}

    # -- routing intents -------------------------------------------------

    def _create_intent(self, app_id: str, target: ProviderTarget) -> str:
        intent_id = "ri-" + uuid.uuid4().hex[:16]
        now = time.time()
        payload = {
            "app_id": app_id,
            "base_url": target.base_url,
            "model": target.default_model,
        }
        with self.store._lock:
            self.store._conn.execute(
                """INSERT INTO routing_intents
                   (id, app_id, kind, payload_json, state, created_at, updated_at)
                   VALUES (?,?,?,?,?,?,?)""",
                (
                    intent_id,
                    app_id,
                    "routing_client_apply",
                    json.dumps(payload, ensure_ascii=False),
                    "pending",
                    now,
                    now,
                ),
            )
            self.store._conn.commit()
        return intent_id

    def _update_intent(self, intent_id: str, state: str) -> None:
        with self.store._lock:
            self.store._conn.execute(
                "UPDATE routing_intents SET state=?, updated_at=? WHERE id=?",
                (state, time.time(), intent_id),
            )
            self.store._conn.commit()

    def intents(self, app_id: Optional[str] = None) -> list:
        with self.store._lock:
            if app_id:
                rows = self.store._conn.execute(
                    "SELECT * FROM routing_intents WHERE app_id=? ORDER BY created_at DESC",
                    (app_id,),
                ).fetchall()
            else:
                rows = self.store._conn.execute(
                    "SELECT * FROM routing_intents ORDER BY created_at DESC"
                ).fetchall()
        result = []
        for row in rows:
            item = dict(row)
            try:
                item["payload"] = json.loads(item.pop("payload_json", None) or "{}")
            except (TypeError, ValueError):
                item["payload"] = {}
            result.append(item)
        return result

    # -- apply / restore ------------------------------------------------

    def apply(
        self,
        app_id: str,
        address: str,
        access_key: str,
        *,
        model: Optional[str] = None,
        dry_run: bool = False,
    ) -> Dict[str, Any]:
        if app_id not in ROUTING_APP_MOUNTS:
            raise ValueError(f"app_does_not_support_routing: {app_id}")
        clean_address = validate_loopback_address(address)
        target = build_routing_target(
            app_id, clean_address, access_key, model=model
        )
        try:
            state = self.cards.get_state(app_id) or {}
            mode = state.get("mode") or "direct"
        except Exception:  # noqa: BLE001
            mode = "direct"
        pending_model_mapping: Optional[Dict[str, str]] = None
        if mode == "aggregation":
            if app_id == "claude":
                env = self._aggregation.claude_env(app_id)
                if env:
                    target.settings["env"] = env
                    default_id = self._aggregation.default_model_id(app_id)
                    if default_id:
                        target.default_model = default_id
            elif app_id == "claude-desktop":
                publication = self._aggregation.claude_desktop_publication(app_id)
                if publication["models"]:
                    target.settings["claude_desktop_models"] = publication["models"]
                    target.default_model = publication["models"][0]
                    pending_model_mapping = publication["mapping"]
            elif app_id == "codex":
                mappings = self._aggregation.codex_model_mappings(app_id)
                if mappings:
                    target.settings["model_mappings"] = mappings
                    default_id = self._aggregation.default_model_id(app_id)
                    if default_id:
                        target.default_model = default_id
            else:
                default_id = self._aggregation.default_model_id(app_id)
                if default_id:
                    target.default_model = default_id
        intent_id: Optional[str] = None
        if not dry_run:
            intent_id = self._create_intent(app_id, target)
        writer = self.switcher._writer(app_id)
        try:
            result = writer.switch(
                target,
                journal=self.switcher.journal,
                dry_run=dry_run,
            )
        except Exception:
            if intent_id is not None:
                self._update_intent(intent_id, "failed")
            raise
        ok = bool(result.get("ok", False))
        if ok and not dry_run and pending_model_mapping:
            existing = self.routes.get_settings(app_id).get("model_mapping")
            merged = dict(existing) if isinstance(existing, dict) else {}
            merged.update(pending_model_mapping)
            self.routes.update_settings(app_id, {"model_mapping": merged})
        if not dry_run:
            self._update_intent(intent_id or "", "done" if ok else "failed")
            if ok:
                routed = self._read_routed()
                routed[app_id] = {
                    "address": clean_address,
                    "base_url": target.base_url,
                    "model": target.default_model,
                    "intent_id": intent_id,
                    "updated_at": time.time(),
                }
                self._write_routed(routed)
        return {
            "ok": ok,
            "app_id": app_id,
            "dry_run": bool(dry_run),
            "routing": {
                "address": clean_address,
                "base_url": target.base_url,
                "model": target.default_model,
            },
            "intent_id": intent_id,
            "result": _sanitize_result(result),
            "restart_notice": restart_notice(app_id),
        }

    def switch_all_direct(self) -> Dict[str, Any]:
        routed = self._read_routed()
        remaining = dict(routed)
        results: Dict[str, Dict[str, Any]] = {}
        for app_id in list(routed.keys()):
            try:
                state = self.cards.get_state(app_id)
                card_id = state.get("active_card_id") or state.get(
                    "direct_card_id"
                )
                card = self.cards.get_card(card_id) if card_id else None
                if card is not None:
                    switched = self.switcher.switch(app_id, card_id)
                    detail = {
                        "ok": bool(switched.get("ok")),
                        "mode": "direct",
                        "card_id": card_id,
                        "restart_notice": switched.get("restart_notice"),
                    }
                else:
                    switched = self.switcher.switch_official(app_id)
                    detail = {
                        "ok": bool(switched.get("ok")),
                        "mode": "official",
                        "card_id": None,
                        "restart_notice": switched.get("restart_notice"),
                    }
                results[app_id] = detail
                if detail["ok"]:
                    remaining.pop(app_id, None)
            except Exception as exc:  # noqa: BLE001
                results[app_id] = {"ok": False, "error": str(exc)}
        self._write_routed(remaining)
        return {
            "ok": all(item.get("ok") for item in results.values()),
            "results": results,
            "remaining": sorted(remaining.keys()),
        }


__all__ = [
    "LOOPBACK_HOSTS",
    "ROUTED_CLIENTS_KEY",
    "ROUTING_APPS",
    "ROUTING_APP_FORMATS",
    "ROUTING_APP_MOUNTS",
    "ROUTING_PLACEHOLDER_MODELS",
    "RoutingClientService",
    "build_routing_target",
    "validate_loopback_address",
]
