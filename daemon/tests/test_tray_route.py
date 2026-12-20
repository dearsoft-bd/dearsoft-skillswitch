from __future__ import annotations

import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from dearsoft_skillsd.app_providers import AppProviderStore  # noqa: E402
from dearsoft_skillsd.m1_routes import handle  # noqa: E402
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
    def __init__(self, authed=True):
        self.authed = authed
        self.sent = []

    def _auth(self):
        if not self.authed:
            self._send(401, {"error": "missing_bearer"})
            return None
        return "sess_test"

    def _send(self, code, payload):
        self.sent.append((code, payload))

    def _body(self):
        return {}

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


def test_tray_providers_route(tmp_path):
    store = Store(tmp_path / "db.sqlite")
    vault = MemoryVault()
    daemon = FakeDaemon(store, vault, tmp_path)
    cards = AppProviderStore(store, vault=vault)
    claude_card = cards.create_card(
        "claude", {"name": "Acme", "base_url": "https://a.test", "api_key": "k"}
    )
    codex_card = cards.create_card(
        "codex", {"name": "Codex One", "base_url": "https://c.test", "api_key": "kc"}
    )
    cards.set_active_card("claude", claude_card["id"], "direct")

    handler = FakeHandler(authed=False)
    assert handle(daemon, handler, "GET", "/api/tray/providers") is True
    assert handler.last[0] == 401

    handler = FakeHandler()
    assert handle(daemon, handler, "GET", "/api/tray/providers") is True
    code, payload = handler.last
    assert code == 200
    assert len(payload["apps"]) == 19
    assert payload["active_count"] == 1
    by_id = {item["id"]: item for item in payload["apps"]}
    assert by_id["claude"]["label"] == "Claude Code"
    assert by_id["claude"]["active_card_id"] == claude_card["id"]
    assert by_id["claude"]["cards"][0]["name"] == "Acme"
    assert set(by_id["claude"]["cards"][0]) == {
        "id",
        "name",
        "kind",
        "category",
        "enabled",
    }
    assert by_id["codex"]["active_card_id"] is None
    assert [card["id"] for card in by_id["codex"]["cards"]] == [codex_card["id"]]
