"""DeepSeek Harness additive writer (M1a-8).

Writes one provider into the shared ``llm-pi-ai`` plugin override of each
target profile (``profiles/web`` + ``profiles/desktop`` always, ``headless`` /
``acp`` only when their patch already exists) and stores the API key as a
reference in ``.credentials.yaml`` (``refs.<CC_SWITCH_DSH_*>``). All files are
written as one plan; official switching removes only this provider from the
profiles (the credential reference is kept for re-adding).
"""

from __future__ import annotations

import copy
import re
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

from .additive import AdditiveWriter, _settings, _upstream_format, additive_key
from .base import (
    NeedsRoutingError,
    ParseError,
    ProviderTarget,
    SwitchPlan,
    WriterError,
    execute_plan,
    plan_file,
)
from . import yaml_lite

DSH_APIS = ("openai-completions", "openai-responses", "anthropic-messages")
DSH_REASONING_LEVELS = ("off", "minimal", "low", "medium", "high", "xhigh", "max")
REQUIRED_PROFILES = ("web", "desktop")
OPTIONAL_PROFILES = ("headless", "acp")


def _read_text(path: Path, label: str) -> Tuple[bool, Optional[str]]:
    try:
        if not path.exists():
            return False, None
        return True, path.read_text(encoding="utf-8")
    except (OSError, UnicodeDecodeError) as exc:
        raise WriterError(f"cannot read {label} at {path}: {exc}") from exc


def _credential_ref(key: str) -> str:
    return "CC_SWITCH_DSH_" + re.sub(r"[^A-Za-z0-9]", "_", key).upper()


def _normalize_reasoning_efforts(value: Any) -> Optional[Any]:
    if value is False:
        return False
    if isinstance(value, dict):
        result: Dict[str, Any] = {}
        for level, mapped in value.items():
            if mapped is not None and not isinstance(mapped, str):
                continue
            if level in DSH_REASONING_LEVELS:
                result[level] = mapped
            elif level == "false" and "off" not in result:
                result["off"] = mapped
        return result or None
    return None


def _positive_int(value: Any) -> Optional[int]:
    if isinstance(value, bool) or not isinstance(value, int) or value <= 0:
        return None
    return value


def _dsh_models(target: ProviderTarget) -> List[Dict[str, Any]]:
    settings = _settings(target)
    raw = settings.get("models")
    items: List[Any] = []
    if isinstance(raw, list):
        items = raw
    elif isinstance(raw, dict):
        for mid, value in raw.items():
            if isinstance(mid, str) and mid.strip():
                entry = dict(value) if isinstance(value, dict) else {}
                entry.setdefault("id", mid.strip())
                items.append(entry)
    if not items:
        for candidate in (target.default_model, settings.get("default_model")):
            if candidate and str(candidate).strip():
                items = [{"id": str(candidate).strip()}]
                break
    if not items:
        raise WriterError("dsh_missing_model")
    result: List[Dict[str, Any]] = []
    for item in items:
        if isinstance(item, str):
            if item.strip():
                result.append({"id": item.strip()})
            continue
        if not isinstance(item, dict):
            raise WriterError("dsh_models_must_be_objects")
        model_id = item.get("id") or item.get("model")
        if not model_id or not str(model_id).strip():
            raise WriterError("dsh_model_missing_id")
        model_id = str(model_id).strip()
        native: Dict[str, Any] = {"id": model_id}
        name = item.get("name") or item.get("display_name") or item.get("displayName")
        if name:
            native["name"] = str(name)
        limit = item.get("limit") if isinstance(item.get("limit"), dict) else {}
        context = (
            item.get("contextWindow")
            or item.get("context_window")
            or limit.get("context")
        )
        context = _positive_int(context)
        if context is not None:
            native["contextWindow"] = context
        output = (
            item.get("maxTokens")
            or item.get("max_output_tokens")
            or limit.get("output")
        )
        output = _positive_int(output)
        if output is not None:
            native["maxTokens"] = output
        input_value = item.get("input")
        if input_value is None:
            modalities = item.get("modalities")
            if isinstance(modalities, dict):
                input_value = modalities.get("input")
        if isinstance(input_value, list):
            filtered = [value for value in input_value if value in ("text", "image")]
            if filtered:
                native["input"] = filtered
        compat = item.get("compat")
        if isinstance(compat, dict) and compat:
            native["compat"] = dict(compat)
        if "reasoningEfforts" in item:
            normalized = _normalize_reasoning_efforts(item.get("reasoningEfforts"))
            if normalized is not None:
                native["reasoningEfforts"] = normalized
        elif item.get("reasoning") is False:
            native["reasoningEfforts"] = False
        elif item.get("reasoning") is True:
            native["reasoningEfforts"] = {
                "off": None,
                "low": "low",
                "medium": "medium",
                "high": "high",
            }
        result.append(native)
    if not result:
        raise WriterError("dsh_missing_model")
    return result


class DshWriter:
    app_id = "dsh"
    display_name = "DeepSeek Harness"
    restart_required = True

    def __init__(self, config_dir: Path, backup_root: Optional[Path] = None) -> None:
        self.config_dir = Path(config_dir)
        self.backup_root = Path(backup_root) if backup_root is not None else None
        self.credentials_path = self.config_dir / ".credentials.yaml"
        self.home_patch_path = self.config_dir / "cordis.patch.yml"
        self.settings_path = self._authoritative_profile()

    def _profile_path(self, name: str) -> Path:
        return self.config_dir / "profiles" / name / "cordis.patch.yml"

    def _authoritative_profile(self) -> Path:
        candidates = [self._profile_path("web"), self._profile_path("desktop")]
        for name in OPTIONAL_PROFILES:
            candidates.append(self._profile_path(name))
        for path in candidates:
            if path.exists():
                return path
        return self._profile_path("web")

    def _write_profile_names(self) -> List[str]:
        names = list(REQUIRED_PROFILES)
        for name in OPTIONAL_PROFILES:
            if self._profile_path(name).exists():
                names.append(name)
        return names

    def _existing_profile_names(self) -> List[str]:
        names = []
        for name in REQUIRED_PROFILES + OPTIONAL_PROFILES:
            if self._profile_path(name).exists():
                names.append(name)
        return names

    # -- parsing / rendering ---------------------------------------------
    @staticmethod
    def _load_entries(text: Optional[str]) -> List[Any]:
        if text is None or text.strip() == "":
            return []
        try:
            parsed = yaml_lite.parse_yaml(text)
        except yaml_lite.YamlLiteError as exc:
            raise ParseError(f"DeepSeek Harness profile YAML: {exc}") from exc
        if parsed is None:
            return []
        if not isinstance(parsed, list):
            raise ParseError("DeepSeek Harness profile must be a YAML sequence")
        return parsed

    def _update_profile(
        self,
        text: Optional[str],
        key: str,
        node: Optional[Dict[str, Any]],
    ) -> Tuple[Optional[str], bool]:
        entries = self._load_entries(text)
        found_index = None
        for index, entry in enumerate(entries):
            if isinstance(entry, dict) and entry.get("id") == "llm-pi-ai":
                if found_index is not None:
                    raise ParseError("DeepSeek Harness profile has duplicate llm-pi-ai entries")
                found_index = index
        if node is None:
            if found_index is None:
                return text, False
            entry = entries[found_index]
            if not isinstance(entry, dict):
                return text, False
            config = entry.get("config")
            if not isinstance(config, dict):
                return text, False
            providers = config.get("providers")
            if not isinstance(providers, dict) or key not in providers:
                return text, False
            updated_providers = dict(providers)
            updated_providers.pop(key, None)
            updated_config = dict(config)
            updated_config["providers"] = updated_providers
            updated_entry = dict(entry)
            updated_entry["config"] = updated_config
            updated_entries = list(entries)
            updated_entries[found_index] = updated_entry
            new_text = yaml_lite.dump_yaml(updated_entries)
            if text is not None and new_text == text:
                return text, False
            return new_text, True

        if found_index is None:
            entries.append(
                {"id": "llm-pi-ai", "config": {"providers": {key: node}}}
            )
            new_text = yaml_lite.dump_yaml(entries)
            changed = text is None or new_text != text
            return new_text, changed
        entry = entries[found_index]
        if not isinstance(entry, dict):
            raise ParseError("DeepSeek Harness llm-pi-ai entry must be a mapping")
        config = entry.get("config")
        if config is None:
            config = {}
        if not isinstance(config, dict):
            raise ParseError("DeepSeek Harness llm-pi-ai config must be a mapping")
        providers = config.get("providers")
        if providers is None:
            providers = {}
        if not isinstance(providers, dict):
            raise ParseError("DeepSeek Harness providers must be a mapping")
        if providers.get(key) == node:
            return text, False
        updated_providers = dict(providers)
        updated_providers[key] = node
        updated_config = dict(config)
        updated_config["providers"] = updated_providers
        updated_entry = dict(entry)
        updated_entry["config"] = updated_config
        updated_entries = list(entries)
        updated_entries[found_index] = updated_entry
        new_text = yaml_lite.dump_yaml(updated_entries)
        return new_text, new_text != (text or "")

    @staticmethod
    def _load_credentials(text: Optional[str]) -> Dict[str, Any]:
        if text is None or text.strip() == "":
            return {"version": 1, "refs": {}, "records": {}}
        try:
            parsed = yaml_lite.parse_yaml(text)
        except yaml_lite.YamlLiteError as exc:
            raise ParseError(f"DeepSeek Harness credentials YAML: {exc}") from exc
        if parsed is None:
            return {"version": 1, "refs": {}, "records": {}}
        if not isinstance(parsed, dict):
            raise ParseError("DeepSeek Harness credentials must be a mapping")
        if parsed.get("version") != 1:
            raise ParseError("DeepSeek Harness credentials version must be 1")
        refs = parsed.get("refs")
        if refs is not None and not isinstance(refs, dict):
            raise ParseError("DeepSeek Harness credential refs must be a mapping")
        return parsed

    def _update_credentials(
        self, text: Optional[str], ref: str, api_key: str
    ) -> Tuple[Optional[str], bool]:
        before = self._load_credentials(text)
        if isinstance(before.get("refs"), dict) and before["refs"].get(ref) == api_key:
            return text, False
        data = copy.deepcopy(before)
        refs = data.get("refs")
        if not isinstance(refs, dict):
            refs = {}
            data["refs"] = refs
        refs[ref] = api_key
        rendered = yaml_lite.dump_yaml(data)
        if text is not None and rendered == text:
            return text, False
        return rendered, True

    # -- provider projection ---------------------------------------------
    def _provider_node(
        self, target: ProviderTarget, key: str
    ) -> Tuple[Dict[str, Any], Optional[str]]:
        settings = _settings(target)
        fmt = _upstream_format(settings)
        api = settings.get("api")
        if not api:
            mapping = {
                None: "openai-completions",
                "openai_chat": "openai-completions",
                "openai_responses": "openai-responses",
                "anthropic_messages": "anthropic-messages",
            }
            api = mapping.get(fmt)
        if fmt == "gemini_native" or api not in DSH_APIS:
            raise NeedsRoutingError(
                f"DeepSeek Harness does not support upstream format {fmt} / api {api}"
            )
        base_url = target.base_url or settings.get("base_url")
        if not base_url:
            raise WriterError("dsh_missing_base_url")
        models = _dsh_models(target)
        node: Dict[str, Any] = {
            "displayName": target.name or key,
            "baseURL": str(base_url),
            "api": api,
            "models": models,
        }
        headers = settings.get("headers")
        if isinstance(headers, dict) and headers:
            node["headers"] = dict(headers)
        needs_credential: Optional[str] = None
        if target.api_key:
            ref = _credential_ref(key)
            node["apiKeyEnv"] = ref
            needs_credential = ref
        else:
            existing_ref = settings.get("api_key_env")
            if isinstance(existing_ref, str) and existing_ref.strip():
                node["apiKeyEnv"] = existing_ref.strip()
            else:
                raise WriterError("dsh_missing_api_key")
        return node, needs_credential

    def _check_home_patch(self) -> None:
        exists, text = _read_text(self.home_patch_path, "cordis.patch.yml")
        if not exists or text is None or text.strip() == "":
            return
        try:
            parsed = yaml_lite.parse_yaml(text)
        except yaml_lite.YamlLiteError as exc:
            raise ParseError(f"DeepSeek Harness home patch YAML: {exc}") from exc
        if parsed is not None and not isinstance(parsed, list):
            raise ParseError("DeepSeek Harness home patch must be a YAML sequence")
        if isinstance(parsed, list):
            for entry in parsed:
                if (
                    isinstance(entry, dict)
                    and entry.get("id") == "llm-pi-ai"
                    and entry.get("config") is not None
                ):
                    raise WriterError("dsh_providers_shadowed_by_home")

    # -- plan / editor view ----------------------------------------------
    def plan(self, target: ProviderTarget) -> SwitchPlan:
        if target.app_id != self.app_id:
            raise WriterError("target app does not match writer")
        official = target.kind == "official"
        if official and not target.card_id:
            return SwitchPlan(self.app_id, target, files=[], warnings=["no_active_card"])
        key = additive_key(target)
        files = []
        warnings: List[str] = []
        if official:
            for name in self._existing_profile_names():
                path = self._profile_path(name)
                exists, text = _read_text(path, f"profiles/{name}/cordis.patch.yml")
                if not exists:
                    continue
                new_text, changed = self._update_profile(text, key, None)
                if new_text is None:
                    continue
                files.append(
                    plan_file(
                        path,
                        f"profiles/{name}/cordis.patch.yml",
                        True,
                        text,
                        new_text,
                        mode=0o600,
                    )
                )
            if not files:
                warnings.append("config_file_missing")
            elif not any(item.changed for item in files):
                warnings.append("already_active")
            return SwitchPlan(self.app_id, target, files=files, warnings=warnings)

        self._check_home_patch()
        node, credential_ref = self._provider_node(target, key)
        if credential_ref is not None:
            cred_exists, cred_text = _read_text(
                self.credentials_path, ".credentials.yaml"
            )
            cred_new, _cred_changed = self._update_credentials(
                cred_text, credential_ref, str(target.api_key)
            )
            if cred_new is not None:
                files.append(
                    plan_file(
                        self.credentials_path,
                        ".credentials.yaml",
                        cred_exists,
                        cred_text,
                        cred_new,
                        mode=0o600,
                    )
                )
        for name in self._write_profile_names():
            path = self._profile_path(name)
            exists, text = _read_text(path, f"profiles/{name}/cordis.patch.yml")
            new_text, _changed = self._update_profile(text, key, node)
            if new_text is None:
                continue
            files.append(
                plan_file(
                    path,
                    f"profiles/{name}/cordis.patch.yml",
                    exists,
                    text,
                    new_text,
                    mode=0o600,
                )
            )
        if files and not any(item.changed for item in files):
            warnings.append("already_active")
        return SwitchPlan(self.app_id, target, files=files, warnings=warnings)

    def editor_view(self, target: ProviderTarget, *, include_content: bool = True) -> Dict[str, Any]:
        plan = self.plan(target)
        view = plan.preview(include_content=include_content)
        view["path"] = str(self.settings_path)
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


__all__ = ["DSH_APIS", "DshWriter"]
