"""Settings center, feature flags and per-app settings (M0-C).

Stores user preferences in ``daemon_settings`` under ``setting.<key>`` (JSON
encoded) and daemon feature flags under ``feature.<name>`` ("1"/"0"). Per-app
overrides (config directory, options, hidden, sort order) live in the
``app_settings`` table created by migration 1.
"""

from __future__ import annotations

import json
import re
import time
from pathlib import Path
from typing import Any, Dict, List, Optional

from .app_registry import APP_IDS, APP_SPECS, app_to_dict, resolve_app_config_dir

VALID_LANGUAGES = ("en", "bn", "zh-CN", "zh-TW", "ja", "ko", "tr", "ru", "de")
VALID_THEMES = ("system", "light", "dark")
VALID_BACKUP_INTERVALS = (0, 6, 12, 24, 48, 168)

SETTINGS_DEFAULTS: Dict[str, Any] = {
    "language": "en",
    "theme": "system",
    "close_to_tray": True,
    "launch_at_startup": False,
    "silent_start": False,
    "preferred_terminal": "",
    "backup_auto_interval_hours": 0,
    "backup_retention": 10,
    "usage_scripts_enabled": False,
    "accounts_enabled": False,
    "record_request_usage": True,
    "sidebar_hidden_apps": [],
    "project_switcher_enabled": False,
    "auto_update_check": True,
}

FEATURE_FLAGS: Dict[str, bool] = {
    "gateway_v2": False,
    "accounts": False,
    "mcp_center": False,
    "prompts": False,
    "sessions": False,
    "usage_v2": False,
    "cloud_sync": False,
    "deep_links": False,
    "plugins": False,
    "projects": False,
    "tools_manager": False,
    "theme_i18n": False,
}

_WINDOWS_ABS_RE = re.compile(r"^[A-Za-z]:[\\/]")


def _is_int(value: Any) -> bool:
    return isinstance(value, int) and not isinstance(value, bool)


def _validate_setting(key: str, value: Any) -> Any:
    if key not in SETTINGS_DEFAULTS:
        raise ValueError(f"unknown setting: {key}")
    default = SETTINGS_DEFAULTS[key]
    if isinstance(default, bool):
        if not isinstance(value, bool):
            raise ValueError(f"setting {key} must be a boolean")
        return value
    if isinstance(default, int):
        if not _is_int(value):
            raise ValueError(f"setting {key} must be an integer")
        if key == "backup_auto_interval_hours":
            if value not in VALID_BACKUP_INTERVALS:
                raise ValueError(f"{key} must be one of {VALID_BACKUP_INTERVALS}")
        elif key == "backup_retention":
            if not 3 <= value <= 50:
                raise ValueError("backup_retention must be between 3 and 50")
        return value
    if isinstance(default, list):
        if not isinstance(value, list) or any(not isinstance(item, str) for item in value):
            raise ValueError(f"setting {key} must be a list of strings")
        return list(value)
    # string defaults
    if not isinstance(value, str):
        raise ValueError(f"setting {key} must be a string")
    if key == "language" and value not in VALID_LANGUAGES:
        raise ValueError(f"language must be one of {VALID_LANGUAGES}")
    if key == "theme" and value not in VALID_THEMES:
        raise ValueError(f"theme must be one of {VALID_THEMES}")
    if key == "preferred_terminal" and len(value) > 500:
        raise ValueError("preferred_terminal is too long")
    return value


def _is_allowed_config_dir(value: str) -> bool:
    if not value or len(value) > 500 or "\x00" in value:
        return False
    if value == "~" or value.startswith("~/"):
        return True
    if _WINDOWS_ABS_RE.match(value):
        return True
    return Path(value).is_absolute()


def _expand_path(value: str, home: Optional[Any]) -> Path:
    base = Path(home) if home is not None else Path.home()
    if value == "~":
        return base
    if value.startswith("~/"):
        return base / value[2:]
    return Path(value)


class SettingsService:
    def __init__(self, store: Any) -> None:
        self.store = store

    # -- daemon settings / feature flags ---------------------------------
    def get_settings(self) -> Dict[str, Any]:
        with self.store._lock:
            rows = self.store._conn.execute(
                "SELECT key, value FROM daemon_settings WHERE key LIKE 'setting.%'"
            ).fetchall()
        merged = dict(SETTINGS_DEFAULTS)
        for row in rows:
            key = str(row["key"])[len("setting."):]
            if key not in SETTINGS_DEFAULTS:
                continue
            try:
                value = json.loads(row["value"])
                merged[key] = _validate_setting(key, value)
            except (TypeError, ValueError):
                continue
        merged["sidebar_hidden_apps"] = list(merged.get("sidebar_hidden_apps") or [])
        return merged

    def get_feature_flags(self) -> Dict[str, bool]:
        with self.store._lock:
            rows = self.store._conn.execute(
                "SELECT key, value FROM daemon_settings WHERE key LIKE 'feature.%'"
            ).fetchall()
        flags = dict(FEATURE_FLAGS)
        for row in rows:
            name = str(row["key"])[len("feature."):]
            if name in flags:
                flags[name] = str(row["value"]) == "1"
        return flags

    def payload(self) -> Dict[str, Any]:
        return {
            "settings": self.get_settings(),
            "feature_flags": self.get_feature_flags(),
        }

    def update(self, body: Any) -> Dict[str, Any]:
        if not isinstance(body, dict):
            raise ValueError("request body must be an object")
        unknown = set(body) - {"settings", "feature_flags"}
        if unknown:
            raise ValueError(f"unknown payload keys: {', '.join(sorted(unknown))}")
        settings_part = body.get("settings", {})
        flags_part = body.get("feature_flags", {})
        if not isinstance(settings_part, dict):
            raise ValueError("settings must be an object")
        if not isinstance(flags_part, dict):
            raise ValueError("feature_flags must be an object")

        validated_settings: Dict[str, Any] = {}
        for key, value in settings_part.items():
            validated_settings[key] = _validate_setting(key, value)
        validated_flags: Dict[str, bool] = {}
        for name, value in flags_part.items():
            if name not in FEATURE_FLAGS:
                raise ValueError(f"unknown feature flag: {name}")
            if not isinstance(value, bool):
                raise ValueError(f"feature flag {name} must be a boolean")
            validated_flags[name] = value

        with self.store._lock:
            self.store._conn.execute("BEGIN IMMEDIATE")
            try:
                for key, value in validated_settings.items():
                    self.store._conn.execute(
                        "INSERT OR REPLACE INTO daemon_settings (key, value) VALUES (?, ?)",
                        (f"setting.{key}", json.dumps(value)),
                    )
                for name, value in validated_flags.items():
                    self.store._conn.execute(
                        "INSERT OR REPLACE INTO daemon_settings (key, value) VALUES (?, ?)",
                        (f"feature.{name}", "1" if value else "0"),
                    )
                self.store._conn.commit()
            except Exception:
                self.store._conn.rollback()
                raise
        return self.payload()

    # -- per-app settings ------------------------------------------------
    def _app_row(self, app_id: str) -> Optional[Dict[str, Any]]:
        with self.store._lock:
            row = self.store._conn.execute(
                "SELECT * FROM app_settings WHERE app_id=?", (app_id,)
            ).fetchone()
        if row is None:
            return None
        try:
            options = json.loads(row["options_json"] or "{}")
        except (TypeError, ValueError):
            options = {}
        if not isinstance(options, dict):
            options = {}
        return {
            "config_dir": row["config_dir"],
            "options": options,
            "hidden": bool(row["hidden"]),
            "sort_order": int(row["sort_order"] or 0),
        }

    def app_settings_payload(
        self,
        app_id: str,
        *,
        home: Optional[Any] = None,
        platform: Optional[str] = None,
        env: Optional[Dict[str, str]] = None,
    ) -> Dict[str, Any]:
        if app_id not in APP_SPECS:
            raise KeyError("app_not_found")
        row = self._app_row(app_id) or {
            "config_dir": None,
            "options": {},
            "hidden": False,
            "sort_order": APP_IDS.index(app_id),
        }
        default_dir = resolve_app_config_dir(app_id, home=home, platform=platform, env=env)
        override = row["config_dir"]
        resolved_dir = _expand_path(override, home) if override else default_dir
        spec = APP_SPECS[app_id]
        files = [
            {
                "name": name,
                "path": str(resolved_dir / name),
                "exists": (resolved_dir / name).exists(),
            }
            for name in spec.config_files
        ]
        installed = resolved_dir.exists() or any(item["exists"] for item in files)
        base = app_to_dict(app_id, home=home, platform=platform, env=env)
        return {
            "id": app_id,
            "label": base["label"],
            "capabilities": base["capabilities"],
            "config_dir": str(resolved_dir),
            "default_config_dir": str(default_dir),
            "config_dir_overridden": bool(override),
            "config_files": files,
            "installed": installed,
            "hidden": bool(row["hidden"]),
            "sort_order": int(row["sort_order"]),
            "options": row["options"],
        }

    def list_apps(
        self,
        *,
        home: Optional[Any] = None,
        platform: Optional[str] = None,
        env: Optional[Dict[str, str]] = None,
    ) -> List[Dict[str, Any]]:
        return [
            self.app_settings_payload(app_id, home=home, platform=platform, env=env)
            for app_id in APP_IDS
        ]

    def set_app_settings(
        self,
        app_id: str,
        body: Any,
        *,
        home: Optional[Any] = None,
        platform: Optional[str] = None,
        env: Optional[Dict[str, str]] = None,
    ) -> Dict[str, Any]:
        if app_id not in APP_SPECS:
            raise KeyError("app_not_found")
        if not isinstance(body, dict):
            raise ValueError("request body must be an object")
        unknown = set(body) - {"config_dir", "options", "hidden", "sort_order"}
        if unknown:
            raise ValueError(f"unknown app settings keys: {', '.join(sorted(unknown))}")

        current = self._app_row(app_id) or {
            "config_dir": None,
            "options": {},
            "hidden": False,
            "sort_order": APP_IDS.index(app_id),
        }
        if "config_dir" in body:
            value = body["config_dir"]
            if value is None or value == "":
                current["config_dir"] = None
            elif isinstance(value, str) and _is_allowed_config_dir(value):
                current["config_dir"] = value
            else:
                raise ValueError("config_dir must be an absolute path, ~/ path, or null")
        if "options" in body:
            value = body["options"]
            if not isinstance(value, dict):
                raise ValueError("options must be an object")
            try:
                encoded = json.dumps(value)
            except (TypeError, ValueError) as exc:
                raise ValueError(f"options must be JSON serializable: {exc}")
            if len(encoded) > 20000:
                raise ValueError("options payload is too large")
            current["options"] = value
        if "hidden" in body:
            if not isinstance(body["hidden"], bool):
                raise ValueError("hidden must be a boolean")
            current["hidden"] = body["hidden"]
        if "sort_order" in body:
            value = body["sort_order"]
            if not _is_int(value) or not 0 <= value <= 1000:
                raise ValueError("sort_order must be an integer between 0 and 1000")
            current["sort_order"] = value

        with self.store._lock:
            self.store._conn.execute(
                """INSERT INTO app_settings
                   (app_id, config_dir, options_json, hidden, sort_order, updated_at)
                   VALUES (?,?,?,?,?,?)
                   ON CONFLICT(app_id) DO UPDATE SET
                       config_dir=excluded.config_dir,
                       options_json=excluded.options_json,
                       hidden=excluded.hidden,
                       sort_order=excluded.sort_order,
                       updated_at=excluded.updated_at""",
                (
                    app_id,
                    current["config_dir"],
                    json.dumps(current["options"]),
                    1 if current["hidden"] else 0,
                    int(current["sort_order"]),
                    time.time(),
                ),
            )
            self.store._conn.commit()
        return self.app_settings_payload(app_id, home=home, platform=platform, env=env)
