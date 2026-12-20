from __future__ import annotations

import json
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from dearsoft_skillsd.app_providers import AppProviderStore  # noqa: E402
from dearsoft_skillsd.app_registry import APP_IDS  # noqa: E402
from dearsoft_skillsd.app_switching import AppSwitchService  # noqa: E402
from dearsoft_skillsd.config_engine import IntentJournal, fingerprint  # noqa: E402
from dearsoft_skillsd.m0_routes import handle as m0_handle  # noqa: E402
from dearsoft_skillsd.store import Store  # noqa: E402
from dearsoft_skillsd.writers import (  # noqa: E402
    NeedsRoutingError,
    UnsupportedAppError,
    get_writer,
)

ORIGINAL_SETTINGS = (
    "{\n"
    '  "permissions": {"keep": true},\n'
    '  "env": {\n'
    '    "ANTHROPIC_API_KEY": "old",\n'
    '    "ANTHROPIC_BASE_URL": "https://old.example"\n'
    "  }\n"
    "}\n"
)


class MemoryVault:
    def __init__(self):
        self.values = {}

    def set_secret(self, ref, value):
        self.values[ref] = value

    def get_secret(self, ref):
        return self.values.get(ref)

    def delete_secret(self, ref):
        self.values.pop(ref, None)


def setup_env(tmp_path, settings_text=ORIGINAL_SETTINGS):
    store = Store(tmp_path / "db.sqlite")
    vault = MemoryVault()
    home = tmp_path / "home"
    (home / ".claude").mkdir(parents=True)
    settings = home / ".claude" / "settings.json"
    if settings_text is not None:
        settings.write_text(settings_text, encoding="utf-8")
    return store, vault, home, settings


# ------------------------------------------------------------------- cards


def test_card_crud_validation_and_vault_only_secret(tmp_path):
    store, vault, home, settings = setup_env(tmp_path)
    cards = AppProviderStore(store, vault=vault)

    card = cards.create_card(
        "claude",
        {
            "name": "Acme",
            "base_url": "https://api.acme.test",
            "default_model": "claude-sonnet-4-5",
            "api_key": "sk-secret",
            "notes": "primary",
            "settings": {"model_mapping": {"haiku": "h"}},
            "endpoints": [
                {"url": "https://api.acme.test"},
                {"url": "https://backup.acme.test"},
            ],
            "model_mappings": [
                {"role": "haiku", "display_name": "Haiku", "requested_model": "h"}
            ],
        },
    )
    card_id = card["id"]
    assert card_id.startswith("claude-")
    assert card["name"] == "Acme"
    assert card["settings"]["base_url"] == "https://api.acme.test"
    assert card["settings"]["default_model"] == "claude-sonnet-4-5"
    assert card["settings"]["model_mapping"] == {"haiku": "h"}
    assert "credential_ref" not in card["settings"]
    assert card["has_credential"] is True
    assert card["upstream_format"] == "anthropic_messages"
    assert [item["url"] for item in card["endpoints"]] == [
        "https://api.acme.test",
        "https://backup.acme.test",
    ]
    assert card["endpoints"][0]["is_default"] is True
    assert card["endpoints"][1]["is_default"] is False
    assert card["model_mappings"][0]["role"] == "haiku"
    assert vault.get_secret(f"app-provider/{card_id}") == "sk-secret"

    row = store._conn.execute(
        "SELECT settings_json FROM app_providers WHERE id=?", (card_id,)
    ).fetchone()
    assert "sk-secret" not in row["settings_json"]
    assert "credential_ref" in row["settings_json"]

    updated = cards.update_card(
        card_id,
        {
            "notes": "updated",
            "endpoints": [{"url": "https://new.example"}],
            "api_key": "sk-rotated",
        },
    )
    assert updated["notes"] == "updated"
    assert [item["url"] for item in updated["endpoints"]] == ["https://new.example"]
    assert updated["endpoints"][0]["is_default"] is True
    assert updated["model_mappings"][0]["role"] == "haiku"
    assert vault.get_secret(f"app-provider/{card_id}") == "sk-rotated"

    with pytest.raises(ValueError):
        cards.create_card(
            "claude",
            {"name": "Leak", "settings": {"env": {"ANTHROPIC_API_KEY": "sk-leak"}}},
        )
    with pytest.raises(ValueError):
        cards.create_card("claude", {"name": "Leak2", "env": {"CUSTOM_API_KEY": "x"}})
    with pytest.raises(ValueError):
        cards.create_card("claude", {"name": "Bad", "unknown": 1})
    with pytest.raises(ValueError):
        cards.create_card("claude", {"name": "Bad", "settings": {"credential_ref": "x"}})
    with pytest.raises(ValueError):
        cards.create_card("claude", {"name": "Bad", "upstream_format": "bogus"})
    with pytest.raises(ValueError):
        cards.update_card(card_id, {"unknown": 1})
    with pytest.raises(ValueError):
        cards.create_card("claude", {"name": "Dup", "id": card_id})
    with pytest.raises(KeyError):
        cards.list_cards("nope")
    with pytest.raises(KeyError):
        cards.update_card("missing-card", {"notes": "x"})
    assert len(cards.list_cards("claude")) == 1

    assert cards.delete_card(card_id) is True
    assert cards.get_card(card_id) is None
    assert vault.get_secret(f"app-provider/{card_id}") is None
    with pytest.raises(KeyError):
        cards.delete_card(card_id)


def test_resolve_target_uses_endpoint_settings_and_canonical_provider(tmp_path):
    store, vault, home, settings = setup_env(tmp_path)
    cards = AppProviderStore(store, vault=vault)

    store.upsert_provider(
        {
            "id": "p1",
            "display_name": "Legacy",
            "protocol": "anthropic-compatible",
            "tier": "standard",
            "base_url": "https://legacy.example",
            "default_model": "legacy-model",
            "models": ["legacy-model"],
            "keyring_ref": "provider/p1",
        }
    )
    vault.set_secret("provider/p1", "legacy-key")
    store.upsert_provider(
        {
            "id": "p2",
            "display_name": "Legacy OpenAI",
            "protocol": "openai-compatible",
            "tier": "standard",
            "base_url": "https://legacy-openai.example",
            "models": [],
        }
    )

    legacy_card = cards.create_card("claude", {"name": "Legacy card", "provider_id": "p1"})
    target = cards.resolve_target(legacy_card["id"])
    assert target.base_url == "https://legacy.example"
    assert target.api_key == "legacy-key"
    assert target.default_model == "legacy-model"
    assert target.kind == "api_key"
    assert target.card_id == legacy_card["id"]
    assert target.settings["upstream_format"] == "anthropic_messages"

    openai_card = cards.create_card("claude", {"name": "Needs routing", "provider_id": "p2"})
    assert openai_card["upstream_format"] == "openai_chat"
    target_openai = cards.resolve_target(openai_card["id"])
    assert target_openai.settings["upstream_format"] == "openai_chat"
    assert target_openai.base_url == "https://legacy-openai.example"

    endpoint_card = cards.create_card(
        "claude",
        {
            "name": "EP",
            "base_url": "https://fallback.example",
            "api_key": "card-key",
            "endpoints": [
                {"url": "https://ep2.example", "position": 2},
                {"url": "https://ep1.example", "position": 1, "is_default": True},
            ],
        },
    )
    target_ep = cards.resolve_target(endpoint_card["id"])
    assert target_ep.base_url == "https://ep1.example"
    assert target_ep.api_key == "card-key"

    store.upsert_provider(
        {
            "id": "p3",
            "display_name": "Legacy P3",
            "protocol": "anthropic-compatible",
            "tier": "standard",
            "base_url": "https://p3.example",
            "models": [],
            "keyring_ref": "provider/p3",
        }
    )
    vault.set_secret("provider/p3", "p3-key")

    override_card = cards.create_card(
        "claude",
        {"name": "Override", "provider_id": "p3", "api_key": "card-wins"},
    )
    assert cards.resolve_target(override_card["id"]).api_key == "card-wins"

    official = cards.create_card("claude", {"name": "Official", "kind": "official"})
    official_target = cards.resolve_target(official["id"])
    assert official_target.kind == "official"
    assert official_target.api_key is None
    assert official["has_credential"] is False

    with pytest.raises(ValueError):
        cards.create_card("claude", {"name": "Missing provider", "provider_id": "missing"})


def test_active_state_and_delete_protection(tmp_path):
    store, vault, home, settings = setup_env(tmp_path)
    cards = AppProviderStore(store, vault=vault)
    card = cards.create_card("claude", {"name": "A", "base_url": "https://a.example", "api_key": "ka"})

    state = cards.set_active_card("claude", card["id"], "direct")
    assert state["mode"] == "direct"
    assert state["active_card_id"] == card["id"]
    assert state["direct_card_id"] == card["id"]
    with pytest.raises(ValueError):
        cards.delete_card(card["id"])
    cleared = cards.clear_active_card("claude")
    assert cleared["active_card_id"] is None
    assert cleared["direct_card_id"] is None
    assert cards.delete_card(card["id"]) is True

    codex_card = cards.create_card("codex", {"name": "Codex", "base_url": "https://c.example", "api_key": "kc"})
    with pytest.raises(ValueError):
        cards.set_active_card("claude", codex_card["id"])
    with pytest.raises(KeyError):
        cards.set_active_card("claude", "missing-card")
    with pytest.raises(KeyError):
        cards.get_state("nope")


# ---------------------------------------------------------------- switching


def test_switch_service_end_to_end(tmp_path):
    store, vault, home, settings = setup_env(tmp_path)
    cards = AppProviderStore(store, vault=vault)
    card_a = cards.create_card(
        "claude",
        {
            "name": "Acme",
            "base_url": "https://api.acme.test",
            "api_key": "sk-new",
            "default_model": "claude-sonnet-4-5",
        },
    )
    service = AppSwitchService(
        store,
        vault=vault,
        backup_root=tmp_path / "backups",
        journal=IntentJournal(tmp_path / "journal"),
        home=home,
        platform="linux",
        env={},
    )

    view = service.editor_view("claude", card_a["id"])
    assert view["path"] == str(settings)
    assert view["files"][0]["fingerprint"] == fingerprint(ORIGINAL_SETTINGS)
    assert "sk-new" in view["files"][0]["after"]

    dry = service.switch("claude", card_a["id"], dry_run=True)
    assert dry["dry_run"] is True
    assert settings.read_text(encoding="utf-8") == ORIGINAL_SETTINGS
    assert cards.get_state("claude")["active_card_id"] is None

    result = service.switch("claude", card_a["id"])
    assert result["ok"] is True
    assert result["state"]["active_card_id"] == card_a["id"]
    assert result["state"]["direct_card_id"] == card_a["id"]
    data = json.loads(settings.read_text(encoding="utf-8"))
    assert data["env"]["ANTHROPIC_API_KEY"] == "sk-new"
    assert data["env"]["ANTHROPIC_BASE_URL"] == "https://api.acme.test"
    assert data["permissions"] == {"keep": True}
    backups = list((tmp_path / "backups" / "live-first-write").glob("*.bak"))
    assert len(backups) == 1
    assert backups[0].read_text(encoding="utf-8") == ORIGINAL_SETTINGS

    card_b = cards.create_card(
        "claude", {"name": "Beta", "base_url": "https://beta.example", "api_key": "sk-b"}
    )
    service.switch("claude", card_b["id"])
    assert json.loads(settings.read_text(encoding="utf-8"))["env"]["ANTHROPIC_API_KEY"] == "sk-b"
    with pytest.raises(ValueError):
        cards.delete_card(card_b["id"])

    status = service.status("claude")
    assert status["config_path"] == str(settings)
    assert status["active_card"]["id"] == card_b["id"]
    assert status["supported_writer"] is True

    official = service.switch_official("claude")
    assert official["ok"] is True
    assert official["state"]["active_card_id"] is None
    restored = json.loads(settings.read_text(encoding="utf-8"))
    assert "env" not in restored
    assert restored["permissions"] == {"keep": True}
    assert cards.delete_card(card_b["id"]) is True

    with pytest.raises(KeyError):
        service.editor_view("claude", "missing")
    with pytest.raises(KeyError):
        service.status("nope")
    with pytest.raises(KeyError):
        service.switch("nope", card_a["id"])


def test_switch_needs_routing_and_unsupported_app(tmp_path):
    store, vault, home, settings = setup_env(tmp_path)
    cards = AppProviderStore(store, vault=vault)
    card = cards.create_card(
        "claude",
        {
            "name": "OpenAIish",
            "base_url": "https://o.example",
            "api_key": "k",
            "upstream_format": "openai_chat",
        },
    )
    dsh_card = cards.create_card(
        "dsh", {"name": "DeepSeek Harness", "base_url": "https://o.example", "api_key": "ko"}
    )
    service = AppSwitchService(
        store,
        vault=vault,
        backup_root=tmp_path / "backups",
        journal=IntentJournal(tmp_path / "journal"),
        home=home,
        platform="linux",
        env={},
    )
    with pytest.raises(NeedsRoutingError):
        service.switch("claude", card["id"])
    with pytest.raises(NeedsRoutingError):
        service.editor_view("claude", card["id"])
    assert settings.read_text(encoding="utf-8") == ORIGINAL_SETTINGS

    for app_id in APP_IDS:
        status = service.status(app_id)
        assert status["supported_writer"] is True
    assert dsh_card["app_id"] == "dsh"
    with pytest.raises(UnsupportedAppError):
        get_writer("not-an-app", tmp_path, tmp_path / "backups")


# ------------------------------------------------------------------- routes


class FakeHandler:
    def __init__(self, body=None, authed=True):
        self.body = body if body is not None else {}
        self.authed = authed
        self.sent = []

    def _auth(self):
        if not self.authed:
            self._send(401, {"error": "missing_bearer"})
            return None
        return "sess_test"

    def _body(self):
        return self.body

    def _send(self, code, payload):
        self.sent.append((code, payload))

    @property
    def last(self):
        return self.sent[-1]


class FakeDaemon:
    def __init__(self, store, vault, home, tmp_path):
        self.store = store
        self.vault = vault
        self.home = home
        self.platform = "linux"
        self.env = {}
        self.backup_root = tmp_path / "backups"


def test_routes_cards_switch_and_official(tmp_path):
    store, vault, home, settings = setup_env(tmp_path)
    daemon = FakeDaemon(store, vault, home, tmp_path)

    handler = FakeHandler(authed=False)
    assert m0_handle(daemon, handler, "GET", "/api/apps/claude/providers") is True
    assert handler.last[0] == 401

    handler = FakeHandler(
        {
            "name": "Route Card",
            "base_url": "https://route.example",
            "api_key": "sk-route-secret",
            "default_model": "m1",
        }
    )
    assert m0_handle(daemon, handler, "POST", "/api/apps/claude/providers") is True
    assert handler.last[0] == 200
    card = handler.last[1]["card"]
    card_id = card["id"]
    assert "sk-route-secret" not in json.dumps(handler.last[1])
    assert vault.get_secret(f"app-provider/{card_id}") == "sk-route-secret"

    handler = FakeHandler()
    assert m0_handle(daemon, handler, "GET", "/api/apps/claude/providers") is True
    assert handler.last[0] == 200
    assert len(handler.last[1]["cards"]) == 1

    handler = FakeHandler()
    assert m0_handle(daemon, handler, "GET", f"/api/apps/claude/providers/{card_id}") is True
    assert handler.last[0] == 200
    assert handler.last[1]["card"]["id"] == card_id

    handler = FakeHandler({"notes": "edited"})
    assert m0_handle(daemon, handler, "PUT", f"/api/apps/claude/providers/{card_id}") is True
    assert handler.last[0] == 200
    assert handler.last[1]["card"]["notes"] == "edited"

    handler = FakeHandler()
    assert m0_handle(
        daemon, handler, "GET", f"/api/apps/claude/providers/{card_id}/editor-view"
    ) is True
    assert handler.last[0] == 200
    assert handler.last[1]["path"] == str(settings)

    handler = FakeHandler({"dry_run": True})
    assert m0_handle(
        daemon, handler, "POST", f"/api/apps/claude/providers/{card_id}/switch"
    ) is True
    assert handler.last[0] == 200
    assert handler.last[1]["dry_run"] is True
    assert settings.read_text(encoding="utf-8") == ORIGINAL_SETTINGS

    handler = FakeHandler(
        {"expected_fingerprints": {str(settings): fingerprint(ORIGINAL_SETTINGS)}}
    )
    assert m0_handle(
        daemon, handler, "POST", f"/api/apps/claude/providers/{card_id}/switch"
    ) is True
    assert handler.last[0] == 200
    assert handler.last[1]["state"]["active_card_id"] == card_id
    assert (
        json.loads(settings.read_text(encoding="utf-8"))["env"]["ANTHROPIC_API_KEY"]
        == "sk-route-secret"
    )

    handler = FakeHandler()
    assert m0_handle(daemon, handler, "GET", "/api/apps/claude/status") is True
    assert handler.last[0] == 200
    assert handler.last[1]["active_card"]["id"] == card_id

    handler = FakeHandler()
    assert m0_handle(daemon, handler, "DELETE", f"/api/apps/claude/providers/{card_id}") is True
    assert handler.last[0] == 409
    assert handler.last[1]["error"] == "active_provider_cannot_be_deleted"

    handler = FakeHandler()
    assert m0_handle(daemon, handler, "POST", "/api/apps/claude/switch-official") is True
    assert handler.last[0] == 200
    assert handler.last[1]["state"]["active_card_id"] is None

    handler = FakeHandler()
    assert m0_handle(daemon, handler, "DELETE", f"/api/apps/claude/providers/{card_id}") is True
    assert handler.last[0] == 200

    handler = FakeHandler()
    assert m0_handle(daemon, handler, "GET", f"/api/apps/claude/providers/{card_id}") is True
    assert handler.last[0] == 404

    handler = FakeHandler(
        {"name": "Leak", "settings": {"env": {"ANTHROPIC_API_KEY": "sk"}}}
    )
    assert m0_handle(daemon, handler, "POST", "/api/apps/claude/providers") is True
    assert handler.last[0] == 400

    handler = FakeHandler()
    assert m0_handle(daemon, handler, "GET", "/api/apps/nope/providers") is True
    assert handler.last[0] == 404
