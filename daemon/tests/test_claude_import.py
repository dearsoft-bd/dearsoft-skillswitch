from __future__ import annotations

import json
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from dearsoft_skillsd.app_providers import AppProviderStore  # noqa: E402
from dearsoft_skillsd.claude_import import (  # noqa: E402
    ClaudeImportService,
    split_1m_suffix,
)
from dearsoft_skillsd.m0_routes import handle as m0_handle  # noqa: E402
from dearsoft_skillsd.store import Store  # noqa: E402
from dearsoft_skillsd.writers import (  # noqa: E402
    ClaudeDesktopWriter,
    NeedsRoutingError,
)
from dearsoft_skillsd.writers.claude_desktop import PROFILE_ID  # noqa: E402


class MemoryVault:
    def __init__(self):
        self.values = {}

    def set_secret(self, ref, value):
        self.values[ref] = value

    def get_secret(self, ref):
        return self.values.get(ref)

    def delete_secret(self, ref):
        self.values.pop(ref, None)


def setup(tmp_path):
    store = Store(tmp_path / "db.sqlite")
    vault = MemoryVault()
    cards = AppProviderStore(store, vault=vault)
    return store, vault, cards


def desktop_writer(tmp_path):
    return ClaudeDesktopWriter(tmp_path / "Claude-3p", backup_root=tmp_path / "backups")


def build_sources(cards):
    direct = cards.create_card(
        "claude",
        {
            "name": "Direct Claude",
            "base_url": "https://direct.example",
            "api_key": "sk-direct",
            "default_model": "claude-sonnet-4-5",
            "notes": "direct source",
            "icon": "anthropic",
            "preset_id": "claude:anthropic",
        },
    )
    legacy = cards.create_card(
        "claude",
        {
            "name": "Legacy 1M",
            "base_url": "https://legacy.example",
            "api_key": "sk-legacy",
            "default_model": "claude-opus-4-1[1M]",
        },
    )
    mapped = cards.create_card(
        "claude",
        {
            "name": "Mapped Roles",
            "base_url": "https://mapped.example",
            "api_key": "sk-mapped",
            "default_model": "main-model",
            "env": {
                "ANTHROPIC_DEFAULT_SONNET_MODEL": "kimi-k2",
                "ANTHROPIC_DEFAULT_OPUS_MODEL": "deepseek-v4-pro",
                "ANTHROPIC_DEFAULT_HAIKU_MODEL": "glm-4.6[1M]",
                "KEEP_ME": "1",
            },
        },
    )
    main_only = cards.create_card(
        "claude",
        {
            "name": "Main Only",
            "base_url": "https://main.example",
            "api_key": "sk-main",
            "default_model": "gpt-5",
        },
    )
    openai_fmt = cards.create_card(
        "claude",
        {
            "name": "OpenAI Format",
            "base_url": "https://openai-format.example/v1",
            "api_key": "sk-oafmt",
            "default_model": "claude-sonnet-4-5",
            "upstream_format": "openai_chat",
        },
    )
    official = cards.create_card(
        "claude", {"name": "Claude Official", "kind": "official"}
    )
    no_base = cards.create_card("claude", {"name": "No Base"})
    no_model = cards.create_card(
        "claude",
        {"name": "No Model", "base_url": "https://nomodel.example", "api_key": "sk-nm"},
    )
    return {
        "direct": direct,
        "legacy": legacy,
        "mapped": mapped,
        "main_only": main_only,
        "openai_fmt": openai_fmt,
        "official": official,
        "no_base": no_base,
        "no_model": no_model,
    }


def by_name(cards, name):
    matches = [card for card in cards.list_cards("claude-desktop") if card["name"] == name]
    assert len(matches) == 1, name
    return matches[0]


def test_split_1m_suffix():
    assert split_1m_suffix("claude-opus-4-1[1M]") == ("claude-opus-4-1", True)
    assert split_1m_suffix("claude-opus-4-1 [1m]") == ("claude-opus-4-1", True)
    assert split_1m_suffix("claude-opus-4-1") == ("claude-opus-4-1", False)
    assert split_1m_suffix(None) == ("", False)


def test_import_preview_and_apply_modes(tmp_path):
    store, vault, cards = setup(tmp_path)
    sources = build_sources(cards)
    service = ClaudeImportService(cards)

    preview = service.preview()
    assert preview["source_app"] == "claude"
    assert preview["target_app"] == "claude-desktop"
    assert preview["create_count"] == 5
    assert preview["skip_count"] == 3
    assert preview["official"]["action"] == "create"
    assert cards.list_cards("claude-desktop") == []
    for secret in ("sk-direct", "sk-legacy", "sk-mapped", "sk-main", "sk-oafmt"):
        assert secret not in json.dumps(preview)
    items = {item["name"]: item for item in preview["items"]}
    assert items["Claude Official"]["action"] == "skip"
    assert items["Claude Official"]["reason"] == "official_source"
    assert items["No Base"]["action"] == "skip"
    assert items["No Base"]["reason"] == "no_base_url"
    assert items["No Model"]["action"] == "skip"
    assert items["No Model"]["reason"] == "no_model"

    assert items["Direct Claude"]["action"] == "create"
    assert items["Direct Claude"]["mode"] == "direct"
    assert items["Direct Claude"]["models"] == ["claude-sonnet-4-5"]
    assert items["Direct Claude"]["mappings"] == []
    assert items["Direct Claude"]["has_credential"] is True
    assert items["Direct Claude"]["base_url"] == "https://direct.example"

    assert items["Legacy 1M"]["mode"] == "direct"
    assert items["Legacy 1M"]["models"] == [
        {"name": "claude-opus-4-1", "supports1m": True}
    ]

    assert items["Mapped Roles"]["mode"] == "model_mapping"
    assert items["Mapped Roles"]["models"] == []
    mappings = {row["role"]: row for row in items["Mapped Roles"]["mappings"]}
    assert list(mappings) == ["sonnet", "opus", "haiku"]
    assert mappings["sonnet"]["requested_model"] == "kimi-k2"
    assert mappings["opus"]["requested_model"] == "deepseek-v4-pro"
    assert mappings["haiku"]["requested_model"] == "glm-4.6"
    assert mappings["haiku"]["supports_1m"] is True
    assert mappings["sonnet"]["supports_1m"] is False
    assert mappings["sonnet"]["display_name"] == "kimi-k2"

    assert items["Main Only"]["mode"] == "model_mapping"
    assert [row["role"] for row in items["Main Only"]["mappings"]] == ["sonnet"]
    assert items["Main Only"]["mappings"][0]["requested_model"] == "gpt-5"

    assert items["OpenAI Format"]["mode"] == "model_mapping"
    assert items["OpenAI Format"]["upstream_format"] == "openai_chat"
    assert items["OpenAI Format"]["mappings"][0]["role"] == "sonnet"
    assert items["OpenAI Format"]["mappings"][0]["requested_model"] == "claude-sonnet-4-5"

    applied = service.apply()
    assert applied["ok"] is True
    assert len(applied["created"]) == 5
    assert len(applied["skipped"]) == 3
    assert applied["official"]["action"] == "create"
    assert applied["official"]["card_id"]
    assert len(cards.list_cards("claude-desktop")) == 6
    # Source providers and their secrets are untouched.
    assert vault.get_secret(f"app-provider/{sources['direct']['id']}") == "sk-direct"
    assert cards.get_card(sources["direct"]["id"])["name"] == "Direct Claude"

    direct_card = by_name(cards, "Direct Claude")
    assert direct_card["upstream_format"] == "anthropic_messages"
    assert direct_card["settings"]["base_url"] == "https://direct.example"
    assert direct_card["settings"]["claude_desktop_models"] == ["claude-sonnet-4-5"]
    assert "claude_desktop_mode" not in direct_card["settings"]
    assert "model_mapping" not in direct_card["settings"]
    assert direct_card["settings"]["imported_from_claude_card_id"] == sources["direct"]["id"]
    assert direct_card["has_credential"] is True
    assert direct_card["preset_id"] == "claude:anthropic"
    assert direct_card["notes"] == "direct source"
    assert direct_card["icon"] == "anthropic"
    assert vault.get_secret(f"app-provider/{direct_card['id']}") == "sk-direct"
    plan = desktop_writer(tmp_path).plan(cards.resolve_target(direct_card["id"]))
    assert len(plan.files) == 4
    profile_plan = [f for f in plan.files if f.label == f"{PROFILE_ID}.json"][0]
    assert "https://direct.example" in profile_plan.new_text
    assert "sk-direct" in profile_plan.new_text
    assert '"claude-sonnet-4-5"' in profile_plan.new_text

    legacy_card = by_name(cards, "Legacy 1M")
    assert legacy_card["settings"]["default_model"] == "claude-opus-4-1"
    assert legacy_card["settings"]["claude_desktop_models"] == [
        {"name": "claude-opus-4-1", "supports1m": True}
    ]
    legacy_plan = desktop_writer(tmp_path).plan(cards.resolve_target(legacy_card["id"]))
    legacy_profile = [f for f in legacy_plan.files if f.label == f"{PROFILE_ID}.json"][0]
    assert "supports1m" in legacy_profile.new_text

    mapped_card = by_name(cards, "Mapped Roles")
    assert mapped_card["upstream_format"] == "anthropic_messages"
    assert mapped_card["settings"]["claude_desktop_mode"] == "proxy"
    assert mapped_card["settings"]["model_mapping"] == {
        "sonnet": "kimi-k2",
        "opus": "deepseek-v4-pro",
        "haiku": "glm-4.6",
    }
    assert mapped_card["settings"]["imported_from_claude_card_id"] == sources["mapped"]["id"]
    assert "ANTHROPIC_DEFAULT_SONNET_MODEL" not in mapped_card["settings"].get("env", {})
    assert mapped_card["settings"]["env"] == {"KEEP_ME": "1"}
    rows = {row["role"]: row for row in mapped_card["model_mappings"]}
    assert list(rows) == ["sonnet", "opus", "haiku"]
    assert rows["sonnet"]["requested_model"] == "kimi-k2"
    assert rows["opus"]["requested_model"] == "deepseek-v4-pro"
    assert rows["haiku"]["requested_model"] == "glm-4.6"
    assert rows["haiku"]["supports_1m"] is True
    assert vault.get_secret(f"app-provider/{mapped_card['id']}") == "sk-mapped"
    with pytest.raises(NeedsRoutingError):
        desktop_writer(tmp_path).plan(cards.resolve_target(mapped_card["id"]))

    main_card = by_name(cards, "Main Only")
    assert main_card["settings"]["claude_desktop_mode"] == "proxy"
    assert main_card["settings"]["model_mapping"] == {"sonnet": "gpt-5"}
    assert [row["role"] for row in main_card["model_mappings"]] == ["sonnet"]
    assert main_card["settings"]["default_model"] == "gpt-5"
    with pytest.raises(NeedsRoutingError):
        desktop_writer(tmp_path).plan(cards.resolve_target(main_card["id"]))

    openai_card = by_name(cards, "OpenAI Format")
    assert openai_card["upstream_format"] == "openai_chat"
    assert openai_card["settings"]["claude_desktop_mode"] == "proxy"
    assert openai_card["settings"]["model_mapping"] == {"sonnet": "claude-sonnet-4-5"}
    with pytest.raises(NeedsRoutingError):
        desktop_writer(tmp_path).plan(cards.resolve_target(openai_card["id"]))

    official_cards = [
        card for card in cards.list_cards("claude-desktop") if card["kind"] == "official"
    ]
    assert len(official_cards) == 1
    assert official_cards[0]["preset_id"] == "claude-desktop:official"
    assert official_cards[0]["name"] == "Claude Desktop Official"

    # Idempotent second pass: nothing overwritten or duplicated.
    cards.update_card(direct_card["id"], {"notes": "edited by user"})
    second_preview = service.preview()
    assert second_preview["create_count"] == 0
    assert second_preview["official"]["action"] == "skip"
    second_preview_items = {item["name"]: item for item in second_preview["items"]}
    for name in ("Direct Claude", "Legacy 1M", "Mapped Roles", "Main Only", "OpenAI Format"):
        assert second_preview_items[name]["action"] == "skip"
        assert second_preview_items[name]["reason"] == "already_exists"
    second_apply = service.apply()
    assert second_apply["created"] == []
    assert second_apply["official"]["action"] == "skip"
    assert len(cards.list_cards("claude-desktop")) == 6
    assert by_name(cards, "Direct Claude")["notes"] == "edited by user"


def test_import_skips_existing_provider_id_and_copies_canonical_secret(tmp_path):
    store, vault, cards = setup(tmp_path)
    store.upsert_provider(
        {
            "id": "p-shared",
            "display_name": "Shared",
            "protocol": "anthropic-compatible",
            "tier": "standard",
            "base_url": "https://shared.example",
            "models": [],
            "keyring_ref": "provider/p-shared",
        }
    )
    vault.set_secret("provider/p-shared", "shared-secret")
    source_existing = cards.create_card(
        "claude",
        {
            "name": "Shared Existing",
            "provider_id": "p-shared",
            "default_model": "claude-sonnet-4-5",
        },
    )
    cards.create_card(
        "claude-desktop",
        {"name": "Desktop Existing", "provider_id": "p-shared", "base_url": "https://x.example"},
    )
    store.upsert_provider(
        {
            "id": "p-copy",
            "display_name": "Copy",
            "protocol": "anthropic-compatible",
            "tier": "standard",
            "base_url": "https://copy.example",
            "models": [],
            "keyring_ref": "provider/p-copy",
        }
    )
    vault.set_secret("provider/p-copy", "copy-secret")
    source_copy = cards.create_card(
        "claude",
        {
            "name": "Shared Copy",
            "provider_id": "p-copy",
            "default_model": "claude-sonnet-4-5",
        },
    )
    service = ClaudeImportService(cards)
    preview = service.preview()
    items = {item["name"]: item for item in preview["items"]}
    assert items["Shared Existing"]["action"] == "skip"
    assert items["Shared Existing"]["reason"] == "already_exists"
    assert items["Shared Copy"]["action"] == "create"
    assert items["Shared Copy"]["has_credential"] is True
    assert preview["create_count"] == 1

    applied = service.apply()
    assert len(applied["created"]) == 1
    copied = by_name(cards, "Shared Copy")
    assert copied["provider_id"] == "p-copy"
    assert vault.get_secret(f"app-provider/{copied['id']}") == "copy-secret"
    assert by_name(cards, "Desktop Existing")["name"] == "Desktop Existing"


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
    def __init__(self, store, vault, cards, tmp_path):
        self.store = store
        self.vault = vault
        self._app_providers = cards
        self.home = tmp_path / "home"
        self.platform = "linux"
        self.env = {}
        self.backup_root = tmp_path / "backups"


def test_import_routes_preview_and_apply(tmp_path):
    store, vault, cards = setup(tmp_path)
    daemon = FakeDaemon(store, vault, cards, tmp_path)
    cards.create_card(
        "claude",
        {
            "name": "Route Direct",
            "base_url": "https://route-direct.example",
            "api_key": "sk-route-direct",
            "default_model": "claude-sonnet-4-5",
        },
    )
    handler = FakeHandler(authed=False)
    assert (
        m0_handle(daemon, handler, "GET", "/api/apps/claude-desktop/import-from-claude")
        is True
    )
    assert handler.last[0] == 401

    handler = FakeHandler()
    assert (
        m0_handle(daemon, handler, "GET", "/api/apps/claude-desktop/import-from-claude")
        is True
    )
    assert handler.last[0] == 200
    assert handler.last[1]["create_count"] == 1
    assert handler.last[1]["official"]["action"] == "create"
    assert "sk-route-direct" not in json.dumps(handler.last[1])
    assert cards.list_cards("claude-desktop") == []

    handler = FakeHandler()
    assert (
        m0_handle(daemon, handler, "POST", "/api/apps/claude-desktop/import-from-claude")
        is True
    )
    assert handler.last[0] == 200
    assert handler.last[1]["ok"] is True
    assert len(handler.last[1]["created"]) == 1
    assert handler.last[1]["official"]["action"] == "create"
    assert len(cards.list_cards("claude-desktop")) == 2
    assert "sk-route-direct" not in json.dumps(handler.last[1])

    handler = FakeHandler()
    assert (
        m0_handle(daemon, handler, "POST", "/api/apps/claude-desktop/import-from-claude")
        is True
    )
    assert handler.last[0] == 200
    assert handler.last[1]["created"] == []
    assert handler.last[1]["official"]["action"] == "skip"
    assert len(cards.list_cards("claude-desktop")) == 2
