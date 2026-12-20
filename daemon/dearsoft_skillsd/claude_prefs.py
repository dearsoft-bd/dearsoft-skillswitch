"""Claude Code quick toggles, VS Code extension sync and first-run skip (M1a-9).

Scope is split the same way as the desktop reference:

* global (written to ``~/.claude/settings.json`` and kept across provider
  switches): Hide AI attribution and Disable auto-upgrade;
* per-provider (stored on the provider card and written while it is active):
  Explicit tool search, Disable artifact tool, Disable auto mode server checks;
* VS Code extension integration: ``primaryApiKey: "any"`` in
  ``<config_dir>/config.json``;
* Skip first-run confirmation: ``hasCompletedOnboarding: true`` in
  ``~/.claude.json``.

Every file edit goes through the surgical JSONC editor and the shared safe
write engine (external-change check, first-write backup, atomic replace,
intent journal). Unrelated keys, comments and formatting stay untouched.
"""

from __future__ import annotations

from pathlib import Path
from typing import Any, Dict, List, Optional

from .config_engine import JsonEditError, SurgicalJsonDocument
from .settings import SettingsService
from .writers import ParseError, ProviderTarget, SwitchPlan, WriterError, plan_file, execute_plan

TOGGLE_KEYS = (
    "hide_ai_attribution",
    "disable_auto_upgrade",
    "extension_integration",
    "skip_first_run",
)
QUICK_TOGGLE_ATTRIBUTION: Dict[str, Any] = {
    "commit": "",
    "pr": "",
    "sessionUrl": False,
}
_UNKNOWN_KEYS_ERROR = "unknown preference fields: {}"


def _is_empty(text: Optional[str]) -> bool:
    return text is None or text.strip() == ""


class ClaudePreferencesService:
    def __init__(
        self,
        store: Any,
        *,
        backup_root: Optional[Path] = None,
        journal: Any = None,
        home: Optional[Any] = None,
        platform: Optional[str] = None,
        env: Optional[Dict[str, str]] = None,
    ) -> None:
        self.store = store
        db_dir = Path(store.db_path).parent
        self.backup_root = Path(backup_root) if backup_root is not None else db_dir / "backups"
        self.journal = journal
        self.home = home
        self.platform = platform
        self.env = env

    # -- paths ------------------------------------------------------------
    def _home(self) -> Path:
        return Path(self.home) if self.home is not None else Path.home()

    def paths(self) -> Dict[str, Path]:
        payload = SettingsService(self.store).app_settings_payload(
            "claude", home=self.home, platform=self.platform, env=self.env
        )
        config_dir = Path(payload["config_dir"])
        return {
            "settings": config_dir / "settings.json",
            "extension_config": config_dir / "config.json",
            "global_config": self._home() / ".claude.json",
        }

    # -- read helpers -----------------------------------------------------
    @staticmethod
    def _read(path: Path) -> Optional[str]:
        if not path.exists():
            return None
        try:
            return path.read_text(encoding="utf-8")
        except OSError as exc:
            raise WriterError(f"cannot read {path}: {exc}") from exc

    @staticmethod
    def _parse_state(path: Path, text: Optional[str]) -> tuple[Optional[Dict[str, Any]], Optional[str]]:
        if _is_empty(text):
            return {}, None
        try:
            document = SurgicalJsonDocument.loads(text or "")
        except JsonEditError as exc:
            return None, str(exc)
        return {
            "attribution": document.get("attribution"),
            "env": document.get("env"),
            "primaryApiKey": document.get("primaryApiKey"),
            "hasCompletedOnboarding": document.get("hasCompletedOnboarding"),
        }, None

    def get_state(self) -> Dict[str, Any]:
        paths = self.paths()
        parse_errors: Dict[str, str] = {}

        settings_state: Optional[Dict[str, Any]] = None
        try:
            settings_text = self._read(paths["settings"])
            settings_state, error = self._parse_state(paths["settings"], settings_text)
            if error:
                parse_errors[str(paths["settings"])] = error
        except WriterError as exc:
            parse_errors[str(paths["settings"])] = str(exc)

        ext_state: Optional[Dict[str, Any]] = None
        try:
            ext_text = self._read(paths["extension_config"])
            ext_state, error = self._parse_state(paths["extension_config"], ext_text)
            if error:
                parse_errors[str(paths["extension_config"])] = error
        except WriterError as exc:
            parse_errors[str(paths["extension_config"])] = str(exc)

        global_state: Optional[Dict[str, Any]] = None
        try:
            global_text = self._read(paths["global_config"])
            global_state, error = self._parse_state(paths["global_config"], global_text)
            if error:
                parse_errors[str(paths["global_config"])] = error
        except WriterError as exc:
            parse_errors[str(paths["global_config"])] = str(exc)

        hide_ai = False
        disable_upgrade = False
        if settings_state is not None:
            attribution = settings_state.get("attribution")
            hide_ai = isinstance(attribution, dict) and all(
                attribution.get(key) == value
                for key, value in QUICK_TOGGLE_ATTRIBUTION.items()
            )
            env = settings_state.get("env")
            if isinstance(env, dict):
                disable_upgrade = env.get("DISABLE_AUTOUPDATER") == "1"

        primary_key_present = bool(
            ext_state is not None and ext_state.get("primaryApiKey")
        )
        skip_first_run = bool(
            global_state is not None and global_state.get("hasCompletedOnboarding") is True
        )

        return {
            "app_id": "claude",
            "paths": {key: str(value) for key, value in paths.items()},
            "hide_ai_attribution": hide_ai,
            "disable_auto_upgrade": disable_upgrade,
            "extension_integration": primary_key_present,
            "extension_config_present": bool(
                ext_state is not None and ext_state.get("primaryApiKey") is not None
            ),
            "skip_first_run": skip_first_run,
            "scope": {
                "global": ["hide_ai_attribution", "disable_auto_upgrade"],
                "per_provider": [
                    "enable_tool_search",
                    "disable_artifact_tool",
                    "disable_auto_mode_server_checks",
                ],
            },
            "parse_errors": parse_errors,
        }

    # -- update planning --------------------------------------------------
    @staticmethod
    def _load_document(path: Path) -> tuple[bool, Optional[str], SurgicalJsonDocument]:
        exists = path.exists()
        text = ClaudePreferencesService._read(path)
        if _is_empty(text):
            source = "{}"
        else:
            source = text or ""
        try:
            document = SurgicalJsonDocument.loads(source)
        except JsonEditError as exc:
            raise ParseError(f"{path}: {exc}") from exc
        return exists, text, document

    @staticmethod
    def _apply_settings_changes(
        document: SurgicalJsonDocument,
        path: Path,
        changes: Dict[str, bool],
    ) -> None:
        try:
            if "hide_ai_attribution" in changes:
                if changes["hide_ai_attribution"]:
                    document.set("attribution", dict(QUICK_TOGGLE_ATTRIBUTION))
                else:
                    document.delete("attribution")
            if "disable_auto_upgrade" in changes:
                env = document.get("env")
                if env is not None and not isinstance(env, dict):
                    raise ParseError(f"{path}: env must be a JSON object")
                if changes["disable_auto_upgrade"]:
                    document.set(["env", "DISABLE_AUTOUPDATER"], "1")
                else:
                    document.delete(["env", "DISABLE_AUTOUPDATER"])
        except JsonEditError as exc:
            raise ParseError(f"{path}: {exc}") from exc

    @staticmethod
    def _apply_simple_toggle(
        document: SurgicalJsonDocument,
        path: Path,
        key: str,
        enabled: bool,
        value: Any,
    ) -> None:
        try:
            if enabled:
                document.set(key, value)
            else:
                document.delete(key)
        except JsonEditError as exc:
            raise ParseError(f"{path}: {exc}") from exc

    @staticmethod
    def _changed_plan(
        path: Path,
        label: str,
        original_exists: bool,
        original_text: Optional[str],
        document: SurgicalJsonDocument,
    ) -> Any:
        new_text = document.render()
        # Disabling a toggle that was never set must not create an empty file.
        if not original_exists and new_text == "{}":
            return None
        return plan_file(path, label, original_exists, original_text, new_text)

    def update(
        self,
        body: Any,
        *,
        expected_fingerprints: Optional[Dict[Any, Optional[str]]] = None,
        dry_run: bool = False,
    ) -> Dict[str, Any]:
        if not isinstance(body, dict):
            raise ValueError("request body must be an object")
        allowed = set(TOGGLE_KEYS) | {"expected_fingerprints", "dry_run"}
        unknown = set(body) - allowed
        if unknown:
            raise ValueError(_UNKNOWN_KEYS_ERROR.format(", ".join(sorted(unknown))))

        changes: Dict[str, bool] = {}
        for key in TOGGLE_KEYS:
            if key in body:
                if not isinstance(body[key], bool):
                    raise ValueError(f"{key} must be a boolean")
                changes[key] = body[key]
        if "expected_fingerprints" in body and body["expected_fingerprints"] is not None:
            if not isinstance(body["expected_fingerprints"], dict):
                raise ValueError("expected_fingerprints must be an object")
            expected_fingerprints = body["expected_fingerprints"]
        if "dry_run" in body:
            if not isinstance(body["dry_run"], bool):
                raise ValueError("dry_run must be a boolean")
            dry_run = body["dry_run"]

        paths = self.paths()
        files: List[Any] = []

        settings_changes = {
            key: changes[key]
            for key in ("hide_ai_attribution", "disable_auto_upgrade")
            if key in changes
        }
        if settings_changes:
            exists, text, document = self._load_document(paths["settings"])
            self._apply_settings_changes(document, paths["settings"], settings_changes)
            plan = self._changed_plan(
                paths["settings"], "settings.json", exists, text, document
            )
            if plan is not None:
                files.append(plan)

        if "extension_integration" in changes:
            exists, text, document = self._load_document(paths["extension_config"])
            self._apply_simple_toggle(
                document,
                paths["extension_config"],
                "primaryApiKey",
                changes["extension_integration"],
                "any",
            )
            plan = self._changed_plan(
                paths["extension_config"], "config.json", exists, text, document
            )
            if plan is not None:
                files.append(plan)

        if "skip_first_run" in changes:
            exists, text, document = self._load_document(paths["global_config"])
            self._apply_simple_toggle(
                document,
                paths["global_config"],
                "hasCompletedOnboarding",
                changes["skip_first_run"],
                True,
            )
            plan = self._changed_plan(
                paths["global_config"], ".claude.json", exists, text, document
            )
            if plan is not None:
                files.append(plan)

        target = ProviderTarget(app_id="claude", name="Claude preferences", kind="settings")
        switch_plan = SwitchPlan(app_id="claude", target=target, files=files)
        result = execute_plan(
            switch_plan,
            self.backup_root,
            journal=self.journal,
            expected_fingerprints=expected_fingerprints,
            dry_run=dry_run,
        )
        result["files"] = switch_plan.preview(include_content=False)["files"]
        result["state"] = self.get_state()
        return result


__all__ = ["ClaudePreferencesService", "QUICK_TOGGLE_ATTRIBUTION", "TOGGLE_KEYS"]
