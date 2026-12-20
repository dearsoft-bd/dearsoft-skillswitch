"""Antigravity CLI / Desktop direct-switch writer (``~/.gemini/config/config.json``).

Third-party cards project to the Enterprise Gateway block (``gateway`` plus an
optional ``models`` list and exclusive ``caCertPath``), mode ``0600``. Official
restore removes those managed top-level keys and leaves plugins / sidecars /
other user settings untouched.
"""

from __future__ import annotations

from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple
from urllib.parse import urlparse

from ..config_engine import (
    JsonEditError,
    SurgicalJsonDocument,
    dumps_json,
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

APP_ID = "agy"
CONFIG_FILENAME = "config.json"
GOOGLE_GEMINI_API_URL = "https://generativelanguage.googleapis.com"
GOOG_API_KEY_HEADER = "x-goog-api-key"
WIRE_GENAI = "genai"
WIRE_OPENAI = "openai"
MANAGED_TOP_KEYS = ("gateway", "models", "caCertPath")
MODEL_OPTION_KEYS = (
    "displayName",
    "maxTokens",
    "maxOutputTokens",
    "supportsThinking",
    "supportsImages",
)

_PROTOCOL_FORMAT = {
    "gemini": "gemini_native",
    "openai-compatible": "openai_chat",
    "anthropic-compatible": "anthropic_messages",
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


def gateway_url(raw: str) -> str:
    url = str(raw or "").strip().rstrip("/")
    for suffix in ("/v1beta", "/v1"):
        if url.endswith(suffix):
            url = url[: -len(suffix)].rstrip("/")
            break
    return url


def _key_only_in_goog_header(protocol: str, url: str) -> bool:
    if protocol != WIRE_GENAI:
        return False
    try:
        parsed = urlparse(url)
    except ValueError:
        return False
    return parsed.hostname == "generativelanguage.googleapis.com"


class AgyWriter:
    app_id = APP_ID
    display_name = "Antigravity CLI"
    restart_required = True

    def __init__(self, config_dir: Path, backup_root: Optional[Path] = None) -> None:
        self.config_dir = Path(config_dir)
        self.backup_root = Path(backup_root) if backup_root is not None else None
        self.config_path = self.config_dir / "config" / CONFIG_FILENAME
        self.settings_path = self.config_path

    # -- desired values ---------------------------------------------------
    def desired_config(self, target: ProviderTarget) -> Dict[str, Any]:
        settings = target.settings if isinstance(target.settings, dict) else {}
        upstream_format = settings.get("upstream_format")
        if upstream_format is None and settings.get("legacy_protocol"):
            upstream_format = _PROTOCOL_FORMAT.get(str(settings.get("legacy_protocol")))
        gateway_opts = settings.get("gateway")
        if gateway_opts is None:
            gateway_opts = {}
        if not isinstance(gateway_opts, dict):
            raise WriterError("gateway settings must be an object")
        if upstream_format not in (None, "gemini_native", "openai_chat"):
            raise NeedsRoutingError(
                f"Antigravity direct gateway needs Gemini native or OpenAI chat; upstream format is {upstream_format}"
            )
        protocol_override = gateway_opts.get("wireProtocol")
        if protocol_override is not None and protocol_override not in (WIRE_GENAI, WIRE_OPENAI):
            raise WriterError("gateway.wireProtocol must be genai or openai")
        protocol = protocol_override or (
            WIRE_OPENAI if upstream_format == "openai_chat" else WIRE_GENAI
        )
        if upstream_format is None and protocol_override == WIRE_OPENAI:
            # Explicit gateway protocol with no upstream format; default format
            # from the card store is enforced by the service.
            pass
        api_key = target.api_key
        if not api_key:
            raise WriterError("agy_missing_api_key")
        api_key = str(api_key)
        raw_url = target.base_url or settings.get("base_url") or gateway_opts.get("url")
        url = gateway_url(raw_url or GOOGLE_GEMINI_API_URL) or GOOGLE_GEMINI_API_URL

        headers: Dict[str, str] = {}
        custom = gateway_opts.get("customHeaders")
        if isinstance(custom, dict):
            for name, value in custom.items():
                if not isinstance(name, str) or not name.strip():
                    continue
                if value is None or isinstance(value, (dict, list)):
                    continue
                text = str(value).strip()
                if text:
                    headers[name.strip()] = text
        key_only_header = _key_only_in_goog_header(protocol, url)
        if protocol == WIRE_GENAI and not any(
            name.lower() == GOOG_API_KEY_HEADER for name in headers
        ):
            headers[GOOG_API_KEY_HEADER] = api_key

        gateway: Dict[str, Any] = {
            "enabled": True,
            "url": url,
            "apiKey": "" if key_only_header else api_key,
            "wireProtocol": protocol,
        }
        if headers:
            gateway["customHeaders"] = headers

        ids: List[str] = []
        raw_models = gateway_opts.get("models")
        if isinstance(raw_models, list):
            for item in raw_models:
                if isinstance(item, str):
                    value = item.strip()
                    if value and value not in ids:
                        ids.append(value)
        if not ids and target.default_model:
            value = str(target.default_model).strip()
            if value:
                ids.append(value)
        models_block = None
        if ids:
            default_model = gateway_opts.get("defaultModel")
            if default_model not in ids:
                default_model = ids[0]
            options = gateway_opts.get("modelOptions")
            options = options if isinstance(options, dict) else {}
            entries: List[Dict[str, Any]] = []
            for model_id in ids:
                entry: Dict[str, Any] = {"modelId": model_id}
                own = options.get(model_id)
                if isinstance(own, dict):
                    for key in MODEL_OPTION_KEYS:
                        if key in own and own[key] is not None:
                            entry[key] = own[key]
                entries.append(entry)
            models_block = {"defaultModelId": default_model, "list": entries}

        ca_cert = gateway_opts.get("caCertPath")
        ca_cert_value = (
            str(ca_cert).strip()
            if isinstance(ca_cert, str) and str(ca_cert).strip()
            else None
        )
        data: Dict[str, Any] = {"gateway": gateway}
        if models_block is not None:
            data["models"] = models_block
        if ca_cert_value is not None:
            data["caCertPath"] = ca_cert_value
        return data

    # -- renderer ---------------------------------------------------------
    def render_config(self, original_text: Optional[str], values: Optional[Dict[str, Any]]) -> Optional[str]:
        if values is None:  # official restore
            if original_text is None:
                return None
            document = self._open(original_text)
            for key in MANAGED_TOP_KEYS:
                document.delete([key])
            return document.render()
        if original_text is None or original_text.strip() == "":
            return dumps_json(values)
        document = self._open(original_text)
        document.set(["gateway"], values["gateway"])
        if "models" in values:
            document.set(["models"], values["models"])
        else:
            document.delete(["models"])
        if "caCertPath" in values:
            document.set(["caCertPath"], values["caCertPath"])
        else:
            document.delete(["caCertPath"])
        return document.render()

    def _open(self, text: str) -> SurgicalJsonDocument:
        try:
            return SurgicalJsonDocument.loads(text)
        except JsonEditError as exc:
            raise ParseError(f"{self.config_path}: {exc}") from exc

    # -- plan / editor view -----------------------------------------------
    def plan(self, target: ProviderTarget) -> SwitchPlan:
        if target.app_id != self.app_id:
            raise WriterError("target app does not match writer")
        official = target.kind == "official"
        values = None if official else self.desired_config(target)
        config_exists, config_text = _read_text(self.config_path, CONFIG_FILENAME)
        files = []
        warnings: List[str] = []
        if official:
            if config_exists:
                files.append(
                    plan_file(
                        self.config_path,
                        CONFIG_FILENAME,
                        True,
                        config_text,
                        self.render_config(config_text, None),
                        mode=0o600,
                    )
                )
            else:
                warnings.append("config_file_missing")
        else:
            files.append(
                plan_file(
                    self.config_path,
                    CONFIG_FILENAME,
                    config_exists,
                    config_text,
                    self.render_config(config_text, values),
                    mode=0o600,
                )
            )
        if files and not any(item.changed for item in files):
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


__all__ = [
    "APP_ID",
    "AgyWriter",
    "CONFIG_FILENAME",
    "GOOGLE_GEMINI_API_URL",
    "MANAGED_TOP_KEYS",
    "gateway_url",
]
