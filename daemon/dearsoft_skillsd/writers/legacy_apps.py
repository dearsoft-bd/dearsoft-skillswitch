"""Additive writers for the non-JSON-family coexist apps (M1a-7).

OpenClaw (JSON5 -> strict JSON rewrite), Hermes / MiniMax Code / Oh My Pi
(block YAML with top-level section replacement so unrelated sections and
comments outside the touched section survive) and Kimi Code (TOML tables via
TomlDocument).
"""

from __future__ import annotations

import copy
import json
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

from ..config_engine import TomlDocument, dumps_json
from . import json5_lite, yaml_lite
from .additive import AdditiveAdapter, AdditiveWriter, _settings, _upstream_format
from .base import NeedsRoutingError, ParseError, ProviderTarget, WriterError

# ------------------------------------------------------------------ OpenClaw


OPENCLAW_APIS = (
    "openai-completions",
    "openai-responses",
    "anthropic-messages",
    "google-generative-ai",
    "bedrock-converse-stream",
)


def _openclaw_models(target: ProviderTarget) -> List[Dict[str, Any]]:
    settings = _settings(target)
    raw = settings.get("models")
    result: List[Dict[str, Any]] = []
    if isinstance(raw, list):
        for item in raw:
            if isinstance(item, str):
                if item.strip():
                    result.append({"id": item.strip()})
            elif isinstance(item, dict):
                value = item.get("id") or item.get("model")
                if not value or not str(value).strip():
                    raise WriterError("openclaw_model_missing_id")
                entry = {"id": str(value).strip()}
                for field, field_value in item.items():
                    if field not in ("id", "model"):
                        entry[field] = field_value
                result.append(entry)
            else:
                raise WriterError("openclaw_models_must_be_objects")
    elif isinstance(raw, dict):
        for mid, value in raw.items():
            if not isinstance(mid, str) or not mid.strip():
                continue
            entry = dict(value) if isinstance(value, dict) else {}
            entry["id"] = mid.strip()
            result.append(entry)
    if not result:
        for candidate in (target.default_model, settings.get("default_model")):
            if candidate and str(candidate).strip():
                result.append({"id": str(candidate).strip()})
                break
    if not result:
        raise WriterError("openclaw_missing_model")
    return result


class OpenClawAdapter(AdditiveAdapter):
    app_id = "openclaw"
    display_name = "OpenClaw"
    filename = "openclaw.json"
    restart_required = True

    @staticmethod
    def _load(text: Optional[str]) -> Dict[str, Any]:
        if text is None or text.strip() == "":
            return {}
        try:
            data = json5_lite.loads(text)
        except ValueError as exc:
            raise ParseError(f"OpenClaw openclaw.json: {exc}") from exc
        if data is None:
            return {}
        if not isinstance(data, dict):
            raise ParseError("OpenClaw config root must be an object")
        models = data.get("models")
        if models is not None and not isinstance(models, dict):
            raise ParseError("OpenClaw models must be an object")
        if isinstance(models, dict):
            providers = models.get("providers")
            if providers is not None and not isinstance(providers, dict):
                raise ParseError("OpenClaw models.providers must be an object")
        return data

    def _entry(self, target: ProviderTarget, key: str) -> Tuple[Dict[str, Any], str]:
        settings = _settings(target)
        fmt = _upstream_format(settings)
        api = settings.get("api")
        if not api:
            mapping = {
                None: "openai-completions",
                "openai_chat": "openai-completions",
                "openai_responses": "openai-responses",
                "anthropic_messages": "anthropic-messages",
                "gemini_native": "google-generative-ai",
            }
            api = mapping.get(fmt)
        if api not in OPENCLAW_APIS:
            raise NeedsRoutingError(f"OpenClaw does not support upstream format {fmt}")
        base_url = target.base_url or settings.get("base_url")
        if not base_url:
            raise WriterError("openclaw_missing_base_url")
        models = _openclaw_models(target)
        entry: Dict[str, Any] = {"baseUrl": str(base_url)}
        if target.api_key:
            entry["apiKey"] = str(target.api_key)
        entry["api"] = api
        headers = settings.get("headers")
        if isinstance(headers, dict) and headers:
            entry["headers"] = dict(headers)
        entry["models"] = models
        return entry, models[0]["id"]

    def upsert(self, target, key, exists, text):
        entry, first_model = self._entry(target, key)
        before = self._load(text)
        data = copy.deepcopy(before) if before else {"models": {"mode": "merge", "providers": {}}}
        models = data.setdefault("models", {"mode": "merge", "providers": {}})
        if not isinstance(models, dict):
            raise ParseError("OpenClaw models must be an object")
        providers = models.setdefault("providers", {})
        if not isinstance(providers, dict):
            raise ParseError("OpenClaw models.providers must be an object")
        providers[key] = entry
        if target.default_model or first_model:
            ref = f"{key}/{first_model}"
            agents = data.setdefault("agents", {})
            if not isinstance(agents, dict):
                raise ParseError("OpenClaw agents must be an object")
            defaults = agents.setdefault("defaults", {})
            if not isinstance(defaults, dict):
                raise ParseError("OpenClaw agents.defaults must be an object")
            existing_model = defaults.get("model")
            model_obj = dict(existing_model) if isinstance(existing_model, dict) else {}
            model_obj["primary"] = ref
            defaults["model"] = model_obj
        if text is not None and data == before:
            return text, []
        return dumps_json(data), []

    def remove(self, target, key, exists, text):
        if text is None:
            return None, ["config_file_missing"]
        before = self._load(text)
        data = copy.deepcopy(before)
        changed = False
        models = data.get("models")
        if isinstance(models, dict):
            providers = models.get("providers")
            if isinstance(providers, dict) and key in providers:
                providers.pop(key)
                changed = True
        agents = data.get("agents")
        defaults = agents.get("defaults") if isinstance(agents, dict) else None
        if isinstance(defaults, dict):
            model = defaults.get("model")
            if isinstance(model, dict):
                primary = model.get("primary")
                if isinstance(primary, str) and primary.startswith(f"{key}/"):
                    model.pop("primary", None)
                    changed = True
                    if not model:
                        defaults.pop("model", None)
            catalog = defaults.get("models")
            if isinstance(catalog, dict):
                prefix = f"{key}/"
                for ref in [k for k in catalog if isinstance(k, str) and k.startswith(prefix)]:
                    catalog.pop(ref, None)
                    changed = True
                if not catalog:
                    defaults.pop("models", None)
        if not changed:
            return text, []
        return dumps_json(data), []


# -------------------------------------------------------------------- Hermes


HERMES_API_MODES = (
    "chat_completions",
    "anthropic_messages",
    "codex_responses",
    "bedrock_converse",
)


def _hermes_models(target: ProviderTarget) -> Dict[str, Any]:
    settings = _settings(target)
    raw = settings.get("models")
    result: Dict[str, Any] = {}
    if isinstance(raw, dict):
        for mid, value in raw.items():
            if isinstance(mid, str) and mid.strip():
                result[mid.strip()] = dict(value) if isinstance(value, dict) else {}
    elif isinstance(raw, list):
        for item in raw:
            if isinstance(item, str) and item.strip():
                result[item.strip()] = {}
            elif isinstance(item, dict):
                mid = item.get("id") or item.get("model")
                if not mid or not str(mid).strip():
                    continue
                mid = str(mid).strip()
                entry: Dict[str, Any] = {}
                context = item.get("context_length", item.get("context_window", item.get("contextWindow")))
                if context is not None:
                    entry["context_length"] = context
                vision = item.get("supports_vision", item.get("supportsVision"))
                if vision is not None:
                    entry["supports_vision"] = bool(vision)
                result[mid] = entry
    if not result:
        for candidate in (target.default_model, settings.get("default_model")):
            if candidate and str(candidate).strip():
                result[str(candidate).strip()] = {}
                break
    return result


class HermesAdapter(AdditiveAdapter):
    app_id = "hermes"
    display_name = "Hermes"
    filename = "config.yaml"
    restart_required = True

    @staticmethod
    def _section(text: Optional[str], key: str) -> Any:
        try:
            return yaml_lite.parse_top_level_section(text, key)
        except yaml_lite.YamlLiteError as exc:
            raise ParseError(f"Hermes config.yaml: {exc}") from exc

    def _entry(self, target: ProviderTarget, key: str) -> Tuple[Dict[str, Any], Optional[str]]:
        settings = _settings(target)
        fmt = _upstream_format(settings)
        api_mode = settings.get("api_mode")
        if not api_mode:
            mapping = {
                None: "chat_completions",
                "openai_chat": "chat_completions",
                "anthropic_messages": "anthropic_messages",
                "openai_responses": "codex_responses",
            }
            api_mode = mapping.get(fmt)
        if api_mode not in HERMES_API_MODES:
            raise NeedsRoutingError(f"Hermes does not support upstream format {fmt}")
        base_url = target.base_url or settings.get("base_url")
        if not base_url:
            raise WriterError("hermes_missing_base_url")
        models = _hermes_models(target)
        entry: Dict[str, Any] = {
            "name": key,
            "base_url": str(base_url),
            "api_mode": api_mode,
        }
        if target.api_key:
            entry["api_key"] = str(target.api_key)
        first_model = None
        if models:
            entry["models"] = models
            first_model = next(iter(models))
            entry["model"] = first_model
        for field in ("rate_limit_delay", "request_timeout_seconds", "key_env"):
            if field in settings and settings[field] is not None:
                entry[field] = settings[field]
        return entry, first_model

    def upsert(self, target, key, exists, text):
        entry, first_model = self._entry(target, key)
        providers = self._section(text, "custom_providers")
        if providers is None:
            providers = []
        if not isinstance(providers, list):
            raise ParseError("Hermes custom_providers must be a list")
        replaced = False
        new_providers: List[Any] = []
        for item in providers:
            if isinstance(item, dict) and item.get("name") == key:
                if replaced:
                    continue
                merged = dict(item)
                merged.update(entry)
                new_providers.append(merged)
                replaced = True
            else:
                new_providers.append(item)
        if not replaced:
            new_providers.append(entry)
        new_text = yaml_lite.replace_top_level_section(text, "custom_providers", new_providers)
        model_section = self._section(new_text, "model")
        if model_section is None:
            model_section = {}
        if not isinstance(model_section, dict):
            raise ParseError("Hermes model section must be a mapping")
        if first_model:
            model_section["default"] = first_model
        model_section["provider"] = key
        new_text = yaml_lite.replace_top_level_section(new_text, "model", model_section)
        if text is not None and new_text == text:
            return text, []
        return new_text, []

    def remove(self, target, key, exists, text):
        if text is None:
            return None, ["config_file_missing"]
        providers = self._section(text, "custom_providers")
        if providers is None:
            providers = []
        if not isinstance(providers, list):
            raise ParseError("Hermes custom_providers must be a list")
        new_text = text
        changed = False
        remaining = [
            item for item in providers if not (isinstance(item, dict) and item.get("name") == key)
        ]
        if len(remaining) != len(providers):
            new_text = yaml_lite.replace_top_level_section(new_text, "custom_providers", remaining)
            changed = True
        model_section = self._section(new_text, "model")
        if isinstance(model_section, dict) and model_section.get("provider") == key:
            model_section.pop("provider", None)
            model_section.pop("default", None)
            changed = True
            if model_section:
                new_text = yaml_lite.replace_top_level_section(new_text, "model", model_section)
            else:
                new_text, _ = yaml_lite.remove_top_level_section(new_text, "model")
        if not changed or new_text == text:
            return text, []
        return new_text, []


# --------------------------------------------------------------- MiniMax Code


MCODE_APIS = ("anthropic-messages", "openai-completions", "openai-responses")


def _mcode_models(target: ProviderTarget) -> Dict[str, Any]:
    settings = _settings(target)
    raw = settings.get("models")
    result: Dict[str, Any] = {}
    if isinstance(raw, dict):
        for mid, value in raw.items():
            if isinstance(mid, str) and mid.strip():
                result[mid.strip()] = dict(value) if isinstance(value, dict) else {}
    elif isinstance(raw, list):
        for item in raw:
            if isinstance(item, str) and item.strip():
                result[item.strip()] = {}
            elif isinstance(item, dict):
                mid = item.get("id") or item.get("model")
                if not mid or not str(mid).strip():
                    continue
                entry = {
                    field: field_value
                    for field, field_value in item.items()
                    if field not in ("id", "model")
                }
                result[str(mid).strip()] = entry
    if not result:
        for candidate in (target.default_model, settings.get("default_model")):
            if candidate and str(candidate).strip():
                result[str(candidate).strip()] = {}
                break
    if not result:
        raise WriterError("mcode_missing_model")
    return result


class McodeAdapter(AdditiveAdapter):
    app_id = "mcode"
    display_name = "MiniMax Code"
    filename = "config.yaml"
    restart_required = True

    @staticmethod
    def _section(text: Optional[str], key: str) -> Any:
        try:
            return yaml_lite.parse_top_level_section(text, key)
        except yaml_lite.YamlLiteError as exc:
            raise ParseError(f"MCode config.yaml: {exc}") from exc

    def _entry(self, target: ProviderTarget, key: str) -> Dict[str, Any]:
        settings = _settings(target)
        fmt = _upstream_format(settings)
        api = settings.get("api")
        if not api:
            mapping = {
                None: "anthropic-messages",
                "anthropic_messages": "anthropic-messages",
                "openai_chat": "openai-completions",
                "openai_responses": "openai-responses",
            }
            api = mapping.get(fmt)
        if api not in MCODE_APIS:
            raise NeedsRoutingError(f"MiniMax Code does not support upstream format {fmt}")
        base_url = target.base_url or settings.get("base_url")
        if not base_url:
            raise WriterError("mcode_missing_base_url")
        options: Dict[str, Any] = {"baseURL": str(base_url)}
        if target.api_key:
            options["apiKey"] = str(target.api_key)
        extra = settings.get("options")
        if isinstance(extra, dict):
            extra_headers = extra.get("headers")
            if isinstance(extra_headers, dict) and extra_headers:
                options["headers"] = dict(extra_headers)
        headers = settings.get("headers")
        if isinstance(headers, dict) and headers:
            options["headers"] = dict(headers)
        return {
            "name": target.name or key,
            "kind": "custom",
            "enabled": True,
            "api": api,
            "options": options,
            "models": _mcode_models(target),
        }

    def upsert(self, target, key, exists, text):
        entry = self._entry(target, key)
        providers = self._section(text, "custom_provider")
        if providers is None:
            providers = {}
        if not isinstance(providers, dict):
            raise ParseError("MCode custom_provider must be a mapping")
        updated = dict(providers)
        existing = updated.get(key)
        if isinstance(existing, dict):
            merged = dict(existing)
            merged.update(entry)
            updated[key] = merged
        else:
            updated[key] = entry
        new_text = yaml_lite.replace_top_level_section(text, "custom_provider", updated)
        if text is not None and new_text == text:
            return text, []
        return new_text, []

    def remove(self, target, key, exists, text):
        if text is None:
            return None, ["config_file_missing"]
        providers = self._section(text, "custom_provider")
        if providers is None:
            return text, []
        if not isinstance(providers, dict):
            raise ParseError("MCode custom_provider must be a mapping")
        if key not in providers:
            return text, []
        prefix = f"custom_provider:{key}/"
        for field in ("defaultModel", "defaultLightModel"):
            selected = self._section(text, field)
            if isinstance(selected, str) and selected.startswith(prefix):
                raise WriterError(
                    f"mcode_default_model_selected: {field} points to this provider"
                )
        updated = dict(providers)
        updated.pop(key, None)
        new_text = yaml_lite.replace_top_level_section(text, "custom_provider", updated)
        if new_text == text:
            return text, []
        return new_text, []


# ----------------------------------------------------------------- Oh My Pi


OMP_APIS = (
    "openai-completions",
    "openai-responses",
    "openai-codex-responses",
    "azure-openai-responses",
    "anthropic-messages",
    "bedrock-converse-stream",
    "google-generative-ai",
    "google-gemini-cli",
    "google-vertex",
    "openrouter-decisions",
    "openai-decisions",
    "workers-ai-systemone",
    "typesafe",
)


def _omp_models(target: ProviderTarget) -> List[Dict[str, Any]]:
    settings = _settings(target)
    raw = settings.get("models")
    result: List[Dict[str, Any]] = []
    if isinstance(raw, list):
        for item in raw:
            if isinstance(item, str) and item.strip():
                result.append({"id": item.strip()})
            elif isinstance(item, dict):
                value = item.get("id") or item.get("model")
                if not value or not str(value).strip():
                    raise WriterError("omp_model_missing_id")
                entry = {"id": str(value).strip()}
                for field, field_value in item.items():
                    if field not in ("id", "model"):
                        entry[field] = field_value
                result.append(entry)
            else:
                raise WriterError("omp_models_must_be_objects")
    elif isinstance(raw, dict):
        for mid, value in raw.items():
            if not isinstance(mid, str) or not mid.strip():
                continue
            entry = dict(value) if isinstance(value, dict) else {}
            entry["id"] = mid.strip()
            result.append(entry)
    if not result:
        for candidate in (target.default_model, settings.get("default_model")):
            if candidate and str(candidate).strip():
                result.append({"id": str(candidate).strip()})
                break
    if not result:
        raise WriterError("omp_missing_model")
    return result


class OmpAdapter(AdditiveAdapter):
    app_id = "omp"
    display_name = "Oh My Pi"
    filename = "models.yml"
    restart_required = True

    def config_path(self, config_dir: Path) -> Path:
        config_dir = Path(config_dir)
        yml = config_dir / "models.yml"
        if yml.exists():
            return yml
        yaml_path = config_dir / "models.yaml"
        if yaml_path.exists():
            return yaml_path
        return yml

    @staticmethod
    def _section(text: Optional[str]) -> Any:
        try:
            return yaml_lite.parse_top_level_section(text, "providers")
        except yaml_lite.YamlLiteError as exc:
            raise ParseError(f"OMP models.yml: {exc}") from exc

    def _entry(self, target: ProviderTarget, key: str) -> Dict[str, Any]:
        settings = _settings(target)
        fmt = _upstream_format(settings)
        api = settings.get("api")
        if not api:
            mapping = {
                None: "openai-completions",
                "openai_chat": "openai-completions",
                "openai_responses": "openai-responses",
                "anthropic_messages": "anthropic-messages",
                "gemini_native": "google-generative-ai",
            }
            api = mapping.get(fmt)
        if api not in OMP_APIS:
            raise NeedsRoutingError(f"Oh My Pi does not support upstream format {fmt}")
        base_url = target.base_url or settings.get("base_url")
        if not base_url:
            raise WriterError("omp_missing_base_url")
        if not target.api_key:
            raise WriterError("omp_missing_api_key")
        entry: Dict[str, Any] = {
            "baseUrl": str(base_url),
            "apiKey": str(target.api_key),
            "api": api,
        }
        headers = settings.get("headers")
        if isinstance(headers, dict) and headers:
            entry["headers"] = dict(headers)
        compat = settings.get("compat")
        if isinstance(compat, dict) and compat:
            entry["compat"] = dict(compat)
        entry["models"] = _omp_models(target)
        return entry

    def upsert(self, target, key, exists, text):
        entry = self._entry(target, key)
        providers = self._section(text)
        if providers is None:
            providers = {}
        if not isinstance(providers, dict):
            raise ParseError("OMP models.yml providers must be a mapping")
        updated = dict(providers)
        updated[key] = entry
        new_text = yaml_lite.replace_top_level_section(text, "providers", updated)
        if text is not None and new_text == text:
            return text, []
        return new_text, []

    def remove(self, target, key, exists, text):
        if text is None:
            return None, ["config_file_missing"]
        providers = self._section(text)
        if providers is None:
            return text, []
        if not isinstance(providers, dict):
            raise ParseError("OMP models.yml providers must be a mapping")
        if key not in providers:
            return text, []
        updated = dict(providers)
        updated.pop(key, None)
        new_text = yaml_lite.replace_top_level_section(text, "providers", updated)
        if new_text == text:
            return text, []
        return new_text, []


# --------------------------------------------------------------- Kimi Code


KIMI_PROVIDER_TYPES = (
    "kimi",
    "openai",
    "openai_responses",
    "anthropic",
    "google-genai",
    "vertexai",
)
KIMI_MODEL_EXTRA_FIELDS = (
    "max_output_size",
    "adaptive_thinking",
    "reasoning_key",
    "support_efforts",
    "default_effort",
    "off_effort",
)


def _toml_section_key(section: str, prefix: str) -> Optional[str]:
    if not section.startswith(prefix):
        return None
    rest = section[len(prefix) :]
    if rest.startswith('"'):
        try:
            return json.loads(rest)
        except ValueError:
            return None
    if rest.startswith("'"):
        return rest.strip("'")
    return rest


class KimiAdapter(AdditiveAdapter):
    app_id = "kimi"
    display_name = "Kimi Code"
    filename = "config.toml"
    restart_required = True

    def _desired(
        self, target: ProviderTarget, key: str
    ) -> Tuple[Dict[str, Any], List[Tuple[str, Dict[str, Any]]]]:
        settings = _settings(target)
        fmt = _upstream_format(settings)
        ptype = settings.get("type")
        if not ptype:
            mapping = {
                None: "openai",
                "openai_chat": "openai",
                "openai_responses": "openai_responses",
                "anthropic_messages": "anthropic",
                "gemini_native": "google-genai",
            }
            ptype = mapping.get(fmt)
        if ptype not in KIMI_PROVIDER_TYPES:
            raise NeedsRoutingError(f"Kimi Code does not support upstream format {fmt}")
        base_url = target.base_url or settings.get("base_url")
        if not base_url:
            raise WriterError("kimi_missing_base_url")
        provider: Dict[str, Any] = {"type": ptype, "base_url": str(base_url)}
        api_key_env = settings.get("api_key_env")
        if target.api_key:
            provider["api_key"] = str(target.api_key)
        elif isinstance(api_key_env, str) and api_key_env.strip():
            provider["api_key_env"] = api_key_env.strip()
        else:
            raise WriterError("kimi_missing_api_key")

        default_context = settings.get("max_context_size") or settings.get("context_window")
        if not isinstance(default_context, int) or isinstance(default_context, bool) or default_context <= 0:
            default_context = 200000
        raw = settings.get("models")
        models: List[Tuple[str, Dict[str, Any]]] = []

        def add_model(alias: str, value: Dict[str, Any]) -> None:
            alias = str(alias or "").strip()
            if not alias:
                return
            model_id = value.get("model") or value.get("id") or alias
            model_id = str(model_id).strip()
            if not model_id:
                raise WriterError("kimi_model_missing_id")
            context = value.get(
                "max_context_size",
                value.get("context_window", value.get("contextWindow", default_context)),
            )
            if isinstance(context, bool) or not isinstance(context, int) or context <= 0:
                raise WriterError("kimi_invalid_max_context_size")
            entry: Dict[str, Any] = {
                "model": model_id,
                "max_context_size": context,
            }
            display = value.get("display_name", value.get("displayName", value.get("name")))
            if display:
                entry["display_name"] = str(display)
            caps = value.get("capabilities")
            if isinstance(caps, list) and all(isinstance(item, str) for item in caps):
                entry["capabilities"] = list(caps)
            for field in KIMI_MODEL_EXTRA_FIELDS:
                if field in value and value[field] is not None:
                    candidate = value[field]
                    if isinstance(candidate, (str, int, float, bool)) or (
                        isinstance(candidate, list)
                        and all(isinstance(item, str) for item in candidate)
                    ):
                        entry[field] = candidate
            if not any(existing == alias for existing, _ in models):
                models.append((alias, entry))

        if isinstance(raw, dict):
            for alias, value in raw.items():
                add_model(alias, dict(value) if isinstance(value, dict) else {})
        elif isinstance(raw, list):
            for item in raw:
                if isinstance(item, str) and item.strip():
                    add_model(item.strip(), {})
                elif isinstance(item, dict):
                    alias = item.get("key") or item.get("alias") or item.get("id") or item.get("model")
                    add_model(str(alias or ""), dict(item))
        if not models:
            for candidate in (target.default_model, settings.get("default_model")):
                if candidate and str(candidate).strip():
                    mid = str(candidate).strip()
                    add_model(
                        mid,
                        {
                            "model": mid,
                            "display_name": settings.get("display_name")
                            or settings.get("displayName")
                            or target.name
                            or mid,
                        },
                    )
                    break
        if not models:
            raise WriterError("kimi_missing_model")
        return provider, models

    def upsert(self, target, key, exists, text):
        provider, models = self._desired(target, key)
        original = text or ""
        document = TomlDocument(original)
        old_default = document.get_value(None, "default_model")
        provider_section = f"providers.{json.dumps(key)}"
        document.set_value(provider_section, "type", provider["type"])
        document.set_value(provider_section, "base_url", provider["base_url"])
        for field in ("api_key", "api_key_env"):
            if field in provider:
                document.set_value(provider_section, field, provider[field])
            elif document.has_key(provider_section, field):
                document.remove_key(provider_section, field)

        existing_sections = list(document.section_names())
        for section in existing_sections:
            if _toml_section_key(section, "models.") is not None and document.get_value(
                section, "provider"
            ) == key:
                document.remove_section(section)

        aliases = [alias for alias, _ in models]
        for alias, entry in models:
            section = f"models.{json.dumps(alias)}"
            document.set_value(section, "provider", key)
            for field in ("model", "max_context_size", "display_name", "capabilities"):
                if field in entry:
                    document.set_value(section, field, entry[field])
                elif document.has_key(section, field):
                    document.remove_key(section, field)
            for field in KIMI_MODEL_EXTRA_FIELDS:
                if field in entry:
                    document.set_value(section, field, entry[field])
                elif document.has_key(section, field):
                    document.remove_key(section, field)
        new_default = old_default if old_default in aliases else aliases[0]
        document.set_value(None, "default_model", new_default)
        rendered = document.render()
        if text is not None and rendered == text:
            return text, []
        return rendered, []

    def remove(self, target, key, exists, text):
        if text is None:
            return None, ["config_file_missing"]
        document = TomlDocument(text)
        changed = False
        removed_aliases = set()
        provider_sections = [
            section
            for section in document.section_names()
            if _toml_section_key(section, "providers.") == key
        ]
        for section in provider_sections:
            document.remove_section(section)
            changed = True
        for section in list(document.section_names()):
            alias = _toml_section_key(section, "models.")
            if alias is not None and document.get_value(section, "provider") == key:
                removed_aliases.add(alias)
                document.remove_section(section)
                changed = True
        if not changed:
            return text, []
        old_default = document.get_value(None, "default_model")
        if old_default in removed_aliases:
            remaining = []
            for section in document.section_names():
                alias = _toml_section_key(section, "models.")
                if alias is not None:
                    remaining.append(alias)
            if remaining:
                document.set_value(None, "default_model", remaining[0])
            else:
                document.remove_key(None, "default_model")
        rendered = document.render()
        if rendered == text:
            return text, []
        return rendered, []


class OpenClawWriter(AdditiveWriter):
    adapter = OpenClawAdapter()


class HermesWriter(AdditiveWriter):
    adapter = HermesAdapter()


class McodeWriter(AdditiveWriter):
    adapter = McodeAdapter()


class OmpWriter(AdditiveWriter):
    adapter = OmpAdapter()


class KimiWriter(AdditiveWriter):
    adapter = KimiAdapter()


__all__ = [
    "HermesWriter",
    "KimiWriter",
    "McodeWriter",
    "OmpWriter",
    "OpenClawWriter",
]
