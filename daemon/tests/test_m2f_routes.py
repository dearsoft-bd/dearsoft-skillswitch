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
    cards.create_card(
        "claude",
        {
            "name": "Acme",
            "base_url": "https://api.acme.test",
            "api_key": "sk-real",
            "default_model": "claude-sonnet-4-5",
            "upstream_format": "anthropic_messages",
        },
    )
    daemon = FakeDaemon(store, vault, tmp_path / "home", tmp_path)
    daemon._app_providers = cards
    return daemon


def test_lifecycle_status_reconcile_and_failover_log_endpoints(tmp_path):
    daemon = make_daemon(tmp_path)

    code, payload = call(daemon, "GET", "/api/routing/lifecycle", authed=False)
    assert code == 401
    code, payload = call(daemon, "GET", "/api/routing/lifecycle")
    assert code == 200
    assert payload["last_startup"] is None
    assert payload["service"]["running"] is False
    assert payload["routed_apps"] == {}

    code, payload = call(daemon, "POST", "/api/routing/reconcile", {})
    assert code == 200
    assert payload["ok"] is True
    assert payload["service"]["reason"] == "auto_start_disabled"
    assert payload["recovered_intents"] == []
    assert payload["routed"]["ok"] is True
    assert daemon._routing_lifecycle_result["ok"] is True

    code, payload = call(
        daemon, "GET", "/api/routing/failovers?app=claude&limit=5"
    )
    assert code == 200
    assert payload["failovers"] == []
    assert "claude" in payload["apps"]
    code, payload = call(daemon, "GET", "/api/routing/failovers?app=nope")
    assert code == 404


def test_app_py_has_routing_lifecycle_hooks():
    app_text = (ROOT / "dearsoft_skillsd" / "app.py").read_text(encoding="utf-8")
    assert "startup_routing_lifecycle" in app_text
    assert "shutdown_routing_lifecycle" in app_text
