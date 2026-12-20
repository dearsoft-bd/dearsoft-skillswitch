from __future__ import annotations

import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from dearsoft_skillsd.tools_routes import handle  # noqa: E402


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
    def __init__(self):
        self._tools_which = lambda binary: "/usr/bin/npm" if binary == "npm" else (
            "/usr/bin/claude" if binary == "claude" else None
        )
        self._tools_path_scan = lambda binary: ["/usr/bin/" + binary] if binary in ("npm", "claude") else []
        self._tools_env = {
            "ANTHROPIC_BASE_URL": "https://override.example.com",
            "ANTHROPIC_AUTH_TOKEN": "sk-ant-secret-token-123",
            "HTTP_PROXY": "http://127.0.0.1:8080",
        }

        def runner(argv, timeout):
            if argv[-1] == "--version" or "--version" in argv:
                if argv[0].endswith("node"):
                    return 0, "v20.11.0", ""
                return 0, "1.2.3", ""
            return 0, "installed ok", ""

        self._tools_runner = runner


def call(daemon, method, path, body=None, authed=True):
    handler = FakeHandler(body=body, authed=authed)
    handled = handle(daemon, handler, method, path)
    assert handled is True, f"{method} {path} not handled"
    return handler.last


def test_tools_routes_list_env_and_auth():
    daemon = FakeDaemon()
    assert call(daemon, "GET", "/api/tools", authed=False) == (
        401,
        {"error": "missing_bearer"},
    )
    code, payload = call(daemon, "GET", "/api/tools")
    assert code == 200
    assert payload["ok"] is True
    tools = {item["id"]: item for item in payload["tools"]}
    assert tools["claude"]["installed"] is True
    assert tools["claude"]["version"] == "1.2.3"
    assert payload["node"]["installed"] is False
    assert payload["env"]["conflict_count"] >= 1
    assert "sk-ant-secret-token-123" not in str(payload)
    assert "env:claude" in {item["id"] for item in payload["env"]["conflicts"]}

    code, env = call(daemon, "GET", "/api/tools/env")
    assert code == 200
    assert env["ok"] is True
    assert env["conflicts"]
    assert "sk-ant-secret-token-123" not in str(env)


def test_tools_routes_action_validation_and_result():
    daemon = FakeDaemon()
    code, result = call(
        daemon,
        "POST",
        "/api/tools/claude/action",
        {"action": "install", "confirm": True},
    )
    assert code == 200
    assert result["ok"] is True
    assert result["argv"] == ["/usr/bin/npm", "install", "-g", "@anthropic-ai/claude-code"]
    assert result["stdout"] == "installed ok"

    assert call(daemon, "POST", "/api/tools/claude/action", {"action": "install"}) == (
        400,
        {"error": "confirmation_required"},
    )
    assert call(daemon, "POST", "/api/tools/unknown/action", {"action": "install", "confirm": True}) == (
        400,
        {"error": "unknown tool"},
    )
    assert call(daemon, "POST", "/api/tools/hermes/action", {"action": "install", "confirm": True}) == (
        400,
        {"error": "install_not_supported"},
    )
    assert call(daemon, "POST", "/api/tools/claude/action", {"action": "bogus", "confirm": True})[0] == 400
    assert call(daemon, "POST", "/api/tools/claude/action", ["bad"])[0] == 400
    assert handle(daemon, FakeHandler(), "PUT", "/api/tools/claude/action") is False
