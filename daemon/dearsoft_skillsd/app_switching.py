"""App switching service: connect provider cards to writers and active state."""

from __future__ import annotations

from pathlib import Path
from typing import Any, Dict, Optional

from .app_providers import AppProviderStore
from .app_registry import APP_SPECS
from .config_engine import IntentJournal
from .settings import SettingsService
from .writers import (
    ProviderTarget,
    UnsupportedAppError,
    get_writer,
)


_RESTART_NOTICES: Dict[str, str] = {
    "claude-desktop": "Restart required: quit and reopen Claude Desktop to load the new provider.",
    "claude": "Restart hint: start a new Claude Code session to use the new provider.",
    "codex": "Restart hint: start a new Codex session (or restart the Codex app) to use the new provider.",
    "gemini": "Restart hint: start a new Gemini CLI session to use the new provider.",
    "grokbuild": "Restart hint: start a new Grok Build session to use the new provider.",
    "agy": "Restart hint: start a new Antigravity CLI session to use the new provider.",
}


def restart_notice(app_id: str) -> str:
    """Per-app restart guidance shown after switching providers (A24)."""
    if app_id in _RESTART_NOTICES:
        return _RESTART_NOTICES[app_id]
    spec = APP_SPECS.get(app_id)
    label = spec.label if spec is not None else app_id
    return f"Restart hint: restart {label} if it is already open to pick up the new provider."


class AppSwitchService:
    def __init__(
        self,
        store: Any,
        vault: Any = None,
        *,
        backup_root: Optional[Path] = None,
        journal: Any = None,
        cards: Optional[AppProviderStore] = None,
        home: Optional[Any] = None,
        platform: Optional[str] = None,
        env: Optional[Dict[str, str]] = None,
    ) -> None:
        self.store = store
        self.vault = vault
        self.cards = cards or AppProviderStore(store, vault=vault)
        db_dir = Path(store.db_path).parent
        self.backup_root = Path(backup_root) if backup_root is not None else db_dir / "backups"
        self.journal = journal if journal is not None else IntentJournal(db_dir)
        self.home = home
        self.platform = platform
        self.env = env

    def config_dir_for(self, app_id: str) -> Path:
        payload = SettingsService(self.store).app_settings_payload(
            app_id, home=self.home, platform=self.platform, env=self.env
        )
        return Path(payload["config_dir"])

    def _writer(self, app_id: str):
        return get_writer(app_id, self.config_dir_for(app_id), self.backup_root)

    def _require_card(self, app_id: str, card_id: str) -> Dict[str, Any]:
        if app_id not in APP_SPECS:
            raise KeyError("app_not_found")
        card = self.cards.get_card(card_id)
        if card is None or card["app_id"] != app_id:
            raise KeyError("card_not_found")
        return card

    def editor_view(self, app_id: str, card_id: Optional[str]) -> Dict[str, Any]:
        if app_id not in APP_SPECS:
            raise KeyError("app_not_found")
        if card_id in (None, "", "official"):
            target = ProviderTarget(app_id=app_id, name="Official", kind="official")
        else:
            card = self._require_card(app_id, card_id)
            target = self.cards.resolve_target(card["id"])
        writer = self._writer(app_id)
        view = writer.editor_view(target, include_content=True)
        view["state"] = self.cards.get_state(app_id)
        return view

    def switch(
        self,
        app_id: str,
        card_id: Optional[str],
        *,
        api_key: Optional[str] = None,
        expected_fingerprints: Optional[Dict[Any, Optional[str]]] = None,
        dry_run: bool = False,
    ) -> Dict[str, Any]:
        if card_id in (None, "", "official"):
            return self.switch_official(
                app_id,
                expected_fingerprints=expected_fingerprints,
                dry_run=dry_run,
            )
        card = self._require_card(app_id, card_id)
        target = self.cards.resolve_target(card["id"], api_key=api_key)
        writer = self._writer(app_id)
        result = writer.switch(
            target,
            journal=self.journal,
            expected_fingerprints=expected_fingerprints,
            dry_run=dry_run,
        )
        result["app_id"] = app_id
        result["card_id"] = card["id"]
        result["restart_notice"] = restart_notice(app_id)
        if not dry_run and result.get("ok"):
            result["state"] = self.cards.set_active_card(app_id, card["id"], "direct")
        else:
            result["state"] = self.cards.get_state(app_id)
        return result

    def switch_official(
        self,
        app_id: str,
        *,
        expected_fingerprints: Optional[Dict[Any, Optional[str]]] = None,
        dry_run: bool = False,
    ) -> Dict[str, Any]:
        if app_id not in APP_SPECS:
            raise KeyError("app_not_found")
        target = ProviderTarget(app_id=app_id, name="Official", kind="official")
        active_id = self.cards.get_state(app_id).get("active_card_id")
        if active_id:
            active_card = self.cards.get_card(active_id)
            if active_card is not None and active_card.get("app_id") == app_id:
                settings = active_card.get("settings")
                target = ProviderTarget(
                    app_id=app_id,
                    name="Official",
                    kind="official",
                    card_id=active_card["id"],
                    settings=dict(settings) if isinstance(settings, dict) else {},
                )
        writer = self._writer(app_id)
        result = writer.switch(
            target,
            journal=self.journal,
            expected_fingerprints=expected_fingerprints,
            dry_run=dry_run,
        )
        result["app_id"] = app_id
        result["card_id"] = None
        result["restart_notice"] = restart_notice(app_id)
        if not dry_run and result.get("ok"):
            result["state"] = self.cards.clear_active_card(app_id)
        else:
            result["state"] = self.cards.get_state(app_id)
        return result

    def status(self, app_id: str) -> Dict[str, Any]:
        if app_id not in APP_SPECS:
            raise KeyError("app_not_found")
        config_dir = self.config_dir_for(app_id)
        state = self.cards.get_state(app_id)
        active_card = None
        if state.get("active_card_id"):
            active_card = self.cards.get_card(state["active_card_id"])
        try:
            writer = self._writer(app_id)
            config_path = getattr(writer, "settings_path", config_dir)
            supported = True
        except UnsupportedAppError:
            config_path = config_dir
            supported = False
        return {
            "app_id": app_id,
            "config_dir": str(config_dir),
            "config_path": str(config_path),
            "state": state,
            "active_card": active_card,
            "supported_writer": supported,
            "restart_notice": restart_notice(app_id),
        }
