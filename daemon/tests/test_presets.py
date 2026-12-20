from __future__ import annotations

import json
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from dearsoft_skillsd.app_providers import AppProviderStore, UPSTREAM_FORMATS  # noqa: E402
from dearsoft_skillsd.app_registry import APP_IDS  # noqa: E402
from dearsoft_skillsd.m0_routes import handle as m0_handle  # noqa: E402
from dearsoft_skillsd.presets import (  # noqa: E402
    PRESET_GROUPS,
    all_presets,
    attach_preset_snapshot,
    build_card_payload,
    find_preset,
    get_preset,
    presets_for_app,
    query_presets,
)
from dearsoft_skillsd.store import Store  # noqa: E402


class MemoryVault:
    def __init__(self):
        self.values = {}

    def set_secret(self, ref, value):
        self.values[ref] = value

    def get_secret(self, ref):
        return self.values.get(ref)

    def delete_secret(self, ref):
        self.values.pop(ref, None)


def test_catalog_is_complete_and_valid():
    total = all_presets()
    assert len(total) >= 90
    app_ids = set(APP_IDS)
    seen_ids = set()
    for app_id in APP_IDS:
        entries = presets_for_app(app_id)
        assert len(entries) >= 80
        assert len({entry.id for entry in entries}) == len(entries)
        for entry in entries:
            assert entry.id.startswith(f"{app_id}:")
            assert entry.app_id == app_id
            assert entry.id not in seen_ids
            seen_ids.add(entry.id)
            assert entry.name
            assert entry.group in {group for group, _label in PRESET_GROUPS}
            assert entry.category == entry.group
            assert entry.domain == "" or "." in entry.domain
            if entry.base_url:
                assert entry.base_url.startswith("http://") or entry.base_url.startswith("https://")
            if entry.upstream_format is not None:
                assert entry.upstream_format in UPSTREAM_FORMATS
            if entry.requires_login:
                assert entry.kind == "official"
            if entry.kind == "api_key" and entry.base_url:
                assert entry.upstream_format is not None
    assert len(presets_for_app("claude")) >= 90


DEFAULT_PRESET_GROUPS = [group for group, _label in PRESET_GROUPS]


def test_family_merge_sort_and_routing_requirement():
    response = query_presets("claude")
    zhipu_rows = [row for row in response["rows"] if row["family"] == "zhipu"]
    assert len(zhipu_rows) == 1
    row = zhipu_rows[0]
    assert row["key"] == "family:zhipu"
    assert row["version_count"] == 4
    assert [v["plan"] for v in row["versions"]] == ["payg", "payg", "coding", "coding"]
    assert [v["region"] for v in row["versions"]] == ["cn", "global", "cn", "global"]
    assert [v["key"] for v in row["versions"]] == [
        "zhipu-payg-cn",
        "zhipu-payg-global",
        "zhipu-coding-cn",
        "zhipu-coding-global",
    ]
    assert row["versions"][0]["version_label"] == "Pay-as-you-go · China"
    assert row["versions"][3]["version_label"] == "Coding plan · Global"
    assert row["needs_routing"] is False
    assert row["versions"][0]["base_url"] == "https://open.bigmodel.cn/api/anthropic"
    assert row["versions"][0]["upstream_format"] == "anthropic_messages"

    codex_row = [
        row for row in query_presets("codex")["rows"] if row["family"] == "zhipu"
    ][0]
    assert codex_row["needs_routing"] is True
    assert codex_row["versions"][0]["upstream_format"] == "openai_chat"
    assert codex_row["versions"][0]["base_url"] == "https://open.bigmodel.cn/api/paas/v4"

    gemini_row = [
        row for row in query_presets("gemini")["rows"] if row["family"] == "zhipu"
    ][0]
    assert gemini_row["needs_routing"] is True

    openai_codex = get_preset("codex", "openai")
    assert openai_codex.upstream_format == "openai_responses"
    assert openai_codex.needs_routing is False
    openai_claude = get_preset("claude", "openai")
    assert openai_claude.upstream_format == "openai_chat"
    assert openai_claude.needs_routing is True
    gemini_native = get_preset("gemini", "google")
    assert gemini_native.upstream_format == "gemini_native"
    assert gemini_native.needs_routing is False


def test_search_by_name_alias_domain_and_category():
    moon = query_presets("claude", query="月之暗面")
    assert moon["rows"]
    assert any(row["family"] == "kimi" for row in moon["rows"])
    kimi_row = [row for row in moon["rows"] if row["family"] == "kimi"][0]
    assert kimi_row["version_count"] == 2

    zhipu = query_presets("claude", query="智谱")
    assert any(row["family"] == "zhipu" for row in zhipu["rows"])
    zhipu_domain = query_presets("claude", query="z.ai")
    assert any(row["family"] == "zhipu" for row in zhipu_domain["rows"])
    api_domain = query_presets("claude", query="api.moonshot.cn")
    assert any(row["family"] == "kimi" for row in api_domain["rows"])
    kimi_global = query_presets("claude", query="kimi global")
    assert any(row["family"] == "kimi" for row in kimi_global["rows"])
    open_router = query_presets("claude", query="open router")
    assert any("openrouter" in row["versions"][0]["key"] for row in open_router["rows"])

    unmatched = query_presets("claude", query="definitely-not-a-provider")
    assert unmatched["rows"] == []
    assert unmatched["row_count"] == 0
    assert next(c for c in unmatched["categories"] if c["id"] == "all")["count"] == 0

    full = query_presets("claude")
    assert [c["id"] for c in full["categories"]] == ["all"] + DEFAULT_PRESET_GROUPS
    assert next(c for c in full["categories"] if c["id"] == "all")["count"] == full["row_count"]
    assert sum(c["count"] for c in full["categories"][1:]) == full["row_count"]

    login = query_presets("claude", category="login")
    assert login["rows"]
    assert all(row["group"] == "login" for row in login["rows"])
    assert any(row["preset"]["kind"] == "official" for row in login["rows"])
    cloud = query_presets("claude", category="cloud")
    assert cloud["rows"]
    assert all(row["group"] == "cloud" for row in cloud["rows"])
    assert "Azure OpenAI" in {row["name"] for row in cloud["rows"]}
    plugin = query_presets("opencode", category="plugin")
    assert len(plugin["rows"]) == 2
    assert all(row["group"] == "plugin" for row in plugin["rows"])

    with pytest.raises(ValueError):
        query_presets("claude", category="bogus")
    with pytest.raises(KeyError):
        query_presets("nope")


def test_get_preset_and_official_login():
    by_key = get_preset("claude", "zhipu-payg-cn")
    by_id = get_preset("claude", "claude:zhipu-payg-cn")
    assert by_key.id == by_id.id == "claude:zhipu-payg-cn"
    assert find_preset("claude:zhipu-payg-cn").key == "zhipu-payg-cn"
    assert find_preset("claude:zhipu-payg-cn").name == "Zhipu GLM"

    official = get_preset("claude", "official")
    assert official.kind == "official"
    assert official.requires_login is True
    assert official.base_url is None
    assert official.needs_routing is False
    assert get_preset("codex", "official").needs_routing is True

    with pytest.raises(KeyError):
        get_preset("claude", "missing")
    with pytest.raises(KeyError):
        get_preset("nope", "official")
    with pytest.raises(KeyError):
        find_preset("missing")


def test_build_card_payload_snapshot_and_overrides():
    payload = build_card_payload(
        "claude",
        "zhipu-payg-cn",
        api_key="sk-preset-secret",
        overrides={"name": "Work GLM", "notes": "team plan"},
    )
    assert payload["name"] == "Work GLM"
    assert payload["notes"] == "team plan"
    assert payload["preset_id"] == "claude:zhipu-payg-cn"
    assert payload["base_url"] == "https://open.bigmodel.cn/api/anthropic"
    assert payload["upstream_format"] == "anthropic_messages"
    assert payload["default_model"] == "glm-4.6"
    snapshot = payload["preset_snapshot"]
    assert snapshot["snapshot_version"]
    assert snapshot["id"] == "claude:zhipu-payg-cn"
    assert snapshot["base_url"] == "https://open.bigmodel.cn/api/anthropic"
    assert snapshot["plan"] == "payg"
    assert snapshot["region"] == "cn"
    assert "sk-preset-secret" not in json.dumps(snapshot)
    assert payload["settings"]["quick_toggles"] == {
        "disable_auto_mode_server_checks": True
    }
    assert payload["settings"]["models"]

    official_payload = build_card_payload("claude", "official")
    assert official_payload["kind"] == "official"
    assert "base_url" not in official_payload
    assert "quick_toggles" not in official_payload["settings"]

    with pytest.raises(ValueError):
        build_card_payload("claude", "openrouter", overrides={"bogus": 1})
    with pytest.raises(ValueError):
        build_card_payload("claude", "openrouter", overrides="nope")


def test_card_store_snapshot_auto_attach(tmp_path):
    store = Store(tmp_path / "db.sqlite")
    vault = MemoryVault()
    cards = AppProviderStore(store, vault=vault)

    payload = build_card_payload(
        "claude", "zhipu-payg-cn", api_key="sk-card", overrides={"name": "GLM Card"}
    )
    card = cards.create_card("claude", payload)
    assert card["preset_id"] == "claude:zhipu-payg-cn"
    assert card["preset_snapshot"]["snapshot_version"]
    assert card["preset_snapshot"]["region"] == "cn"
    assert card["settings"]["base_url"] == "https://open.bigmodel.cn/api/anthropic"
    assert card["settings"]["quick_toggles"] == {"disable_auto_mode_server_checks": True}
    assert "sk-card" not in json.dumps(card)
    assert vault.get_secret(f"app-provider/{card['id']}") == "sk-card"

    attached = attach_preset_snapshot(
        "claude", {"name": "Auto", "preset_id": "claude:openrouter"}
    )
    assert attached["preset_snapshot"]["id"] == "claude:openrouter"
    assert attach_preset_snapshot("claude", {"name": "No preset"}) == {
        "name": "No preset"
    }
    auto = cards.create_card("claude", attached)
    assert auto["preset_snapshot"]["name"] == "OpenRouter"
    with pytest.raises(KeyError):
        attach_preset_snapshot("claude", {"name": "Bad", "preset_id": "nope"})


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
    def __init__(self, store, vault, tmp_path):
        self.store = store
        self.vault = vault
        self.home = tmp_path / "home"
        self.platform = "linux"
        self.env = {}
        self.backup_root = tmp_path / "backups"


def test_preset_routes_and_from_preset(tmp_path):
    store = Store(tmp_path / "db.sqlite")
    vault = MemoryVault()
    daemon = FakeDaemon(store, vault, tmp_path)

    handler = FakeHandler(authed=False)
    assert m0_handle(daemon, handler, "GET", "/api/presets?app=claude") is True
    assert handler.last[0] == 401

    handler = FakeHandler()
    assert m0_handle(daemon, handler, "GET", "/api/presets?app=claude&query=zhipu") is True
    assert handler.last[0] == 200
    assert any(row["family"] == "zhipu" for row in handler.last[1]["rows"])

    handler = FakeHandler()
    assert m0_handle(daemon, handler, "GET", "/api/presets?app=claude&category=login") is True
    assert handler.last[0] == 200
    assert all(row["group"] == "login" for row in handler.last[1]["rows"])

    handler = FakeHandler()
    assert m0_handle(daemon, handler, "GET", "/api/presets") is True
    assert handler.last[0] == 400
    assert handler.last[1]["error"] == "app_required"

    handler = FakeHandler()
    assert m0_handle(daemon, handler, "GET", "/api/presets?app=nope") is True
    assert handler.last[0] == 404

    handler = FakeHandler()
    assert m0_handle(daemon, handler, "GET", "/api/presets?app=claude&category=bogus") is True
    assert handler.last[0] == 400
    assert handler.last[1]["error"] == "invalid_category"

    handler = FakeHandler()
    assert m0_handle(daemon, handler, "GET", "/api/presets/claude:zhipu-payg-cn") is True
    assert handler.last[0] == 200
    assert handler.last[1]["preset"]["id"] == "claude:zhipu-payg-cn"

    handler = FakeHandler()
    assert m0_handle(daemon, handler, "GET", "/api/presets/nope") is True
    assert handler.last[0] == 404
    assert handler.last[1]["error"] == "preset_not_found"

    handler = FakeHandler(
        {
            "preset_id": "zhipu-payg-cn",
            "api_key": "sk-route-preset",
            "name": "Route GLM",
        }
    )
    assert m0_handle(
        daemon, handler, "POST", "/api/apps/claude/providers/from-preset"
    ) is True
    assert handler.last[0] == 200
    card = handler.last[1]["card"]
    assert card["name"] == "Route GLM"
    assert card["preset_id"] == "claude:zhipu-payg-cn"
    assert card["preset_snapshot"]["snapshot_version"]
    assert card["settings"]["quick_toggles"] == {"disable_auto_mode_server_checks": True}
    assert vault.get_secret(f"app-provider/{card['id']}") == "sk-route-preset"
    assert "sk-route-preset" not in json.dumps(handler.last[1])

    handler = FakeHandler(
        {
            "preset_id": "openrouter",
            "overrides": {"name": "OR override", "notes": "note"},
        }
    )
    assert m0_handle(
        daemon, handler, "POST", "/api/apps/claude/providers/from-preset"
    ) is True
    assert handler.last[0] == 200
    assert handler.last[1]["card"]["name"] == "OR override"

    handler = FakeHandler({"name": "Auto snapshot", "preset_id": "claude:openrouter"})
    assert m0_handle(daemon, handler, "POST", "/api/apps/claude/providers") is True
    assert handler.last[0] == 200
    assert handler.last[1]["card"]["preset_snapshot"]["id"] == "claude:openrouter"

    handler = FakeHandler({"name": "Bad snapshot", "preset_id": "nope"})
    assert m0_handle(daemon, handler, "POST", "/api/apps/claude/providers") is True
    assert handler.last[0] == 400
    assert handler.last[1]["error"] == "preset_not_found"

    handler = FakeHandler({"preset_id": "nope"})
    assert m0_handle(
        daemon, handler, "POST", "/api/apps/claude/providers/from-preset"
    ) is True
    assert handler.last[0] == 404
    assert handler.last[1]["error"] == "preset_not_found"

    handler = FakeHandler({"preset_id": "openrouter"})
    assert m0_handle(
        daemon, handler, "POST", "/api/apps/nope/providers/from-preset"
    ) is True
    assert handler.last[0] == 404
    assert handler.last[1]["error"] == "app_not_found"

    handler = FakeHandler({})
    assert m0_handle(
        daemon, handler, "POST", "/api/apps/claude/providers/from-preset"
    ) is True
    assert handler.last[0] == 400
