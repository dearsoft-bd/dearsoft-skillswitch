"""Additive (coexist) writers for apps that keep multiple providers side by side.

These apps do not replace a whole config on switch; each card owns one entry
(keyed by a stable provider key derived from the card id / settings.provider_key)
and every other entry stays untouched. Switching to a card upserts its entry;
official / removing the active card removes only that entry.
"""

from __future__ import annotations

import copy
import json
import re
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

from ..config_engine import (
    JsonEditError,
    JsonParseError,
    SurgicalJsonDocument,
    dumps_json,
    loads_jsonc,
)
from .base import (
    NeedsRoutingError,
    ParseError,
    ProviderTarget,
    SwitchPlan,
    WriterError,
    execute_plan,
    plan_file,
)

_PROTOCOL_FORMAT = {
    "openai-compatible": "openai_chat",
    "anthropic-compatible": "anthropic_messages",
    "gemini": "gemini_native",
    "custom": "openai_chat",
}


def _settings(target: ProviderTarget) -> Dict[str, Any]:
    return target.settings if isinstance(target.settings, dict) else {}


def _upstream_format(settings: Dict[str, Any]) -> Optional[str]:
    fmt = settings.get("upstream_format")
    if fmt is None and settings.get("legacy_protocol"):
        fmt = _PROTOCOL_FORMAT.get(str(settings.get("legacy_protocol")))
    return fmt


def additive_key(target: ProviderTarget) -> str:
    settings = _settings(target)
    raw = (
        settings.get("provider_key")
        or settings.get("key")
        or target.card_id
        or target.name
        or "dearsoft"
    )
    value = re.sub(r"[^A-Za-z0-9._-]+", "-", str(raw)).strip("-._")
    if not value:
        value = "dearsoft"
    if not value[0].isalnum():
        value = "p-" + value
    return value[:64]


def _read_text(path: Path, filename: str) -> Tuple[bool, Optional[str]]:
    try:
        if not path.exists():
            return False, None
        return True, path.read_text(encoding="utf-8")
    except (OSError, UnicodeDecodeError) as exc:
        raise WriterError(f"cannot read {filename} at {path}: {exc}") from exc


def _load_json_object(text: Optional[str], label: str, *, strict: bool) -> Dict[str, Any]:
    if text is None or text.strip() == "" or text.strip() == "null":
        return {}
    try:
        data = json.loads(text) if strict else loads_jsonc(text)
    except (ValueError, JsonParseError) as exc:
        raise ParseError(f"{label}: {exc}") from exc
    if data is None:
        return {}
    if not isinstance(data, dict):
        raise ParseError(f"{label}: root must be a JSON object")
    return data


def _open_jsonc(text: Optional[str], label: str) -> SurgicalJsonDocument:
    source = "{}" if text is None or text.strip() == "" else text
    try:
        return SurgicalJsonDocument.loads(source)
    except JsonEditError as exc:
        raise ParseError(f"{label}: {exc}") from exc


def _model_ids(target: ProviderTarget) -> List[str]:
    settings = _settings(target)
    ids: List[str] = []
    raw = settings.get("models")
    if isinstance(raw, list):
        for item in raw:
            if isinstance(item, str):
                mid = item.strip()
            elif isinstance(item, dict):
                value = item.get("model") or item.get("id") or item.get("slug") or item.get("name")
                mid = str(value).strip() if value else ""
            else:
                raise WriterError("models entries must be strings or objects")
            if mid and mid not in ids:
                ids.append(mid)
    elif isinstance(raw, dict):
        for key in raw:
            if isinstance(key, str) and key.strip() and key.strip() not in ids:
                ids.append(key.strip())
    if not ids:
        for candidate in (target.default_model, settings.get("default_model")):
            if candidate and str(candidate).strip():
                mid = str(candidate).strip()
                if mid not in ids:
                    ids.append(mid)
                break
    return ids


def _list_model_objects(target: ProviderTarget, key_name: str) -> List[Dict[str, Any]]:
    settings = _settings(target)
    raw = settings.get("models")
    result: List[Dict[str, Any]] = []
    if isinstance(raw, list):
        for item in raw:
            if isinstance(item, str):
                if item.strip():
                    result.append({key_name: item.strip()})
            elif isinstance(item, dict):
                item_copy = dict(item)
                if not item_copy.get(key_name):
                    alt = item_copy.get("id") or item_copy.get("model") or item_copy.get("name")
                    if alt:
                        item_copy[key_name] = str(alt)
                if item_copy.get(key_name):
                    result.append(item_copy)
            else:
                raise WriterError("models entries must be strings or objects")
    elif isinstance(raw, dict):
        for mid, value in raw.items():
            if not isinstance(mid, str) or not mid.strip():
                continue
            if isinstance(value, dict):
                item_copy = {"name": value.get("name") or mid, "id": mid}
                item_copy = dict(value)
                item_copy.setdefault(key_name, mid)
                result.append(item_copy)
            else:
                result.append({key_name: mid})
    if not result:
        for candidate in (target.default_model, settings.get("default_model")):
            if candidate and str(candidate).strip():
                result.append({key_name: str(candidate).strip()})
                break
    return result


class AdditiveAdapter:
    app_id = ""
    display_name = ""
    filename = ""
    mode = 0o600
    restart_required = True

    def config_path(self, config_dir: Path) -> Path:
        return Path(config_dir) / self.filename

    def upsert(
        self, target: ProviderTarget, key: str, exists: bool, text: Optional[str]
    ) -> Tuple[str, List[str]]:
        raise NotImplementedError

    def remove(
        self, target: ProviderTarget, key: str, exists: bool, text: Optional[str]
    ) -> Tuple[Optional[str], List[str]]:
        raise NotImplementedError


# ------------------------------------------------------------------ OpenCode


class OpenCodeAdapter(AdditiveAdapter):
    app_id = "opencode"
    display_name = "OpenCode"
    filename = "opencode.json"

    def config_path(self, config_dir: Path) -> Path:
        config_dir = Path(config_dir)
        jsonc = config_dir / "opencode.jsonc"
        if jsonc.exists():
            return jsonc
        return config_dir / "opencode.json"

    @staticmethod
    def _models(target: ProviderTarget) -> Dict[str, Any]:
        settings = _settings(target)
        result: Dict[str, Any] = {}
        raw = settings.get("models")
        if isinstance(raw, dict):
            for mid, value in raw.items():
                if not isinstance(mid, str) or not mid.strip():
                    continue
                mid = mid.strip()
                if isinstance(value, dict):
                    entry = dict(value)
                    entry.setdefault("name", mid)
                else:
                    entry = {"name": str(value) if value else mid}
                result[mid] = entry
        elif isinstance(raw, list):
            for item in raw:
                if isinstance(item, str) and item.strip():
                    mid = item.strip()
                    result[mid] = {"name": mid}
                elif isinstance(item, dict):
                    value = item.get("id") or item.get("model") or item.get("name")
                    if not value:
                        continue
                    mid = str(value).strip()
                    entry = {k: v for k, v in item.items() if k != "id"}
                    entry.setdefault("name", mid)
                    result[mid] = entry
        if not result and target.default_model and str(target.default_model).strip():
            mid = str(target.default_model).strip()
            result[mid] = {"name": mid}
        return result

    def _entry(self, target: ProviderTarget, key: str) -> Dict[str, Any]:
        settings = _settings(target)
        fmt = _upstream_format(settings)
        npm = settings.get("npm")
        if not npm:
            mapping = {
                None: "@ai-sdk/openai-compatible",
                "openai_chat": "@ai-sdk/openai-compatible",
                "openai_responses": "@ai-sdk/openai",
                "anthropic_messages": "@ai-sdk/anthropic",
                "gemini_native": "@ai-sdk/google",
            }
            if fmt not in mapping:
                raise NeedsRoutingError(f"OpenCode does not support upstream format {fmt}")
            npm = mapping[fmt]
        base_url = target.base_url or settings.get("base_url")
        if not base_url:
            raise WriterError("opencode_missing_base_url")
        options: Dict[str, Any] = {"baseURL": str(base_url)}
        extra = settings.get("options")
        if isinstance(extra, dict):
            for option_key, option_value in extra.items():
                if option_key not in ("baseURL", "apiKey"):
                    options[option_key] = option_value
        if target.api_key:
            options["apiKey"] = str(target.api_key)
        entry: Dict[str, Any] = {
            "npm": str(npm),
            "name": target.name or key,
            "options": options,
        }
        models = self._models(target)
        if models:
            entry["models"] = models
        return entry

    def upsert(self, target, key, exists, text):
        entry = self._entry(target, key)
        if text is None or text.strip() == "":
            return dumps_json({"provider": {key: entry}}), []
        document = _open_jsonc(text, self.filename)
        providers = document.get(["provider"])
        if providers is not None and not isinstance(providers, dict):
            raise ParseError(f"{self.filename}: provider must be an object")
        if isinstance(providers, dict) and providers.get(key) == entry:
            return text, []
        document.set(["provider", key], entry)
        return document.render(), []

    def remove(self, target, key, exists, text):
        if text is None:
            return None, ["config_file_missing"]
        document = _open_jsonc(text, self.filename)
        providers = document.get(["provider"])
        if providers is None:
            return text, []
        if not isinstance(providers, dict):
            raise ParseError(f"{self.filename}: provider must be an object")
        if key not in providers:
            return text, []
        document.delete(["provider", key])
        return document.render(), []


# ------------------------------------------------------------------------ Pi


class PiAdapter(AdditiveAdapter):
    app_id = "pi"
    display_name = "Pi"
    filename = "models.json"

    def _entry(self, target: ProviderTarget, key: str) -> Dict[str, Any]:
        settings = _settings(target)
        fmt = _upstream_format(settings)
        mapping = {
            None: "openai-completions",
            "openai_chat": "openai-completions",
            "openai_responses": "openai-responses",
            "anthropic_messages": "anthropic-messages",
            "gemini_native": "google-generative-ai",
        }
        api = settings.get("api") or mapping.get(fmt)
        if not api:
            raise NeedsRoutingError(f"Pi does not support upstream format {fmt}")
        base_url = target.base_url or settings.get("base_url")
        if not base_url:
            raise WriterError("pi_missing_base_url")
        models = _list_model_objects(target, "id")
        if not models:
            raise WriterError("pi_missing_model")
        entry: Dict[str, Any] = {
            "name": target.name or key,
            "baseUrl": str(base_url),
            "api": str(api),
        }
        if target.api_key:
            entry["apiKey"] = str(target.api_key)
        headers = settings.get("headers")
        if isinstance(headers, dict) and headers:
            entry["headers"] = dict(headers)
        compat = settings.get("compat")
        if isinstance(compat, dict) and compat:
            entry["compat"] = dict(compat)
        entry["models"] = models
        return entry

    def upsert(self, target, key, exists, text):
        entry = self._entry(target, key)
        if text is None or text.strip() == "":
            return dumps_json({"providers": {key: entry}}), []
        document = _open_jsonc(text, self.filename)
        providers = document.get(["providers"])
        if providers is not None and not isinstance(providers, dict):
            raise ParseError(f"{self.filename}: providers must be an object")
        if isinstance(providers, dict) and providers.get(key) == entry:
            return text, []
        document.set(["providers", key], entry)
        return document.render(), []

    def remove(self, target, key, exists, text):
        if text is None:
            return None, ["config_file_missing"]
        document = _open_jsonc(text, self.filename)
        providers = document.get(["providers"])
        if providers is None:
            return text, []
        if not isinstance(providers, dict):
            raise ParseError(f"{self.filename}: providers must be an object")
        if key not in providers:
            return text, []
        document.delete(["providers", key])
        return document.render(), []


# ------------------------------------------------------------------- Copilot


class CopilotAdapter(AdditiveAdapter):
    app_id = "copilot"
    display_name = "GitHub Copilot CLI"
    filename = "providers.json"

    def _entry_and_models(
        self, target: ProviderTarget, key: str
    ) -> Tuple[Dict[str, Any], List[Dict[str, Any]]]:
        settings = _settings(target)
        fmt = _upstream_format(settings)
        if fmt not in (None, "openai_chat", "openai_responses", "anthropic_messages"):
            raise NeedsRoutingError(
                f"GitHub Copilot CLI BYOK does not support upstream format {fmt}"
            )
        provider_cfg = settings.get("provider")
        provider_cfg = dict(provider_cfg) if isinstance(provider_cfg, dict) else {}
        if fmt == "anthropic_messages":
            protocol = {"type": "anthropic"}
        elif fmt == "openai_responses":
            protocol = {"type": "openai", "wireApi": "responses"}
        elif fmt == "openai_chat":
            protocol = {"type": "openai", "wireApi": "completions"}
        elif provider_cfg.get("type") in ("openai", "anthropic", "azure"):
            protocol = {"type": provider_cfg.get("type")}
            if provider_cfg.get("wireApi") in ("completions", "responses"):
                protocol["wireApi"] = provider_cfg.get("wireApi")
        else:
            protocol = {"type": "openai", "wireApi": "completions"}

        base_url = target.base_url or provider_cfg.get("baseUrl") or settings.get("base_url")
        if not base_url:
            raise WriterError("copilot_missing_base_url")
        entry: Dict[str, Any] = {"name": key}
        entry.update(protocol)
        for field, value in provider_cfg.items():
            if field in ("name", "type", "wireApi", "baseUrl", "apiKey"):
                continue
            entry[field] = value
        entry["baseUrl"] = str(base_url)
        api_key = target.api_key or provider_cfg.get("apiKey")
        if api_key is not None:
            entry["apiKey"] = str(api_key)
        if len(key) > 64 or any(ch.isspace() or ch in "/\x00" for ch in key):
            raise WriterError("copilot_invalid_provider_key")

        models: List[Dict[str, Any]] = []
        raw_models = _list_model_objects(target, "id")
        for item in raw_models:
            model_id = str(item.get("id") or "").strip()
            if not model_id:
                raise WriterError("copilot_model_missing_id")
            model: Dict[str, Any] = {"id": model_id, "provider": key}
            for field, value in item.items():
                if field not in ("id", "provider"):
                    model[field] = value
            models.append(model)
        if not models:
            raise WriterError("copilot_missing_model")
        ids = [model["id"] for model in models]
        if len(set(ids)) != len(ids):
            raise WriterError("copilot_duplicate_model_id")
        return entry, models

    def upsert(self, target, key, exists, text):
        entry, new_models = self._entry_and_models(target, key)
        before = _load_json_object(text, self.filename, strict=True)
        data = copy.deepcopy(before)
        providers = data.get("providers")
        if providers is None:
            providers = []
            data["providers"] = providers
        if not isinstance(providers, list):
            raise ParseError(f"{self.filename}: providers must be an array")
        position = None
        for index, item in enumerate(providers):
            if isinstance(item, dict) and item.get("name") == key:
                position = index
                break
        if position is None:
            providers.append(entry)
        else:
            providers[position] = entry
        models = data.get("models")
        if models is None:
            models = []
            data["models"] = models
        if not isinstance(models, list):
            raise ParseError(f"{self.filename}: models must be an array")
        first = None
        for index, item in enumerate(models):
            if isinstance(item, dict) and item.get("provider") == key:
                first = index
                break
        kept = [
            item
            for item in models
            if not (isinstance(item, dict) and item.get("provider") == key)
        ]
        insert_at = first if first is not None else len(kept)
        insert_at = min(insert_at, len(kept))
        combined = kept[:insert_at] + new_models + kept[insert_at:]
        data["models"] = combined
        if text is not None and data == before:
            return text, []
        return dumps_json(data), []

    def remove(self, target, key, exists, text):
        if text is None:
            return None, ["config_file_missing"]
        before = _load_json_object(text, self.filename, strict=True)
        data = copy.deepcopy(before)
        changed = False
        providers = data.get("providers")
        if isinstance(providers, list):
            kept = [
                item
                for item in providers
                if not (isinstance(item, dict) and item.get("name") == key)
            ]
            if len(kept) != len(providers):
                data["providers"] = kept
                changed = True
        elif providers is not None:
            raise ParseError(f"{self.filename}: providers must be an array")
        models = data.get("models")
        if isinstance(models, list):
            kept_models = [
                item
                for item in models
                if not (isinstance(item, dict) and item.get("provider") == key)
            ]
            if len(kept_models) != len(models):
                data["models"] = kept_models
                changed = True
        elif models is not None:
            raise ParseError(f"{self.filename}: models must be an array")
        if not changed:
            return text, []
        return dumps_json(data), []


# ------------------------------------------------------------------ CodeBuddy


CODEBUDDY_OPTIONAL_FIELDS = (
    "api",
    "maxInputTokens",
    "maxOutputTokens",
    "supportsToolCall",
    "supportsImages",
    "supportsReasoning",
)


class CodeBuddyAdapter(AdditiveAdapter):
    app_id = "codebuddy"
    display_name = "CodeBuddy CLI"
    filename = "models.json"
    restart_required = False

    def _entry(self, target: ProviderTarget, key: str) -> Dict[str, Any]:
        settings = _settings(target)
        base_url = target.base_url or settings.get("base_url")
        if not base_url:
            raise WriterError("codebuddy_missing_base_url")
        entry: Dict[str, Any] = {
            "id": key,
            "name": target.name or key,
            "vendor": settings.get("vendor") or target.name or key,
            "url": str(base_url),
        }
        if target.api_key is not None:
            entry["apiKey"] = str(target.api_key)
        for field in CODEBUDDY_OPTIONAL_FIELDS:
            if field in settings and settings[field] is not None:
                entry[field] = settings[field]
        for numeric in ("maxInputTokens", "maxOutputTokens"):
            if numeric in entry and (
                isinstance(entry[numeric], bool)
                or not isinstance(entry[numeric], int)
                or entry[numeric] <= 0
            ):
                raise WriterError(f"codebuddy_invalid_{numeric}")
        return entry

    def upsert(self, target, key, exists, text):
        entry = self._entry(target, key)
        before = _load_json_object(text, self.filename, strict=True)
        data = copy.deepcopy(before)
        models = data.get("models")
        if models is None:
            models = []
            data["models"] = models
        if not isinstance(models, list):
            raise ParseError(f"{self.filename}: models must be an array")
        index = None
        for position, item in enumerate(models):
            if isinstance(item, dict) and item.get("id") == key:
                index = position
                break
        if index is None:
            models.append(entry)
        else:
            models[index] = entry
        available = data.get("availableModels")
        if isinstance(available, list) and available and key not in available:
            available.append(key)
        if text is not None and data == before:
            return text, []
        return dumps_json(data), []

    def remove(self, target, key, exists, text):
        if text is None:
            return None, ["config_file_missing"]
        before = _load_json_object(text, self.filename, strict=True)
        data = copy.deepcopy(before)
        changed = False
        models = data.get("models")
        if isinstance(models, list):
            kept = [
                item
                for item in models
                if not (isinstance(item, dict) and item.get("id") == key)
            ]
            if len(kept) != len(models):
                data["models"] = kept
                changed = True
        elif models is not None:
            raise ParseError(f"{self.filename}: models must be an array")
        available = data.get("availableModels")
        if isinstance(available, list):
            kept_available = [item for item in available if item != key]
            if len(kept_available) != len(available):
                data["availableModels"] = kept_available
                changed = True
        if not changed:
            return text, []
        return dumps_json(data), []


# ------------------------------------------------------------------ WorkBuddy


WORKBUDDY_OWNER_FIELD = "ccSwitchProviderId"
WORKBUDDY_SHARED_FIELDS = ("vendor", "url", "apiKey", "api")


def _blank(value: Any) -> bool:
    if value is None:
        return True
    if isinstance(value, str):
        return value.strip() == ""
    return False


class WorkBuddyAdapter(AdditiveAdapter):
    app_id = "workbuddy"
    display_name = "WorkBuddy"
    filename = "models.json"
    restart_required = False

    @staticmethod
    def _load(text: Optional[str]) -> Dict[str, Any]:
        if text is None or text.strip() == "" or text.strip() == "null":
            return {}
        try:
            parsed = json.loads(text)
        except ValueError as exc:
            raise ParseError(f"WorkBuddy models.json: {exc}") from exc
        if parsed is None:
            return {}
        if isinstance(parsed, list):
            return {"models": parsed}
        if not isinstance(parsed, dict):
            raise ParseError("WorkBuddy models.json: root must be a JSON object")
        return parsed

    def _entries(self, target: ProviderTarget, key: str) -> List[Dict[str, Any]]:
        settings = _settings(target)
        raw = settings.get("models")
        models: List[Dict[str, Any]] = []
        if isinstance(raw, list):
            for item in raw:
                if isinstance(item, str):
                    if item.strip():
                        models.append({"id": item.strip()})
                elif isinstance(item, dict):
                    models.append(dict(item))
                else:
                    raise WriterError("workbuddy_models_must_be_objects")
        elif isinstance(raw, dict):
            for mid, value in raw.items():
                if not isinstance(mid, str) or not mid.strip():
                    continue
                entry = dict(value) if isinstance(value, dict) else {}
                entry.setdefault("id", mid.strip())
                models.append(entry)
        if not models:
            if target.default_model and str(target.default_model).strip():
                models.append({"id": str(target.default_model).strip()})
        if not models:
            raise WriterError("workbuddy_missing_model")
        shared: Dict[str, Any] = {}
        vendor = settings.get("vendor") or target.name
        if not _blank(vendor):
            shared["vendor"] = vendor
        url = target.base_url or settings.get("url")
        if _blank(url):
            raise WriterError("workbuddy_missing_url")
        shared["url"] = url
        if target.api_key:
            shared["apiKey"] = str(target.api_key)
        if not _blank(settings.get("api")):
            shared["api"] = settings.get("api")
        entries: List[Dict[str, Any]] = []
        seen = set()
        for model in models:
            model_id = model.get("id") or model.get("model")
            if _blank(model_id):
                raise WriterError("workbuddy_model_missing_id")
            model_id = str(model_id).strip()
            if model_id in seen:
                raise WriterError(f"workbuddy_duplicate_model: {model_id}")
            seen.add(model_id)
            entry: Dict[str, Any] = {"id": model_id}
            for field, value in model.items():
                if field in ("id", "model", WORKBUDDY_OWNER_FIELD):
                    continue
                entry[field] = value
            for field in WORKBUDDY_SHARED_FIELDS:
                if field not in entry and field in shared and not _blank(shared[field]):
                    entry[field] = shared[field]
            if _blank(entry.get("name")):
                if not _blank(entry.get("vendor")):
                    entry["name"] = entry["vendor"]
                else:
                    entry.pop("name", None)
            entry[WORKBUDDY_OWNER_FIELD] = key
            entries.append(entry)
        return entries

    def upsert(self, target, key, exists, text):
        new_entries = self._entries(target, key)
        before = self._load(text)
        data = copy.deepcopy(before)
        models = data.get("models")
        if models is None:
            models = []
        if not isinstance(models, list):
            raise ParseError('WorkBuddy models.json "models" must be an array')
        existing = [item for item in models if isinstance(item, dict)]
        removed_ids = [
            str(item.get("id"))
            for item in existing
            if item.get(WORKBUDDY_OWNER_FIELD) == key and not _blank(item.get("id"))
        ]
        kept = [item for item in models if not (isinstance(item, dict) and item.get(WORKBUDDY_OWNER_FIELD) == key)]
        new_ids = [entry["id"] for entry in new_entries]
        other_ids = {
            str(item.get("id"))
            for item in kept
            if isinstance(item, dict) and not _blank(item.get("id"))
        }
        conflict = next((mid for mid in new_ids if mid in other_ids), None)
        if conflict is not None:
            raise WriterError(f"workbuddy_duplicate_model: {conflict}")
        data["models"] = kept + new_entries
        available = data.get("availableModels")
        if isinstance(available, list) and available:
            filtered = [
                value
                for value in available
                if not (isinstance(value, str) and value in removed_ids and value not in new_ids)
            ]
            for mid in new_ids:
                if mid not in filtered:
                    filtered.append(mid)
            data["availableModels"] = filtered
        if text is not None and data == before:
            return text, []
        return dumps_json(data), []

    def remove(self, target, key, exists, text):
        if text is None:
            return None, ["config_file_missing"]
        before = self._load(text)
        models = before.get("models")
        if models is None:
            return text, []
        if not isinstance(models, list):
            raise ParseError('WorkBuddy models.json "models" must be an array')
        removed_ids = [
            str(item.get("id"))
            for item in models
            if isinstance(item, dict)
            and item.get(WORKBUDDY_OWNER_FIELD) == key
            and not _blank(item.get("id"))
        ]
        kept = [
            item
            for item in models
            if not (isinstance(item, dict) and item.get(WORKBUDDY_OWNER_FIELD) == key)
        ]
        if len(kept) == len(models):
            return text, []
        data = copy.deepcopy(before)
        data["models"] = kept
        available = data.get("availableModels")
        if isinstance(available, list):
            data["availableModels"] = [
                value
                for value in available
                if not (isinstance(value, str) and value in removed_ids)
            ]
        return dumps_json(data), []


# ---------------------------------------------------------------------- Qoder


class QoderAdapter(AdditiveAdapter):
    app_id = "qoder"
    display_name = "Qoder"
    filename = "settings.json"

    def _entry(self, target: ProviderTarget, key: str) -> Dict[str, Any]:
        settings = _settings(target)
        fmt = _upstream_format(settings)
        mapping = {
            None: "openai",
            "openai_chat": "openai",
            "openai_responses": "openai-responses",
            "anthropic_messages": "anthropic",
        }
        protocol = settings.get("protocol") or mapping.get(fmt)
        if protocol not in ("openai", "openai-responses", "anthropic"):
            raise NeedsRoutingError(f"Qoder does not support upstream format {fmt}")
        base_url = target.base_url or settings.get("base_url")
        if not base_url:
            raise WriterError("qoder_missing_base_url")
        raw_models = _list_model_objects(target, "model")
        models: List[Dict[str, Any]] = []
        seen = set()
        for item in raw_models:
            mid = str(item.get("model") or "").strip()
            if not mid:
                raise WriterError("qoder_model_missing_id")
            if mid in seen:
                raise WriterError(f"qoder_duplicate_model: {mid}")
            seen.add(mid)
            model_entry: Dict[str, Any] = {"model": mid}
            for field, value in item.items():
                if field in ("model", "id"):
                    continue
                model_entry[field] = value
            models.append(model_entry)
        if not models:
            raise WriterError("qoder_missing_model")
        return {
            "displayName": target.name or key,
            "type": "openai-compatible",
            "protocol": protocol,
            "authType": "api-key" if protocol == "anthropic" else "bearer",
            "baseUrl": str(base_url),
            "apiKey": str(target.api_key) if target.api_key is not None else "",
            "model": models[0]["model"],
            "models": models,
        }

    def upsert(self, target, key, exists, text):
        entry = self._entry(target, key)
        default_model = f"{key}/{entry['model']}"
        if text is None or text.strip() == "":
            return dumps_json(
                {"providers": {key: entry}, "model": {"name": default_model}}
            ), []
        document = _open_jsonc(text, self.filename)
        providers = document.get(["providers"])
        if providers is not None and not isinstance(providers, dict):
            raise ParseError("Qoder providers must be an object")
        model_block = document.get(["model"])
        if model_block is not None and not isinstance(model_block, dict):
            raise ParseError("Qoder model must be an object")
        if (
            isinstance(providers, dict)
            and providers.get(key) == entry
            and document.get(["model", "name"]) == default_model
        ):
            return text, []
        document.set(["providers", key], entry)
        document.set(["model", "name"], default_model)
        return document.render(), []

    def remove(self, target, key, exists, text):
        if text is None:
            return None, ["config_file_missing"]
        document = _open_jsonc(text, self.filename)
        providers = document.get(["providers"])
        if providers is None:
            return text, []
        if not isinstance(providers, dict):
            raise ParseError("Qoder providers must be an object")
        if key not in providers:
            return text, []
        document.delete(["providers", key])
        model_name = document.get(["model", "name"])
        if isinstance(model_name, str) and model_name.startswith(f"{key}/"):
            document.set(["model", "name"], "auto")
        return document.render(), []


# ---------------------------------------------------------------------- ZCode


ZCODE_API_TYPES = {
    "anthropic": "anthropic-messages",
    "openai": "openai-responses",
    "openai-compatible": "openai-chat-completions",
}


class ZCodeAdapter(AdditiveAdapter):
    app_id = "zcode"
    display_name = "ZCode"
    filename = "provider_config.json"
    restart_required = True

    def config_path(self, config_dir: Path) -> Path:
        return Path(config_dir) / "v2" / self.filename

    def _rule(self, target: ProviderTarget, key: str) -> Dict[str, Any]:
        settings = _settings(target)
        fmt = _upstream_format(settings)
        fmt_to_kind = {
            None: "anthropic",
            "anthropic_messages": "anthropic",
            "openai_responses": "openai",
            "openai_chat": "openai-compatible",
        }
        kind = settings.get("kind") or fmt_to_kind.get(fmt)
        if kind not in ZCODE_API_TYPES:
            raise NeedsRoutingError(f"ZCode does not support upstream format {fmt}")
        base_url = target.base_url or settings.get("base_url")
        if not base_url:
            raise WriterError("zcode_missing_base_url")
        model_ids = _model_ids(target)
        access: Dict[str, Any] = {"type": "api-key"}
        if target.api_key:
            access["apiKey"] = str(target.api_key)
        rule: Dict[str, Any] = {
            "providerId": key,
            "providerName": target.name or key,
            "enabled": True,
            "config": {
                "group": "standard-personal",
                "access": access,
                "personalModelIds": list(model_ids),
                "modelOrder": list(model_ids),
                "api": {"type": ZCODE_API_TYPES[kind], "baseUrl": str(base_url)},
            },
        }
        return rule

    def _prepare_document(self, data: Dict[str, Any]) -> None:
        root = data
        version = root.get("schemaVersion")
        if version is None:
            root["schemaVersion"] = 1
        elif version != 1:
            raise ParseError("ZCode provider_config.json: unsupported schemaVersion")
        config = root.get("config")
        if config is None:
            config = {}
            root["config"] = config
        if not isinstance(config, dict):
            raise ParseError("ZCode provider_config.json: config must be an object")
        model_rules = config.get("modelConfigRules")
        if model_rules is None:
            model_rules = {"providerModelRules": [], "manualProviderModelRules": []}
            config["modelConfigRules"] = model_rules
        if not isinstance(model_rules, dict):
            raise ParseError("ZCode provider_config.json: modelConfigRules must be an object")
        for field in ("providerModelRules", "manualProviderModelRules"):
            if field not in model_rules:
                model_rules[field] = []
            if not isinstance(model_rules[field], list):
                raise ParseError(
                    f"ZCode provider_config.json: modelConfigRules.{field} must be an array"
                )
        provider_rules = config.get("providerConfigRules")
        if provider_rules is None:
            provider_rules = {}
            config["providerConfigRules"] = provider_rules
        if not isinstance(provider_rules, dict):
            raise ParseError("ZCode provider_config.json: providerConfigRules must be an object")
        rules = provider_rules.get("providerRules")
        if rules is None:
            rules = []
            provider_rules["providerRules"] = rules
        if not isinstance(rules, list):
            raise ParseError("ZCode provider_config.json: providerRules must be an array")

    def upsert(self, target, key, exists, text):
        rule = self._rule(target, key)
        before = _load_json_object(text, self.filename, strict=True)
        data = copy.deepcopy(before) if before else {}
        self._prepare_document(data)
        rules = data["config"]["providerConfigRules"]["providerRules"]
        position = None
        for index, item in enumerate(rules):
            if isinstance(item, dict) and item.get("providerId") == key:
                position = index
                break
        if position is None:
            rules.append(rule)
        else:
            rules[position] = rule
        if text is not None and data == before:
            return text, []
        return dumps_json(data), []

    def remove(self, target, key, exists, text):
        if text is None:
            return None, ["config_file_missing"]
        before = _load_json_object(text, self.filename, strict=True)
        data = copy.deepcopy(before)
        config = data.get("config")
        if config is None:
            return text, []
        if not isinstance(config, dict):
            raise ParseError("ZCode provider_config.json: config must be an object")
        changed = False
        provider_rules = config.get("providerConfigRules")
        if isinstance(provider_rules, dict):
            rules = provider_rules.get("providerRules")
            if isinstance(rules, list):
                kept = [
                    item
                    for item in rules
                    if not (isinstance(item, dict) and item.get("providerId") == key)
                ]
                if len(kept) != len(rules):
                    provider_rules["providerRules"] = kept
                    changed = True
            elif rules is not None:
                raise ParseError("ZCode provider_config.json: providerRules must be an array")
        elif provider_rules is not None:
            raise ParseError(
                "ZCode provider_config.json: providerConfigRules must be an object"
            )
        order = config.get("providerOrder")
        if isinstance(order, list):
            kept_order = [item for item in order if item != key]
            if len(kept_order) != len(order):
                config["providerOrder"] = kept_order
                changed = True
        model_rules = config.get("modelConfigRules")
        if isinstance(model_rules, dict):
            for field in ("providerModelRules", "manualProviderModelRules"):
                rules = model_rules.get(field)
                if isinstance(rules, list):
                    kept_rules = [
                        item
                        for item in rules
                        if not (isinstance(item, dict) and item.get("providerId") == key)
                    ]
                    if len(kept_rules) != len(rules):
                        model_rules[field] = kept_rules
                        changed = True
        selection = config.get("defaultModelSelection")
        if (
            isinstance(selection, dict)
            and selection.get("providerId") == key
        ):
            config.pop("defaultModelSelection", None)
            changed = True
        if not changed:
            return text, []
        return dumps_json(data), []


ADAPTERS = {
    "opencode": OpenCodeAdapter,
    "pi": PiAdapter,
    "copilot": CopilotAdapter,
    "codebuddy": CodeBuddyAdapter,
    "workbuddy": WorkBuddyAdapter,
    "qoder": QoderAdapter,
    "zcode": ZCodeAdapter,
}


# --------------------------------------------------------------- generic writer


class AdditiveWriter:
    adapter: AdditiveAdapter

    def __init__(self, config_dir: Path, backup_root: Optional[Path] = None) -> None:
        self.config_dir = Path(config_dir)
        self.backup_root = Path(backup_root) if backup_root is not None else None
        self.config_path = self.adapter.config_path(self.config_dir)
        self.settings_path = self.config_path
        self.app_id = self.adapter.app_id
        self.display_name = self.adapter.display_name
        self.restart_required = self.adapter.restart_required

    def plan(self, target: ProviderTarget) -> SwitchPlan:
        if target.app_id != self.app_id:
            raise WriterError("target app does not match writer")
        official = target.kind == "official"
        if official and not target.card_id:
            return SwitchPlan(self.app_id, target, files=[], warnings=["no_active_card"])
        exists, text = _read_text(self.config_path, self.adapter.filename)
        key = additive_key(target)
        warnings: List[str] = []
        if official:
            new_text, extra = self.adapter.remove(target, key, exists, text)
            warnings.extend(extra)
        else:
            new_text, extra = self.adapter.upsert(target, key, exists, text)
            warnings.extend(extra)
        files = []
        if new_text is not None:
            files.append(
                plan_file(
                    self.config_path,
                    self.adapter.filename,
                    exists,
                    text,
                    new_text,
                    mode=self.adapter.mode,
                )
            )
        if files and not any(item.changed for item in files):
            if "already_active" not in warnings:
                warnings.append("already_active")
        return SwitchPlan(self.app_id, target, files=files, warnings=warnings)

    def editor_view(self, target: ProviderTarget, *, include_content: bool = True) -> Dict[str, Any]:
        plan = self.plan(target)
        view = plan.preview(include_content=include_content)
        view["path"] = str(self.config_path)
        view["restart_required"] = self.restart_required
        return view

    def switch(
        self,
        target: ProviderTarget,
        *,
        journal: Any = None,
        expected_fingerprints: Optional[Dict[Any, Optional[str]]] = None,
        dry_run: bool = False,
    ) -> Dict[str, Any]:
        plan = self.plan(target)
        result = execute_plan(
            plan,
            self.backup_root,
            journal=journal,
            expected_fingerprints=expected_fingerprints,
            dry_run=dry_run,
        )
        result["preview"] = plan.preview(include_content=False)
        result["warnings"] = list(plan.warnings)
        result["restart_required"] = self.restart_required
        return result


class OpenCodeWriter(AdditiveWriter):
    adapter = OpenCodeAdapter()


class PiWriter(AdditiveWriter):
    adapter = PiAdapter()


class CopilotWriter(AdditiveWriter):
    adapter = CopilotAdapter()


class CodeBuddyWriter(AdditiveWriter):
    adapter = CodeBuddyAdapter()


class WorkBuddyWriter(AdditiveWriter):
    adapter = WorkBuddyAdapter()


class QoderWriter(AdditiveWriter):
    adapter = QoderAdapter()


class ZCodeWriter(AdditiveWriter):
    adapter = ZCodeAdapter()


__all__ = [
    "ADAPTERS",
    "AdditiveWriter",
    "CodeBuddyWriter",
    "CopilotWriter",
    "OpenCodeWriter",
    "PiWriter",
    "QoderWriter",
    "WorkBuddyWriter",
    "ZCodeWriter",
    "additive_key",
]
