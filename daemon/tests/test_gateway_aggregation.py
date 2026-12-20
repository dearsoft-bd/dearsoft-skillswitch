from __future__ import annotations

import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from dearsoft_skillsd.app_providers import AppProviderStore  # noqa: E402
from dearsoft_skillsd.app_switching import AppSwitchService  # noqa: E402
from dearsoft_skillsd.config_engine import IntentJournal  # noqa: E402
from dearsoft_skillsd.gateway.aggregation import AggregationService  # noqa: E402
from dearsoft_skillsd.gateway.pipeline import RoutingConfigStore  # noqa: E402
from dearsoft_skillsd.routing_clients import RoutingClientService  # noqa: E402
from dearsoft_skillsd.store import Store  # noqa: E402
from dearsoft_skillsd.writers.claude_desktop import is_safe_model_id  # noqa: E402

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


def make_switcher_env(tmp_path):
    store = Store(tmp_path / "db.sqlite")
    vault = MemoryVault()
    cards = AppProviderStore(store, vault=vault)
    home = tmp_path / "home"
    (home / ".claude").mkdir(parents=True)
    (home / ".codex").mkdir(parents=True)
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
    clients = RoutingClientService(store, cards, vault, switcher=switcher)
    routes = RoutingConfigStore(store, cards=cards)
    return store, vault, cards, routes, home, settings, clients


def test_aggregation_roster_publications_and_aliases(tmp_path):
    store, vault, cards, routes, home, settings, clients = make_switcher_env(tmp_path)
    c1 = cards.create_card(
        "claude",
        {
            "name": "Anthropic A",
            "base_url": "https://a.example",
            "api_key": "sk-a",
            "default_model": "claude-a",
            "upstream_format": "anthropic_messages",
            "settings": {"models": ["claude-a", "shared"], "context_window": 200000},
        },
    )["id"]
    c2 = cards.create_card(
        "claude",
        {
            "name": "OpenAI B",
            "base_url": "https://b.example",
            "api_key": "sk-b",
            "default_model": "gpt-b",
            "upstream_format": "openai_chat",
            "settings": {"models": ["gpt-b"]},
        },
    )["id"]
    routes.update_state(
        "claude",
        {"mode": "aggregation", "active_card_id": c1, "direct_card_id": c1},
    )
    routes.update_settings(
        "claude", {"aggregation_roster": [c1, c2], "default_card_id": c1}
    )
    aggregation = AggregationService(cards, routes=routes)
    entries = aggregation.list_models("claude")
    assert [entry["id"] for entry in entries] == [
        f"dearsoft/{c1}/claude-a",
        f"dearsoft/{c1}/shared",
        f"dearsoft/{c2}/gpt-b",
    ]
    assert entries[0]["is_default"] is True
    assert entries[1]["is_default"] is False
    assert entries[0]["display_name"] == "Anthropic A · claude-a"
    assert entries[2]["owned_by"] == c2
    payload = aggregation.payload("claude")
    assert payload["object"] == "list"
    assert len(payload["data"]) == 3

    default_id = aggregation.default_model_id("claude")
    assert default_id == f"dearsoft/{c1}/claude-a"
    env = aggregation.claude_env("claude")
    assert env["ANTHROPIC_MODEL"] == default_id
    assert env["ANTHROPIC_DEFAULT_SONNET_MODEL"] == f"dearsoft/{c1}/claude-a"
    assert env["ANTHROPIC_DEFAULT_OPUS_MODEL"] == f"dearsoft/{c1}/shared"
    assert env["ANTHROPIC_DEFAULT_HAIKU_MODEL"] == f"dearsoft/{c2}/gpt-b"
    assert all(value.startswith("dearsoft/") for value in env.values())

    mappings = aggregation.codex_model_mappings("claude")
    assert [m["requested_model"] for m in mappings] == [
        entry["id"] for entry in entries
    ]
    assert mappings[0]["extras"]["context_window"] == 200000
    assert mappings[0]["supports_1m"] is False

    publication = aggregation.claude_desktop_publication("claude")
    assert publication["models"][0] == "claude-sonnet-4-5"
    assert len(publication["models"]) == 3
    assert all(is_safe_model_id(alias) for alias in publication["models"])
    assert publication["mapping"]["claude-sonnet-4-5"] == f"dearsoft/{c1}/claude-a"
    assert (
        publication["mapping"]["claude-opus-4-1"] == f"dearsoft/{c1}/shared"
    )

    restart = AggregationService.codex_restart_payload()
    assert restart["ok"] is True
    assert restart["action"] == "restart_codex"
    assert "model_catalog_json" in restart["restart_notice"]


def test_routing_client_apply_uses_aggregation_publication(tmp_path):
    store, vault, cards, routes, home, settings, clients = make_switcher_env(tmp_path)
    claude_card = cards.create_card(
        "claude",
        {
            "name": "Claude A",
            "base_url": "https://claude.example",
            "api_key": "sk-claude",
            "default_model": "claude-a",
            "upstream_format": "anthropic_messages",
            "settings": {"models": ["claude-a", "claude-b"]},
        },
    )["id"]
    codex_card = cards.create_card(
        "codex",
        {
            "name": "Codex A",
            "base_url": "https://codex.example",
            "api_key": "sk-codex",
            "default_model": "gpt-5a",
            "upstream_format": "openai_responses",
            "settings": {"models": ["gpt-5a", "gpt-5b"]},
        },
    )["id"]
    desktop_card = cards.create_card(
        "claude-desktop",
        {
            "name": "Desktop A",
            "base_url": "https://desktop.example",
            "api_key": "sk-desktop",
            "default_model": "claude-sonnet-4-5",
            "upstream_format": "anthropic_messages",
            "settings": {"models": ["claude-sonnet-4-5", "claude-opus-4-1"]},
        },
    )["id"]
    for app_id, card_id in (
        ("claude", claude_card),
        ("codex", codex_card),
        ("claude-desktop", desktop_card),
    ):
        routes.update_state(
            app_id,
            {
                "mode": "aggregation",
                "active_card_id": card_id,
                "direct_card_id": card_id,
            },
        )
        routes.update_settings(
            app_id,
            {
                "aggregation_roster": [card_id],
                "default_card_id": card_id,
            },
        )

    route_key = "sk-ds-aggregation-key"
    claude_result = clients.apply("claude", "http://127.0.0.1:8790", route_key)
    assert claude_result["ok"] is True
    assert "restart_notice" in claude_result
    claude_env = json.loads(settings.read_text(encoding="utf-8"))["env"]
    assert claude_env["ANTHROPIC_MODEL"] == f"dearsoft/{claude_card}/claude-a"
    assert (
        claude_env["ANTHROPIC_DEFAULT_SONNET_MODEL"]
        == f"dearsoft/{claude_card}/claude-a"
    )
    assert (
        claude_env["ANTHROPIC_DEFAULT_OPUS_MODEL"]
        == f"dearsoft/{claude_card}/claude-b"
    )

    codex_result = clients.apply("codex", "http://127.0.0.1:8790", route_key)
    assert codex_result["ok"] is True
    assert "restart_notice" in codex_result
    codex_dir = home / ".codex"
    codex_config = (codex_dir / "config.toml").read_text(encoding="utf-8")
    expected_codex_default = f"dearsoft/{codex_card}/gpt-5a"
    assert f'model = "{expected_codex_default}"' in codex_config
    assert "model_catalog_json" in codex_config
    catalog_path = codex_dir / "dearsoft-model-catalog.json"
    assert catalog_path.exists()
    catalog = json.loads(catalog_path.read_text(encoding="utf-8"))
    slugs = [entry["slug"] for entry in catalog["models"]]
    assert expected_codex_default in slugs
    assert f"dearsoft/{codex_card}/gpt-5b" in slugs

    preview = clients.apply(
        "claude-desktop", "http://127.0.0.1:8790", route_key, dry_run=True
    )
    assert preview["ok"] is True
    assert routes.get_settings("claude-desktop")["model_mapping"] == {}

    desktop_result = clients.apply(
        "claude-desktop", "http://127.0.0.1:8790", route_key
    )
    assert desktop_result["ok"] is True
    assert "restart_notice" in desktop_result
    profile_dir = home / ".config" / "Claude-3p" / "configLibrary"
    profile_files = [
        path for path in profile_dir.glob("*.json") if path.name != "_meta.json"
    ]
    assert profile_files
    profile = json.loads(profile_files[0].read_text(encoding="utf-8"))
    assert profile["inferenceModels"][0] == "claude-sonnet-4-5"
    assert all(is_safe_model_id(name) for name in profile["inferenceModels"])
    saved_mapping = routes.get_settings("claude-desktop")["model_mapping"]
    assert (
        saved_mapping["claude-sonnet-4-5"]
        == f"dearsoft/{desktop_card}/claude-sonnet-4-5"
    )
    assert (
        saved_mapping["claude-opus-4-1"]
        == f"dearsoft/{desktop_card}/claude-opus-4-1"
    )
    routed = clients.routed_apps()
    assert set(routed) == {"claude", "codex", "claude-desktop"}
    assert route_key not in json.dumps(routed)
