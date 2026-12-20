"""Claude Desktop direct-switch writer (3P gateway profile, no local proxy).

Direct write touches four desktop files as one plan:
  * ``Claude/claude_desktop_config.json``  -> ``deploymentMode = "3p"``
  * ``Claude-3p/claude_desktop_config.json`` -> ``deploymentMode = "3p"``
  * ``Claude-3p/configLibrary/<profile>.json`` -> gateway profile fields
  * ``Claude-3p/configLibrary/_meta.json`` -> register profile + appliedId

Official restore sets deploymentMode back to ``1p``, clears legacy
enterpriseConfig gateway keys, removes managed profile fields (including the API
key) and removes the profile entry from ``_meta.json``. Model-mapping cards
require the local gateway (M2) and raise ``NeedsRoutingError``.
"""

from __future__ import annotations

import json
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

APP_ID = "claude-desktop"
CONFIG_FILENAME = "claude_desktop_config.json"
PROFILE_ID = "00000000-0000-4000-8000-000000157210"
PROFILE_NAME = "SkillSwitch"
MAX_INFERENCE_MODELS = 200

LEGACY_ENTERPRISE_KEYS = (
    "disableDeploymentModeChooser",
    "inferenceGatewayApiKey",
    "inferenceGatewayAuthScheme",
    "inferenceGatewayBaseUrl",
    "inferenceProvider",
)

MANAGED_PROFILE_KEYS = (
    "inferenceProvider",
    "inferenceGatewayBaseUrl",
    "inferenceGatewayApiKey",
    "inferenceGatewayAuthScheme",
    "disableDeploymentModeChooser",
    "coworkEgressAllowedHosts",
    "inferenceModels",
)

_PROTOCOL_FORMAT = {
    "anthropic-compatible": "anthropic_messages",
    "openai-compatible": "openai_chat",
    "gemini": "gemini_native",
    "custom": "openai_chat",
}


def _read_text(path: Path, label: str) -> Tuple[bool, Optional[str]]:
    try:
        exists = path.exists()
        if not exists:
            return False, None
        return True, path.read_text(encoding="utf-8")
    except (OSError, UnicodeDecodeError) as exc:
        raise WriterError(f"cannot read {label} at {path}: {exc}") from exc


def _load_object(text: Optional[str], label: str) -> Dict[str, Any]:
    if text is None or text.strip() == "":
        return {}
    try:
        data = loads_jsonc(text)
    except JsonParseError as exc:
        raise ParseError(f"{label}: {exc}") from exc
    if not isinstance(data, dict):
        raise ParseError(f"{label}: root must be a JSON object")
    return data


def _open_surgical(text: Optional[str], label: str) -> SurgicalJsonDocument:
    source = "{}" if text is None or text.strip() == "" else text
    try:
        return SurgicalJsonDocument.loads(source)
    except JsonEditError as exc:
        raise ParseError(f"{label}: {exc}") from exc


def is_safe_model_id(model: str) -> bool:
    normalized = str(model or "").strip().lower()
    if not normalized or "[1m]" in normalized:
        return False
    if normalized.startswith("anthropic/claude-"):
        tail = normalized[len("anthropic/claude-") :]
    elif normalized.startswith("claude-"):
        tail = normalized[len("claude-") :]
    else:
        return False
    return any(
        tail.startswith(prefix) and len(tail) > len(prefix)
        for prefix in ("sonnet-", "opus-", "haiku-", "fable-")
    )


def _model_entry(name: str, label: Optional[str], supports_1m: bool) -> Any:
    if supports_1m or label:
        item: Dict[str, Any] = {"name": name}
        if label:
            item["labelOverride"] = label
        if supports_1m:
            item["supports1m"] = True
            item["prefer1m"] = True
        return item
    return name


class ClaudeDesktopWriter:
    app_id = APP_ID
    display_name = "Claude Desktop"
    restart_required = True

    def __init__(self, config_dir: Path, backup_root: Optional[Path] = None) -> None:
        self.config_dir = Path(config_dir)  # .../Claude-3p
        self.backup_root = Path(backup_root) if backup_root is not None else None
        self.root_dir = self.config_dir.parent
        self.normal_dir = self.root_dir / "Claude"
        self.normal_config_path = self.normal_dir / CONFIG_FILENAME
        self.threep_config_path = self.config_dir / CONFIG_FILENAME
        self.settings_path = self.threep_config_path
        self.config_library = self.config_dir / "configLibrary"
        self.profile_path = self.config_library / f"{PROFILE_ID}.json"
        self.meta_path = self.config_library / "_meta.json"

    # -- field projection -------------------------------------------------
    @staticmethod
    def direct_models(settings: Dict[str, Any]) -> List[Any]:
        if settings.get("model_mappings") or settings.get("model_mapping"):
            raise NeedsRoutingError(
                "Claude Desktop direct mode cannot map models; use the local gateway (M2)"
            )
        specs: List[Tuple[str, Optional[str], bool]] = []
        routes = settings.get("claude_desktop_model_routes")
        if routes is not None:
            if not isinstance(routes, dict):
                raise WriterError("claude_desktop_model_routes must be an object")
            for route_id, route in routes.items():
                if not isinstance(route, dict):
                    raise WriterError("each claude desktop route must be an object")
                upstream = str(route.get("model") or route_id or "").strip()
                name = str(route_id or "").strip()
                if not name:
                    continue
                if upstream and upstream != name:
                    raise NeedsRoutingError(
                        f"Claude Desktop direct mode cannot map model {name} -> {upstream}"
                    )
                label = route.get("labelOverride", route.get("label_override"))
                supports = bool(route.get("supports1m", route.get("supports_1m", False)))
                specs.append((name, str(label) if label else None, supports))
        models = settings.get("claude_desktop_models")
        if models is None:
            models = settings.get("inference_models")
        if models is not None:
            if not isinstance(models, list):
                raise WriterError("claude_desktop_models must be a list")
            for item in models:
                if isinstance(item, str):
                    specs.append((item.strip(), None, False))
                elif isinstance(item, dict):
                    name = str(item.get("name") or item.get("route_id") or item.get("id") or "").strip()
                    if not name:
                        continue
                    label = item.get("labelOverride", item.get("label_override"))
                    supports = bool(item.get("supports1m", item.get("supports_1m", False)))
                    specs.append((name, str(label) if label else None, supports))
                else:
                    raise WriterError("claude_desktop_models entries must be strings or objects")
        result: List[Any] = []
        seen = set()
        for name, label, supports in specs:
            if not name:
                continue
            if not is_safe_model_id(name):
                raise WriterError(
                    f"Claude Desktop direct model must use a claude-* name: {name}"
                )
            if name in seen:
                continue
            seen.add(name)
            result.append(_model_entry(name, label, supports))
            if len(result) >= MAX_INFERENCE_MODELS:
                break
        return result

    def _gateway_values(self, target: ProviderTarget) -> Dict[str, Any]:
        settings = target.settings if isinstance(target.settings, dict) else {}
        upstream_format = settings.get("upstream_format")
        if upstream_format is None and settings.get("legacy_protocol"):
            upstream_format = _PROTOCOL_FORMAT.get(str(settings.get("legacy_protocol")))
        if upstream_format not in (None, "anthropic_messages"):
            raise NeedsRoutingError(
                "Claude Desktop direct mode only supports Anthropic Messages; "
                f"upstream format is {upstream_format}"
            )
        if settings.get("claude_desktop_mode") == "proxy":
            raise NeedsRoutingError(
                "Claude Desktop proxy-mode cards need the local gateway (M2)"
            )
        models = self.direct_models(settings)
        base_url = target.base_url or settings.get("base_url")
        api_key = target.api_key
        missing = []
        if not base_url:
            missing.append("base_url")
        if not api_key:
            missing.append("api_key")
        if missing:
            raise WriterError("claude_desktop_missing_fields: " + ", ".join(missing))
        return {
            "inferenceProvider": "gateway",
            "inferenceGatewayBaseUrl": str(base_url).strip(),
            "inferenceGatewayApiKey": str(api_key),
            "inferenceGatewayAuthScheme": "bearer",
            "disableDeploymentModeChooser": True,
            "coworkEgressAllowedHosts": ["*"],
            "inferenceModels": models,
        }

    # -- renderers --------------------------------------------------------
    def render_deployment(
        self, original_text: Optional[str], mode: str, *, create: bool
    ) -> Optional[str]:
        if original_text is None:
            if not create:
                return None
            return dumps_json({"deploymentMode": mode})
        document = _open_surgical(original_text, CONFIG_FILENAME)
        document.set(["deploymentMode"], mode)
        return document.render()

    def render_threep_official(self, original_text: Optional[str]) -> Optional[str]:
        if original_text is None:
            return None
        document = _open_surgical(original_text, CONFIG_FILENAME)
        document.set(["deploymentMode"], "1p")
        enterprise = document.get(["enterpriseConfig"])
        if isinstance(enterprise, dict):
            for key in LEGACY_ENTERPRISE_KEYS:
                document.delete(["enterpriseConfig", key])
            if document.get(["enterpriseConfig"]) == {}:
                document.delete(["enterpriseConfig"])
        return document.render()

    def render_profile(
        self, original_text: Optional[str], values: Optional[Dict[str, Any]]
    ) -> Optional[str]:
        if values is None:  # official restore
            if original_text is None:
                return None
            document = _open_surgical(original_text, "profile")
            for key in MANAGED_PROFILE_KEYS:
                document.delete([key])
            return document.render()
        if original_text is None or original_text.strip() == "":
            data: Dict[str, Any] = {
                "coworkEgressAllowedHosts": values["coworkEgressAllowedHosts"],
                "disableDeploymentModeChooser": True,
                "inferenceGatewayApiKey": values["inferenceGatewayApiKey"],
                "inferenceGatewayAuthScheme": values["inferenceGatewayAuthScheme"],
                "inferenceGatewayBaseUrl": values["inferenceGatewayBaseUrl"],
                "inferenceProvider": values["inferenceProvider"],
            }
            if values["inferenceModels"]:
                data["inferenceModels"] = values["inferenceModels"]
            return dumps_json(data)
        document = _open_surgical(original_text, "profile")
        if document.get(["disableDeploymentModeChooser"]) is None:
            document.set(["disableDeploymentModeChooser"], True)
        if document.get(["coworkEgressAllowedHosts"]) is None:
            document.set(["coworkEgressAllowedHosts"], ["*"])
        document.set(["inferenceProvider"], values["inferenceProvider"])
        document.set(["inferenceGatewayBaseUrl"], values["inferenceGatewayBaseUrl"])
        document.set(["inferenceGatewayApiKey"], values["inferenceGatewayApiKey"])
        document.set(["inferenceGatewayAuthScheme"], values["inferenceGatewayAuthScheme"])
        if values["inferenceModels"]:
            document.set(["inferenceModels"], values["inferenceModels"])
        else:
            document.delete(["inferenceModels"])
        return document.render()

    def render_meta(self, original_text: Optional[str], *, official: bool) -> Optional[str]:
        if original_text is None:
            if official:
                return None
            data = {
                "entries": [{"id": PROFILE_ID, "name": PROFILE_NAME}],
                "appliedId": PROFILE_ID,
            }
            return dumps_json(data)
        data = _load_object(original_text, "_meta.json")
        entries = data.get("entries")
        if official:
            dirty = False
            next_id: Optional[str] = None
            if isinstance(entries, list):
                remaining = [
                    entry
                    for entry in entries
                    if not (isinstance(entry, dict) and entry.get("id") == PROFILE_ID)
                ]
                if len(remaining) != len(entries):
                    data["entries"] = remaining
                    dirty = True
                for entry in remaining:
                    if isinstance(entry, dict) and isinstance(entry.get("id"), str):
                        next_id = entry["id"]
                        break
            elif entries is not None:
                raise ParseError("_meta.json: entries must be an array")
            if data.get("appliedId") == PROFILE_ID:
                if next_id is not None:
                    data["appliedId"] = next_id
                else:
                    data.pop("appliedId", None)
                dirty = True
            return dumps_json(data) if dirty else original_text
        if entries is None:
            entries = []
            data["entries"] = entries
        elif not isinstance(entries, list):
            raise ParseError("_meta.json: entries must be an array")
        index = None
        for position, entry in enumerate(entries):
            if isinstance(entry, dict) and entry.get("id") == PROFILE_ID:
                index = position
                break
        dirty = False
        if index is None:
            entries.append({"id": PROFILE_ID, "name": PROFILE_NAME})
            dirty = True
        elif entries[index].get("name") != PROFILE_NAME:
            entries[index]["name"] = PROFILE_NAME
            dirty = True
        if data.get("appliedId") != PROFILE_ID:
            data["appliedId"] = PROFILE_ID
            dirty = True
        if not dirty:
            return original_text
        return dumps_json(data)

    # -- plan / editor view -----------------------------------------------
    def plan(self, target: ProviderTarget) -> SwitchPlan:
        if target.app_id != self.app_id:
            raise WriterError("target app does not match writer")
        official = target.kind == "official"
        values = None if official else self._gateway_values(target)
        files = []
        warnings: List[str] = []

        normal_exists, normal_text = _read_text(self.normal_config_path, CONFIG_FILENAME)
        threep_exists, threep_text = _read_text(self.threep_config_path, CONFIG_FILENAME)
        profile_exists, profile_text = _read_text(self.profile_path, "profile")
        meta_exists, meta_text = _read_text(self.meta_path, "_meta.json")

        if official:
            if normal_exists:
                files.append(
                    plan_file(
                        self.normal_config_path,
                        f"Claude/{CONFIG_FILENAME}",
                        True,
                        normal_text,
                        self.render_deployment(normal_text, "1p", create=False),
                    )
                )
            if threep_exists:
                files.append(
                    plan_file(
                        self.threep_config_path,
                        f"Claude-3p/{CONFIG_FILENAME}",
                        True,
                        threep_text,
                        self.render_threep_official(threep_text),
                    )
                )
            if profile_exists:
                files.append(
                    plan_file(
                        self.profile_path,
                        f"{PROFILE_ID}.json",
                        True,
                        profile_text,
                        self.render_profile(profile_text, None),
                        mode=0o600,
                    )
                )
            if meta_exists:
                new_meta = self.render_meta(meta_text, official=True)
                files.append(
                    plan_file(self.meta_path, "_meta.json", True, meta_text, new_meta)
                )
            if not files:
                warnings.append("config_file_missing")
        else:
            files.append(
                plan_file(
                    self.normal_config_path,
                    f"Claude/{CONFIG_FILENAME}",
                    normal_exists,
                    normal_text,
                    self.render_deployment(normal_text, "3p", create=True),
                )
            )
            files.append(
                plan_file(
                    self.threep_config_path,
                    f"Claude-3p/{CONFIG_FILENAME}",
                    threep_exists,
                    threep_text,
                    self.render_deployment(threep_text, "3p", create=True),
                )
            )
            files.append(
                plan_file(
                    self.profile_path,
                    f"{PROFILE_ID}.json",
                    profile_exists,
                    profile_text,
                    self.render_profile(profile_text, values),
                    mode=0o600,
                )
            )
            files.append(
                plan_file(
                    self.meta_path,
                    "_meta.json",
                    meta_exists,
                    meta_text,
                    self.render_meta(meta_text, official=False),
                )
            )
        if files and not any(item.changed for item in files):
            warnings.append("already_active")
        return SwitchPlan(self.app_id, target, files=files, warnings=warnings)

    def editor_view(self, target: ProviderTarget, *, include_content: bool = True) -> Dict[str, Any]:
        plan = self.plan(target)
        view = plan.preview(include_content=include_content)
        view["path"] = str(self.profile_path)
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


__all__ = [
    "APP_ID",
    "CONFIG_FILENAME",
    "ClaudeDesktopWriter",
    "LEGACY_ENTERPRISE_KEYS",
    "MANAGED_PROFILE_KEYS",
    "PROFILE_ID",
    "PROFILE_NAME",
    "is_safe_model_id",
]
