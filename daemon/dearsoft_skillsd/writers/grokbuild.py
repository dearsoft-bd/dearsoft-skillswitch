"""Grok Build direct-switch writer (``~/.grok/config.toml``).

Managed region:
  * ``[models] default = "<profile>"``
  * the whole ``[model."<profile>"]`` table we wrote last time (tracked in
    ``grok-live-state.json`` so switching away removes our table, never a
    user's own ``[model.*]`` table)

All other tables (MCP servers, user model tables) and comments stay untouched.
Official restore removes ``models.default`` and our last model table.
"""

from __future__ import annotations

import json
import re
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

from ..config_engine import TomlDocument
from .base import (
    NeedsRoutingError,
    ProviderTarget,
    SwitchPlan,
    WriterError,
    execute_plan,
    plan_file,
)

APP_ID = "grokbuild"
CONFIG_FILENAME = "config.toml"
STATE_FILENAME = "grok-live-state.json"
DEFAULT_CONTEXT_WINDOW = 500000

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


def _slug_profile(value: str) -> str:
    slug = re.sub(r"[^a-z0-9]+", "-", str(value or "").lower()).strip("-")
    return (slug or "custom")[:48]


def _section_name(profile: str) -> str:
    return f'model."{profile}"'


class GrokBuildWriter:
    app_id = APP_ID
    display_name = "Grok Build"
    restart_required = True

    def __init__(
        self,
        config_dir: Path,
        backup_root: Optional[Path] = None,
        state_path: Optional[Path] = None,
    ) -> None:
        self.config_dir = Path(config_dir)
        self.backup_root = Path(backup_root) if backup_root is not None else None
        self.settings_path = self.config_dir / CONFIG_FILENAME
        self.config_path = self.settings_path
        if state_path is not None:
            self.state_path: Optional[Path] = Path(state_path)
        elif self.backup_root is not None:
            self.state_path = self.backup_root.parent / STATE_FILENAME
        else:
            self.state_path = None

    def _read_state(self) -> Dict[str, Any]:
        if self.state_path is None or not self.state_path.exists():
            return {}
        try:
            data = json.loads(self.state_path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return {}
        return data if isinstance(data, dict) else {}

    # -- desired key fields ----------------------------------------------
    def desired_table(self, target: ProviderTarget) -> Tuple[str, Dict[str, Any]]:
        settings = target.settings if isinstance(target.settings, dict) else {}
        upstream_format = settings.get("upstream_format")
        if upstream_format is None and settings.get("legacy_protocol"):
            upstream_format = _PROTOCOL_TO_FORMAT.get(str(settings.get("legacy_protocol")))
        if upstream_format in ("responses",):
            upstream_format = "openai_responses"
        if upstream_format not in (None, "openai_responses"):
            raise NeedsRoutingError(
                f"Grok Build direct switching needs OpenAI Responses; upstream format is {upstream_format}"
            )

        mappings = settings.get("model_mappings")
        first_mapping_model = None
        if isinstance(mappings, list):
            for mapping in mappings:
                if isinstance(mapping, dict):
                    candidate = mapping.get("requested_model") or mapping.get("display_name")
                    if candidate:
                        first_mapping_model = str(candidate)
                        break
        model = (
            target.default_model
            or settings.get("model")
            or settings.get("default_model")
            or first_mapping_model
        )
        base_url = target.base_url or settings.get("base_url")
        env_key = settings.get("env_key")
        missing = []
        if not model:
            missing.append("model")
        if not base_url:
            missing.append("base_url")
        if not target.api_key and not env_key:
            missing.append("api_key/env_key")
        if missing:
            raise WriterError(
                "grok_config_missing_fields: " + ", ".join(missing)
            )
        if env_key is not None and (not isinstance(env_key, str) or not env_key.strip()):
            raise WriterError("env_key must be a non-empty string")

        context = settings.get("context_window", DEFAULT_CONTEXT_WINDOW)
        if settings.get("one_million") is True:
            context = 1000000
        if isinstance(context, bool) or not isinstance(context, int) or context <= 0:
            raise WriterError("context_window must be a positive integer")

        profile = settings.get("profile")
        if profile:
            profile = _slug_profile(profile)
        else:
            profile = _slug_profile(target.name or target.card_id or "custom")

        table: Dict[str, Any] = {
            "model": str(model),
            "base_url": str(base_url),
            "name": str(target.name or settings.get("provider_name") or profile),
        }
        if target.api_key:
            table["api_key"] = str(target.api_key)
        elif env_key:
            table["env_key"] = str(env_key)
        table["api_backend"] = "responses"
        table["context_window"] = context
        reasoning_summary = settings.get("reasoning_summary")
        if reasoning_summary:
            table["reasoning_summary"] = str(reasoning_summary)
        return profile, table

    # -- plan / editor view -----------------------------------------------
    def plan(self, target: ProviderTarget) -> SwitchPlan:
        if target.app_id != self.app_id:
            raise WriterError("target app does not match writer")
        official = target.kind == "official"
        if official:
            profile: Optional[str] = None
            table: Dict[str, Any] = {}
        else:
            profile, table = self.desired_table(target)

        state = self._read_state()
        previous = state.get("table")
        if not isinstance(previous, str) or not previous:
            previous = None

        config_exists, config_text = _read_text(self.config_path, CONFIG_FILENAME)
        document = TomlDocument(config_text or "")
        sections = set(document.section_names())

        if previous and previous != profile:
            old_section = _section_name(previous)
            if old_section in sections:
                document.remove_section(old_section)
                sections = set(document.section_names())

        if profile is not None:
            section = _section_name(profile)
            if section in sections:
                document.remove_section(section)
            document.set_value("models", "default", profile)
            for key, value in table.items():
                document.set_value(section, key, value)
        else:
            if document.has_key("models", "default"):
                document.remove_key("models", "default")
            if "models" in document.section_names() and not document.keys("models"):
                document.remove_section("models")
        new_config = document.render()

        files = []
        if profile is not None or config_exists:
            files.append(
                plan_file(
                    self.config_path,
                    CONFIG_FILENAME,
                    config_exists,
                    config_text,
                    new_config,
                    mode=0o600,
                )
            )

        if self.state_path is not None:
            state_exists, state_original = _read_text(self.state_path, STATE_FILENAME)
            if profile is not None or state_exists:
                state_text = json.dumps({"table": profile}) + "\n"
                state_plan = plan_file(
                    self.state_path,
                    STATE_FILENAME,
                    state_exists,
                    state_original,
                    state_text,
                )
                if state_plan.changed or not state_exists:
                    files.append(state_plan)

        warnings: List[str] = []
        if official and not files:
            warnings.append("config_file_missing")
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
    "CONFIG_FILENAME",
    "DEFAULT_CONTEXT_WINDOW",
    "GrokBuildWriter",
    "STATE_FILENAME",
]
