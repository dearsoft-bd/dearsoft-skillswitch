"""Codex direct-switch writer (``~/.codex/config.toml`` + ``auth.json``).

Key fields only:
  * top-level: ``model_provider``, ``model``, ``model_reasoning_effort``,
    ``model_context_window``, ``model_auto_compact_token_limit``,
    ``model_catalog_json``
  * table ``[model_providers.custom]``: ``name``, ``base_url``, ``wire_api``,
    ``experimental_bearer_token``, ``requires_oopenai_auth`` (optional)

Everything else (MCP tables, projects, comments, other provider tables) stays
byte-for-byte untouched through the line-preserving TOML editor.
Third-party API keys are written only to ``config.toml``; ``auth.json`` is
reserved for the official ChatGPT/Codex login (stashed/restored via
``codex-login-stash.json`` when direct switching deletes it).
"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

from ..config_engine import TomlDocument
from .base import (
    NeedsRoutingError,
    ParseError,
    ProviderTarget,
    SwitchPlan,
    WriterError,
    execute_plan,
    plan_file,
)

APP_ID = "codex"
CODEX_CONFIG_FILENAME = "config.toml"
CODEX_AUTH_FILENAME = "auth.json"
CATALOG_FILENAME = "dearsoft-model-catalog.json"
STASH_FILENAME = "codex-login-stash.json"
CODEX_TABLE = "model_providers.custom"

CODEX_MANAGED_TOP = [
    "model_provider",
    "model",
    "model_reasoning_effort",
    "model_context_window",
    "model_auto_compact_token_limit",
    "model_catalog_json",
]
CODEX_MANAGED_TABLE_KEYS = [
    "name",
    "base_url",
    "wire_api",
    "experimental_bearer_token",
    "requires_openai_auth",
]

_DEFAULT_REASONING_LEVELS = [
    {"effort": "low", "description": "Fast responses with lighter reasoning"},
    {"effort": "medium", "description": "Balanced reasoning depth"},
    {"effort": "high", "description": "Deeper reasoning for complex problems"},
]

_PROTOCOL_TO_FORMAT = {
    "openai-compatible": "openai_chat",
    "anthropic-compatible": "anthropic_messages",
    "gemini": "gemini_native",
    "custom": "openai_chat",
}


def _mapping_context(mapping: Dict[str, Any]) -> Dict[str, Any]:
    extras = mapping.get("extras")
    return extras if isinstance(extras, dict) else {}


def build_model_catalog(
    mappings: List[Dict[str, Any]],
    *,
    context_default: Optional[int] = None,
) -> Dict[str, Any]:
    """Build the Codex ``model_catalog_json`` document from card model mappings."""
    models: List[Dict[str, Any]] = []
    for mapping in mappings:
        if not isinstance(mapping, dict):
            continue
        requested = str(mapping.get("requested_model") or "").strip()
        display = str(mapping.get("display_name") or "").strip()
        slug = requested or display
        if not slug:
            continue
        extras = _mapping_context(mapping)
        context_raw = extras.get("context_window") or mapping.get("context_window") or context_default or 128000
        try:
            context_int = int(context_raw)
        except (TypeError, ValueError):
            context_int = 128000
        if context_int <= 0:
            context_int = 128000
        max_raw = extras.get("max_context_window") or mapping.get("max_context_window") or context_int
        try:
            max_int = int(max_raw)
        except (TypeError, ValueError):
            max_int = context_int
        if max_int <= 0:
            max_int = context_int

        levels_raw = extras.get("supported_reasoning_levels") or extras.get("reasoning_levels")
        levels: List[Dict[str, str]] = []
        if isinstance(levels_raw, list):
            for item in levels_raw:
                if isinstance(item, str) and item:
                    levels.append({"effort": item, "description": item})
                elif isinstance(item, dict) and item.get("effort"):
                    levels.append(
                        {
                            "effort": str(item["effort"]),
                            "description": str(item.get("description") or item["effort"]),
                        }
                    )
        if not levels:
            levels = [dict(level) for level in _DEFAULT_REASONING_LEVELS]
        default_level = str(extras.get("default_reasoning_level") or "medium")

        entry: Dict[str, Any] = {
            "slug": slug,
            "display_name": display or slug,
            "description": str(extras.get("description") or f"{display or slug} ({slug})"),
            "context_window": context_int,
            "max_context_window": max_int,
            "default_reasoning_level": default_level,
            "supported_reasoning_levels": levels,
            "visibility": "list",
            "supported_in_api": True,
            "priority": len(models) + 1,
        }
        if mapping.get("supports_1m"):
            entry["context_window"] = 1000000
            entry["max_context_window"] = 1000000
            entry["auto_compact_token_limit"] = 900000
        elif extras.get("auto_compact_token_limit") is not None:
            try:
                entry["auto_compact_token_limit"] = int(extras["auto_compact_token_limit"])
            except (TypeError, ValueError):
                pass
        models.append(entry)
    return {"models": models}


def _read_text(path: Path, label: str) -> Tuple[bool, Optional[str]]:
    try:
        exists = path.exists()
        if not exists:
            return False, None
        return True, path.read_text(encoding="utf-8")
    except (OSError, UnicodeDecodeError) as exc:
        raise WriterError(f"cannot read {label} at {path}: {exc}") from exc


class CodexWriter:
    app_id = APP_ID
    display_name = "Codex"
    restart_required = True
    catalog_filename = CATALOG_FILENAME

    def __init__(
        self,
        config_dir: Path,
        backup_root: Optional[Path] = None,
        stash_path: Optional[Path] = None,
    ) -> None:
        self.config_dir = Path(config_dir)
        self.backup_root = Path(backup_root) if backup_root is not None else None
        self.settings_path = self.config_dir / CODEX_CONFIG_FILENAME
        self.config_path = self.settings_path
        self.auth_path = self.config_dir / CODEX_AUTH_FILENAME
        self.catalog_path = self.config_dir / self.catalog_filename
        if stash_path is not None:
            self.stash_path: Optional[Path] = Path(stash_path)
        elif self.backup_root is not None:
            self.stash_path = self.backup_root.parent / STASH_FILENAME
        else:
            self.stash_path = None

    # -- desired key fields ----------------------------------------------
    def desired_fields(
        self, target: ProviderTarget
    ) -> Tuple[Dict[str, Any], Dict[str, Any], Optional[Dict[str, Any]]]:
        settings = target.settings if isinstance(target.settings, dict) else {}
        upstream_format = settings.get("upstream_format")
        if upstream_format is None and settings.get("legacy_protocol"):
            upstream_format = _PROTOCOL_TO_FORMAT.get(str(settings.get("legacy_protocol")))
        if upstream_format in ("responses",):
            upstream_format = "openai_responses"
        if upstream_format not in (None, "openai_responses"):
            raise NeedsRoutingError(
                f"Codex direct switching needs OpenAI Responses; upstream format is {upstream_format}"
            )

        mappings = settings.get("model_mappings")
        catalog_data: Optional[Dict[str, Any]] = None
        first_mapping_model: Optional[str] = None
        if isinstance(mappings, list) and mappings:
            catalog = build_model_catalog(mappings, context_default=settings.get("context_window"))
            if catalog["models"]:
                catalog_data = catalog
                first_mapping_model = catalog["models"][0]["slug"]

        top: Dict[str, Any] = {"model_provider": "custom"}
        model = (
            target.default_model
            or settings.get("model")
            or settings.get("default_model")
            or first_mapping_model
        )
        if model:
            top["model"] = str(model)
        reasoning = settings.get("reasoning_effort") or settings.get("model_reasoning_effort")
        if reasoning:
            top["model_reasoning_effort"] = str(reasoning)

        context = settings.get("context_window")
        if settings.get("one_million") is True:
            context = 1000000
        if context is not None:
            if isinstance(context, bool) or not isinstance(context, int) or context <= 0:
                raise WriterError("context_window must be a positive integer")
            top["model_context_window"] = context
        auto = settings.get("auto_compact_token_limit") or settings.get("model_auto_compact_token_limit")
        if auto is not None and (isinstance(auto, bool) or not isinstance(auto, int) or auto <= 0):
            raise WriterError("auto_compact_token_limit must be a positive integer")
        if auto is None and "model_context_window" in top:
            auto = int(top["model_context_window"] * 0.9)
        if auto is not None:
            top["model_auto_compact_token_limit"] = auto
        if catalog_data is not None:
            top["model_catalog_json"] = str(self.catalog_path)

        table: Dict[str, Any] = {
            "name": target.name or settings.get("provider_name") or "custom",
        }
        base_url = target.base_url or settings.get("base_url")
        if base_url:
            table["base_url"] = str(base_url)
        table["wire_api"] = "responses"
        if target.api_key:
            table["experimental_bearer_token"] = str(target.api_key)
        if settings.get("requires_openai_auth") is True:
            table["requires_openai_auth"] = True
        return top, table, catalog_data

    @staticmethod
    def _apply_top(document: TomlDocument, desired: Dict[str, Any]) -> None:
        for key in CODEX_MANAGED_TOP:
            if key not in desired and document.has_key(None, key):
                document.remove_key(None, key)
        for key, value in desired.items():
            document.set_value(None, key, value)

    @staticmethod
    def _apply_table(document: TomlDocument, desired: Dict[str, Any]) -> None:
        section_existed = CODEX_TABLE in document.section_names()
        for key in document.keys(CODEX_TABLE):
            if key in CODEX_MANAGED_TABLE_KEYS and key not in desired:
                document.remove_key(CODEX_TABLE, key)
        for key, value in desired.items():
            document.set_value(CODEX_TABLE, key, value)
        if section_existed and not document.keys(CODEX_TABLE):
            document.remove_section(CODEX_TABLE)

    # -- plan / editor view -----------------------------------------------
    def plan(self, target: ProviderTarget) -> SwitchPlan:
        if target.app_id != self.app_id:
            raise WriterError("target app does not match writer")
        settings = target.settings if isinstance(target.settings, dict) else {}
        official = target.kind == "official"
        if official:
            top: Dict[str, Any] = {}
            table: Dict[str, Any] = {}
            catalog_data: Optional[Dict[str, Any]] = None
        else:
            top, table, catalog_data = self.desired_fields(target)

        files = []

        config_exists, config_text = _read_text(self.config_path, CODEX_CONFIG_FILENAME)
        if config_exists or top or table:
            document = TomlDocument(config_text or "")
            self._apply_top(document, top)
            self._apply_table(document, table)
            new_config = document.render()
            files.append(
                plan_file(
                    self.config_path,
                    CODEX_CONFIG_FILENAME,
                    config_exists,
                    config_text,
                    new_config,
                    mode=0o600,
                )
            )

        if catalog_data is not None:
            catalog_text = json.dumps(catalog_data, indent=2, ensure_ascii=False) + "\n"
            catalog_exists, catalog_original = _read_text(self.catalog_path, CATALOG_FILENAME)
            files.append(
                plan_file(
                    self.catalog_path,
                    CATALOG_FILENAME,
                    catalog_exists,
                    catalog_original,
                    catalog_text,
                )
            )

        if official:
            if self.stash_path is not None and self.stash_path.exists():
                _, stash_text = _read_text(self.stash_path, STASH_FILENAME)
                if stash_text is not None:
                    auth_exists, auth_original = _read_text(self.auth_path, CODEX_AUTH_FILENAME)
                    files.append(
                        plan_file(
                            self.auth_path,
                            CODEX_AUTH_FILENAME,
                            auth_exists,
                            auth_original,
                            stash_text,
                        )
                    )
        else:
            keep_official_login = bool(settings.get("keep_official_login", False))
            if not keep_official_login and self.auth_path.exists():
                if self.stash_path is None:
                    raise WriterError("stash_path_required_to_delete_auth_json")
                auth_exists, auth_text = _read_text(self.auth_path, CODEX_AUTH_FILENAME)
                assert auth_exists and auth_text is not None
                stash_exists, stash_original = _read_text(self.stash_path, STASH_FILENAME)
                files.append(
                    plan_file(
                        self.stash_path,
                        STASH_FILENAME,
                        stash_exists,
                        stash_original,
                        auth_text,
                    )
                )
                files.append(
                    plan_file(
                        self.auth_path,
                        CODEX_AUTH_FILENAME,
                        True,
                        auth_text,
                        None,
                    )
                )

        warnings: List[str] = []
        if not official:
            if "base_url" not in table:
                warnings.append("missing_base_url")
            if "experimental_bearer_token" not in table:
                warnings.append("missing_credential")
            if "model" not in top:
                warnings.append("missing_model")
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
    "CATALOG_FILENAME",
    "CODEX_MANAGED_TABLE_KEYS",
    "CODEX_MANAGED_TOP",
    "CODEX_TABLE",
    "CodexWriter",
    "build_model_catalog",
]
