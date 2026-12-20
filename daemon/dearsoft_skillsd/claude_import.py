"""Import Claude Code providers into Claude Desktop (M1a-15, parity A4).

Implements the documented import rules:

* existing Desktop cards with the same provider ID / already imported source
  card are never overwritten;
* providers whose models are Claude Desktop role IDs
  (``claude-sonnet-*`` / ``claude-opus-*`` / ``claude-haiku-*``) over a native
  Anthropic Messages endpoint import as direct mode;
* providers with ``ANTHROPIC_DEFAULT_SONNET_MODEL`` / ``OPUS`` / ``HAIKU``
  environment values, or non-role model names, or a non-Anthropic upstream
  format import as model-mapping mode when at least one mapping can be
  inferred (the writer then requires the local gateway, built in M2; until
  then switching such a card returns ``needs_routing``);
* a legacy ``[1M]`` model suffix is stripped and recorded as ``supports1m``;
* providers whose model mapping cannot be inferred are skipped;
* importing automatically creates the Claude Desktop Official card if it is
  missing.

Secrets are copied into each new card's own vault entry; previews never
contain API keys.
"""

from __future__ import annotations

import copy
from typing import Any, Dict, List, Optional, Tuple

from .app_providers import AppProviderStore
from .presets import build_card_payload
from .writers.claude_desktop import is_safe_model_id

ROLE_ENV_KEYS = {
    "sonnet": "ANTHROPIC_DEFAULT_SONNET_MODEL",
    "opus": "ANTHROPIC_DEFAULT_OPUS_MODEL",
    "haiku": "ANTHROPIC_DEFAULT_HAIKU_MODEL",
}
ROLE_SETTING_KEYS = {
    "sonnet": "sonnet_model",
    "opus": "opus_model",
    "haiku": "haiku_model",
}
ROLE_ORDER = ("sonnet", "opus", "haiku")
OFFICIAL_PRESET_ID = "claude-desktop:official"


def split_1m_suffix(value: Any) -> Tuple[str, bool]:
    text = str(value or "").strip()
    supports = False
    if text.lower().endswith("[1m]"):
        text = text[:-4].strip()
        supports = True
    return text, supports


def _child_mappings(target: Any, source: Dict[str, Any]) -> Dict[str, Dict[str, Any]]:
    settings = target.settings if isinstance(target.settings, dict) else {}
    items = settings.get("model_mappings")
    if not isinstance(items, list):
        items = source.get("model_mappings") or []
    result: Dict[str, Dict[str, Any]] = {}
    if isinstance(items, list):
        for item in items:
            if not isinstance(item, dict):
                continue
            role = item.get("role")
            if role in ROLE_ORDER and role not in result:
                result[role] = item
    return result


def _extract_model_plan(target: Any, source: Dict[str, Any]) -> Dict[str, Any]:
    settings = target.settings if isinstance(target.settings, dict) else {}
    env = settings.get("env") if isinstance(settings.get("env"), dict) else {}
    model_mapping = settings.get("model_mapping") if isinstance(settings.get("model_mapping"), dict) else {}
    child = _child_mappings(target, source)

    main_raw = (
        target.default_model
        or settings.get("model")
        or settings.get("default_model")
        or env.get("ANTHROPIC_MODEL")
    )
    if not main_raw:
        models = settings.get("models")
        if isinstance(models, list) and models:
            for item in models:
                if isinstance(item, str) and item.strip():
                    main_raw = item
                    break
    main_name = ""
    main_1m = False
    if main_raw:
        main_name, main_1m = split_1m_suffix(main_raw)

    roles: Dict[str, Dict[str, Any]] = {}
    for role in ROLE_ORDER:
        raw = (
            env.get(ROLE_ENV_KEYS[role])
            or settings.get(ROLE_SETTING_KEYS[role])
            or model_mapping.get(role)
        )
        child_item = child.get(role)
        child_supports = False
        child_display = ""
        if child_item:
            child_supports = bool(child_item.get("supports_1m"))
            child_display = str(child_item.get("display_name") or "")
            if not raw:
                raw = child_item.get("requested_model")
        if raw in (None, ""):
            continue
        name, suffix_1m = split_1m_suffix(raw)
        if not name:
            continue
        roles[role] = {
            "model": name,
            "supports_1m": bool(child_supports or suffix_1m),
            "display_name": child_display or name,
        }

    fmt = (
        settings.get("upstream_format")
        or source.get("upstream_format")
        or "anthropic_messages"
    )
    explicit_mapping = bool(roles)
    direct = False
    direct_models: List[Any] = []
    mapping_rows: List[Dict[str, Any]] = []

    if explicit_mapping:
        mode = "model_mapping"
    elif main_name and fmt in (None, "anthropic_messages") and is_safe_model_id(main_name):
        mode = "direct"
        direct = True
    elif main_name:
        mode = "model_mapping"
    else:
        return {"mode": None, "reason": "no_model"}

    if direct:
        if main_1m:
            direct_models = [{"name": main_name, "supports1m": True}]
        else:
            direct_models = [main_name]
    else:
        mapping: Dict[str, Dict[str, Any]] = dict(roles)
        if "sonnet" not in mapping and main_name:
            mapping["sonnet"] = {
                "model": main_name,
                "supports_1m": main_1m,
                "display_name": main_name,
            }
        if not mapping:
            return {"mode": None, "reason": "mapping_unavailable"}
        for position, role in enumerate(ROLE_ORDER):
            if role not in mapping:
                continue
            item = mapping[role]
            mapping_rows.append(
                {
                    "role": role,
                    "display_name": item["display_name"] or item["model"],
                    "requested_model": item["model"],
                    "supports_1m": bool(item["supports_1m"]),
                    "extras": {"imported_from": "claude"},
                    "position": position,
                }
            )
        roles = mapping

    return {
        "mode": mode,
        "direct": direct,
        "format": fmt or "anthropic_messages",
        "main_model": main_name,
        "direct_models": direct_models,
        "mapping_rows": mapping_rows,
        "mapping_dict": {role: item["model"] for role, item in roles.items()},
    }


class ClaudeImportService:
    def __init__(self, cards: AppProviderStore) -> None:
        self.cards = cards

    # -- shared context ---------------------------------------------------
    def _desktop_context(self) -> Dict[str, Any]:
        desktop_cards = self.cards.list_cards("claude-desktop")
        card_ids = {card["id"] for card in desktop_cards}
        provider_ids = {
            card["provider_id"] for card in desktop_cards if card.get("provider_id")
        }
        imported_from = set()
        for card in desktop_cards:
            settings = card.get("settings") or {}
            source_id = settings.get("imported_from_claude_card_id")
            if isinstance(source_id, str) and source_id:
                imported_from.add(source_id)
        has_official = any(
            card.get("kind") == "official"
            or card.get("preset_id") == OFFICIAL_PRESET_ID
            or card.get("name") == "Claude Desktop Official"
            for card in desktop_cards
        )
        return {
            "card_ids": card_ids,
            "provider_ids": provider_ids,
            "imported_from": imported_from,
            "has_official": has_official,
        }

    def _plan_source(
        self, source: Dict[str, Any], context: Dict[str, Any]
    ) -> Dict[str, Any]:
        source_id = source["id"]
        base_item: Dict[str, Any] = {"source_card_id": source_id, "name": source["name"]}
        if source.get("kind") == "official":
            return dict(base_item, action="skip", reason="official_source")
        if (
            source_id in context["imported_from"]
            or source_id in context["card_ids"]
            or (
                source.get("provider_id")
                and source["provider_id"] in context["provider_ids"]
            )
        ):
            return dict(base_item, action="skip", reason="already_exists")
        try:
            target = self.cards.resolve_target(source_id)
        except Exception:  # noqa: BLE001
            return dict(base_item, action="skip", reason="unresolvable")
        base_url = target.base_url or (
            (source.get("settings") or {}).get("base_url")
        )
        if not base_url:
            return dict(base_item, action="skip", reason="no_base_url")
        model_plan = _extract_model_plan(target, source)
        if model_plan.get("mode") is None:
            return dict(base_item, action="skip", reason=model_plan["reason"])

        direct = bool(model_plan["direct"])
        fmt = model_plan["format"]
        settings = copy.deepcopy(source.get("settings") or {})
        for key in (
            "credential_ref",
            "universal_id",
            "universal_provider_type",
            "claude_desktop_mode",
            "claude_desktop_models",
            "model_mapping",
            "model_mappings",
        ):
            settings.pop(key, None)
        env = settings.get("env")
        if isinstance(env, dict):
            for key in (
                "ANTHROPIC_MODEL",
                "ANTHROPIC_DEFAULT_SONNET_MODEL",
                "ANTHROPIC_DEFAULT_OPUS_MODEL",
                "ANTHROPIC_DEFAULT_HAIKU_MODEL",
                "ANTHROPIC_SMALL_FAST_MODEL",
            ):
                env.pop(key, None)
            if not env:
                settings.pop("env", None)
        settings["imported_from_claude_card_id"] = source_id

        default_model = model_plan["main_model"]
        if direct:
            settings["claude_desktop_models"] = copy.deepcopy(model_plan["direct_models"])
        else:
            settings["claude_desktop_mode"] = "proxy"
            settings["model_mapping"] = dict(model_plan["mapping_dict"])
            if not default_model:
                first = model_plan["mapping_rows"][0]["requested_model"]
                default_model = first

        payload: Dict[str, Any] = {
            "name": source["name"],
            "kind": "api_key",
            "category": source.get("category") or "custom",
            "notes": source.get("notes") or "",
            "homepage": source.get("homepage") or "",
            "icon": source.get("icon"),
            "upstream_format": fmt,
            "base_url": base_url,
            "full_url": bool(source.get("full_url", False)),
            "upstream_stream_mode": source.get("upstream_stream_mode") or "inherit",
            "settings": settings,
        }
        if default_model:
            payload["default_model"] = default_model
        if source.get("provider_id"):
            payload["provider_id"] = source["provider_id"]
        if source.get("preset_id"):
            payload["preset_id"] = source["preset_id"]
        if source.get("preset_snapshot") is not None:
            payload["preset_snapshot"] = source["preset_snapshot"]
        if target.api_key:
            payload["api_key"] = target.api_key
        if model_plan["mapping_rows"]:
            payload["model_mappings"] = model_plan["mapping_rows"]

        preview = dict(
            base_item,
            action="create",
            mode=model_plan["mode"],
            base_url=base_url,
            upstream_format=fmt,
            has_credential=bool(target.api_key),
            models=copy.deepcopy(model_plan["direct_models"]),
            mappings=copy.deepcopy(model_plan["mapping_rows"]),
        )
        return {"preview": preview, "payload": payload}

    def preview(self) -> Dict[str, Any]:
        context = self._desktop_context()
        sources = self.cards.list_cards("claude")
        items: List[Dict[str, Any]] = []
        for source in sources:
            planned = self._plan_source(source, context)
            if "preview" in planned:
                items.append(planned["preview"])
            else:
                items.append(planned)
        created_count = sum(1 for item in items if item["action"] == "create")
        skipped_count = len(items) - created_count
        return {
            "source_app": "claude",
            "target_app": "claude-desktop",
            "items": items,
            "create_count": created_count,
            "skip_count": skipped_count,
            "skipped": [
                item["source_card_id"] for item in items if item["action"] == "skip"
            ],
            "official": {
                "action": "skip" if context["has_official"] else "create",
                "preset_id": OFFICIAL_PRESET_ID,
            },
        }

    def apply(self) -> Dict[str, Any]:
        context = self._desktop_context()
        sources = self.cards.list_cards("claude")
        items: List[Dict[str, Any]] = []
        created: List[str] = []
        skipped: List[str] = []
        for source in sources:
            planned = self._plan_source(source, context)
            if "preview" not in planned:
                items.append(planned)
                skipped.append(source["id"])
                continue
            preview = planned["preview"]
            card = self.cards.create_card("claude-desktop", planned["payload"])
            preview = dict(preview, created_card_id=card["id"])
            items.append(preview)
            created.append(card["id"])
            context["card_ids"].add(card["id"])
            context["imported_from"].add(source["id"])
            if card.get("provider_id"):
                context["provider_ids"].add(card["provider_id"])

        official: Dict[str, Any] = {
            "action": "skip" if context["has_official"] else "create",
            "preset_id": OFFICIAL_PRESET_ID,
        }
        if not context["has_official"]:
            official_payload = build_card_payload("claude-desktop", "official")
            official_card = self.cards.create_card("claude-desktop", official_payload)
            official["card_id"] = official_card["id"]
            official["action"] = "create"
        return {
            "ok": True,
            "source_app": "claude",
            "target_app": "claude-desktop",
            "items": items,
            "created": created,
            "skipped": skipped,
            "official": official,
        }


__all__ = [
    "ClaudeImportService",
    "ROLE_ENV_KEYS",
    "ROLE_ORDER",
    "split_1m_suffix",
]
