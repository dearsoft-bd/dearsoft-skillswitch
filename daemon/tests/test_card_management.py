from __future__ import annotations

import json
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from dearsoft_skillsd.app_providers import AppProviderStore  # noqa: E402
from dearsoft_skillsd.m0_routes import handle as m0_handle  # noqa: E402
from dearsoft_skillsd.provider_speedtest import (  # noqa: E402
    EndpointSpeedTester,
    latency_band,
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


def setup(tmp_path):
    store = Store(tmp_path / "db.sqlite")
    vault = MemoryVault()
    cards = AppProviderStore(store, vault=vault)
    return store, vault, cards


# ---------------------------------------------------------------- duplicate


def test_duplicate_card_copies_metadata_endpoints_mappings_and_secret(tmp_path):
    store, vault, cards = setup(tmp_path)
    store.upsert_provider(
        {
            "id": "p1",
            "display_name": "Canonical",
            "protocol": "anthropic-compatible",
            "tier": "standard",
            "base_url": "https://canon.example",
            "models": [],
            "keyring_ref": "provider/p1",
        }
    )
    vault.set_secret("provider/p1", "canon-secret")
    original = cards.create_card(
        "claude",
        {
            "name": "Acme",
            "provider_id": "p1",
            "notes": "team",
            "homepage": "https://acme.test",
            "icon": "acme",
            "category": "vendor",
            "preset_id": "claude:openrouter",
            "preset_snapshot": {"id": "claude:openrouter", "name": "OpenRouter"},
            "settings": {"quick_toggles": {"enable_tool_search": True}},
            "endpoints": [
                {"url": "https://ep1.example", "is_default": True},
                {"url": "https://ep2.example"},
            ],
            "model_mappings": [
                {"role": "haiku", "display_name": "Haiku", "requested_model": "h"}
            ],
        },
    )
    duplicate = cards.duplicate_card(original["id"])
    assert duplicate["id"] != original["id"]
    assert duplicate["id"].startswith("claude-")
    assert duplicate["name"] == "Copy of Acme"
    assert duplicate["provider_id"] is None
    assert duplicate["notes"] == "team"
    assert duplicate["homepage"] == "https://acme.test"
    assert duplicate["icon"] == "acme"
    assert duplicate["category"] == "vendor"
    assert duplicate["preset_id"] == "claude:openrouter"
    assert duplicate["preset_snapshot"] == {"id": "claude:openrouter", "name": "OpenRouter"}
    assert duplicate["settings"]["quick_toggles"] == {"enable_tool_search": True}
    assert duplicate["has_credential"] is True
    raw_row = store._conn.execute(
        "SELECT settings_json FROM app_providers WHERE id=?", (duplicate["id"],)
    ).fetchone()
    assert "app-provider/" in raw_row["settings_json"]
    assert "canon-secret" not in raw_row["settings_json"]
    assert vault.get_secret(f"app-provider/{duplicate['id']}") == "canon-secret"
    assert vault.get_secret("provider/p1") == "canon-secret"
    assert "canon-secret" not in json.dumps(duplicate)
    assert [e["url"] for e in duplicate["endpoints"]] == [
        "https://ep1.example",
        "https://ep2.example",
    ]
    assert duplicate["endpoints"][0]["is_default"] is True
    assert duplicate["model_mappings"][0]["requested_model"] == "h"
    assert all(
        new["id"] != old["id"]
        for new, old in zip(duplicate["endpoints"], original["endpoints"])
    )
    assert duplicate["sort_order"] > original["sort_order"]

    renamed = cards.duplicate_card(original["id"], new_name="Renamed Copy")
    assert renamed["name"] == "Renamed Copy"
    assert cards.delete_card(duplicate["id"]) is True
    assert cards.get_card(original["id"]) is not None
    assert cards.delete_card(renamed["id"]) is True

    standalone = cards.create_card(
        "claude",
        {"name": "Standalone", "base_url": "https://s.example", "api_key": "standalone-key"},
    )
    copied = cards.duplicate_card(standalone["id"])
    assert vault.get_secret(f"app-provider/{copied['id']}") == "standalone-key"
    assert vault.get_secret(f"app-provider/{standalone['id']}") == "standalone-key"

    with pytest.raises(KeyError):
        cards.duplicate_card("missing-card")
    with pytest.raises(ValueError):
        cards.duplicate_card(original["id"], new_name=123)


def test_duplicate_without_vault_or_missing_secret_does_not_leak_or_fail(tmp_path):
    store = Store(tmp_path / "db.sqlite")
    cards = AppProviderStore(store, vault=None)
    card = cards.create_card("claude", {"name": "NoVault", "base_url": "https://x.example"})
    duplicate = cards.duplicate_card(card["id"])
    assert duplicate["has_credential"] is False
    assert duplicate["name"] == "Copy of NoVault"


# ---------------------------------------------------------------- search/filter


def test_list_cards_search_category_enabled_filters(tmp_path):
    store, vault, cards = setup(tmp_path)
    alpha = cards.create_card(
        "claude",
        {
            "name": "Acme Work",
            "notes": "team alpha",
            "homepage": "https://acme.test",
            "category": "vendor",
            "base_url": "https://api.acme.test",
        },
    )
    beta = cards.create_card(
        "claude",
        {
            "name": "Beta",
            "notes": "personal",
            "category": "thirdparty",
            "base_url": "https://beta.example",
        },
    )
    gamma = cards.create_card(
        "claude",
        {
            "name": "Acme Off",
            "category": "vendor",
            "enabled": False,
            "base_url": "https://off.example",
        },
    )
    assert {c["id"] for c in cards.list_cards("claude", query="acme")} == {
        alpha["id"],
        gamma["id"],
    }
    assert [c["id"] for c in cards.list_cards("claude", query="team alpha")] == [alpha["id"]]
    assert [c["id"] for c in cards.list_cards("claude", query="https://acme.test")] == [
        alpha["id"]
    ]
    assert [c["id"] for c in cards.list_cards("claude", query="api.acme.test")] == [
        alpha["id"]
    ]
    assert [c["id"] for c in cards.list_cards("claude", enabled=False)] == [gamma["id"]]
    assert [c["id"] for c in cards.list_cards("claude", category="thirdparty")] == [
        beta["id"]
    ]
    assert [c["id"] for c in cards.list_cards("claude", query="acme", enabled=True)] == [
        alpha["id"]
    ]
    assert {c["id"] for c in cards.list_cards("claude", query="acme", category="vendor")} == {
        alpha["id"],
        gamma["id"],
    }
    with pytest.raises(ValueError):
        cards.list_cards("claude", enabled="yes")


# ---------------------------------------------------------------- reorder


def test_reorder_cards_full_partial_and_validation(tmp_path):
    store, vault, cards = setup(tmp_path)
    created = []
    for index, name in enumerate(("A", "B", "C", "D")):
        created.append(
            cards.create_card(
                "claude", {"name": name, "base_url": f"https://{name.lower()}.example", "sort_order": 10 + index * 10}
            )
        )
    a, b, c, d = [item["id"] for item in created]
    assert [card["name"] for card in cards.list_cards("claude")] == ["A", "B", "C", "D"]

    full = cards.reorder_cards("claude", [d, b, a, c])
    assert [card["id"] for card in full] == [d, b, a, c]
    assert [card["sort_order"] for card in full] == [0, 1, 2, 3]

    partial = cards.reorder_cards("claude", [c])
    assert [card["id"] for card in partial] == [c, d, b, a]

    empty = cards.reorder_cards("claude", [])
    assert [card["id"] for card in empty] == [c, d, b, a]

    with pytest.raises(ValueError):
        cards.reorder_cards("claude", ["missing"])
    with pytest.raises(ValueError):
        cards.reorder_cards("claude", [a, a])
    with pytest.raises(ValueError):
        cards.reorder_cards("claude", "not-a-list")
    wrong = cards.create_card("codex", {"name": "Codex", "base_url": "https://codex.example"})
    with pytest.raises(ValueError):
        cards.reorder_cards("claude", [wrong["id"]])
    with pytest.raises(KeyError):
        cards.reorder_cards("nope", [a])


# ---------------------------------------------------------------- speedtest


def test_latency_bands_boundaries():
    assert latency_band(None) == "error"
    assert latency_band(0) == "green"
    assert latency_band(299) == "green"
    assert latency_band(300) == "yellow"
    assert latency_band(499) == "yellow"
    assert latency_band(500) == "orange"
    assert latency_band(799) == "orange"
    assert latency_band(800) == "red"
    assert latency_band(5000) == "red"


def test_endpoint_speedtest_bands_persistence_and_overrides(tmp_path):
    store, vault, cards = setup(tmp_path)
    card = cards.create_card(
        "claude",
        {
            "name": "Speed",
            "base_url": "https://base.example",
            "endpoints": [
                {"url": "https://ep1.example", "is_default": True},
                {"url": "https://ep2.example"},
                {"url": "https://ep3.example"},
                {"url": "https://ep4.example"},
                {"url": "https://ep5.example"},
            ],
        },
    )
    ticks = iter([0.0, 0.05, 1.0, 1.4, 2.0, 2.6, 3.0, 3.9, 4.0, 4.01])
    statuses = {
        "https://ep1.example": 200,
        "https://ep2.example": 204,
        "https://ep3.example": 404,
        "https://ep4.example": 500,
    }
    probed = []

    def probe(url, timeout_s):
        probed.append((url, timeout_s))
        if url == "https://ep5.example":
            raise OSError("connection refused")
        return statuses[url]

    tester = EndpointSpeedTester(
        cards, probe=probe, clock=lambda: next(ticks), timeout_s=3.0
    )
    result = tester.test_card_endpoints("claude", card["id"], timeout_ms=1500)
    assert result["timeout_ms"] == 1500
    assert result["tested"] == 5
    assert [item["band"] for item in result["results"]] == [
        "green",
        "yellow",
        "orange",
        "red",
        "error",
    ]
    assert [item["latency_ms"] for item in result["results"]] == [
        50,
        400,
        600,
        900,
        None,
    ]
    assert [item["ok"] for item in result["results"]] == [True, True, True, True, False]
    assert result["results"][4]["error"].startswith("OSError")
    assert result["results"][0]["is_default"] is True
    assert result["results"][1]["is_default"] is False
    assert all(timeout == 1.5 for _url, timeout in probed)
    refreshed = cards.get_card(card["id"])
    assert [e["last_latency_ms"] for e in refreshed["endpoints"]] == [
        50,
        400,
        600,
        900,
        None,
    ]

    # Explicit URLs override; unstored URLs are tested but not saved.
    ticks2 = iter([0.0, 0.1])
    tester2 = EndpointSpeedTester(
        cards, probe=lambda url, timeout: 200, clock=lambda: next(ticks2)
    )
    override = tester2.test_card_endpoints(
        "claude", card["id"], urls=["https://other.example/v1"]
    )
    assert override["tested"] == 1
    assert override["results"][0]["latency_ms"] == 100
    assert override["results"][0]["stored"] is False
    assert len(cards.get_card(card["id"])["endpoints"]) == 5

    no_endpoints = cards.create_card(
        "claude", {"name": "BaseOnly", "base_url": "https://base-only.example"}
    )
    ticks3 = iter([0.0, 0.2])
    tester3 = EndpointSpeedTester(
        cards, probe=lambda url, timeout: 200, clock=lambda: next(ticks3)
    )
    base_result = tester3.test_card_endpoints("claude", no_endpoints["id"])
    assert base_result["results"] == [
        {
            "url": "https://base-only.example",
            "ok": True,
            "status_code": 200,
            "latency_ms": 200,
            "band": "green",
            "is_default": True,
            "stored": False,
            "error": None,
        }
    ]

    with pytest.raises(ValueError):
        tester3.test_card_endpoints("claude", card["id"], timeout_ms=50)
    with pytest.raises(ValueError):
        tester3.test_card_endpoints("claude", card["id"], timeout_ms=True)
    with pytest.raises(ValueError):
        tester3.test_card_endpoints("claude", card["id"], urls=["ftp://bad.example"])
    with pytest.raises(ValueError):
        tester3.test_card_endpoints(
            "claude", card["id"], urls=[f"https://e{i}.example" for i in range(21)]
        )
    with pytest.raises(KeyError):
        tester3.test_card_endpoints("claude", "missing")
    with pytest.raises(KeyError):
        tester3.test_card_endpoints("codex", card["id"])


# ---------------------------------------------------------------- routes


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


def test_card_management_routes(tmp_path):
    store, vault, cards = setup(tmp_path)
    daemon = FakeDaemon(store, vault, cards, tmp_path)
    card = cards.create_card(
        "claude",
        {
            "name": "Route Acme",
            "notes": "team",
            "category": "vendor",
            "base_url": "https://route-acme.example",
            "api_key": "sk-route-acme",
            "endpoints": [{"url": "https://route-ep1.example", "is_default": True}],
        },
    )
    second = cards.create_card(
        "claude",
        {
            "name": "Route Beta",
            "category": "thirdparty",
            "base_url": "https://route-beta.example",
        },
    )
    other = cards.create_card(
        "claude",
        {
            "name": "Route Acme Disabled",
            "category": "vendor",
            "enabled": False,
            "base_url": "https://route-off.example",
        },
    )

    handler = FakeHandler()
    assert (
        m0_handle(
            daemon,
            handler,
            "GET",
            "/api/apps/claude/providers?query=acme&category=vendor&enabled=true",
        )
        is True
    )
    assert handler.last[0] == 200
    assert [c["id"] for c in handler.last[1]["cards"]] == [card["id"]]
    assert handler.last[1]["count"] == 1

    handler = FakeHandler()
    assert (
        m0_handle(daemon, handler, "GET", "/api/apps/claude/providers?enabled=bogus")
        is True
    )
    assert handler.last[0] == 400

    handler = FakeHandler(authed=False)
    assert m0_handle(daemon, handler, "GET", "/api/apps/claude/providers") is True
    assert handler.last[0] == 401

    handler = FakeHandler({"name": "Route Copy"})
    assert (
        m0_handle(
            daemon, handler, "POST", f"/api/apps/claude/providers/{card['id']}/duplicate"
        )
        is True
    )
    assert handler.last[0] == 200
    copy = handler.last[1]["card"]
    assert copy["name"] == "Route Copy"
    assert vault.get_secret(f"app-provider/{copy['id']}") == "sk-route-acme"
    assert "sk-route-acme" not in json.dumps(handler.last[1])

    handler = FakeHandler()
    assert (
        m0_handle(
            daemon, handler, "POST", "/api/apps/claude/providers/missing/duplicate"
        )
        is True
    )
    assert handler.last[0] == 404

    handler = FakeHandler({"order": [second["id"], card["id"], copy["id"], other["id"]]})
    assert (
        m0_handle(daemon, handler, "POST", "/api/apps/claude/providers/reorder") is True
    )
    assert handler.last[0] == 200
    assert [c["id"] for c in handler.last[1]["cards"]] == [
        second["id"],
        card["id"],
        copy["id"],
        other["id"],
    ]

    handler = FakeHandler({"cards": [{"id": card["id"]}, {"id": second["id"]}]})
    assert (
        m0_handle(daemon, handler, "POST", "/api/apps/claude/providers/reorder") is True
    )
    assert handler.last[0] == 200
    assert [c["id"] for c in handler.last[1]["cards"]][:2] == [card["id"], second["id"]]

    handler = FakeHandler({"order": ["missing"]})
    assert (
        m0_handle(daemon, handler, "POST", "/api/apps/claude/providers/reorder") is True
    )
    assert handler.last[0] == 400

    # Speed test route with an injected deterministic tester.
    ticks = iter([0.0, 0.05, 0.1, 0.15])
    daemon._speed_tester = EndpointSpeedTester(
        cards, probe=lambda url, timeout: 200, clock=lambda: next(ticks)
    )
    handler = FakeHandler({"timeout_ms": 1000})
    assert (
        m0_handle(
            daemon,
            handler,
            "POST",
            f"/api/apps/claude/providers/{card['id']}/speedtest",
        )
        is True
    )
    assert handler.last[0] == 200
    assert handler.last[1]["results"][0]["latency_ms"] == 50
    assert handler.last[1]["results"][0]["band"] == "green"
    assert cards.get_card(card["id"])["endpoints"][0]["last_latency_ms"] == 50

    handler = FakeHandler({"urls": ["ftp://bad"]})
    assert (
        m0_handle(
            daemon,
            handler,
            "POST",
            f"/api/apps/claude/providers/{card['id']}/speedtest",
        )
        is True
    )
    assert handler.last[0] == 400

    handler = FakeHandler()
    assert (
        m0_handle(
            daemon,
            handler,
            "POST",
            f"/api/apps/claude/providers/{second['id']}/speedtest",
        )
        is True
    )
    # second has only base_url, so the route tests it as an unstored endpoint
    assert handler.last[0] == 200
    assert handler.last[1]["results"][0]["url"] == "https://route-beta.example"
