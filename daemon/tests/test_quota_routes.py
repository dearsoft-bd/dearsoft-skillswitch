from __future__ import annotations

import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from dearsoft_skillsd.m3_routes import handle  # noqa: E402
from dearsoft_skillsd.quota import GENERAL_SCRIPT, QuotaError  # noqa: E402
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


def fake_runner(phase, script, variables, response=None):
    if phase == "request":
        if "REQUEST_ERROR" in script:
            return {"ok": False, "error": "script_error"}
        return {
            "ok": True,
            "request": {
                "url": variables["baseUrl"] + "/user/balance",
                "method": "GET",
                "headers": {"Authorization": "Bearer " + variables["apiKey"]},
                "body": None,
            },
        }
    if "MULTI" in script:
        return {
            "ok": True,
            "result": {
                "plans": [
                    {"planName": "A", "remaining": 1, "unit": "USD"},
                    {"planName": "B", "remaining": 2, "unit": "USD"},
                ]
            },
        }
    return {
        "ok": True,
        "result": {"isValid": True, "planName": "Pro", "remaining": 12.5, "unit": "USD"},
    }


def fake_requester(request, timeout):
    if "fail" in request["url"]:
        raise QuotaError("request_failed: boom")
    return 200, {}, json.dumps({"balance": 12.5}).encode("utf-8")


class FakeDaemon:
    def __init__(self, store, vault):
        self.store = store
        self.vault = vault
        self.home = Path("/tmp")
        self.platform = "linux"
        self.env = {}
        self._quota_clock = lambda: 1700010000.0
        self._quota_runner = fake_runner
        self._quota_requester = fake_requester


def make_daemon(tmp_path):
    return FakeDaemon(Store(tmp_path / "db.sqlite"), MemoryVault())


def call(daemon, method, path, body=None, authed=True):
    handler = FakeHandler(body=body, authed=authed)
    handled = handle(daemon, handler, method, path)
    assert handled is True, f"{method} {path} not handled"
    return handler.last


def test_quota_routes_config_crud_test_and_refresh(tmp_path):
    daemon = make_daemon(tmp_path)

    code, payload = call(daemon, "GET", "/api/quota/templates", authed=False)
    assert code == 401
    code, payload = call(daemon, "GET", "/api/quota/templates")
    assert code == 200
    assert len(payload["templates"]) >= 16

    code, payload = call(daemon, "GET", "/api/quota/configs")
    assert code == 200
    assert payload["configs"] == []

    code, payload = call(daemon, "GET", "/api/quota/card-1/config")
    assert code == 200
    assert payload["enabled"] is False
    assert payload["params"]["has_api_key"] is False
    code, payload = call(daemon, "GET", "/api/quota/bad$/config")
    assert code == 400

    config_body = {
        "enabled": True,
        "template": "general",
        "script": GENERAL_SCRIPT,
        "params": {
            "base_url": "https://api.example.com",
            "api_key": "route-secret",
            "user_id": "u1",
        },
        "auto_interval_min": 10,
        "timeout_s": 12,
    }
    code, payload = call(
        daemon, "PUT", "/api/quota/card-1/config", config_body, authed=False
    )
    assert code == 401
    code, payload = call(daemon, "PUT", "/api/quota/card-1/config", config_body)
    assert code == 200
    assert payload["ok"] is True
    config = payload["config"]
    assert config["enabled"] is True
    assert config["template"] == "general"
    assert config["params"]["has_api_key"] is True
    assert "route-secret" not in json.dumps(payload)
    assert daemon.vault.get_secret("quota/card-1/api_key") == "route-secret"

    code, payload = call(daemon, "GET", "/api/quota/card-1/config")
    assert code == 200
    assert payload["params"]["base_url"] == "https://api.example.com"
    assert payload["timeout_s"] == 12

    code, payload = call(daemon, "GET", "/api/quota/configs")
    assert code == 200
    assert [item["card_id"] for item in payload["configs"]] == ["card-1"]

    code, payload = call(
        daemon, "PUT", "/api/quota/card-1/config", {"template": "nope"}
    )
    assert code == 400
    code, payload = call(
        daemon, "PUT", "/api/quota/card-1/config", {"timeout_s": 0}
    )
    assert code == 400
    code, payload = call(daemon, "PUT", "/api/quota/card-1/config", ["bad"])
    assert code == 400

    code, payload = call(daemon, "POST", "/api/quota/card-1/test", {})
    assert code == 200
    assert payload["ok"] is True
    assert payload["valid"] is True
    assert payload["primary"]["remaining"] == 12.5
    code, payload = call(
        daemon, "POST", "/api/quota/card-1/test", {"script": "MULTI"}
    )
    assert code == 200
    assert [plan["plan_name"] for plan in payload["plans"]] == ["A", "B"]
    code, payload = call(
        daemon, "POST", "/api/quota/card-1/test", {"script": "REQUEST_ERROR"}
    )
    assert code == 200
    assert payload["ok"] is False
    assert payload["error"] == "script_error"
    code, payload = call(daemon, "POST", "/api/quota/card-1/test", ["bad"])
    assert code == 400
    code, payload = call(
        daemon, "POST", "/api/quota/card-1/test", {}, authed=False
    )
    assert code == 401

    code, payload = call(
        daemon,
        "PUT",
        "/api/quota/card-fail/config",
        {
            "enabled": True,
            "script": "ok",
            "params": {"base_url": "https://fail.example.com", "api_key": "k"},
        },
    )
    assert code == 200
    code, payload = call(daemon, "POST", "/api/quota/card-fail/refresh", {})
    assert code == 200
    assert payload["ok"] is True
    assert payload["result"]["ok"] is False
    assert payload["result"]["error"].startswith("request_failed")
    assert payload["config"]["last_result"]["ok"] is False

    code, payload = call(
        daemon, "PUT", "/api/quota/card-off/config", {"enabled": False, "script": "ok"}
    )
    assert code == 200
    code, payload = call(daemon, "POST", "/api/quota/card-off/refresh", {})
    assert code == 400
    assert payload["error"] == "quota_not_enabled"
    code, payload = call(
        daemon, "POST", "/api/quota/card-off/refresh", {}, authed=False
    )
    assert code == 401

    code, payload = call(daemon, "POST", "/api/quota/card-1/refresh", {})
    assert code == 200
    assert payload["ok"] is True
    assert payload["result"]["ok"] is True
    assert payload["config"]["last_result"]["primary"]["remaining"] == 12.5
    assert payload["config"]["last_checked_at"] == 1700010000.0

    code, payload = call(
        daemon, "DELETE", "/api/quota/card-1/config", authed=False
    )
    assert code == 401
    code, payload = call(daemon, "DELETE", "/api/quota/card-1/config")
    assert code == 200
    assert payload["ok"] is True
    code, payload = call(daemon, "GET", "/api/quota/card-1/config")
    assert code == 200
    assert payload["enabled"] is False
    assert daemon.vault.get_secret("quota/card-1/api_key") is None
