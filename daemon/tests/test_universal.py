from __future__ import annotations

import json
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from dearsoft_skillsd.app_providers import AppProviderStore  # noqa: E402
from dearsoft_skillsd.m0_routes import handle as m0_handle  # noqa: E402
from dearsoft_skillsd.store import Store  # noqa: E402
from dearsoft_skillsd.universal import (  # noqa: E402
    DEFAULT_MODELS,
    UNIVERSAL_APPS,
    UNIVERSAL_PRESETS,
    UniversalProviderStore,
    secret_ref,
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


def setup(tmp_path):
    store = Store(tmp_path / "db.sqlite")
    vault = MemoryVault()
    cards = AppProviderStore(store, vault=vault)
    uni = UniversalProviderStore(store, vault=vault, cards=cards)
    return store, vault, cards, uni


def create_sample(uni, **overrides):
    data = {
        "name": "Gateway",
        "provider_type": "newapi",
        "base_url": "https://gw.example",
        "api_key": "sk-uni-secret",
        "apps": {"claude": True, "codex": True, "gemini": True},
        "models": {
            "claude": {
                "model": "claude-main",
                "sonnetModel": "claude-s",
                "opusModel": "claude-o",
                "haikuModel": "claude-h",
            },
            "codex": {"model": "gpt-x", "reasoningEffort": "high"},
            "gemini": {"model": "gemini-x"},
        },
        "website_url": "https://gw.example",
        "icon": "newapi",
        "icon_color": "#00A67E",
        "notes": "shared gateway",
    }
    data.update(overrides)
    return uni.create_provider(data)


# ------------------------------------------------------------------- CRUD


def test_universal_crud_validation_and_vault_only_secret(tmp_path):
    store, vault, cards, uni = setup(tmp_path)
    provider = create_sample(uni)
    uid = provider["id"]
    assert uid.startswith("uni-")
    assert provider["name"] == "Gateway"
    assert provider["provider_type"] == "newapi"
    assert provider["apps"] == {"claude": True, "codex": True, "gemini": True}
    assert provider["base_url"] == "https://gw.example"
    assert provider["has_credential"] is True
    assert provider["models"]["claude"]["model"] == "claude-main"
    assert provider["models"]["codex"]["reasoningEffort"] == "high"
    assert "api_key" not in provider
    assert "credential_ref" not in provider
    assert "sk-uni-secret" not in json.dumps(provider)
    row = store._conn.execute(
        "SELECT * FROM universal_providers WHERE id=?", (uid,)
    ).fetchone()
    assert row is not None
    row_text = " ".join(
        str(row[col]) for col in ("id", "name", "provider_type", "apps_json", "base_url", "models_json", "website_url", "icon", "notes")
    )
    assert "sk-uni-secret" not in row_text
    assert vault.get_secret(secret_ref(uid)) == "sk-uni-secret"
    assert row["credential_ref"] == secret_ref(uid)

    assert [item["id"] for item in uni.list_providers()] == [uid]
    assert uni.get_provider(uid)["name"] == "Gateway"
    assert uni.get_provider("uni-missing") is None

    minimal = uni.create_provider({"name": "Minimal", "base_url": "https://min.example"})
    assert minimal["apps"] == {"claude": True, "codex": True, "gemini": True}
    assert minimal["provider_type"] == "custom_gateway"
    assert minimal["models"]["claude"]["model"] == DEFAULT_MODELS["claude"]["model"]
    assert minimal["models"]["codex"]["model"] == DEFAULT_MODELS["codex"]["model"]
    assert minimal["models"]["gemini"]["model"] == DEFAULT_MODELS["gemini"]["model"]
    assert minimal["has_credential"] is False
    assert minimal["icon"] is None

    invalid_bodies = [
        {"name": "No URL"},
        {"base_url": "https://x.example"},
        {"name": "   ", "base_url": "https://x.example"},
        {"name": "BadURL", "base_url": "ftp://x.example"},
        {"name": "BadField", "base_url": "https://x.example", "bogus": 1},
        {"name": "BadApps", "base_url": "https://x.example", "apps": {"other": True}},
        {"name": "BadAppBool", "base_url": "https://x.example", "apps": {"claude": "yes"}},
        {
            "name": "NoApps",
            "base_url": "https://x.example",
            "apps": {"claude": False, "codex": False, "gemini": False},
        },
        {
            "name": "BadModelsApp",
            "base_url": "https://x.example",
            "models": {"other": {"model": "x"}},
        },
        {
            "name": "BadModelField",
            "base_url": "https://x.example",
            "models": {"claude": {"bogus": "x"}},
        },
        {
            "name": "BadModelValue",
            "base_url": "https://x.example",
            "models": {"claude": {"model": 5}},
        },
        {
            "name": "LongModel",
            "base_url": "https://x.example",
            "models": {"claude": {"model": "x" * 201}},
        },
        {
            "name": "BadColor",
            "base_url": "https://x.example",
            "icon_color": "red",
        },
        {
            "name": "BadWebsite",
            "base_url": "https://x.example",
            "website_url": "not a url",
        },
        {
            "name": "BadKey",
            "base_url": "https://x.example",
            "api_key": 123,
        },
        {"name": "DupId", "base_url": "https://x.example", "id": uid},
        {"name": "BadId", "base_url": "https://x.example", "id": "bad id!"},
    ]
    for body in invalid_bodies:
        with pytest.raises(ValueError):
            uni.create_provider(body)

    no_vault = UniversalProviderStore(store, vault=None, cards=cards)
    with pytest.raises(ValueError):
        no_vault.create_provider(
            {"name": "NoVault", "base_url": "https://nv.example", "api_key": "sk"}
        )

    # Update: partial model merge, apps, secret preservation / rotation / clear.
    updated = uni.update_provider(
        uid,
        {
            "name": "Renamed",
            "apps": {"codex": False},
            "models": {
                "claude": {"model": "claude-new"},
                "codex": {"reasoningEffort": "low"},
            },
        },
    )
    assert updated["name"] == "Renamed"
    assert updated["apps"] == {"claude": True, "codex": False, "gemini": True}
    assert updated["models"]["claude"]["model"] == "claude-new"
    assert updated["models"]["claude"]["sonnetModel"] == "claude-s"
    assert updated["models"]["codex"]["model"] == "gpt-x"
    assert updated["models"]["codex"]["reasoningEffort"] == "low"
    assert vault.get_secret(secret_ref(uid)) == "sk-uni-secret"
    assert updated["has_credential"] is True

    rotated = uni.update_provider(uid, {"api_key": "sk-rotated"})
    assert rotated["has_credential"] is True
    assert vault.get_secret(secret_ref(uid)) == "sk-rotated"
    cleared = uni.update_provider(uid, {"api_key": None})
    assert cleared["has_credential"] is False
    assert vault.get_secret(secret_ref(uid)) is None
    assert "sk-rotated" not in json.dumps(cleared)

    with pytest.raises(KeyError):
        uni.update_provider("uni-missing", {"name": "X"})
    with pytest.raises(ValueError):
        uni.update_provider(uid, {"bogus": 1})

    # Duplicate copies config and secret into a new vault ref.
    uni.update_provider(uid, {"api_key": "sk-dup"})
    duplicate = uni.duplicate_provider(uid)
    assert duplicate["id"] != uid
    assert duplicate["name"] == "Copy of Renamed"
    assert duplicate["apps"] == {"claude": True, "codex": False, "gemini": True}
    assert duplicate["has_credential"] is True
    assert vault.get_secret(secret_ref(duplicate["id"])) == "sk-dup"
    assert vault.get_secret(secret_ref(uid)) == "sk-dup"
    renamed_copy = uni.duplicate_provider(uid, new_name="Dup 2")
    assert renamed_copy["name"] == "Dup 2"
    with pytest.raises(KeyError):
        uni.duplicate_provider("uni-missing")


# ------------------------------------------------------------------- sync


def test_universal_sync_lifecycle_and_cascade(tmp_path):
    store, vault, cards, uni = setup(tmp_path)
    unrelated = cards.create_card(
        "claude", {"name": "Unrelated", "base_url": "https://unrelated.example"}
    )
    provider = create_sample(uni)
    uid = provider["id"]

    first = uni.sync(uid)
    assert first["ok"] is True
    assert first["universal_id"] == uid
    assert first["apps"] == ["claude", "codex", "gemini"]
    assert first["synced"] == ["claude", "codex", "gemini"]
    assert len(first["created"]) == 3
    assert first["updated"] == []
    assert first["removed"] == []

    claude_cards = [c for c in cards.list_cards("claude") if c["id"] != unrelated["id"]]
    assert len(claude_cards) == 1
    claude_card = claude_cards[0]
    assert claude_card["name"] == "Gateway"
    assert claude_card["category"] == "universal"
    assert claude_card["upstream_format"] == "anthropic_messages"
    assert claude_card["homepage"] == "https://gw.example"
    assert claude_card["icon"] == "newapi"
    assert claude_card["settings"]["universal_id"] == uid
    assert claude_card["settings"]["universal_provider_type"] == "newapi"
    assert claude_card["settings"]["base_url"] == "https://gw.example"
    assert claude_card["settings"]["default_model"] == "claude-main"
    assert claude_card["settings"]["model_mapping"] == {
        "sonnet": "claude-s",
        "opus": "claude-o",
        "haiku": "claude-h",
    }
    assert claude_card["has_credential"] is True
    assert vault.get_secret(f"app-provider/{claude_card['id']}") == "sk-uni-secret"

    codex_cards = cards.list_cards("codex")
    assert len(codex_cards) == 1
    codex_card = codex_cards[0]
    assert codex_card["upstream_format"] == "openai_responses"
    assert codex_card["settings"]["base_url"] == "https://gw.example"
    assert codex_card["settings"]["default_model"] == "gpt-x"
    assert codex_card["settings"]["reasoning_effort"] == "high"
    assert codex_card["settings"]["universal_id"] == uid
    assert vault.get_secret(f"app-provider/{codex_card['id']}") == "sk-uni-secret"

    gemini_cards = cards.list_cards("gemini")
    assert len(gemini_cards) == 1
    gemini_card = gemini_cards[0]
    assert gemini_card["upstream_format"] == "gemini_native"
    assert gemini_card["settings"]["base_url"] == "https://gw.example"
    assert gemini_card["settings"]["default_model"] == "gemini-x"
    assert gemini_card["settings"]["universal_id"] == uid
    assert vault.get_secret(f"app-provider/{gemini_card['id']}") == "sk-uni-secret"

    # Sync is idempotent: cards updated in place, never duplicated.
    second = uni.sync(uid)
    assert second["created"] == []
    assert sorted(second["updated"]) == sorted(
        [claude_card["id"], codex_card["id"], gemini_card["id"]]
    )
    assert len([c for c in cards.list_cards("claude") if c["id"] != unrelated["id"]]) == 1

    # Update provider: uncheck gemini, change models and name.
    uni.update_provider(
        uid,
        {
            "name": "Gateway 2",
            "apps": {"gemini": False},
            "models": {
                "claude": {"model": "claude-main2", "sonnetModel": "claude-s2"},
                "codex": {"reasoningEffort": "low"},
            },
        },
    )
    third = uni.sync(uid)
    assert third["created"] == []
    assert sorted(third["removed"]) == [gemini_card["id"]]
    assert set(third["updated"]) == {claude_card["id"], codex_card["id"]}
    assert third["synced"] == ["claude", "codex"]
    assert third["apps"] == ["claude", "codex"]
    assert cards.list_cards("gemini") == []
    assert vault.get_secret(f"app-provider/{gemini_card['id']}") is None

    updated_claude = cards.get_card(claude_card["id"])
    assert updated_claude["name"] == "Gateway 2"
    assert updated_claude["settings"]["default_model"] == "claude-main2"
    assert updated_claude["settings"]["model_mapping"] == {
        "sonnet": "claude-s2",
        "opus": "claude-o",
        "haiku": "claude-h",
    }
    updated_codex = cards.get_card(codex_card["id"])
    assert updated_codex["name"] == "Gateway 2"
    assert updated_codex["settings"]["reasoning_effort"] == "low"
    assert updated_codex["settings"]["default_model"] == "gpt-x"

    # Re-enable gemini creates a fresh linked card.
    uni.update_provider(uid, {"apps": {"gemini": True}})
    fourth = uni.sync(uid)
    assert fourth["synced"] == ["claude", "codex", "gemini"]
    assert len(fourth["created"]) == 1
    assert fourth["removed"] == []
    new_gemini = cards.list_cards("gemini")
    assert len(new_gemini) == 1 and new_gemini[0]["id"] != gemini_card["id"]

    # Clearing the universal key removes credentials from linked cards on sync.
    uni.update_provider(uid, {"api_key": None})
    fifth = uni.sync(uid)
    assert fifth["created"] == []
    refreshed_claude = cards.get_card(claude_card["id"])
    assert refreshed_claude["has_credential"] is False
    assert vault.get_secret(f"app-provider/{claude_card['id']}") is None
    assert vault.get_secret(secret_ref(uid)) is None

    # Delete cascades to all linked cards, clears active state and secrets,
    # but leaves unrelated cards alone.
    uni.update_provider(uid, {"api_key": "sk-final"})
    uni.sync(uid)
    cards.set_active_card("claude", claude_card["id"], "direct")
    linked_ids = {
        claude_card["id"],
        codex_card["id"],
        new_gemini[0]["id"],
    }
    deleted = uni.delete_provider(uid)
    assert deleted["ok"] is True
    assert deleted["id"] == uid
    assert set(deleted["removed_cards"]) == linked_ids
    assert uni.get_provider(uid) is None
    assert cards.get_card(claude_card["id"]) is None
    assert cards.get_card(codex_card["id"]) is None
    assert cards.get_card(new_gemini[0]["id"]) is None
    assert cards.get_card(unrelated["id"]) is not None
    assert cards.get_state("claude")["active_card_id"] is None
    assert vault.get_secret(secret_ref(uid)) is None
    assert vault.get_secret(f"app-provider/{claude_card['id']}") is None
    with pytest.raises(KeyError):
        uni.delete_provider(uid)


def test_universal_sync_without_key_and_non_universal_apps_untouched(tmp_path):
    store, vault, cards, uni = setup(tmp_path)
    other = cards.create_card(
        "opencode", {"name": "Keep", "base_url": "https://keep.example"}
    )
    provider = uni.create_provider(
        {
            "name": "Local Gateway",
            "base_url": "https://local-gw.example",
            "apps": {"claude": True, "codex": False, "gemini": False},
        }
    )
    result = uni.sync(provider["id"])
    assert result["synced"] == ["claude"]
    assert len(result["created"]) == 1
    card = cards.get_card(result["created"][0])
    assert card["has_credential"] is False
    assert cards.get_card(other["id"]) is not None
    assert cards.list_cards("codex") == []
    assert cards.list_cards("gemini") == []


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


def test_universal_routes(tmp_path):
    store, vault, cards, direct = setup(tmp_path)
    daemon = FakeDaemon(store, vault, cards, tmp_path)
    sample = {
        "name": "Route Gateway",
        "provider_type": "newapi",
        "base_url": "https://route-gw.example",
        "api_key": "sk-route-uni",
        "website_url": "https://route-gw.example",
        "icon": "newapi",
    }

    handler = FakeHandler(authed=False)
    assert m0_handle(daemon, handler, "GET", "/api/universal-providers") is True
    assert handler.last[0] == 401

    handler = FakeHandler()
    assert m0_handle(daemon, handler, "GET", "/api/universal-providers") is True
    assert handler.last[0] == 200
    assert handler.last[1]["universal_providers"] == []
    assert [p["name"] for p in handler.last[1]["presets"]] == ["NewAPI", "Custom Gateway"]
    assert handler.last[1]["presets"] == UNIVERSAL_PRESETS

    handler = FakeHandler(dict(sample))
    assert m0_handle(daemon, handler, "POST", "/api/universal-providers") is True
    assert handler.last[0] == 200
    provider = handler.last[1]["universal_provider"]
    uid = provider["id"]
    assert handler.last[1]["sync"]["created"] and len(handler.last[1]["sync"]["created"]) == 3
    assert "sk-route-uni" not in json.dumps(handler.last[1])
    assert vault.get_secret(secret_ref(uid)) == "sk-route-uni"

    handler = FakeHandler()
    assert m0_handle(daemon, handler, "GET", "/api/universal-providers") is True
    assert len(handler.last[1]["universal_providers"]) == 1
    assert handler.last[1]["universal_providers"][0]["id"] == uid

    handler = FakeHandler()
    assert m0_handle(daemon, handler, "GET", f"/api/universal-providers/{uid}") is True
    assert handler.last[0] == 200
    assert handler.last[1]["universal_provider"]["name"] == "Route Gateway"
    handler = FakeHandler()
    assert m0_handle(daemon, handler, "GET", "/api/universal-providers/uni-missing") is True
    assert handler.last[0] == 404
    assert handler.last[1]["error"] == "universal_not_found"

    handler = FakeHandler()
    assert (
        m0_handle(daemon, handler, "POST", f"/api/universal-providers/{uid}/sync")
        is True
    )
    assert handler.last[0] == 200
    assert len(handler.last[1]["updated"]) == 3
    assert handler.last[1]["created"] == []

    handler = FakeHandler({"name": "Route Copy"})
    assert (
        m0_handle(
            daemon, handler, "POST", f"/api/universal-providers/{uid}/duplicate"
        )
        is True
    )
    assert handler.last[0] == 200
    copy = handler.last[1]["universal_provider"]
    assert copy["id"] != uid
    assert copy["name"] == "Route Copy"
    assert handler.last[1]["sync"] is None
    assert vault.get_secret(secret_ref(copy["id"])) == "sk-route-uni"

    handler = FakeHandler({"name": "Renamed Route", "sync": True})
    assert (
        m0_handle(daemon, handler, "PUT", f"/api/universal-providers/{uid}")
        is True
    )
    assert handler.last[0] == 200
    assert handler.last[1]["universal_provider"]["name"] == "Renamed Route"
    assert len(handler.last[1]["sync"]["updated"]) == 3
    assert handler.last[1]["universal_provider"]["apps"] == {
        "claude": True,
        "codex": True,
        "gemini": True,
    }

    handler = FakeHandler({"name": "No Sync"})
    assert (
        m0_handle(daemon, handler, "PUT", f"/api/universal-providers/{uid}")
        is True
    )
    assert handler.last[0] == 200
    assert handler.last[1]["sync"] is None

    handler = FakeHandler({"sync": "yes"})
    assert (
        m0_handle(daemon, handler, "PUT", f"/api/universal-providers/{uid}")
        is True
    )
    assert handler.last[0] == 400

    handler = FakeHandler({"name": "X"})
    assert (
        m0_handle(daemon, handler, "PUT", "/api/universal-providers/uni-missing")
        is True
    )
    assert handler.last[0] == 404

    handler = FakeHandler({"name": "Bad", "base_url": "ftp://bad"})
    assert m0_handle(daemon, handler, "POST", "/api/universal-providers") is True
    assert handler.last[0] == 400

    handler = FakeHandler({"name": "Save Only", "base_url": "https://save.example", "sync": False})
    assert m0_handle(daemon, handler, "POST", "/api/universal-providers") is True
    assert handler.last[0] == 200
    assert handler.last[1]["sync"] is None
    save_only = handler.last[1]["universal_provider"]
    assert cards.list_cards("claude") != []  # still only the three from Route Gateway

    handler = FakeHandler()
    assert (
        m0_handle(daemon, handler, "POST", "/api/universal-providers/uni-missing/sync")
        is True
    )
    assert handler.last[0] == 404
    handler = FakeHandler()
    assert (
        m0_handle(
            daemon, handler, "POST", "/api/universal-providers/uni-missing/duplicate"
        )
        is True
    )
    assert handler.last[0] == 404

    handler = FakeHandler()
    assert (
        m0_handle(daemon, handler, "DELETE", f"/api/universal-providers/{uid}")
        is True
    )
    assert handler.last[0] == 200
    assert len(handler.last[1]["removed_cards"]) == 3
    assert cards.list_cards("claude") == []
    assert cards.list_cards("codex") == []
    assert cards.list_cards("gemini") == []

    handler = FakeHandler()
    assert (
        m0_handle(daemon, handler, "DELETE", f"/api/universal-providers/{uid}")
        is True
    )
    assert handler.last[0] == 404

    # The save-only provider remains, and deleting it cascades nothing extra.
    assert direct.get_provider(save_only["id"]) is not None
    handler = FakeHandler()
    assert (
        m0_handle(
            daemon, handler, "DELETE", f"/api/universal-providers/{save_only['id']}"
        )
        is True
    )
    assert handler.last[0] == 200
    assert handler.last[1]["removed_cards"] == []
