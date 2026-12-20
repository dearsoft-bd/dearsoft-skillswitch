from __future__ import annotations

import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from dearsoft_skillsd.m3_routes import handle  # noqa: E402
from dearsoft_skillsd.plugins import PluginService  # noqa: E402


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


class FakeRunner:
    def __init__(self):
        self.calls = []
        self.fail_action = False

    def __call__(self, command, timeout):
        self.calls.append(list(command))
        if "list" in command:
            if command[0] == "claude":
                return {
                    "returncode": 0,
                    "stdout": json.dumps(
                        [
                            {
                                "id": "hello",
                                "name": "Hello Plugin",
                                "version": "0.1",
                                "enabled": True,
                            }
                        ]
                    ),
                    "stderr": "",
                }
            return {"returncode": 0, "stdout": "[]", "stderr": ""}
        if self.fail_action:
            return {"returncode": 1, "stdout": "", "stderr": "nope"}
        return {"returncode": 0, "stdout": "ok", "stderr": ""}


class FakeDaemon:
    pass


def make_daemon():
    daemon = FakeDaemon()
    runner = FakeRunner()
    daemon._plugin_service = PluginService(
        runner=runner,
        which=lambda binary: "/usr/bin/claude" if binary == "claude" else None,
    )
    daemon._runner = runner
    return daemon


def call(daemon, method, path, body=None, authed=True):
    handler = FakeHandler(body=body, authed=authed)
    handled = handle(daemon, handler, method, path)
    assert handled is True, f"{method} {path} not handled"
    return handler.last


def test_plugins_routes_list_and_detail():
    daemon = make_daemon()

    code, payload = call(daemon, "GET", "/api/plugins", authed=False)
    assert code == 401

    code, payload = call(daemon, "GET", "/api/plugins")
    assert code == 200
    assert len(payload["apps"]) == 7
    assert len(payload["cli"]) == 7
    claude_app = next(item for item in payload["apps"] if item["app_id"] == "claude")
    assert claude_app["cli_installed"] is True
    assert claude_app["plugins"][0]["id"] == "hello"

    code, payload = call(daemon, "GET", "/api/plugins/claude")
    assert code == 200
    assert payload["ok"] is True
    assert payload["cli_installed"] is True
    assert payload["plugins"][0]["name"] == "Hello Plugin"

    code, payload = call(daemon, "GET", "/api/plugins/codex")
    assert code == 200
    assert payload["cli_installed"] is False
    assert payload["plugins"] == []

    code, payload = call(daemon, "GET", "/api/plugins/unknown")
    assert code == 404
    assert payload["error"] == "plugin_app_not_found"


def test_plugins_routes_action_validation_and_failure():
    daemon = make_daemon()
    runner = daemon._runner

    code, payload = call(
        daemon,
        "POST",
        "/api/plugins/claude/action",
        {"action": "install", "target": "hello"},
        authed=False,
    )
    assert code == 401

    code, payload = call(
        daemon, "POST", "/api/plugins/claude/action", {"action": "install", "target": "hello"}
    )
    assert code == 200
    assert payload["ok"] is True
    assert payload["action"] == "install"
    assert payload["target"] == "hello"
    assert runner.calls[-1] == ["claude", "plugin", "install", "hello"]

    runner.fail_action = True
    code, payload = call(
        daemon, "POST", "/api/plugins/codex/action", {"action": "disable", "target": "p1"}
    )
    assert code == 200
    assert payload["ok"] is False
    assert payload["returncode"] == 1
    assert payload["stderr"] == "nope"

    code, payload = call(
        daemon, "POST", "/api/plugins/claude/action", {"action": "explode", "target": "x"}
    )
    assert code == 400
    assert "error" in payload

    code, payload = call(
        daemon, "POST", "/api/plugins/claude/action", {"action": "install", "target": "-bad"}
    )
    assert code == 400

    code, payload = call(
        daemon, "POST", "/api/plugins/claude/action", {"action": "install"}
    )
    assert code == 400

    code, payload = call(
        daemon, "POST", "/api/plugins/claude/action", ["not", "object"]
    )
    assert code == 400

    code, payload = call(
        daemon, "POST", "/api/plugins/unknown/action", {"action": "install", "target": "x"}
    )
    assert code == 404
    assert payload["error"] == "plugin_app_not_found"
