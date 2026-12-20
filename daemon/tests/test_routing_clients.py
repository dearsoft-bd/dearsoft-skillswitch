from __future__ import annotations

import json
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from dearsoft_skillsd.app_providers import AppProviderStore  # noqa: E402
from dearsoft_skillsd.app_switching import AppSwitchService  # noqa: E402
from dearsoft_skillsd.config_engine import IntentJournal  # noqa: E402
from dearsoft_skillsd.routing_clients import (  # noqa: E402
    ROUTING_APPS,
    RoutingClientService,
    build_routing_target,
    validate_loopback_address,
)
from dearsoft_skillsd.store import Store  # noqa: E402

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


def make_env(tmp_path):
    store = Store(tmp_path / "db.sqlite")
    vault = MemoryVault()
    cards = AppProviderStore(store, vault=vault)
    home = tmp_path / "home"
    (home / ".claude").mkdir(parents=True)
    (home / ".codex").mkdir(parents=True)
    (home / ".gemini").mkdir(parents=True)
    settings = home / ".claude" / "settings.json"
    settings.write_text(ORIGINAL_SETTINGS, encoding="utf-8")
    switcher = AppSwitchService(
        store,
        vault=vault,
        cards=cards,
        backup_root=tmp_path / "backups",
        journal=IntentJournal(tmp_path / "journal"),
        home=home,
        platform="linux",
        env={},
    )
    clients = RoutingClientService(
        store, cards, vault, switcher=switcher
    )
    return store, vault, cards, home, settings, clients


def test_validate_address_and_build_routing_targets():
    assert validate_loopback_address("http://127.0.0.1:8790/") == "http://127.0.0.1:8790"
    assert validate_loopback_address("http://localhost:8790") == "http://localhost:8790"
    with pytest.raises(ValueError):
        validate_loopback_address("https://127.0.0.1:8790")
    with pytest.raises(ValueError):
        validate_loopback_address("http://10.0.0.5:8790")
    with pytest.raises(ValueError):
        validate_loopback_address("http://127.0.0.1:8790/path")
    with pytest.raises(ValueError):
        validate_loopback_address("http://user:pass@127.0.0.1:8790")
    with pytest.raises(ValueError):
        validate_loopback_address("http://127.0.0.1:80")

    expected = {
        "claude": ("/claude", "anthropic_messages", "claude-sonnet-4-5"),
        "claude-desktop": (
            "/claude-desktop",
            "anthropic_messages",
            "claude-sonnet-4-5",
        ),
        "codex": ("/codex/v1", "openai_responses", "gpt-5"),
        "gemini": ("/gemini", "gemini_native", "gemini-2.5-pro"),
        "grokbuild": ("/grokbuild/v1", "openai_responses", "grok-4"),
        "agy": ("/agy", "gemini_native", "gemini-2.5-pro"),
    }
    assert set(ROUTING_APPS) == set(expected)
    for app_id, (mount, fmt, model) in expected.items():
        target = build_routing_target(
            app_id, "http://127.0.0.1:8790", "sk-ds-key"
        )
        assert target.app_id == app_id
        assert target.base_url == "http://127.0.0.1:8790" + mount
        assert target.api_key == "sk-ds-key"
        assert target.default_model == model
        assert target.settings["upstream_format"] == fmt
        if app_id == "claude-desktop":
            assert target.settings["claude_desktop_models"] == [model]

    custom = build_routing_target(
        "codex", "http://127.0.0.1:8790", "sk-ds-key", model="my-model"
    )
    assert custom.default_model == "my-model"
    with pytest.raises(ValueError):
        build_routing_target("opencode", "http://127.0.0.1:8790", "sk-ds-key")
    with pytest.raises(ValueError):
        build_routing_target("claude", "http://127.0.0.1:8790", "")


def test_apply_claude_routing_and_switch_all_direct(tmp_path):
    store, vault, cards, home, settings, clients = make_env(tmp_path)
    card = cards.create_card(
        "claude",
        {
            "name": "Acme",
            "base_url": "https://api.acme.test",
            "api_key": "sk-real",
            "default_model": "claude-sonnet-4-5",
        },
    )
    cards.set_active_card("claude", card["id"], "direct")
    routing_key = "sk-ds-route-key-123456"

    preview = clients.apply(
        "claude",
        "http://127.0.0.1:8790",
        routing_key,
        dry_run=True,
    )
    assert preview["ok"] is True
    assert preview["dry_run"] is True
    assert settings.read_text(encoding="utf-8") == ORIGINAL_SETTINGS
    assert clients.routed_apps() == {}
    assert clients.intents("claude") == []

    applied = clients.apply(
        "claude", "http://127.0.0.1:8790", routing_key
    )
    assert applied["ok"] is True
    assert applied["routing"] == {
        "address": "http://127.0.0.1:8790",
        "base_url": "http://127.0.0.1:8790/claude",
        "model": "claude-sonnet-4-5",
    }
    assert routing_key not in json.dumps(applied)
    data = json.loads(settings.read_text(encoding="utf-8"))
    assert data["permissions"] == {"keep": True}
    assert data["env"]["ANTHROPIC_BASE_URL"] == "http://127.0.0.1:8790/claude"
    assert data["env"]["ANTHROPIC_API_KEY"] == routing_key
    assert data["env"]["ANTHROPIC_MODEL"] == "claude-sonnet-4-5"

    routed = clients.routed_apps()
    assert "claude" in routed
    assert routed["claude"]["base_url"] == "http://127.0.0.1:8790/claude"
    assert routing_key not in json.dumps(routed)
    intents = clients.intents("claude")
    assert len(intents) == 1
    assert intents[0]["state"] == "done"
    assert intents[0]["kind"] == "routing_client_apply"
    assert routing_key not in json.dumps(intents[0])
    rows = store._conn.execute(
        "SELECT value FROM daemon_settings WHERE key!='gateway.routing_clients'"
    ).fetchall()
    assert all(routing_key not in row["value"] for row in rows)

    restored = clients.switch_all_direct()
    assert restored["ok"] is True
    assert restored["results"]["claude"]["ok"] is True
    assert restored["results"]["claude"]["mode"] == "direct"
    assert restored["results"]["claude"]["card_id"] == card["id"]
    assert restored["remaining"] == []
    assert clients.routed_apps() == {}
    direct = json.loads(settings.read_text(encoding="utf-8"))
    assert direct["permissions"] == {"keep": True}
    assert direct["env"]["ANTHROPIC_BASE_URL"] == "https://api.acme.test"
    assert direct["env"]["ANTHROPIC_API_KEY"] == "sk-real"
    assert cards.get_state("claude")["mode"] == "direct"
    assert cards.get_state("claude")["active_card_id"] == card["id"]


def test_apply_codex_gemini_and_claude_desktop_routing_targets(tmp_path):
    store, vault, cards, home, settings, clients = make_env(tmp_path)
    codex_card = cards.create_card(
        "codex",
        {
            "name": "Codex Direct",
            "base_url": "https://codex.example",
            "api_key": "sk-codex",
            "default_model": "gpt-5",
            "upstream_format": "openai_responses",
        },
    )
    cards.set_active_card("codex", codex_card["id"], "direct")
    route_key = "sk-ds-codex-key"

    codex_result = clients.apply("codex", "http://127.0.0.1:8790", route_key)
    assert codex_result["ok"] is True
    codex_config = (home / ".codex" / "config.toml").read_text(encoding="utf-8")
    assert 'model_provider = "custom"' in codex_config
    assert 'base_url = "http://127.0.0.1:8790/codex/v1"' in codex_config
    assert 'wire_api = "responses"' in codex_config
    assert route_key in codex_config
    assert 'model = "gpt-5"' in codex_config

    gemini_result = clients.apply("gemini", "http://127.0.0.1:8790", "sk-ds-gem-key")
    assert gemini_result["ok"] is True
    env_text = (home / ".gemini" / ".env").read_text(encoding="utf-8")
    assert "GOOGLE_GEMINI_BASE_URL=http://127.0.0.1:8790/gemini" in env_text
    assert "GEMINI_API_KEY=sk-ds-gem-key" in env_text
    assert "GEMINI_MODEL=gemini-2.5-pro" in env_text
    gemini_settings = json.loads(
        (home / ".gemini" / "settings.json").read_text(encoding="utf-8")
    )
    assert gemini_settings["security"]["auth"]["selectedType"] == "gemini-api-key"
    assert gemini_settings["model"]["name"] == "gemini-2.5-pro"

    desktop_result = clients.apply(
        "claude-desktop", "http://127.0.0.1:8790", "sk-ds-desktop-key"
    )
    assert desktop_result["ok"] is True
    profiles = list((home / ".config" / "Claude-3p" / "configLibrary").glob("*.json"))
    profile_files = [path for path in profiles if path.name != "_meta.json"]
    assert profile_files
    profile = json.loads(profile_files[0].read_text(encoding="utf-8"))
    assert profile["inferenceProvider"] == "gateway"
    assert profile["inferenceGatewayBaseUrl"] == "http://127.0.0.1:8790/claude-desktop"
    assert profile["inferenceGatewayApiKey"] == "sk-ds-desktop-key"
    assert profile["inferenceModels"][0] == "claude-sonnet-4-5"

    routed = clients.routed_apps()
    assert set(routed) == {"codex", "gemini", "claude-desktop"}
    assert route_key not in json.dumps(routed)

    # Restoring all direct writes the active codex card back and leaves
    # apps without active cards on official mode.
    restored = clients.switch_all_direct()
    assert restored["ok"] is True
    assert restored["results"]["codex"]["mode"] == "direct"
    assert restored["results"]["codex"]["ok"] is True
    restored_codex = (home / ".codex" / "config.toml").read_text(encoding="utf-8")
    assert 'base_url = "https://codex.example"' in restored_codex
    assert "sk-ds-codex-key" not in restored_codex
    assert "sk-codex" in restored_codex
    assert restored["remaining"] == []
