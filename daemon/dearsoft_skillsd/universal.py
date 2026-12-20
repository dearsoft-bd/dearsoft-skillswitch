"""Universal providers synced across Claude Code, Codex and Gemini (M1a-14).

A universal provider holds one shared configuration (name, endpoint, vault-only
API key, per-app model settings) and syncs it into linked per-app cards for
Claude Code, Codex and Gemini CLI. Linked cards carry
``settings.universal_id``; syncing updates them, removes cards for unchecked
apps, and deleting a universal provider cascades to all linked cards and their
vault secrets.

Secrets live only in AuthVault under ``universal-provider/<id>`` and are copied
into each linked card's own ``app-provider/<card id>`` vault entry, so deleting
a card never removes the universal secret. SQLite stores only non-secret
metadata.
"""

from __future__ import annotations

import copy
import json
import re
import time
import uuid
from typing import Any, Dict, List, Optional, Tuple
from urllib.parse import urlsplit

from .app_providers import AppProviderStore, CARD_ID_RE

UNIVERSAL_APPS: Tuple[str, ...] = ("claude", "codex", "gemini")
SECRET_PREFIX = "universal-provider/"
CARD_FORMATS = {
    "claude": "anthropic_messages",
    "codex": "openai_responses",
    "gemini": "gemini_native",
}
DEFAULT_APPS = {"claude": True, "codex": True, "gemini": True}
DEFAULT_MODELS: Dict[str, Dict[str, str]] = {
    "claude": {
        "model": "claude-sonnet-4-5",
        "haikuModel": "claude-haiku-4-5",
        "sonnetModel": "claude-sonnet-4-5",
        "opusModel": "claude-opus-4-1",
        "fableModel": "",
    },
    "codex": {
        "model": "gpt-5",
        "reasoningEffort": "medium",
    },
    "gemini": {
        "model": "gemini-2.5-pro",
    },
}
MODEL_FIELDS: Dict[str, Tuple[str, ...]] = {
    "claude": ("model", "haikuModel", "sonnetModel", "opusModel", "fableModel"),
    "codex": ("model", "reasoningEffort"),
    "gemini": ("model",),
}
UNIVERSAL_PRESETS: List[Dict[str, Any]] = [
    {
        "name": "NewAPI",
        "provider_type": "newapi",
        "default_apps": dict(DEFAULT_APPS),
        "default_models": copy.deepcopy(DEFAULT_MODELS),
        "website_url": "https://www.newapi.pro",
        "icon": "newapi",
        "icon_color": "#00A67E",
        "description": (
            "Self-hosted API gateway supporting Anthropic, OpenAI and Gemini protocols"
        ),
        "is_custom_template": False,
    },
    {
        "name": "Custom Gateway",
        "provider_type": "custom_gateway",
        "default_apps": dict(DEFAULT_APPS),
        "default_models": copy.deepcopy(DEFAULT_MODELS),
        "website_url": "",
        "icon": "openai",
        "icon_color": "#6366F1",
        "description": "Custom-configured API gateway",
        "is_custom_template": True,
    },
]

_ALLOWED_CREATE = {
    "id",
    "name",
    "provider_type",
    "apps",
    "base_url",
    "api_key",
    "models",
    "website_url",
    "icon",
    "icon_color",
    "notes",
}
_ALLOWED_UPDATE = _ALLOWED_CREATE - {"id"}
_HEX_COLOR_RE = re.compile(r"^#[0-9A-Fa-f]{3,8}$")


def secret_ref(universal_id: str) -> str:
    return f"{SECRET_PREFIX}{universal_id}"


def _clean_str(
    value: Any,
    field: str,
    *,
    required: bool = False,
    max_len: int = 500,
    allow_none: bool = False,
) -> Any:
    if value is None or value == "":
        if required:
            raise ValueError(f"{field} is required")
        return None if allow_none else ""
    if not isinstance(value, str):
        raise ValueError(f"{field} must be a string")
    if len(value) > max_len:
        raise ValueError(f"{field} is too long")
    return value


def _clean_url(value: Any, field: str, *, required: bool) -> str:
    if value in (None, ""):
        if required:
            raise ValueError(f"{field} is required")
        return ""
    if not isinstance(value, str) or len(value) > 1000:
        raise ValueError(f"{field} must be an http(s) URL")
    parts = urlsplit(value)
    if parts.scheme not in ("http", "https") or not parts.hostname:
        raise ValueError(f"{field} must be an http(s) URL")
    return value


def _validate_apps(raw: Any, current: Optional[Dict[str, bool]] = None) -> Dict[str, bool]:
    base = dict(DEFAULT_APPS) if current is None else {app: bool(current.get(app)) for app in UNIVERSAL_APPS}
    if raw is not None:
        if not isinstance(raw, dict):
            raise ValueError("apps must be an object")
        unknown = set(raw) - set(UNIVERSAL_APPS)
        if unknown:
            raise ValueError(f"unknown apps: {', '.join(sorted(unknown))}")
        for app in UNIVERSAL_APPS:
            if app in raw:
                if not isinstance(raw[app], bool):
                    raise ValueError(f"apps.{app} must be a boolean")
                base[app] = raw[app]
    result = {app: base[app] for app in UNIVERSAL_APPS}
    if not any(result.values()):
        raise ValueError("at least one app must be enabled")
    return result


def _validate_models(
    raw: Any,
    *,
    current: Optional[Dict[str, Dict[str, str]]] = None,
    create: bool = False,
) -> Dict[str, Dict[str, str]]:
    if raw is None:
        if create:
            return copy.deepcopy(DEFAULT_MODELS)
        if current is None:
            return copy.deepcopy(DEFAULT_MODELS)
        return copy.deepcopy(current)
    if not isinstance(raw, dict):
        raise ValueError("models must be an object")
    unknown = set(raw) - set(UNIVERSAL_APPS)
    if unknown:
        raise ValueError(f"unknown model app: {', '.join(sorted(unknown))}")
    result: Dict[str, Dict[str, str]] = (
        copy.deepcopy(DEFAULT_MODELS)
        if create and current is None
        else copy.deepcopy(current or DEFAULT_MODELS)
    )
    for app in UNIVERSAL_APPS:
        result.setdefault(app, {})
    for app, app_models in raw.items():
        if not isinstance(app_models, dict):
            raise ValueError(f"models.{app} must be an object")
        allowed = MODEL_FIELDS[app]
        unknown_fields = set(app_models) - set(allowed)
        if unknown_fields:
            raise ValueError(
                f"unknown models.{app} fields: {', '.join(sorted(unknown_fields))}"
            )
        target = result[app]
        for field, value in app_models.items():
            if value is None or value == "":
                target.pop(field, None)
                continue
            if not isinstance(value, str):
                raise ValueError(f"models.{app}.{field} must be a string")
            if len(value) > 200:
                raise ValueError(f"models.{app}.{field} is too long")
            cleaned = value.strip()
            if cleaned:
                target[field] = cleaned
            else:
                target.pop(field, None)
    return result


class UniversalProviderStore:
    def __init__(self, store: Any, vault: Any = None, cards: Optional[AppProviderStore] = None) -> None:
        self.store = store
        self.vault = vault
        self.cards = cards or AppProviderStore(store, vault=vault)

    # -- helpers ----------------------------------------------------------
    def _load_raw(self, universal_id: str) -> Dict[str, Any]:
        with self.store._lock:
            row = self.store._conn.execute(
                "SELECT * FROM universal_providers WHERE id=?", (universal_id,)
            ).fetchone()
        if row is None:
            raise KeyError("universal_not_found")
        return dict(row)

    def _to_public(self, raw: Dict[str, Any]) -> Dict[str, Any]:
        try:
            apps = json.loads(raw.get("apps_json") or "{}")
        except (TypeError, ValueError):
            apps = {}
        if not isinstance(apps, dict):
            apps = {}
        try:
            models = json.loads(raw.get("models_json") or "{}")
        except (TypeError, ValueError):
            models = {}
        if not isinstance(models, dict):
            models = {}
        return {
            "id": raw["id"],
            "name": raw["name"],
            "provider_type": raw["provider_type"],
            "apps": {app: bool(apps.get(app, False)) for app in UNIVERSAL_APPS},
            "base_url": raw["base_url"],
            "has_credential": bool(raw.get("credential_ref")),
            "models": models,
            "website_url": raw.get("website_url") or "",
            "icon": raw.get("icon"),
            "icon_color": raw.get("icon_color"),
            "notes": raw.get("notes") or "",
            "created_at": raw["created_at"],
            "updated_at": raw["updated_at"],
        }

    def _secret(self, universal_id: str) -> Optional[str]:
        raw = self._load_raw(universal_id)
        ref = raw.get("credential_ref")
        if not ref or self.vault is None:
            return None
        try:
            return self.vault.get_secret(ref)
        except Exception:  # noqa: BLE001
            return None

    def _linked_cards(self, universal_id: str) -> Dict[str, List[str]]:
        """Map app id -> linked card ids (ordered by card sort order)."""
        with self.store._lock:
            rows = self.store._conn.execute(
                "SELECT id, app_id, settings_json FROM app_providers "
                "ORDER BY sort_order, id"
            ).fetchall()
        linked: Dict[str, List[str]] = {}
        for row in rows:
            try:
                settings = json.loads(row["settings_json"] or "{}")
            except (TypeError, ValueError):
                continue
            if isinstance(settings, dict) and settings.get("universal_id") == universal_id:
                linked.setdefault(row["app_id"], []).append(row["id"])
        return linked

    # -- CRUD -------------------------------------------------------------
    def list_providers(self) -> List[Dict[str, Any]]:
        with self.store._lock:
            rows = self.store._conn.execute(
                "SELECT * FROM universal_providers ORDER BY created_at, name, id"
            ).fetchall()
        return [self._to_public(dict(row)) for row in rows]

    def get_provider(self, universal_id: str) -> Optional[Dict[str, Any]]:
        try:
            raw = self._load_raw(universal_id)
        except KeyError:
            return None
        return self._to_public(raw)

    def create_provider(self, data: Dict[str, Any]) -> Dict[str, Any]:
        if not isinstance(data, dict):
            raise ValueError("request body must be an object")
        unknown = set(data) - _ALLOWED_CREATE
        if unknown:
            raise ValueError(f"unknown universal provider fields: {', '.join(sorted(unknown))}")
        universal_id = data.get("id") or f"uni-{uuid.uuid4().hex[:12]}"
        if not isinstance(universal_id, str) or not CARD_ID_RE.match(universal_id):
            raise ValueError("invalid universal provider id")
        with self.store._lock:
            exists = self.store._conn.execute(
                "SELECT 1 FROM universal_providers WHERE id=?", (universal_id,)
            ).fetchone()
        if exists:
            raise ValueError("universal provider id already exists")

        name = _clean_str(data.get("name"), "name", required=True, max_len=120)
        name = name.strip()
        if not name:
            raise ValueError("name is required")
        provider_type = _clean_str(
            data.get("provider_type", "custom_gateway"),
            "provider_type",
            required=True,
            max_len=60,
        )
        base_url = _clean_url(data.get("base_url"), "base_url", required=True)
        apps = _validate_apps(data.get("apps"), current=None)
        models = _validate_models(data.get("models"), create=True)
        website_url = _clean_url(data.get("website_url", ""), "website_url", required=False)
        icon = _clean_str(data.get("icon"), "icon", max_len=200, allow_none=True)
        icon_color = _clean_str(data.get("icon_color"), "icon_color", max_len=16, allow_none=True)
        if icon_color and not _HEX_COLOR_RE.match(icon_color):
            raise ValueError("icon_color must be a hex color such as #00A67E")
        notes = _clean_str(data.get("notes", ""), "notes", max_len=2000)

        api_key = data.get("api_key")
        credential_ref: Optional[str] = None
        created_secret: Optional[str] = None
        if api_key not in (None, ""):
            if not isinstance(api_key, str) or len(api_key) > 8192:
                raise ValueError("invalid api_key")
            if self.vault is None:
                raise ValueError("vault_unavailable")
            ref = secret_ref(universal_id)
            self.vault.set_secret(ref, api_key)
            credential_ref = ref
            created_secret = ref

        now = time.time()
        try:
            with self.store._lock:
                self.store._conn.execute("BEGIN IMMEDIATE")
                try:
                    self.store._conn.execute(
                        """INSERT INTO universal_providers
                           (id, name, provider_type, apps_json, base_url, credential_ref,
                            models_json, website_url, icon, icon_color, notes, created_at, updated_at)
                           VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?)""",
                        (
                            universal_id,
                            name,
                            provider_type,
                            json.dumps(apps),
                            base_url,
                            credential_ref,
                            json.dumps(models, ensure_ascii=False),
                            website_url,
                            icon,
                            icon_color,
                            notes,
                            now,
                            now,
                        ),
                    )
                    self.store._conn.commit()
                except Exception:
                    self.store._conn.rollback()
                    raise
        except Exception:
            if created_secret and self.vault is not None:
                try:
                    self.vault.delete_secret(created_secret)
                except Exception:  # noqa: BLE001
                    pass
            raise
        return self.get_provider(universal_id)  # type: ignore[return-value]

    def update_provider(self, universal_id: str, data: Dict[str, Any]) -> Dict[str, Any]:
        if not isinstance(data, dict):
            raise ValueError("request body must be an object")
        unknown = set(data) - _ALLOWED_UPDATE
        if unknown:
            raise ValueError(f"unknown universal provider fields: {', '.join(sorted(unknown))}")
        raw = self._load_raw(universal_id)
        try:
            current_apps = json.loads(raw.get("apps_json") or "{}")
        except (TypeError, ValueError):
            current_apps = {}
        if not isinstance(current_apps, dict):
            current_apps = {}
        try:
            current_models = json.loads(raw.get("models_json") or "{}")
        except (TypeError, ValueError):
            current_models = {}
        if not isinstance(current_models, dict):
            current_models = {}

        name = raw["name"]
        if "name" in data:
            name = _clean_str(data["name"], "name", required=True, max_len=120).strip()
            if not name:
                raise ValueError("name is required")
        provider_type = raw["provider_type"]
        if "provider_type" in data:
            provider_type = _clean_str(
                data["provider_type"], "provider_type", required=True, max_len=60
            )
        base_url = raw["base_url"]
        if "base_url" in data:
            base_url = _clean_url(data["base_url"], "base_url", required=True)
        apps = (
            _validate_apps(data["apps"], current=current_apps)
            if "apps" in data
            else _validate_apps(None, current=current_apps)
        )
        models = (
            _validate_models(data["models"], current=current_models, create=False)
            if "models" in data
            else copy.deepcopy(current_models)
        )
        website_url = raw.get("website_url") or ""
        if "website_url" in data:
            website_url = _clean_url(data["website_url"], "website_url", required=False)
        icon = raw.get("icon")
        if "icon" in data:
            icon = _clean_str(data["icon"], "icon", max_len=200, allow_none=True)
        icon_color = raw.get("icon_color")
        if "icon_color" in data:
            icon_color = _clean_str(
                data["icon_color"], "icon_color", max_len=16, allow_none=True
            )
            if icon_color and not _HEX_COLOR_RE.match(icon_color):
                raise ValueError("icon_color must be a hex color such as #00A67E")
        notes = raw.get("notes") or ""
        if "notes" in data:
            notes = _clean_str(data["notes"], "notes", max_len=2000)

        credential_ref = raw.get("credential_ref")
        secret_changed = False
        old_secret: Optional[str] = None
        if "api_key" in data:
            api_key = data["api_key"]
            if api_key in (None, ""):
                if credential_ref and self.vault is not None:
                    try:
                        old_secret = self.vault.get_secret(credential_ref)
                        self.vault.delete_secret(credential_ref)
                    except Exception:  # noqa: BLE001
                        pass
                credential_ref = None
                secret_changed = True
            else:
                if not isinstance(api_key, str) or len(api_key) > 8192:
                    raise ValueError("invalid api_key")
                if self.vault is None:
                    raise ValueError("vault_unavailable")
                ref = credential_ref or secret_ref(universal_id)
                self.vault.set_secret(ref, api_key)
                credential_ref = ref
                secret_changed = True

        now = time.time()
        try:
            with self.store._lock:
                self.store._conn.execute("BEGIN IMMEDIATE")
                try:
                    self.store._conn.execute(
                        """UPDATE universal_providers SET
                               name=?, provider_type=?, apps_json=?, base_url=?,
                               credential_ref=?, models_json=?, website_url=?,
                               icon=?, icon_color=?, notes=?, updated_at=?
                           WHERE id=?""",
                        (
                            name,
                            provider_type,
                            json.dumps(apps),
                            base_url,
                            credential_ref,
                            json.dumps(models, ensure_ascii=False),
                            website_url,
                            icon,
                            icon_color,
                            notes,
                            now,
                            universal_id,
                        ),
                    )
                    self.store._conn.commit()
                except Exception:
                    self.store._conn.rollback()
                    raise
        except Exception:
            # Best-effort restore if a rotated secret was written but the row failed.
            if secret_changed and credential_ref and old_secret is not None and self.vault is not None:
                try:
                    self.vault.set_secret(credential_ref, old_secret)
                except Exception:  # noqa: BLE001
                    pass
            raise
        return self.get_provider(universal_id)  # type: ignore[return-value]

    def duplicate_provider(
        self, universal_id: str, new_name: Optional[str] = None
    ) -> Dict[str, Any]:
        raw = self._load_raw(universal_id)
        public = self._to_public(raw)
        name = (
            _clean_str(new_name, "name", required=True, max_len=120).strip()
            if new_name not in (None, "")
            else ("Copy of " + public["name"])[:120]
        )
        payload: Dict[str, Any] = {
            "name": name,
            "provider_type": public["provider_type"],
            "apps": dict(public["apps"]),
            "base_url": public["base_url"],
            "models": copy.deepcopy(public["models"]),
            "website_url": public["website_url"],
            "icon": public["icon"],
            "icon_color": public["icon_color"],
            "notes": public["notes"],
        }
        key = self._secret(universal_id)
        if key is not None:
            payload["api_key"] = key
        return self.create_provider(payload)

    def delete_provider(self, universal_id: str) -> Dict[str, Any]:
        raw = self._load_raw(universal_id)
        linked = self._linked_cards(universal_id)
        with self.store._lock:
            self.store._conn.execute(
                "DELETE FROM universal_providers WHERE id=?", (universal_id,)
            )
            self.store._conn.commit()
        ref = raw.get("credential_ref")
        if ref and self.vault is not None:
            try:
                self.vault.delete_secret(ref)
            except Exception:  # noqa: BLE001
                pass
        removed_cards: List[str] = []
        for app in UNIVERSAL_APPS:
            for card_id in linked.get(app, []):
                try:
                    self.cards.delete_card(card_id, force=True)
                    removed_cards.append(card_id)
                except KeyError:
                    pass
        # Also cascade any linked cards in non-universal apps (defensive).
        for app, card_ids in linked.items():
            if app in UNIVERSAL_APPS:
                continue
            for card_id in card_ids:
                try:
                    self.cards.delete_card(card_id, force=True)
                    removed_cards.append(card_id)
                except KeyError:
                    pass
        return {"ok": True, "id": universal_id, "removed_cards": removed_cards}

    # -- sync -------------------------------------------------------------
    def _clear_card_secret(self, card_id: str) -> None:
        try:
            raw = self.cards._load_raw(card_id)  # noqa: SLF001
        except KeyError:
            return
        try:
            settings = json.loads(raw.get("settings_json") or "{}")
        except (TypeError, ValueError):
            settings = {}
        if not isinstance(settings, dict):
            settings = {}
        ref = settings.pop("credential_ref", None)
        if ref and self.vault is not None:
            try:
                self.vault.delete_secret(ref)
            except Exception:  # noqa: BLE001
                pass
        with self.store._lock:
            self.store._conn.execute(
                "UPDATE app_providers SET settings_json=? WHERE id=?",
                (json.dumps(settings, ensure_ascii=False), card_id),
            )
            self.store._conn.commit()

    def _card_payload(
        self, public: Dict[str, Any], app_id: str, api_key: Optional[str]
    ) -> Dict[str, Any]:
        models = public["models"].get(app_id) or {}
        if not isinstance(models, dict):
            models = {}
        payload: Dict[str, Any] = {
            "name": public["name"],
            "kind": "api_key",
            "category": "universal",
            "base_url": public["base_url"],
            "notes": public["notes"],
            "homepage": public["website_url"],
            "icon": public["icon"],
            "upstream_format": CARD_FORMATS[app_id],
            "settings": {
                "universal_id": public["id"],
                "universal_provider_type": public["provider_type"],
                "models": copy.deepcopy(public["models"]),
            },
        }
        if app_id == "claude":
            payload["default_model"] = models.get("model") or models.get("sonnetModel")
            mapping: Dict[str, str] = {}
            for role, field in (
                ("sonnet", "sonnetModel"),
                ("opus", "opusModel"),
                ("haiku", "haikuModel"),
                ("fable", "fableModel"),
            ):
                value = models.get(field)
                if value:
                    mapping[role] = str(value)
            payload["model_mapping"] = mapping
        elif app_id == "codex":
            payload["default_model"] = models.get("model")
            payload["settings"]["reasoning_effort"] = models.get("reasoningEffort")
        elif app_id == "gemini":
            payload["default_model"] = models.get("model")
        else:
            payload["default_model"] = models.get("model")
        if api_key is not None:
            payload["api_key"] = api_key
        return payload

    def sync(self, universal_id: str) -> Dict[str, Any]:
        raw = self._load_raw(universal_id)
        public = self._to_public(raw)
        api_key = self._secret(universal_id)
        linked = self._linked_cards(universal_id)
        created: List[str] = []
        updated: List[str] = []
        removed: List[str] = []
        synced_apps: List[str] = []

        # Remove cards for apps that are unchecked or no longer universal apps.
        for app_id, card_ids in linked.items():
            if app_id not in UNIVERSAL_APPS or not public["apps"].get(app_id):
                for card_id in card_ids:
                    try:
                        self.cards.delete_card(card_id, force=True)
                        removed.append(card_id)
                    except KeyError:
                        pass

        for app_id in UNIVERSAL_APPS:
            if not public["apps"].get(app_id):
                continue
            existing_ids = list(linked.get(app_id, []))
            payload = self._card_payload(public, app_id, api_key)
            card_id: Optional[str] = None
            if existing_ids:
                card_id = existing_ids[0]
                for extra_id in existing_ids[1:]:
                    try:
                        self.cards.delete_card(extra_id, force=True)
                        removed.append(extra_id)
                    except KeyError:
                        pass
                try:
                    self.cards.update_card(card_id, payload)
                except KeyError:
                    card_id = None
                else:
                    if api_key is None:
                        self._clear_card_secret(card_id)
                    updated.append(card_id)
                    synced_apps.append(app_id)
                    continue
            card = self.cards.create_card(app_id, payload)
            if api_key is None:
                self._clear_card_secret(card["id"])
            created.append(card["id"])
            synced_apps.append(app_id)

        return {
            "ok": True,
            "universal_id": universal_id,
            "apps": [app for app in UNIVERSAL_APPS if public["apps"].get(app)],
            "synced": synced_apps,
            "created": created,
            "updated": updated,
            "removed": removed,
        }


__all__ = [
    "CARD_FORMATS",
    "DEFAULT_APPS",
    "DEFAULT_MODELS",
    "MODEL_FIELDS",
    "SECRET_PREFIX",
    "UNIVERSAL_APPS",
    "UNIVERSAL_PRESETS",
    "UniversalProviderStore",
    "secret_ref",
]
