"""Gemini CLI direct-switch writer (``~/.gemini/.env`` + ``settings.json``).

Only key fields change:
  * ``.env``: ``GEMINI_API_KEY`` / ``GOOGLE_API_KEY``, ``GOOGLE_GEMINI_BASE_URL``,
    ``GEMINI_MODEL`` and Vertex ``GOOGLE_*`` variables; user variables, comments
    and line order stay untouched.
  * ``settings.json``: only ``security.auth.selectedType`` and ``model.name``.
Both files are updated together as one plan.
"""

from __future__ import annotations

from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

from ..config_engine import (
    DotenvDocument,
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

APP_ID = "gemini"
ENV_FILENAME = ".env"
SETTINGS_FILENAME = "settings.json"

GEMINI_MANAGED_ENV_KEYS = [
    "GEMINI_API_KEY",
    "GOOGLE_GEMINI_BASE_URL",
    "GEMINI_MODEL",
    "GOOGLE_API_KEY",
    "GOOGLE_GENAI_USE_VERTEXAI",
    "GOOGLE_CLOUD_PROJECT",
    "GOOGLE_CLOUD_LOCATION",
    "GOOGLE_VERTEX_AI_PROJECT",
    "GOOGLE_VERTEX_AI_LOCATION",
]

_PROTOCOL_TO_FORMAT = {
    "openai-compatible": "openai_chat",
    "anthropic-compatible": "anthropic_messages",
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


class GeminiCliWriter:
    app_id = APP_ID
    display_name = "Gemini CLI"
    restart_required = True

    def __init__(self, config_dir: Path, backup_root: Optional[Path] = None) -> None:
        self.config_dir = Path(config_dir)
        self.backup_root = Path(backup_root) if backup_root is not None else None
        self.env_path = self.config_dir / ENV_FILENAME
        self.settings_path = self.config_dir / SETTINGS_FILENAME
        self.config_path = self.settings_path

    # -- desired key fields ----------------------------------------------
    def desired_env(self, target: ProviderTarget) -> Dict[str, str]:
        settings = target.settings if isinstance(target.settings, dict) else {}
        explicit = settings.get("env")
        explicit_env: Dict[str, str] = {}
        if isinstance(explicit, dict):
            for key, value in explicit.items():
                if isinstance(key, str) and value is not None:
                    explicit_env[key] = str(value)
        env: Dict[str, str] = dict(explicit_env)
        base_url = target.base_url or settings.get("base_url")
        if base_url:
            env.setdefault("GOOGLE_GEMINI_BASE_URL", str(base_url))
        if target.api_key:
            vertex = bool(settings.get("vertexai") or settings.get("vertex"))
            default_key_env = "GOOGLE_API_KEY" if vertex else "GEMINI_API_KEY"
            if "GOOGLE_API_KEY" in explicit_env and "GEMINI_API_KEY" not in explicit_env:
                default_key_env = "GOOGLE_API_KEY"
            key_env = settings.get("api_key_env") or default_key_env
            if key_env not in ("GEMINI_API_KEY", "GOOGLE_API_KEY"):
                raise WriterError("api_key_env must be GEMINI_API_KEY or GOOGLE_API_KEY")
            env[key_env] = str(target.api_key)
        model = target.default_model or settings.get("model") or settings.get("default_model")
        if model:
            env.setdefault("GEMINI_MODEL", str(model))
        if settings.get("vertexai") is True or settings.get("vertex") is True:
            env.setdefault("GOOGLE_GENAI_USE_VERTEXAI", "true")
        project = settings.get("vertex_project") or settings.get("project")
        if project:
            env.setdefault("GOOGLE_CLOUD_PROJECT", str(project))
        location = settings.get("vertex_location") or settings.get("location")
        if location:
            env.setdefault("GOOGLE_CLOUD_LOCATION", str(location))
        return {key: str(value) for key, value in env.items() if value is not None}

    @staticmethod
    def _model_name(target: ProviderTarget) -> Optional[str]:
        settings = target.settings if isinstance(target.settings, dict) else {}
        model = target.default_model or settings.get("model") or settings.get("default_model")
        return str(model) if model else None

    @staticmethod
    def render_env(original_text: Optional[str], desired: Dict[str, str]) -> str:
        if original_text is None or original_text.strip() == "":
            if not desired:
                return original_text if original_text is not None else ""
            document = DotenvDocument("")
            for key, value in desired.items():
                document.set(key, value)
            return document.render()
        document = DotenvDocument(original_text)
        for key in list(document.as_dict().keys()):
            if key in GEMINI_MANAGED_ENV_KEYS and key not in desired:
                document.remove(key)
        for key, value in desired.items():
            document.set(key, value)
        return document.render()

    def render_settings(
        self,
        original_text: Optional[str],
        auth_type: str,
        model_name: Optional[str],
        *,
        official: bool,
    ) -> Optional[str]:
        if original_text is None or original_text.strip() == "":
            if official:
                return None
            data: Dict[str, Any] = {"security": {"auth": {"selectedType": auth_type}}}
            if model_name:
                data["model"] = {"name": model_name}
            return dumps_json(data)
        try:
            document = SurgicalJsonDocument.loads(original_text)
            document.set(["security", "auth", "selectedType"], auth_type)
            if model_name:
                document.set(["model", "name"], model_name)
            else:
                document.delete(["model", "name"])
                if document.get("model") == {}:
                    document.delete("model")
        except JsonEditError as exc:
            raise ParseError(f"{self.settings_path}: {exc}") from exc
        return document.render()

    # -- plan / editor view -----------------------------------------------
    def plan(self, target: ProviderTarget) -> SwitchPlan:
        if target.app_id != self.app_id:
            raise WriterError("target app does not match writer")
        settings = target.settings if isinstance(target.settings, dict) else {}
        official = target.kind == "official"
        if not official:
            upstream_format = settings.get("upstream_format")
            if upstream_format is None and settings.get("legacy_protocol"):
                upstream_format = _PROTOCOL_TO_FORMAT.get(str(settings.get("legacy_protocol")))
            if upstream_format not in (None, "gemini_native"):
                raise NeedsRoutingError(
                    f"Gemini CLI direct switching needs Gemini native; upstream format is {upstream_format}"
                )

        env_exists, env_text = _read_text(self.env_path, ENV_FILENAME)
        settings_exists, settings_text = _read_text(self.settings_path, SETTINGS_FILENAME)
        auth_type = "oauth-personal" if official else "gemini-api-key"
        model_name = None if official else self._model_name(target)
        files = []
        warnings: List[str] = []

        if official:
            if env_exists:
                new_env = self.render_env(env_text, {})
                files.append(
                    plan_file(
                        self.env_path,
                        ENV_FILENAME,
                        True,
                        env_text,
                        new_env,
                        mode=0o600,
                    )
                )
            if settings_exists:
                new_settings = self.render_settings(
                    settings_text, auth_type, model_name, official=True
                )
                files.append(
                    plan_file(
                        self.settings_path,
                        SETTINGS_FILENAME,
                        True,
                        settings_text,
                        new_settings,
                    )
                )
            if not files:
                warnings.append("config_file_missing")
        else:
            desired = self.desired_env(target)
            if env_exists or desired:
                new_env = self.render_env(env_text, desired)
                files.append(
                    plan_file(
                        self.env_path,
                        ENV_FILENAME,
                        env_exists,
                        env_text,
                        new_env,
                        mode=0o600,
                    )
                )
            new_settings = self.render_settings(
                settings_text, auth_type, model_name, official=False
            )
            files.append(
                plan_file(
                    self.settings_path,
                    SETTINGS_FILENAME,
                    settings_exists,
                    settings_text,
                    new_settings,
                )
            )
            has_credential = any(
                key in desired
                for key in ("GEMINI_API_KEY", "GOOGLE_API_KEY", "GOOGLE_GENAI_USE_VERTEXAI")
            )
            if not has_credential:
                warnings.append("missing_credential")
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


__all__ = [
    "APP_ID",
    "GEMINI_MANAGED_ENV_KEYS",
    "GeminiCliWriter",
]
