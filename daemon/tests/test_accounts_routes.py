from __future__ import annotations

import json
import sys
import urllib.parse
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from dearsoft_skillsd.m3_routes import handle  # noqa: E402
from dearsoft_skillsd.store import Store  # noqa: E402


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


class MemoryVault:
    def __init__(self):
        self.values = {}

    def set_secret(self, ref, value):
        self.values[ref] = value

    def get_secret(self, ref):
        return self.values.get(ref)

    def delete_secret(self, ref):
        self.values.pop(ref, None)


class FakeTransport:
    def __init__(self):
        self.calls = []

    def __call__(self, method, url, headers, data, timeout):
        form = {}
        if data:
            text = data.decode("utf-8") if isinstance(data, (bytes, bytearray)) else str(data)
            form = {k: v[0] for k, v in urllib.parse.parse_qs(text).items() if v}
        self.calls.append((method, url, form))
        if "token" in url:
            return (
                200,
                {},
                json.dumps(
                    {
                        "access_token": "route-access",
                        "refresh_token": "route-refresh",
                        "expires_in": 3600,
                        "token_type": "Bearer",
                    }
                ).encode("utf-8"),
            )
        if "user" in url:
            return (
                200,
                {},
                json.dumps({"login": "routeuser", "email": "r@example.com"}).encode("utf-8"),
            )
        return 404, {}, b"{}"


PROVIDERS = {
    "copilot": {
        "authorize_url": "https://auth.example.com/authorize",
        "token_url": "https://auth.example.com/token",
        "profile_url": "https://api.example.com/user",
        "client_id": "cid",
        "scopes": "read:user",
    }
}


class FakeDaemon:
    def __init__(self, store, vault, transport):
        self.store = store
        self.vault = vault
        self.home = Path("/tmp")
        self.platform = "linux"
        self.env = {}
        self._accounts_clock = lambda: 1700010000.0
        self._accounts_transport = transport
        self._accounts_providers = PROVIDERS
        self._accounts_redirect_uri = "http://127.0.0.1:9876/callback"


def make_daemon(tmp_path):
    store = Store(tmp_path / "db.sqlite")
    return FakeDaemon(store, MemoryVault(), FakeTransport())


def call(daemon, method, path, body=None, authed=True):
    handler = FakeHandler(body=body, authed=authed)
    handled = handle(daemon, handler, method, path)
    assert handled is True, f"{method} {path} not handled"
    return handler.last


def test_accounts_routes_settings_login_crud_refresh_bindings(tmp_path):
    daemon = make_daemon(tmp_path)

    code, payload = call(daemon, "GET", "/api/accounts/settings", authed=False)
    assert code == 401
    code, payload = call(daemon, "GET", "/api/accounts/settings")
    assert code == 200
    assert payload["enabled"] is False
    assert payload["consent"] is False

    code, payload = call(daemon, "GET", "/api/accounts/types")
    assert code == 200
    assert len(payload["types"]) == 8
    assert payload["risk_notice"]

    code, payload = call(daemon, "GET", "/api/accounts")
    assert code == 403
    assert payload["error"] == "accounts_disabled"

    code, payload = call(
        daemon, "PUT", "/api/accounts/settings", {"enabled": True}
    )
    assert code == 403
    assert payload["error"] == "consent_required"
    code, payload = call(
        daemon, "PUT", "/api/accounts/settings", {"enabled": True, "consent": True}
    )
    assert code == 200
    assert payload["enabled"] is True
    assert payload["consent"] is True
    code, payload = call(
        daemon, "PUT", "/api/accounts/settings", {"enabled": "yes"}
    )
    assert code == 400

    code, payload = call(daemon, "GET", "/api/accounts")
    assert code == 200
    assert payload["accounts"] == []

    code, payload = call(daemon, "POST", "/api/accounts/copilot/login/start", {}, authed=False)
    assert code == 401
    code, payload = call(
        daemon, "POST", "/api/accounts/copilot/login/start", {"label": "Route Work"}
    )
    assert code == 200
    state = payload["state"]
    assert "code_challenge=" in payload["authorize_url"]
    code, payload = call(daemon, "POST", "/api/accounts/copilot/login/start", ["bad"])
    assert code == 400

    code, payload = call(
        daemon, "POST", "/api/accounts/copilot/login/poll", {"state": state}
    )
    assert code == 400
    code, payload = call(
        daemon,
        "POST",
        "/api/accounts/copilot/login/poll",
        {"state": "wrong", "code": "route-code"},
    )
    assert code == 400
    code, payload = call(
        daemon, "POST", "/api/accounts/copilot/login/poll", ["bad"]
    )
    assert code == 400
    code, payload = call(
        daemon,
        "POST",
        "/api/accounts/copilot/login/poll",
        {"state": state, "code": "route-code"},
    )
    assert code == 200
    assert payload["ok"] is True
    account = payload["account"]
    account_id = account["id"]
    assert account["label"] == "Route Work"
    assert account["is_default"] is True
    assert account["has_refresh_token"] is True
    assert "route-access" not in json.dumps(payload)
    assert "route-refresh" not in json.dumps(payload)
    blob = json.loads(daemon.vault.get_secret(f"account/{account_id}"))
    assert blob["access_token"] == "route-access"

    code, payload = call(daemon, "GET", "/api/accounts?type=copilot")
    assert code == 200
    assert [item["id"] for item in payload["accounts"]] == [account_id]
    code, payload = call(daemon, "GET", "/api/accounts?type=nope")
    assert code == 400

    code, payload = call(daemon, "GET", f"/api/accounts/{account_id}")
    assert code == 200
    assert payload["label"] == "Route Work"
    code, payload = call(daemon, "GET", "/api/accounts/missing-id")
    assert code == 404
    code, payload = call(daemon, "GET", "/api/accounts/bad$id")
    assert code == 404

    code, payload = call(
        daemon,
        "PUT",
        f"/api/accounts/{account_id}",
        {"label": "Renamed", "auto_query": False},
    )
    assert code == 200
    assert payload["account"]["label"] == "Renamed"
    assert payload["account"]["auto_query"] is False
    code, payload = call(
        daemon, "PUT", f"/api/accounts/{account_id}", {"unknown": 1}
    )
    assert code == 400
    code, payload = call(
        daemon, "PUT", "/api/accounts/missing-id", {"label": "x"}
    )
    assert code == 404

    code, payload = call(daemon, "POST", f"/api/accounts/{account_id}/default", {})
    assert code == 200
    assert payload["account"]["is_default"] is True
    code, payload = call(daemon, "POST", "/api/accounts/missing-id/default", {})
    assert code == 404

    code, payload = call(daemon, "POST", f"/api/accounts/{account_id}/bind/card-1", {})
    assert code == 200
    assert payload["bindings"] == [account_id]
    code, payload = call(daemon, "GET", f"/api/accounts/{account_id}/bindings")
    assert code == 200
    assert payload["bindings"] == ["card-1"]
    code, payload = call(
        daemon, "DELETE", f"/api/accounts/{account_id}/bind/card-1"
    )
    assert code == 200
    assert payload["bindings"] == []
    code, payload = call(
        daemon, "POST", f"/api/accounts/{account_id}/bind/bad card", {}
    )
    assert code == 400
    code, payload = call(daemon, "POST", "/api/accounts/missing-id/bind/card-1", {})
    assert code == 404

    code, payload = call(daemon, "POST", f"/api/accounts/{account_id}/refresh", {})
    assert code == 200
    assert payload["ok"] is True
    assert payload["refreshed"] is True
    assert payload["account"]["has_refresh_token"] is True
    code, payload = call(daemon, "POST", "/api/accounts/missing-id/refresh", {})
    assert code == 404

    code, payload = call(daemon, "POST", f"/api/accounts/{account_id}/remove", {}, authed=False)
    assert code == 401
    code, payload = call(daemon, "POST", f"/api/accounts/{account_id}/remove", {})
    assert code == 200
    assert payload["ok"] is True
    code, payload = call(daemon, "GET", f"/api/accounts/{account_id}")
    assert code == 404
    code, payload = call(daemon, "DELETE", f"/api/accounts/{account_id}")
    assert code == 404

    # Disabling accounts gates everything again.
    code, payload = call(
        daemon, "PUT", "/api/accounts/settings", {"consent": False}
    )
    assert code == 200
    assert payload["enabled"] is False
    code, payload = call(daemon, "GET", "/api/accounts")
    assert code == 403
    code, payload = call(daemon, "POST", "/api/accounts/copilot/login/start", {})
    assert code == 403
    assert payload["error"] == "accounts_disabled"
    code, payload = call(
        daemon, "PUT", "/api/accounts/settings", {"enabled": True, "consent": True}, authed=False
    )
    assert code == 401
