"""Per-app provider cards for CC Switch parity (M1a).

Stores card metadata in ``app_providers``, endpoints in ``provider_endpoints``,
role mappings in ``model_mappings`` and per-app active state in
``app_provider_state``. API keys live only in the vault; SQLite stores a
non-secret reference (``settings_json.credential_ref``) or uses the canonical
provider's ``keyring_ref``.
"""

from __future__ import annotations

import copy
import json
import re
import time
import uuid
from pathlib import Path
from typing import Any, Dict, List, Optional

from .app_registry import APP_SPECS
from .writers import ProviderTarget

CARD_ID_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9:._-]{0,127}$")
UPSTREAM_FORMATS = ("anthropic_messages", "openai_chat", "openai_responses", "gemini_native")
STREAM_MODES = ("inherit", "force_stream", "force_non_stream")
STATE_MODES = ("direct", "routing", "aggregation")

_PROTOCOL_TO_FORMAT = {
    "openai-compatible": "openai_chat",
    "anthropic-compatible": "anthropic_messages",
    "gemini": "gemini_native",
    "custom": "openai_chat",
}

_DEFAULT_APP_FORMAT = {
    "claude": "anthropic_messages",
    "claude-desktop": "anthropic_messages",
    "codex": "openai_responses",
    "grokbuild": "openai_responses",
    "gemini": "gemini_native",
    "agy": "gemini_native",
}

_SENSITIVE_EXACT = {
    "ANTHROPIC_API_KEY",
    "ANTHROPIC_AUTH_TOKEN",
    "OPENAI_API_KEY",
    "GEMINI_API_KEY",
    "GOOGLE_API_KEY",
    "AWS_ACCESS_KEY_ID",
    "AWS_SECRET_ACCESS_KEY",
    "AWS_SESSION_TOKEN",
    "AWS_BEARER_TOKEN_BEDROCK",
}
_SENSITIVE_SUFFIXES = (
    "_API_KEY",
    "_AUTH_TOKEN",
    "_ACCESS_TOKEN",
    "_BEARER_TOKEN",
    "_SECRET",
    "_SECRET_ACCESS_KEY",
    "_PASSWORD",
)

_ALLOWED_FIELDS = {
    "id",
    "provider_id",
    "kind",
    "name",
    "notes",
    "homepage",
    "icon",
    "category",
    "preset_id",
    "preset_snapshot",
    "sort_order",
    "enabled",
    "upstream_format",
    "full_url",
    "upstream_stream_mode",
    "settings",
    "base_url",
    "env",
    "model_mapping",
    "default_model",
    "auth_env",
    "quick_toggles",
    "endpoints",
    "model_mappings",
    "api_key",
}
_ALLOWED_CREATE = set(_ALLOWED_FIELDS)
_ALLOWED_UPDATE = set(_ALLOWED_FIELDS) - {"id"}


def _check_no_secrets(value: Any, path: str = "settings") -> None:
    if isinstance(value, dict):
        for key, item in value.items():
            if key == "credential_ref":
                raise ValueError("credential_ref is managed by the server")
            if isinstance(key, str) and isinstance(item, str) and item:
                upper = key.upper()
                if upper in _SENSITIVE_EXACT or upper.endswith(_SENSITIVE_SUFFIXES):
                    raise ValueError(
                        f"secrets must be stored in the vault, not in {path}.{key}"
                    )
            _check_no_secrets(item, f"{path}.{key}")
    elif isinstance(value, list):
        for index, item in enumerate(value):
            _check_no_secrets(item, f"{path}[{index}]")


def _is_int(value: Any) -> bool:
    return isinstance(value, int) and not isinstance(value, bool)


class AppProviderStore:
    def __init__(self, store: Any, vault: Any = None) -> None:
        self.store = store
        self.vault = vault

    # -- low-level helpers ------------------------------------------------
    def _validate_app(self, app_id: str) -> None:
        if app_id not in APP_SPECS:
            raise KeyError("app_not_found")

    def _provider_exists(self, provider_id: str) -> bool:
        with self.store._lock:
            row = self.store._conn.execute(
                "SELECT 1 FROM providers WHERE id=?", (provider_id,)
            ).fetchone()
        return row is not None

    def _provider_protocol(self, provider_id: Optional[str]) -> Optional[str]:
        if not provider_id:
            return None
        with self.store._lock:
            row = self.store._conn.execute(
                "SELECT protocol FROM providers WHERE id=?", (provider_id,)
            ).fetchone()
        return str(row["protocol"]) if row is not None else None

    @staticmethod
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

    @staticmethod
    def _clean_bool(value: Any, field: str) -> bool:
        if not isinstance(value, bool):
            raise ValueError(f"{field} must be a boolean")
        return value

    @staticmethod
    def _clean_quick_toggles(raw: Any) -> Dict[str, bool]:
        """Validate per-provider Claude quick toggles (false/None removes a key)."""
        if raw is None:
            return {}
        if not isinstance(raw, dict):
            raise ValueError("quick_toggles must be an object")
        allowed = (
            "enable_tool_search",
            "disable_artifact_tool",
            "disable_auto_mode_server_checks",
        )
        unknown = set(raw) - set(allowed)
        if unknown:
            raise ValueError(
                f"unknown quick_toggles fields: {', '.join(sorted(unknown))}"
            )
        cleaned: Dict[str, bool] = {}
        for key in allowed:
            if key not in raw:
                continue
            value = raw[key]
            if value is None:
                continue
            if not isinstance(value, bool):
                raise ValueError(f"quick_toggles.{key} must be a boolean or null")
            cleaned[key] = value
        return cleaned

    @staticmethod
    def _clean_sort_order(value: Any) -> int:
        if not _is_int(value) or not 0 <= value <= 10000:
            raise ValueError("sort_order must be an integer between 0 and 10000")
        return value

    @staticmethod
    def _clean_preset_snapshot(value: Any) -> Optional[str]:
        if value is None:
            return None
        try:
            return json.dumps(value, ensure_ascii=False)
        except (TypeError, ValueError) as exc:
            raise ValueError(f"preset_snapshot must be JSON serializable: {exc}") from exc

    def _apply_settings_fields(self, settings: Dict[str, Any], data: Dict[str, Any]) -> None:
        if "settings" in data:
            incoming = data["settings"]
            if not isinstance(incoming, dict):
                raise ValueError("settings must be an object")
            _check_no_secrets(incoming)
            try:
                json.dumps(incoming)
            except (TypeError, ValueError) as exc:
                raise ValueError(f"settings must be JSON serializable: {exc}") from exc
            settings.update(copy.deepcopy(incoming))
        if "base_url" in data:
            value = data["base_url"]
            if value in (None, ""):
                settings.pop("base_url", None)
            else:
                settings["base_url"] = self._clean_str(
                    value, "base_url", required=True, max_len=500
                )
        if "env" in data:
            env = data["env"]
            if env is None:
                settings.pop("env", None)
            elif not isinstance(env, dict):
                raise ValueError("env must be an object")
            else:
                _check_no_secrets(env)
                cleaned: Dict[str, str] = {}
                for key, value in env.items():
                    if not isinstance(key, str) or not key or len(key) > 120:
                        raise ValueError("env keys must be non-empty strings")
                    if value is None or isinstance(value, (dict, list)):
                        raise ValueError("env values must be scalar strings")
                    cleaned[key] = str(value)
                settings["env"] = cleaned
        if "model_mapping" in data:
            mapping = data["model_mapping"]
            if mapping is None:
                settings.pop("model_mapping", None)
            elif not isinstance(mapping, dict):
                raise ValueError("model_mapping must be an object")
            else:
                cleaned_mapping: Dict[str, str] = {}
                for role, value in mapping.items():
                    if not isinstance(role, str) or not role:
                        raise ValueError("model_mapping keys must be strings")
                    if value in (None, ""):
                        continue
                    cleaned_mapping[role] = str(value)
                settings["model_mapping"] = cleaned_mapping
        if "default_model" in data:
            value = data["default_model"]
            if value in (None, ""):
                settings.pop("default_model", None)
            else:
                settings["default_model"] = self._clean_str(
                    value, "default_model", required=True, max_len=200
                )
        if "auth_env" in data:
            value = data["auth_env"]
            if value in (None, ""):
                settings.pop("auth_env", None)
            else:
                settings["auth_env"] = self._clean_str(
                    value, "auth_env", required=True, max_len=100
                )
        if "quick_toggles" in data:
            settings["quick_toggles"] = data["quick_toggles"]
        if "quick_toggles" in settings:
            cleaned_toggles = self._clean_quick_toggles(settings.get("quick_toggles"))
            if cleaned_toggles:
                settings["quick_toggles"] = cleaned_toggles
            else:
                settings.pop("quick_toggles", None)

    @staticmethod
    def _clean_endpoints(raw: Any) -> Optional[List[Dict[str, Any]]]:
        if raw is None:
            return None
        if not isinstance(raw, list) or len(raw) > 20:
            raise ValueError("endpoints must be a list of up to 20 entries")
        cleaned: List[Dict[str, Any]] = []
        for index, item in enumerate(raw):
            if isinstance(item, str):
                item = {"url": item}
            if not isinstance(item, dict):
                raise ValueError("endpoint entries must be objects or URL strings")
            url = item.get("url")
            if (
                not isinstance(url, str)
                or not (url.startswith("https://") or url.startswith("http://"))
                or len(url) > 1000
            ):
                raise ValueError("endpoint url must be an http(s) URL")
            position = item.get("position", index)
            if not _is_int(position) or position < 0:
                raise ValueError("endpoint position must be a non-negative integer")
            latency = item.get("last_latency_ms")
            if latency is not None and (not _is_int(latency) or latency < 0):
                raise ValueError("last_latency_ms must be a non-negative integer or null")
            cleaned.append(
                {
                    "url": url,
                    "is_default": bool(item.get("is_default", False)),
                    "position": position,
                    "last_latency_ms": latency,
                }
            )
        if cleaned:
            defaults = [entry for entry in cleaned if entry["is_default"]]
            if not defaults:
                cleaned[0]["is_default"] = True
            else:
                for entry in defaults[1:]:
                    entry["is_default"] = False
        return cleaned

    @staticmethod
    def _clean_model_mappings(raw: Any) -> Optional[List[Dict[str, Any]]]:
        if raw is None:
            return None
        if not isinstance(raw, list) or len(raw) > 100:
            raise ValueError("model_mappings must be a list of up to 100 entries")
        cleaned: List[Dict[str, Any]] = []
        for index, item in enumerate(raw):
            if not isinstance(item, dict):
                raise ValueError("model mapping entries must be objects")
            role = item.get("role")
            if not isinstance(role, str) or not role or len(role) > 40:
                raise ValueError("model mapping role is required")
            display_name = item.get("display_name") or ""
            requested_model = item.get("requested_model") or ""
            if not isinstance(display_name, str) or len(display_name) > 200:
                raise ValueError("display_name must be a string up to 200 characters")
            if not isinstance(requested_model, str) or len(requested_model) > 200:
                raise ValueError("requested_model must be a string up to 200 characters")
            extras = item.get("extras") or {}
            if not isinstance(extras, dict):
                raise ValueError("extras must be an object")
            try:
                json.dumps(extras)
            except (TypeError, ValueError) as exc:
                raise ValueError(f"extras must be JSON serializable: {exc}") from exc
            position = item.get("position", index)
            if not _is_int(position) or position < 0:
                raise ValueError("position must be a non-negative integer")
            cleaned.append(
                {
                    "role": role,
                    "display_name": display_name,
                    "requested_model": requested_model,
                    "supports_1m": bool(item.get("supports_1m", False)),
                    "extras": extras,
                    "position": position,
                }
            )
        return cleaned

    def _resolve_upstream_format(
        self,
        explicit: Optional[str],
        settings: Dict[str, Any],
        provider_id: Optional[str],
        app_id: Optional[str] = None,
    ) -> str:
        value = explicit
        if value is None:
            value = settings.get("upstream_format")
        if value is None:
            protocol = settings.get("legacy_protocol") or self._provider_protocol(provider_id)
            if protocol is not None:
                value = _PROTOCOL_TO_FORMAT.get(str(protocol))
        if value is None:
            value = _DEFAULT_APP_FORMAT.get(app_id or "", "anthropic_messages")
        if value not in UPSTREAM_FORMATS:
            raise ValueError(
                f"upstream_format must be one of {', '.join(UPSTREAM_FORMATS)}"
            )
        return str(value)

    # -- row conversion ---------------------------------------------------
    def _fetch_endpoints(self, card_id: str) -> List[Dict[str, Any]]:
        with self.store._lock:
            rows = self.store._conn.execute(
                "SELECT * FROM provider_endpoints WHERE provider_card_id=? "
                "ORDER BY position, id",
                (card_id,),
            ).fetchall()
        return [
            {
                "id": row["id"],
                "url": row["url"],
                "is_default": bool(row["is_default"]),
                "position": row["position"],
                "last_latency_ms": row["last_latency_ms"],
            }
            for row in rows
        ]

    def _fetch_model_mappings(self, card_id: str) -> List[Dict[str, Any]]:
        with self.store._lock:
            rows = self.store._conn.execute(
                "SELECT * FROM model_mappings WHERE provider_card_id=? "
                "ORDER BY position, id",
                (card_id,),
            ).fetchall()
        result = []
        for row in rows:
            try:
                extras = json.loads(row["extras_json"] or "{}")
            except (TypeError, ValueError):
                extras = {}
            result.append(
                {
                    "id": row["id"],
                    "role": row["role"],
                    "display_name": row["display_name"],
                    "requested_model": row["requested_model"],
                    "supports_1m": bool(row["supports_1m"]),
                    "extras": extras if isinstance(extras, dict) else {},
                    "position": row["position"],
                }
            )
        return result

    def _load_raw(self, card_id: str) -> Dict[str, Any]:
        with self.store._lock:
            row = self.store._conn.execute(
                "SELECT * FROM app_providers WHERE id=?", (card_id,)
            ).fetchone()
        if row is None:
            raise KeyError("card_not_found")
        return dict(row)

    def _to_public(self, raw: Dict[str, Any]) -> Dict[str, Any]:
        try:
            settings = json.loads(raw.get("settings_json") or "{}")
        except (TypeError, ValueError):
            settings = {}
        settings = dict(settings) if isinstance(settings, dict) else {}
        credential_ref = settings.pop("credential_ref", None)
        snapshot = None
        if raw.get("preset_snapshot_json"):
            try:
                snapshot = json.loads(raw["preset_snapshot_json"])
            except (TypeError, ValueError):
                snapshot = None
        return {
            "id": raw["id"],
            "app_id": raw["app_id"],
            "provider_id": raw["provider_id"],
            "kind": raw["kind"],
            "name": raw["name"],
            "notes": raw["notes"] or "",
            "homepage": raw["homepage"] or "",
            "icon": raw["icon"],
            "category": raw["category"] or "custom",
            "preset_id": raw["preset_id"],
            "preset_snapshot": snapshot,
            "sort_order": raw["sort_order"],
            "enabled": bool(raw["enabled"]),
            "upstream_format": raw["upstream_format"],
            "full_url": bool(raw["full_url"]),
            "upstream_stream_mode": raw["upstream_stream_mode"] or "inherit",
            "settings": settings,
            "has_credential": bool(credential_ref or raw["provider_id"]),
            "endpoints": self._fetch_endpoints(raw["id"]),
            "model_mappings": self._fetch_model_mappings(raw["id"]),
            "created_at": raw["created_at"],
            "updated_at": raw["updated_at"],
        }

    # -- CRUD -------------------------------------------------------------
    def list_cards(
        self,
        app_id: str,
        *,
        query: Optional[str] = None,
        category: Optional[str] = None,
        enabled: Optional[bool] = None,
    ) -> List[Dict[str, Any]]:
        self._validate_app(app_id)
        with self.store._lock:
            rows = self.store._conn.execute(
                "SELECT * FROM app_providers WHERE app_id=? ORDER BY sort_order, name, id",
                (app_id,),
            ).fetchall()
        cards = [self._to_public(dict(row)) for row in rows]
        if enabled is not None:
            if not isinstance(enabled, bool):
                raise ValueError("enabled filter must be a boolean")
            cards = [card for card in cards if card["enabled"] is enabled]
        if category:
            wanted = str(category).strip().lower()
            cards = [card for card in cards if str(card.get("category") or "").lower() == wanted]
        if query and str(query).strip():
            tokens = str(query).strip().lower().split()
            filtered: List[Dict[str, Any]] = []
            for card in cards:
                settings = card.get("settings") or {}
                haystack_parts = [
                    card.get("id") or "",
                    card.get("name") or "",
                    card.get("notes") or "",
                    card.get("homepage") or "",
                    card.get("category") or "",
                    card.get("preset_id") or "",
                    card.get("icon") or "",
                    card.get("provider_id") or "",
                    settings.get("base_url") or "",
                    settings.get("default_model") or "",
                    " ".join(str(m) for m in (settings.get("models") or []) if m),
                ]
                haystack = " ".join(str(part) for part in haystack_parts).lower()
                if all(token in haystack for token in tokens):
                    filtered.append(card)
            cards = filtered
        return cards

    def get_card(self, card_id: str) -> Optional[Dict[str, Any]]:
        try:
            raw = self._load_raw(card_id)
        except KeyError:
            return None
        return self._to_public(raw)

    def _insert_children(
        self,
        conn: Any,
        card_id: str,
        endpoints: Optional[List[Dict[str, Any]]],
        model_mappings: Optional[List[Dict[str, Any]]],
    ) -> None:
        conn.execute("DELETE FROM provider_endpoints WHERE provider_card_id=?", (card_id,))
        conn.execute("DELETE FROM model_mappings WHERE provider_card_id=?", (card_id,))
        for index, endpoint in enumerate(endpoints or []):
            conn.execute(
                "INSERT INTO provider_endpoints (id, provider_card_id, url, is_default, position, last_latency_ms) "
                "VALUES (?,?,?,?,?,?)",
                (
                    f"ep-{uuid.uuid4().hex[:16]}",
                    card_id,
                    endpoint["url"],
                    1 if endpoint["is_default"] else 0,
                    endpoint["position"] if "position" in endpoint else index,
                    endpoint.get("last_latency_ms"),
                ),
            )
        for index, mapping in enumerate(model_mappings or []):
            conn.execute(
                "INSERT INTO model_mappings (id, provider_card_id, role, display_name, requested_model, supports_1m, extras_json, position) "
                "VALUES (?,?,?,?,?,?,?,?)",
                (
                    f"mm-{uuid.uuid4().hex[:16]}",
                    card_id,
                    mapping["role"],
                    mapping["display_name"],
                    mapping["requested_model"],
                    1 if mapping["supports_1m"] else 0,
                    json.dumps(mapping["extras"]),
                    mapping["position"] if "position" in mapping else index,
                ),
            )

    def create_card(self, app_id: str, data: Dict[str, Any]) -> Dict[str, Any]:
        self._validate_app(app_id)
        if not isinstance(data, dict):
            raise ValueError("request body must be an object")
        unknown = set(data) - _ALLOWED_CREATE
        if unknown:
            raise ValueError(f"unknown card fields: {', '.join(sorted(unknown))}")

        card_id = data.get("id") or f"{app_id}-{uuid.uuid4().hex[:12]}"
        if not isinstance(card_id, str) or not CARD_ID_RE.match(card_id):
            raise ValueError("invalid card id")
        with self.store._lock:
            exists = self.store._conn.execute(
                "SELECT 1 FROM app_providers WHERE id=?", (card_id,)
            ).fetchone()
        if exists:
            raise ValueError("card id already exists")

        kind = data.get("kind", "api_key")
        if kind not in ("api_key", "official"):
            raise ValueError("kind must be api_key or official")
        name = self._clean_str(data.get("name"), "name", required=True, max_len=120)
        notes = self._clean_str(data.get("notes", ""), "notes", max_len=2000)
        homepage = self._clean_str(data.get("homepage", ""), "homepage", max_len=500)
        icon = self._clean_str(data.get("icon"), "icon", max_len=200, allow_none=True)
        category = self._clean_str(data.get("category", "custom"), "category", required=True, max_len=60)
        preset_id = self._clean_str(data.get("preset_id"), "preset_id", max_len=120, allow_none=True)
        preset_snapshot_json = self._clean_preset_snapshot(data.get("preset_snapshot"))
        sort_order = self._clean_sort_order(data.get("sort_order", 100))
        enabled = self._clean_bool(data.get("enabled", True), "enabled")
        full_url = self._clean_bool(data.get("full_url", False), "full_url")
        stream_mode = data.get("upstream_stream_mode", "inherit")
        if stream_mode not in STREAM_MODES:
            raise ValueError(f"upstream_stream_mode must be one of {', '.join(STREAM_MODES)}")

        provider_id = data.get("provider_id")
        if provider_id in (None, ""):
            provider_id = None
        else:
            if not isinstance(provider_id, str) or len(provider_id) > 128:
                raise ValueError("provider_id must be a string")
            if not self._provider_exists(provider_id):
                raise ValueError("provider_not_found")

        settings: Dict[str, Any] = {}
        self._apply_settings_fields(settings, data)
        upstream_format = self._resolve_upstream_format(
            data.get("upstream_format"), settings, provider_id, app_id
        )
        settings["upstream_format"] = upstream_format

        endpoints = self._clean_endpoints(data.get("endpoints"))
        model_mappings = self._clean_model_mappings(data.get("model_mappings"))

        api_key = data.get("api_key")
        created_secret: Optional[str] = None
        if api_key not in (None, ""):
            if not isinstance(api_key, str) or len(api_key) > 8192:
                raise ValueError("invalid api_key")
            if self.vault is None:
                raise ValueError("vault_unavailable")
            credential_ref = f"app-provider/{card_id}"
            self.vault.set_secret(credential_ref, api_key)
            created_secret = credential_ref
            settings["credential_ref"] = credential_ref

        now = time.time()
        try:
            with self.store._lock:
                self.store._conn.execute("BEGIN IMMEDIATE")
                try:
                    self.store._conn.execute(
                        """INSERT INTO app_providers
                           (id, app_id, provider_id, kind, name, notes, homepage, icon,
                            category, preset_id, preset_snapshot_json, sort_order, enabled,
                            upstream_format, full_url, upstream_stream_mode, settings_json,
                            created_at, updated_at)
                           VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)""",
                        (
                            card_id,
                            app_id,
                            provider_id,
                            kind,
                            name,
                            notes,
                            homepage,
                            icon,
                            category,
                            preset_id,
                            preset_snapshot_json,
                            sort_order,
                            1 if enabled else 0,
                            upstream_format,
                            1 if full_url else 0,
                            stream_mode,
                            json.dumps(settings, ensure_ascii=False),
                            now,
                            now,
                        ),
                    )
                    self._insert_children(self.store._conn, card_id, endpoints, model_mappings)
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
        return self.get_card(card_id)  # type: ignore[return-value]

    def update_card(self, card_id: str, data: Dict[str, Any]) -> Dict[str, Any]:
        if not isinstance(data, dict):
            raise ValueError("request body must be an object")
        unknown = set(data) - _ALLOWED_UPDATE
        if unknown:
            raise ValueError(f"unknown card fields: {', '.join(sorted(unknown))}")
        raw = self._load_raw(card_id)

        kind = data.get("kind", raw["kind"])
        if kind not in ("api_key", "official"):
            raise ValueError("kind must be api_key or official")
        name = self._clean_str(data["name"], "name", required=True, max_len=120) if "name" in data else raw["name"]
        notes = self._clean_str(data.get("notes", raw["notes"] or ""), "notes", max_len=2000)
        homepage = self._clean_str(data.get("homepage", raw["homepage"] or ""), "homepage", max_len=500)
        icon = self._clean_str(data["icon"], "icon", max_len=200, allow_none=True) if "icon" in data else raw["icon"]
        category = (
            self._clean_str(data["category"], "category", required=True, max_len=60)
            if "category" in data
            else raw["category"]
        )
        preset_id = (
            self._clean_str(data["preset_id"], "preset_id", max_len=120, allow_none=True)
            if "preset_id" in data
            else raw["preset_id"]
        )
        preset_snapshot_json = (
            self._clean_preset_snapshot(data.get("preset_snapshot"))
            if "preset_snapshot" in data
            else raw["preset_snapshot_json"]
        )
        sort_order = (
            self._clean_sort_order(data["sort_order"]) if "sort_order" in data else raw["sort_order"]
        )
        enabled = (
            self._clean_bool(data["enabled"], "enabled") if "enabled" in data else bool(raw["enabled"])
        )
        full_url = (
            self._clean_bool(data["full_url"], "full_url") if "full_url" in data else bool(raw["full_url"])
        )
        stream_mode = data.get("upstream_stream_mode", raw["upstream_stream_mode"] or "inherit")
        if stream_mode not in STREAM_MODES:
            raise ValueError(f"upstream_stream_mode must be one of {', '.join(STREAM_MODES)}")

        provider_id = raw["provider_id"]
        if "provider_id" in data:
            value = data["provider_id"]
            if value in (None, ""):
                provider_id = None
            else:
                if not isinstance(value, str) or len(value) > 128:
                    raise ValueError("provider_id must be a string")
                if not self._provider_exists(value):
                    raise ValueError("provider_not_found")
                provider_id = value

        try:
            settings = json.loads(raw["settings_json"] or "{}")
        except (TypeError, ValueError):
            settings = {}
        settings = dict(settings) if isinstance(settings, dict) else {}
        settings_changed = False
        if any(
            field in data
            for field in (
                "settings",
                "base_url",
                "env",
                "model_mapping",
                "default_model",
                "auth_env",
                "quick_toggles",
            )
        ):
            self._apply_settings_fields(settings, data)
            settings_changed = True
        if "upstream_format" in data or ("settings" in data and "upstream_format" in data["settings"]):
            upstream_format = self._resolve_upstream_format(
                data.get("upstream_format"), settings, provider_id, raw["app_id"]
            )
            settings_changed = True
        else:
            upstream_format = raw["upstream_format"]
        if settings_changed:
            settings["upstream_format"] = upstream_format

        api_key = data.get("api_key")
        created_secret: Optional[str] = None
        if api_key not in (None, ""):
            if not isinstance(api_key, str) or len(api_key) > 8192:
                raise ValueError("invalid api_key")
            if self.vault is None:
                raise ValueError("vault_unavailable")
            credential_ref = settings.get("credential_ref") or f"app-provider/{card_id}"
            self.vault.set_secret(credential_ref, api_key)
            created_secret = credential_ref if credential_ref != settings.get("credential_ref") else None
            settings["credential_ref"] = credential_ref
            settings_changed = True
        if settings_changed:
            settings["upstream_format"] = upstream_format

        endpoints = self._clean_endpoints(data["endpoints"]) if "endpoints" in data else None
        model_mappings = (
            self._clean_model_mappings(data["model_mappings"]) if "model_mappings" in data else None
        )
        if endpoints is None and "endpoints" in data:
            endpoints = []
        if model_mappings is None and "model_mappings" in data:
            model_mappings = []
        replace_children = "endpoints" in data or "model_mappings" in data
        if replace_children:
            if endpoints is None:
                endpoints = self._fetch_endpoints(card_id)
            if model_mappings is None:
                model_mappings = self._fetch_model_mappings(card_id)

        now = time.time()
        try:
            with self.store._lock:
                self.store._conn.execute("BEGIN IMMEDIATE")
                try:
                    self.store._conn.execute(
                        """UPDATE app_providers SET
                               provider_id=?, kind=?, name=?, notes=?, homepage=?, icon=?,
                               category=?, preset_id=?, preset_snapshot_json=?, sort_order=?,
                               enabled=?, upstream_format=?, full_url=?, upstream_stream_mode=?,
                               settings_json=?, updated_at=?
                           WHERE id=?""",
                        (
                            provider_id,
                            kind,
                            name,
                            notes,
                            homepage,
                            icon,
                            category,
                            preset_id,
                            preset_snapshot_json,
                            sort_order,
                            1 if enabled else 0,
                            upstream_format,
                            1 if full_url else 0,
                            stream_mode,
                            json.dumps(settings, ensure_ascii=False),
                            now,
                            card_id,
                        ),
                    )
                    if replace_children:
                        self._insert_children(
                            self.store._conn, card_id, endpoints, model_mappings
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
        return self.get_card(card_id)  # type: ignore[return-value]

    def delete_card(self, card_id: str, *, force: bool = False) -> bool:
        raw = self._load_raw(card_id)
        app_id = raw["app_id"]
        state = self.get_state(app_id)
        if not force and (
            state.get("active_card_id") == card_id or state.get("direct_card_id") == card_id
        ):
            raise ValueError("active_provider_cannot_be_deleted")
        try:
            settings = json.loads(raw["settings_json"] or "{}")
        except (TypeError, ValueError):
            settings = {}
        credential_ref = settings.get("credential_ref") if isinstance(settings, dict) else None
        with self.store._lock:
            self.store._conn.execute("BEGIN IMMEDIATE")
            try:
                self.store._conn.execute(
                    "DELETE FROM provider_endpoints WHERE provider_card_id=?", (card_id,)
                )
                self.store._conn.execute(
                    "DELETE FROM model_mappings WHERE provider_card_id=?", (card_id,)
                )
                self.store._conn.execute("DELETE FROM failover_queue WHERE card_id=?", (card_id,))
                if force:
                    self.store._conn.execute(
                        "UPDATE app_provider_state SET "
                        "active_card_id=CASE WHEN active_card_id=? THEN NULL ELSE active_card_id END, "
                        "direct_card_id=CASE WHEN direct_card_id=? THEN NULL ELSE direct_card_id END "
                        "WHERE app_id=?",
                        (card_id, card_id, app_id),
                    )
                self.store._conn.execute("DELETE FROM app_providers WHERE id=?", (card_id,))
                self.store._conn.commit()
            except Exception:
                self.store._conn.rollback()
                raise
        if credential_ref and self.vault is not None:
            try:
                self.vault.delete_secret(credential_ref)
            except Exception:  # noqa: BLE001
                pass
        return True

    def duplicate_card(
        self,
        card_id: str,
        *,
        new_name: Optional[str] = None,
    ) -> Dict[str, Any]:
        raw = self._load_raw(card_id)
        app_id = raw["app_id"]
        name = (
            self._clean_str(new_name, "name", required=True, max_len=120)
            if new_name not in (None, "")
            else ("Copy of " + raw["name"])[:120]
        )
        new_id = f"{app_id}-{uuid.uuid4().hex[:12]}"
        while True:
            with self.store._lock:
                exists = self.store._conn.execute(
                    "SELECT 1 FROM app_providers WHERE id=?", (new_id,)
                ).fetchone()
            if not exists:
                break
            new_id = f"{app_id}-{uuid.uuid4().hex[:12]}"

        try:
            settings = json.loads(raw["settings_json"] or "{}")
        except (TypeError, ValueError):
            settings = {}
        settings = copy.deepcopy(settings) if isinstance(settings, dict) else {}
        source_ref = settings.get("credential_ref")
        source_key = None
        if self.vault is not None:
            try:
                if source_ref:
                    source_key = self.vault.get_secret(source_ref)
                elif raw["provider_id"]:
                    with self.store._lock:
                        prow = self.store._conn.execute(
                            "SELECT keyring_ref FROM providers WHERE id=?",
                            (raw["provider_id"],),
                        ).fetchone()
                    canonical_ref = prow["keyring_ref"] if prow is not None else None
                    if canonical_ref:
                        source_key = self.vault.get_secret(canonical_ref)
            except Exception:  # noqa: BLE001
                source_key = None

        new_ref: Optional[str] = None
        if source_key is not None:
            if self.vault is None:
                settings.pop("credential_ref", None)
            else:
                new_ref = f"app-provider/{new_id}"
                try:
                    self.vault.set_secret(new_ref, source_key)
                except Exception:
                    new_ref = None
                    settings.pop("credential_ref", None)
                else:
                    settings["credential_ref"] = new_ref
        else:
            settings.pop("credential_ref", None)

        with self.store._lock:
            row = self.store._conn.execute(
                "SELECT COALESCE(MAX(sort_order), 0) AS m FROM app_providers WHERE app_id=?",
                (app_id,),
            ).fetchone()
        next_sort_order = int(row["m"]) + 1 if row is not None else 1

        endpoints = self._fetch_endpoints(card_id)
        model_mappings = self._fetch_model_mappings(card_id)
        now = time.time()
        try:
            with self.store._lock:
                self.store._conn.execute("BEGIN IMMEDIATE")
                try:
                    self.store._conn.execute(
                        """INSERT INTO app_providers
                           (id, app_id, provider_id, kind, name, notes, homepage, icon,
                            category, preset_id, preset_snapshot_json, sort_order, enabled,
                            upstream_format, full_url, upstream_stream_mode, settings_json,
                            created_at, updated_at)
                           VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)""",
                        (
                            new_id,
                            app_id,
                            None,
                            raw["kind"],
                            name,
                            raw["notes"] or "",
                            raw["homepage"] or "",
                            raw["icon"],
                            raw["category"] or "custom",
                            raw["preset_id"],
                            raw["preset_snapshot_json"],
                            next_sort_order,
                            raw["enabled"],
                            raw["upstream_format"],
                            raw["full_url"],
                            raw["upstream_stream_mode"] or "inherit",
                            json.dumps(settings, ensure_ascii=False),
                            now,
                            now,
                        ),
                    )
                    self._insert_children(self.store._conn, new_id, endpoints, model_mappings)
                    self.store._conn.commit()
                except Exception:
                    self.store._conn.rollback()
                    raise
        except Exception:
            if new_ref and self.vault is not None:
                try:
                    self.vault.delete_secret(new_ref)
                except Exception:  # noqa: BLE001
                    pass
            raise
        return self.get_card(new_id)  # type: ignore[return-value]

    def reorder_cards(self, app_id: str, ordered_ids: List[str]) -> List[Dict[str, Any]]:
        self._validate_app(app_id)
        if not isinstance(ordered_ids, list) or any(
            not isinstance(card_id, str) for card_id in ordered_ids
        ):
            raise ValueError("order must be a list of card ids")
        if len(set(ordered_ids)) != len(ordered_ids):
            raise ValueError("duplicate card ids in order")
        cards = self.list_cards(app_id)
        by_id = {card["id"]: card for card in cards}
        unknown = [card_id for card_id in ordered_ids if card_id not in by_id]
        if unknown:
            raise ValueError(f"unknown card id for {app_id}: {unknown[0]}")
        seen = set(ordered_ids)
        final_ids = list(ordered_ids) + [
            card["id"] for card in cards if card["id"] not in seen
        ]
        now = time.time()
        with self.store._lock:
            self.store._conn.execute("BEGIN IMMEDIATE")
            try:
                for index, card_id in enumerate(final_ids):
                    self.store._conn.execute(
                        "UPDATE app_providers SET sort_order=?, updated_at=? WHERE id=? AND app_id=?",
                        (index, now, card_id, app_id),
                    )
                self.store._conn.commit()
            except Exception:
                self.store._conn.rollback()
                raise
        return self.list_cards(app_id)

    def set_endpoint_latency(
        self, card_id: str, url: str, latency_ms: Optional[int]
    ) -> bool:
        self._load_raw(card_id)
        if latency_ms is not None and (not _is_int(latency_ms) or latency_ms < 0):
            raise ValueError("latency_ms must be a non-negative integer or null")
        with self.store._lock:
            cursor = self.store._conn.execute(
                "UPDATE provider_endpoints SET last_latency_ms=? "
                "WHERE provider_card_id=? AND url=?",
                (latency_ms, card_id, url),
            )
            self.store._conn.commit()
        return cursor.rowcount > 0

    # -- endpoints / model mappings --------------------------------------
    def list_endpoints(self, card_id: str) -> List[Dict[str, Any]]:
        self._load_raw(card_id)
        return self._fetch_endpoints(card_id)

    def list_model_mappings(self, card_id: str) -> List[Dict[str, Any]]:
        self._load_raw(card_id)
        return self._fetch_model_mappings(card_id)

    # -- active state -----------------------------------------------------
    def get_state(self, app_id: str) -> Dict[str, Any]:
        self._validate_app(app_id)
        with self.store._lock:
            row = self.store._conn.execute(
                "SELECT * FROM app_provider_state WHERE app_id=?", (app_id,)
            ).fetchone()
        if row is None:
            return {
                "app_id": app_id,
                "mode": "direct",
                "active_card_id": None,
                "direct_card_id": None,
                "failover_enabled": False,
                "updated_at": None,
            }
        return {
            "app_id": row["app_id"],
            "mode": row["mode"],
            "active_card_id": row["active_card_id"],
            "direct_card_id": row["direct_card_id"],
            "failover_enabled": bool(row["failover_enabled"]),
            "updated_at": row["updated_at"],
        }

    def set_active_card(self, app_id: str, card_id: str, mode: str = "direct") -> Dict[str, Any]:
        self._validate_app(app_id)
        if mode not in STATE_MODES:
            raise ValueError(f"mode must be one of {', '.join(STATE_MODES)}")
        raw = self._load_raw(card_id)
        if raw["app_id"] != app_id:
            raise ValueError("card does not belong to app")
        current = self.get_state(app_id)
        direct_card_id = card_id if mode == "direct" else current.get("direct_card_id")
        now = time.time()
        with self.store._lock:
            self.store._conn.execute(
                """INSERT INTO app_provider_state
                   (app_id, mode, active_card_id, direct_card_id, failover_enabled, updated_at)
                   VALUES (?,?,?,?,?,?)
                   ON CONFLICT(app_id) DO UPDATE SET
                       mode=excluded.mode,
                       active_card_id=excluded.active_card_id,
                       direct_card_id=excluded.direct_card_id,
                       failover_enabled=excluded.failover_enabled,
                       updated_at=excluded.updated_at""",
                (
                    app_id,
                    mode,
                    card_id,
                    direct_card_id,
                    1 if current.get("failover_enabled") else 0,
                    now,
                ),
            )
            self.store._conn.commit()
        return self.get_state(app_id)

    def clear_active_card(self, app_id: str) -> Dict[str, Any]:
        self._validate_app(app_id)
        current = self.get_state(app_id)
        with self.store._lock:
            self.store._conn.execute(
                """INSERT INTO app_provider_state
                   (app_id, mode, active_card_id, direct_card_id, failover_enabled, updated_at)
                   VALUES (?,?,?,?,?,?)
                   ON CONFLICT(app_id) DO UPDATE SET
                       mode=excluded.mode,
                       active_card_id=excluded.active_card_id,
                       direct_card_id=excluded.direct_card_id,
                       failover_enabled=excluded.failover_enabled,
                       updated_at=excluded.updated_at""",
                (
                    app_id,
                    "direct",
                    None,
                    None,
                    1 if current.get("failover_enabled") else 0,
                    time.time(),
                ),
            )
            self.store._conn.commit()
        return self.get_state(app_id)

    # -- writer target ----------------------------------------------------
    def resolve_target(self, card_id: str, api_key: Optional[str] = None) -> ProviderTarget:
        raw = self._load_raw(card_id)
        try:
            settings = json.loads(raw["settings_json"] or "{}")
        except (TypeError, ValueError):
            settings = {}
        settings = dict(settings) if isinstance(settings, dict) else {}
        credential_ref = settings.get("credential_ref")

        canonical = None
        if raw["provider_id"]:
            with self.store._lock:
                prow = self.store._conn.execute(
                    "SELECT * FROM providers WHERE id=?", (raw["provider_id"],)
                ).fetchone()
            if prow is not None:
                canonical = dict(prow)

        endpoints = self._fetch_endpoints(card_id)
        endpoint_url = None
        for endpoint in endpoints:
            if endpoint["is_default"]:
                endpoint_url = endpoint["url"]
                break
        if endpoint_url is None and endpoints:
            endpoint_url = endpoints[0]["url"]
        base_url = (
            endpoint_url
            or settings.get("base_url")
            or (canonical.get("base_url") if canonical else None)
        )
        default_model = (
            settings.get("default_model")
            or (canonical.get("default_model") if canonical else None)
        )
        settings.setdefault("upstream_format", raw["upstream_format"])
        mappings = self._fetch_model_mappings(card_id)
        if mappings:
            settings["model_mappings"] = mappings

        key = api_key
        if key is None and raw["kind"] != "official":
            ref = credential_ref or (canonical.get("keyring_ref") if canonical else None)
            if ref and self.vault is not None:
                key = self.vault.get_secret(ref)
        return ProviderTarget(
            app_id=raw["app_id"],
            name=raw["name"],
            kind=raw["kind"],
            card_id=raw["id"],
            base_url=base_url,
            api_key=key,
            default_model=default_model,
            settings=settings,
        )
