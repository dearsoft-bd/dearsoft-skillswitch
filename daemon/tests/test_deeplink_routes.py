from __future__ import annotations

import base64
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from dearsoft_skillsd.deeplink_routes import handle  # noqa: E402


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
    pass


def call(method, path, body=None, authed=True):
    handler = FakeHandler(body=body, authed=authed)
    handled = handle(FakeDaemon(), handler, method, path)
    assert handled is True, f"{method} {path} not handled"
    return handler.last


def test_deeplink_routes_info_and_auth():
    assert call("GET", "/api/deeplinks/info", authed=False) == (
        401,
        {"error": "missing_bearer"},
    )
    code, payload = call("GET", "/api/deeplinks/info")
    assert code == 200
    assert payload["schemes"] == ["ccswitch", "dearsoft-skillswitch"]
    assert payload["requires_confirmation"] is True
    assert payload["auto_import"] is False


def test_deeplink_preview_provider_prompt_and_errors():
    secret = "sk-route-secret-777"
    url = (
        "ccswitch://v1/import?resource=provider&app=claude&name=Route%20Relay"
        "&endpoint=https%3A%2F%2Fapi.example.com&apiKey=" + secret
    )
    code, payload = call("POST", "/api/deeplinks/preview", {"url": url})
    assert code == 200
    assert payload["ok"] is True
    assert payload["resource"] == "provider"
    assert payload["requires_confirmation"] is True
    assert payload["preview"]["name"] == "Route Relay"
    assert payload["preview"]["has_api_key"] is True
    assert secret not in str(payload)

    prompt = "ccswitch://v1/import?resource=prompt&app=codex&name=P&content=" + base64.urlsafe_b64encode(
        b"Hello prompt"
    ).decode("ascii")
    code, payload = call("POST", "/api/deeplinks/preview", {"url": prompt})
    assert code == 200
    assert payload["preview"]["content"] == "Hello prompt"

    assert call("POST", "/api/deeplinks/preview", {"url": "ccswitch://v1/import?resource=bad"}) == (
        400,
        {"error": "unsupported or missing resource type"},
    )
    assert call("POST", "/api/deeplinks/preview", {"url": 42})[0] == 400
    assert call("POST", "/api/deeplinks/preview", ["not-object"])[0] == 400
    assert call("POST", "/api/deeplinks/preview", {"url": url}, authed=False) == (
        401,
        {"error": "missing_bearer"},
    )
    assert handle(FakeDaemon(), FakeHandler(), "GET", "/api/deeplinks/other") is False
    assert handle(FakeDaemon(), FakeHandler(), "PUT", "/api/deeplinks/preview") is False
