from __future__ import annotations

import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from dearsoft_skillsd.app_providers import AppProviderStore  # noqa: E402
from dearsoft_skillsd.gateway.service import (  # noqa: E402
    ACCESS_KEY_REF,
    RoutingService,
)
from dearsoft_skillsd.m2_routes import handle  # noqa: E402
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


def make_daemon(tmp_path):
    store = Store(tmp_path / "db.sqlite")
    vault = MemoryVault()
    home = tmp_path / "home"
    (home / ".claude").mkdir(parents=True)
    settings = home / ".claude" / "settings.json"
    settings.write_text(ORIGINAL_SETTINGS, encoding="utf-8")
    cards = AppProviderStore(store, vault=vault)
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
    daemon = FakeDaemon(store, vault, home, tmp_path)
    daemon._app_providers = cards
    return daemon, cards, card, settings


def call(daemon, method, path, body=None, authed=True):
    handler = FakeHandler(body=body, authed=authed)
    handled = handle(daemon, handler, method, path)
    assert handled is True, f"{method} {path} not handled"
    return handler.last


def test_legacy_routing_config_path_is_not_intercepted(tmp_path):
    daemon, cards, card, settings = make_daemon(tmp_path)
    handler = FakeHandler(body={"mode": "routing", "queue": [], "aggregation": []})
    assert handle(daemon, handler, "PUT", "/api/routing/config") is False
    assert handler.sent == []
    assert handle(daemon, handler, "GET", "/api/routing/config") is False
    assert handler.sent == []


def test_routing_config_start_stop_rotate_and_status(tmp_path):
    daemon, cards, card, settings = make_daemon(tmp_path)

    code, payload = call(daemon, "GET", "/api/routing/service", authed=False)
    assert code == 401

    code, payload = call(daemon, "GET", "/api/routing/service")
    assert code == 200
    assert payload["host"] == "127.0.0.1"
    assert payload["access_key_configured"] is False

    code, payload = call(daemon, "PUT", "/api/routing/service", {"host": "0.0.0.0"})
    assert code == 400
    assert "loopback" in payload["error"]

    code, payload = call(
        daemon,
        "PUT",
        "/api/routing/service",
        {"host": "127.0.0.1", "port": 0, "auto_start": False},
    )
    assert code == 200
    assert payload["port"] == 0
    assert payload["address"] == "http://127.0.0.1:0"

    service = daemon._routing_service
    assert isinstance(service, RoutingService)
    key_before = service.access_key()
    try:
        code, payload = call(daemon, "POST", "/api/routing/start", {})
        assert code == 200
        assert payload["ok"] is True
        assert payload["status"]["running"] is True
        port = payload["status"]["port"]
        assert port > 0
        assert payload["status"]["address"] == f"http://127.0.0.1:{port}"
        assert payload["config"]["access_key_configured"] is True

        code, payload = call(daemon, "POST", "/api/routing/rotate-key", {})
        assert code == 200
        new_key = daemon.vault.get_secret(ACCESS_KEY_REF)
        assert new_key != key_before
        assert payload["access_key_masked"] != new_key
        assert new_key not in json.dumps(payload)

        code, payload = call(daemon, "GET", "/api/routing/status")
        assert code == 200
        assert payload["running"] is True
        assert payload["config"]["address"] == f"http://127.0.0.1:{port}"
        assert "claude" in payload["apps"]
        assert payload["apps"]["claude"]["state"]["active_card_id"] == card["id"]
        assert payload["apps"]["claude"]["candidates"] == [card["id"]]
        assert payload["apps"]["claude"]["breaker"] == {}
        assert payload["routed_apps"] == {}
    finally:
        code, payload = call(daemon, "POST", "/api/routing/stop", {})
    assert code == 200
    assert payload["ok"] is True
    assert payload["status"]["running"] is False


def test_app_routing_queue_failover_settings_and_errors(tmp_path):
    daemon, cards, card1, settings = make_daemon(tmp_path)
    card2 = cards.create_card(
        "claude",
        {
            "name": "Beta",
            "base_url": "https://beta.example",
            "api_key": "sk-beta",
            "default_model": "claude-sonnet-4-5",
        },
    )["id"]
    c1 = card1["id"]

    code, payload = call(daemon, "GET", f"/api/apps/claude/routing")
    assert code == 200
    assert payload["state"]["mode"] == "direct"
    assert payload["failover_queue"] == []
    assert payload["candidates"] == [c1]

    code, payload = call(daemon, "GET", "/api/apps/nope/routing")
    assert code == 404
    assert payload["error"] == "app_not_found"

    code, payload = call(
        daemon,
        "PUT",
        "/api/apps/claude/routing",
        {
            "mode": "routing",
            "active_card_id": c1,
            "direct_card_id": c1,
            "failover_enabled": True,
            "max_retries": 0,
            "timeout_ms": 5000,
            "settings": {"failure_threshold": 2, "cooldown_seconds": 15},
        },
    )
    assert code == 200
    assert payload["state"]["mode"] == "routing"
    assert payload["state"]["failover_enabled"] is True
    assert payload["settings"]["max_retries"] == 0
    assert payload["settings"]["timeout_ms"] == 5000
    assert payload["settings"]["failure_threshold"] == 2
    assert payload["settings"]["cooldown_seconds"] == 15
    assert set(payload["candidates"]) == {c1, card2}

    code, payload = call(
        daemon, "PUT", "/api/apps/claude/routing", {"bogus": True}
    )
    assert code == 400
    assert "unknown routing fields" in payload["error"]

    code, payload = call(
        daemon,
        "PUT",
        "/api/apps/claude/routing/queue",
        {"queue": [card2, c1]},
    )
    assert code == 200
    assert payload["failover_queue"] == [card2, c1]
    assert payload["candidates"][0] == c1
    assert payload["candidates"][1] == card2

    code, payload = call(
        daemon,
        "PUT",
        "/api/apps/claude/routing/queue",
        {"queue": [card2, "missing-card"]},
    )
    assert code == 400
    assert "unknown card" in payload["error"]

    code, payload = call(
        daemon,
        "PUT",
        "/api/apps/claude/failover-settings",
        {"max_retries": 2, "cooldown_seconds": 45, "retry_statuses": [500, 502]},
    )
    assert code == 200
    assert payload["settings"]["max_retries"] == 2
    assert payload["settings"]["cooldown_seconds"] == 45
    assert payload["settings"]["retry_statuses"] == [500, 502]

    code, payload = call(daemon, "GET", "/api/apps/claude/failover-settings")
    assert code == 200
    assert payload["settings"]["max_retries"] == 2
    assert payload["app_id"] == "claude"

    code, payload = call(
        daemon,
        "PUT",
        "/api/apps/claude/failover-settings",
        {"timeout_ms": 1},
    )
    assert code == 400


def test_routing_apply_and_switch_all_direct_routes(tmp_path):
    daemon, cards, card, settings = make_daemon(tmp_path)
    call(daemon, "PUT", "/api/routing/service", {"host": "127.0.0.1", "port": 0})
    service = daemon._routing_service
    key = service.access_key()
    try:
        call(daemon, "POST", "/api/routing/start", {})
        bound_port = service.status()["port"]

        code, payload = call(
            daemon, "POST", "/api/apps/claude/routing/apply", {}
        )
        assert code == 200
        assert payload["ok"] is True
        assert payload["routing"]["base_url"] == (
            f"http://127.0.0.1:{bound_port}/claude"
        )
        assert key not in json.dumps(payload)
        data = json.loads(settings.read_text(encoding="utf-8"))
        assert data["env"]["ANTHROPIC_BASE_URL"] == (
            f"http://127.0.0.1:{bound_port}/claude"
        )
        assert data["env"]["ANTHROPIC_API_KEY"] == key

        code, payload = call(
            daemon, "GET", "/api/routing/status"
        )
        assert code == 200
        assert "claude" in payload["routed_apps"]
        assert payload["routed_apps"]["claude"]["base_url"].endswith("/claude")

        code, payload = call(
            daemon, "POST", "/api/apps/opencode/routing/apply", {}
        )
        assert code == 400
        assert "app_does_not_support_routing" in payload["error"]

        code, payload = call(
            daemon, "POST", "/api/apps/nope/routing/apply", {}
        )
        assert code == 404
        assert payload["error"] == "app_not_found"

        code, payload = call(
            daemon, "POST", "/api/routing/switch-all-direct", {}
        )
        assert code == 200
        assert payload["ok"] is True
        assert payload["results"]["claude"]["mode"] == "direct"
        assert payload["remaining"] == []
        restored = json.loads(settings.read_text(encoding="utf-8"))
        assert restored["env"]["ANTHROPIC_BASE_URL"] == "https://api.acme.test"
        assert restored["env"]["ANTHROPIC_API_KEY"] == "sk-real"
        assert daemon._routing_clients_service.routed_apps() == {}
    finally:
        service.stop()
