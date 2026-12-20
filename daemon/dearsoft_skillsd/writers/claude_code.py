"""Claude Code direct-switch writer (``~/.claude/settings.json``).

Changes only the provider key fields inside ``env`` (connection/auth vars,
models and per-provider compatibility options). ``permissions``, ``hooks``,
``enabledPlugins``, ``statusLine``, user comments, formatting and any other
keys are left byte-for-byte untouched via the surgical JSONC editor.
"""

from __future__ import annotations

from pathlib import Path
from typing import Any, Dict, List, Optional

from ..config_engine import JsonEditError, SurgicalJsonDocument, dumps_json
from .base import (
    ExternalChangeError,
    NeedsRoutingError,
    ParseError,
    ProviderTarget,
    SwitchPlan,
    WriterError,
    execute_plan,
    plan_file,
)

APP_ID = "claude"
SETTINGS_FILENAME = "settings.json"

CLAUDE_MANAGED_ENV_KEYS: List[str] = [
    "ANTHROPIC_API_KEY",
    "ANTHROPIC_AUTH_TOKEN",
    "ANTHROPIC_BASE_URL",
    "ANTHROPIC_MODEL",
    "ANTHROPIC_DEFAULT_SONNET_MODEL",
    "ANTHROPIC_DEFAULT_OPUS_MODEL",
    "ANTHROPIC_DEFAULT_HAIKU_MODEL",
    "ANTHROPIC_SMALL_FAST_MODEL",
    "CLAUDE_CODE_USE_BEDROCK",
    "CLAUDE_CODE_USE_VERTEX",
    "CLAUDE_CODE_DISABLE_ARTIFACT",
    "ENABLE_TOOL_SEARCH",
    "CLAUDE_CODE_AUTO_MODE_SERVER",
    "CLAUDE_CODE_MAX_CONTEXT_TOKENS",
    "CLAUDE_CODE_AUTO_COMPACT_WINDOW",
    "AWS_REGION",
    "AWS_ACCESS_KEY_ID",
    "AWS_SECRET_ACCESS_KEY",
    "AWS_SESSION_TOKEN",
    "AWS_BEARER_TOKEN_BEDROCK",
    "AWS_PROFILE",
]

_ROLE_ENV_KEYS = {
    "sonnet": "ANTHROPIC_DEFAULT_SONNET_MODEL",
    "opus": "ANTHROPIC_DEFAULT_OPUS_MODEL",
    "haiku": "ANTHROPIC_DEFAULT_HAIKU_MODEL",
}


class ClaudeCodeWriter:
    app_id = APP_ID
    display_name = "Claude Code"
    restart_required = False  # Claude Code hot-reloads settings.json

    def __init__(self, config_dir: Path, backup_root: Optional[Path] = None) -> None:
        self.config_dir = Path(config_dir)
        self.backup_root = Path(backup_root) if backup_root is not None else None
        self.settings_path = self.config_dir / SETTINGS_FILENAME

    # -- key-field projection ---------------------------------------------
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
            env.setdefault("ANTHROPIC_BASE_URL", str(base_url))
        if target.api_key:
            default_auth = "ANTHROPIC_API_KEY"
            if "ANTHROPIC_AUTH_TOKEN" in explicit_env and "ANTHROPIC_API_KEY" not in explicit_env:
                default_auth = "ANTHROPIC_AUTH_TOKEN"
            auth_env = settings.get("auth_env") or default_auth
            if auth_env not in ("ANTHROPIC_API_KEY", "ANTHROPIC_AUTH_TOKEN"):
                raise WriterError("auth_env must be ANTHROPIC_API_KEY or ANTHROPIC_AUTH_TOKEN")
            env[auth_env] = str(target.api_key)
        model = target.default_model or settings.get("model") or settings.get("default_model")
        if model:
            env.setdefault("ANTHROPIC_MODEL", str(model))
        mapping = settings.get("model_mapping")
        if isinstance(mapping, dict):
            for role, env_key in _ROLE_ENV_KEYS.items():
                value = mapping.get(role)
                if value:
                    env.setdefault(env_key, str(value))
        for setting_key, env_key in (
            ("sonnet_model", "ANTHROPIC_DEFAULT_SONNET_MODEL"),
            ("opus_model", "ANTHROPIC_DEFAULT_OPUS_MODEL"),
            ("haiku_model", "ANTHROPIC_DEFAULT_HAIKU_MODEL"),
        ):
            value = settings.get(setting_key)
            if value:
                env.setdefault(env_key, str(value))
        quick = settings.get("quick_toggles")
        if quick is not None and not isinstance(quick, dict):
            raise WriterError("quick_toggles must be an object")
        if isinstance(quick, dict):
            # Per-provider Claude quick toggles (global ones live in
            # settings.json and are managed by claude_prefs).
            for toggle_key, env_key, enabled_value in (
                ("enable_tool_search", "ENABLE_TOOL_SEARCH", "true"),
                ("disable_artifact_tool", "CLAUDE_CODE_DISABLE_ARTIFACT", "1"),
                (
                    "disable_auto_mode_server_checks",
                    "CLAUDE_CODE_AUTO_MODE_SERVER",
                    "0",
                ),
            ):
                if toggle_key not in quick or quick[toggle_key] is None:
                    continue
                value = quick[toggle_key]
                if not isinstance(value, bool):
                    raise WriterError(f"quick_toggles.{toggle_key} must be a boolean or null")
                if value:
                    env[env_key] = enabled_value
                else:
                    env.pop(env_key, None)
        return {key: str(value) for key, value in env.items() if value is not None}

    def render(
        self,
        original_text: Optional[str],
        desired_env: Dict[str, str],
        *,
        official: bool = False,
    ) -> str:
        path = self.settings_path
        if original_text is None or original_text.strip() == "":
            if official:
                return original_text if original_text is not None else ""
            return dumps_json({"env": desired_env})
        try:
            document = SurgicalJsonDocument.loads(original_text)
        except JsonEditError as exc:
            raise ParseError(f"{path}: {exc}") from exc
        existing_env = document.get("env")
        if existing_env is not None and not isinstance(existing_env, dict):
            raise ParseError(f"{path}: env must be a JSON object")
        try:
            if isinstance(existing_env, dict):
                for key in list(existing_env.keys()):
                    if key in CLAUDE_MANAGED_ENV_KEYS and key not in desired_env:
                        document.delete(["env", key])
            for key, value in desired_env.items():
                document.set(["env", key], value)
            if not desired_env:
                remaining = document.get("env")
                if isinstance(remaining, dict) and not remaining:
                    document.delete("env")
        except JsonEditError as exc:
            raise ParseError(f"{path}: {exc}") from exc
        return document.render()

    # -- plan / editor view -----------------------------------------------
    def plan(self, target: ProviderTarget) -> SwitchPlan:
        if target.app_id != self.app_id:
            raise WriterError("target app does not match writer")
        settings = target.settings if isinstance(target.settings, dict) else {}
        official = target.kind == "official"
        if not official:
            upstream_format = settings.get("upstream_format") or settings.get("legacy_protocol")
            if upstream_format in ("openai_chat", "openai_responses", "gemini_native"):
                raise NeedsRoutingError(
                    f"Claude Code direct switching needs Anthropic Messages; upstream format is {upstream_format}"
                )
            if upstream_format == "openai-compatible":
                raise NeedsRoutingError(
                    "Claude Code direct switching needs Anthropic Messages; legacy protocol is openai-compatible"
                )

        path = self.settings_path
        try:
            exists = path.exists()
            original_text = path.read_text(encoding="utf-8") if exists else None
        except OSError as exc:
            raise WriterError(f"cannot read {path}: {exc}") from exc

        if official:
            if not exists or original_text is None or original_text.strip() == "":
                warnings: List[str] = ["config_file_missing"] if not exists else []
                return SwitchPlan(self.app_id, target, files=[], warnings=warnings)
            desired: Dict[str, str] = {}
        else:
            desired = self.desired_env(target)

        new_text = self.render(original_text, desired, official=official)
        if new_text is None:
            new_text = ""
        if original_text is None and new_text == "":
            return SwitchPlan(self.app_id, target, files=[], warnings=["config_file_missing"])

        file_plan = plan_file(path, SETTINGS_FILENAME, exists, original_text, new_text)
        warnings = []
        if not official:
            has_credential = any(
                key in desired
                for key in ("ANTHROPIC_API_KEY", "ANTHROPIC_AUTH_TOKEN", "CLAUDE_CODE_USE_BEDROCK", "CLAUDE_CODE_USE_VERTEX")
            )
            if not has_credential:
                warnings.append("missing_credential")
            if "ANTHROPIC_BASE_URL" not in desired:
                warnings.append("missing_base_url")
            if file_plan.changed is False:
                warnings.append("already_active")
        return SwitchPlan(self.app_id, target, files=[file_plan], warnings=warnings)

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
    "CLAUDE_MANAGED_ENV_KEYS",
    "ClaudeCodeWriter",
    "ExternalChangeError",
    "NeedsRoutingError",
    "ParseError",
    "WriterError",
]
