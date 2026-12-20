"""Aggregation v2 model roster and client publication helpers (M2e).

Builds the prefixed aggregation model catalogue (``dearsoft/<card>/<model>``)
and projects it into client-specific shapes:

* Claude Code: ``ANTHROPIC_MODEL`` / default role env vars
* Codex: ``model_mappings`` consumed by ``CodexWriter`` -> model_catalog_json
* Claude Desktop: safe ``claude-*`` display aliases plus a route model mapping
"""

from __future__ import annotations

from typing import Any, Dict, List, Optional

from ..app_registry import APP_IDS
from .pipeline import RoutingConfigStore

AGGREGATION_PREFIX = "dearsoft/"

_DESKTOP_ALIASES = (
    "claude-sonnet-4-5",
    "claude-opus-4-1",
    "claude-haiku-4-5",
)
_DESKTOP_ALIAS_PREFIX = "claude-sonnet-4-5-"


def _card_models(card: Dict[str, Any]) -> List[str]:
    settings = card.get("settings") if isinstance(card.get("settings"), dict) else {}
    models: List[str] = []
    default_model = settings.get("default_model")
    if isinstance(default_model, str) and default_model and default_model not in models:
        models.append(default_model)
    for item in settings.get("models") or []:
        if isinstance(item, str) and item and item not in models:
            models.append(item)
    return models


class AggregationService:
    def __init__(self, cards: Any, routes: Optional[RoutingConfigStore] = None) -> None:
        self.cards = cards
        self.routes = routes or RoutingConfigStore(cards.store, cards=cards)

    def _validate_app(self, app_id: str) -> None:
        if app_id not in APP_IDS:
            raise KeyError("app_not_found")

    def _enabled_cards(self, app_id: str) -> List[Dict[str, Any]]:
        return self.cards.list_cards(app_id, enabled=True)

    def _roster(self, app_id: str) -> List[Dict[str, Any]]:
        self._validate_app(app_id)
        enabled_cards = self._enabled_cards(app_id)
        by_id = {card["id"]: card for card in enabled_cards}
        state = self.cards.get_state(app_id)
        settings = self.routes.get_settings(app_id)
        roster_ids = [
            card_id
            for card_id in settings.get("aggregation_roster") or []
            if card_id in by_id
        ]
        if roster_ids:
            return [by_id[card_id] for card_id in roster_ids]
        default_card = settings.get("default_card_id")
        if default_card in by_id:
            return [by_id[default_card]]
        active = state.get("active_card_id")
        if active in by_id:
            return [by_id[active]]
        return enabled_cards[:1]

    def _default_card(self, app_id: str) -> Optional[Dict[str, Any]]:
        roster = self._roster(app_id)
        if not roster:
            return None
        state = self.cards.get_state(app_id)
        settings = self.routes.get_settings(app_id)
        by_id = {card["id"]: card for card in self._enabled_cards(app_id)}
        for candidate in (
            settings.get("default_card_id"),
            state.get("active_card_id"),
        ):
            if candidate in by_id:
                return by_id[candidate]
        return roster[0]

    def list_models(self, app_id: str) -> List[Dict[str, Any]]:
        self._validate_app(app_id)
        default_card = self._default_card(app_id)
        default_card_id = default_card["id"] if default_card else None
        entries: List[Dict[str, Any]] = []
        seen = set()
        for card in self._roster(app_id):
            card_id = card["id"]
            card_settings = (
                card.get("settings") if isinstance(card.get("settings"), dict) else {}
            )
            default_model = card_settings.get("default_model")
            for model in _card_models(card):
                model_id = f"{AGGREGATION_PREFIX}{card_id}/{model}"
                if model_id in seen:
                    continue
                seen.add(model_id)
                entries.append(
                    {
                        "id": model_id,
                        "object": "model",
                        "owned_by": card_id,
                        "display_name": f"{card.get('name') or card_id} · {model}",
                        "card_id": card_id,
                        "model": model,
                        "is_default": bool(
                            card_id == default_card_id and model == default_model
                            or (
                                card_id == default_card_id
                                and not default_model
                                and model == _card_models(card)[0]
                            )
                        ),
                    }
                )
        if entries and not any(item.get("is_default") for item in entries):
            for item in entries:
                if item.get("card_id") == default_card_id:
                    item["is_default"] = True
                    break
            else:
                entries[0]["is_default"] = True
        return entries

    def payload(self, app_id: str) -> Dict[str, Any]:
        return {"object": "list", "data": self.list_models(app_id)}

    def default_model_id(self, app_id: str) -> Optional[str]:
        models = self.list_models(app_id)
        for item in models:
            if item.get("is_default"):
                return str(item["id"])
        return str(models[0]["id"]) if models else None

    def claude_env(self, app_id: str) -> Dict[str, str]:
        models = self.list_models(app_id)
        ids = [str(item["id"]) for item in models]
        if not ids:
            return {}
        default_id = self.default_model_id(app_id) or ids[0]
        sonnet = ids[0]
        opus = ids[1] if len(ids) > 1 else sonnet
        haiku = ids[2] if len(ids) > 2 else (sonnet if len(ids) < 2 else ids[-1])
        return {
            "ANTHROPIC_MODEL": default_id,
            "ANTHROPIC_DEFAULT_SONNET_MODEL": sonnet,
            "ANTHROPIC_DEFAULT_OPUS_MODEL": opus,
            "ANTHROPIC_DEFAULT_HAIKU_MODEL": haiku,
        }

    def codex_model_mappings(self, app_id: str) -> List[Dict[str, Any]]:
        self._validate_app(app_id)
        cards_by_id = {
            card["id"]: card for card in self._enabled_cards(app_id)
        }
        mappings: List[Dict[str, Any]] = []
        for item in self.list_models(app_id):
            card = cards_by_id.get(item["card_id"]) or {}
            settings = card.get("settings") if isinstance(card.get("settings"), dict) else {}
            context_raw = settings.get("context_window", 128000)
            try:
                context_window = int(context_raw)
            except (TypeError, ValueError):
                context_window = 128000
            if context_window <= 0:
                context_window = 128000
            mappings.append(
                {
                    "role": "aggregation",
                    "requested_model": item["id"],
                    "display_name": item["display_name"],
                    "supports_1m": bool(
                        settings.get("one_million") is True
                        or settings.get("supports_1m") is True
                    ),
                    "extras": {
                        "description": item["display_name"],
                        "context_window": context_window,
                    },
                }
            )
        return mappings

    def claude_desktop_publication(self, app_id: str) -> Dict[str, Any]:
        models = self.list_models(app_id)
        aliases: List[str] = []
        mapping: Dict[str, str] = {}
        for index, item in enumerate(models):
            if index < len(_DESKTOP_ALIASES):
                alias = _DESKTOP_ALIASES[index]
            else:
                alias = f"{_DESKTOP_ALIAS_PREFIX}{index + 1}"
            aliases.append(alias)
            mapping[alias] = str(item["id"])
        return {"models": aliases, "mapping": mapping}

    @staticmethod
    def codex_restart_payload() -> Dict[str, Any]:
        return {
            "ok": True,
            "action": "restart_codex",
            "restart_required": True,
            "restart_notice": (
                "Restart hint: restart the Codex app or daemon to reload "
                "model_catalog_json."
            ),
        }


__all__ = [
    "AGGREGATION_PREFIX",
    "AggregationService",
]
