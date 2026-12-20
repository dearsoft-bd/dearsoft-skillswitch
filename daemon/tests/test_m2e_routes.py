from __future__ import annotations

import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from dearsoft_skillsd.app_providers import AppProviderStore  # noqa: E402
from dearsoft_skillsd.m2_routes import handle  # noqa: E402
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


def call(daemon, method, path, body=None, authed=True):
    handler = FakeHandler(body=body, authed=authed)
    handled = handle(daemon, handler, method, path)
    assert handled is True, f"{method} {path} not handled"
    return handler.last


def make_daemon(tmp_path):
    store = Store(tmp_path / "db.sqlite")
    vault = MemoryVault()
    cards = AppProviderStore(store, vault=vault)
    card = cards.create_card(
        "claude",
        {
            "name": "Acme",
            "base_url": "https://api.acme.test",
            "api_key": "sk-real",
            "default_model": "claude-sonnet-4-5",
            "upstream_format": "anthropic_messages",
            "settings": {"models": ["claude-sonnet-4-5", "claude-opus-4-1"]},
        },
    )
    cards.set_active_card("claude", card["id"], "direct")
    daemon = FakeDaemon(store, vault, tmp_path / "home", tmp_path)
    daemon._app_providers = cards
    return daemon, cards, card


def test_routing_models_endpoint_and_model_mapping_setting(tmp_path):
    daemon, cards, card = make_daemon(tmp_path)

    code, payload = call(
        daemon, "GET", "/api/apps/claude/routing/models", authed=False
    )
    assert code == 401
    code, payload = call(daemon, "GET", "/api/apps/claude/routing/models")
    assert code == 200
    assert payload["object"] == "list"
    ids = [item["id"] for item in payload["data"]]
    assert f"dearsoft/{card['id']}/claude-sonnet-4-5" in ids
    assert f"dearsoft/{card['id']}/claude-opus-4-1" in ids
    assert payload["data"][0]["is_default"] is True

    code, payload = call(daemon, "GET", "/api/apps/nope/routing/models")
    assert code == 404

    code, payload = call(
        daemon,
        "PUT",
        "/api/apps/claude/routing",
        {
            "mode": "aggregation",
            "model_mapping": {
                "claude-sonnet-4-5": f"dearsoft/{card['id']}/claude-opus-4-1"
            },
        },
    )
    assert code == 200
    assert payload["state"]["mode"] == "aggregation"
    assert payload["settings"]["model_mapping"] == {
        "claude-sonnet-4-5": f"dearsoft/{card['id']}/claude-opus-4-1"
    }


def test_codex_restart_action_endpoint(tmp_path):
    daemon, cards, card = make_daemon(tmp_path)
    code, payload = call(daemon, "POST", "/api/apps/codex/routing/restart", {})
    assert code == 200
    assert payload["ok"] is True
    assert payload["action"] == "restart_codex"
    assert payload["restart_required"] is True
    assert "model_catalog_json" in payload["restart_notice"]
