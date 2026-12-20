from __future__ import annotations

import sys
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


class FakeDaemon:
    def __init__(self, store, home):
        self.store = store
        self.vault = None
        self.home = home
        self.platform = "linux"
        self.env = {}
        self.backup_root = home / "backups"


def make_daemon(tmp_path):
    home = tmp_path / "home"
    home.mkdir(parents=True, exist_ok=True)
    store = Store(tmp_path / "db.sqlite")
    return FakeDaemon(store, home)


def call(daemon, method, path, body=None, authed=True):
    handler = FakeHandler(body=body, authed=authed)
    handled = handle(daemon, handler, method, path)
    assert handled is True, f"{method} {path} not handled"
    return handler.last


def test_workspace_routes_files_daily_and_hermes_memory(tmp_path):
    daemon = make_daemon(tmp_path)

    code, payload = call(daemon, "GET", "/api/workspace", authed=False)
    assert code == 401
    code, payload = call(daemon, "GET", "/api/workspace")
    assert code == 200
    assert len(payload["files"]) == 9
    assert payload["workspace_dir"].endswith(".openclaw/workspace")

    code, payload = call(daemon, "GET", "/api/workspace/files/AGENTS.md")
    assert code == 200
    assert payload["exists"] is False
    code, payload = call(daemon, "GET", "/api/workspace/files/bad.md")
    assert code == 400

    code, payload = call(
        daemon, "PUT", "/api/workspace/files/AGENTS.md", {"content": "# Agents\nHello"}
    )
    assert code == 200
    assert payload["ok"] is True
    assert payload["created"] is True
    code, payload = call(daemon, "GET", "/api/workspace/files/AGENTS.md")
    assert payload["exists"] is True
    assert payload["content"] == "# Agents\nHello"
    code, payload = call(daemon, "PUT", "/api/workspace/files/AGENTS.md", {"content": 5})
    assert code == 400
    code, payload = call(daemon, "PUT", "/api/workspace/files/AGENTS.md", {})
    assert code == 400
    code, payload = call(
        daemon, "PUT", "/api/workspace/files/AGENTS.md", {"content": "x"}, authed=False
    )
    assert code == 401

    code, payload = call(daemon, "GET", "/api/workspace/daily-memory")
    assert code == 200
    assert payload["files"] == []

    code, payload = call(
        daemon,
        "PUT",
        "/api/workspace/daily-memory/2026-04-01.md",
        {"content": "Daily alpha note"},
    )
    assert code == 200
    assert payload["ok"] is True
    code, payload = call(
        daemon, "PUT", "/api/workspace/daily-memory/notes.md", {"content": "bad"}
    )
    assert code == 400

    code, payload = call(daemon, "GET", "/api/workspace/daily-memory/2026-04-01.md")
    assert code == 200
    assert payload["content"] == "Daily alpha note"
    code, payload = call(daemon, "GET", "/api/workspace/daily-memory/search?q=alpha")
    assert code == 200
    assert len(payload["results"]) == 1
    assert payload["results"][0]["filename"] == "2026-04-01.md"

    code, payload = call(
        daemon, "DELETE", "/api/workspace/daily-memory/2026-04-01.md", authed=False
    )
    assert code == 401
    code, payload = call(daemon, "DELETE", "/api/workspace/daily-memory/2026-04-01.md")
    assert code == 200
    assert payload["deleted"] is True
    code, payload = call(daemon, "DELETE", "/api/workspace/daily-memory/2026-04-01.md")
    assert code == 200
    assert payload["deleted"] is False

    code, payload = call(daemon, "GET", "/api/workspace/hermes/memory")
    assert code == 200
    assert payload["files"]["memory"]["filename"] == "MEMORY.md"
    assert payload["files"]["user"]["filename"] == "USER.md"
    assert payload["files"]["memory"]["char_limit"] == 2200

    code, payload = call(daemon, "GET", "/api/workspace/hermes/memory/memory")
    assert code == 200
    assert payload["kind"] == "memory"
    assert payload["exists"] is False

    code, payload = call(
        daemon,
        "PUT",
        "/api/workspace/hermes/memory/memory",
        {"content": "Hermes memory route", "enabled": False, "limit": 2000},
    )
    assert code == 200
    assert payload["ok"] is True
    assert payload["content"] == "Hermes memory route"
    assert payload["enabled"] is False
    assert payload["char_limit"] == 2000

    code, payload = call(daemon, "GET", "/api/workspace/hermes/memory/nope")
    assert code == 400
    code, payload = call(
        daemon, "PUT", "/api/workspace/hermes/memory/user", {"enabled": "no"}
    )
    assert code == 400
    code, payload = call(
        daemon, "PUT", "/api/workspace/hermes/memory/user", ["bad"]
    )
    assert code == 400
    code, payload = call(daemon, "PUT", "/api/workspace/hermes/memory/user", {}, authed=False)
    assert code == 401

    code, payload = call(daemon, "GET", "/api/workspace/hermes")
    assert code == 200
    assert payload["files"]["memory"]["content"] == "Hermes memory route"
    assert payload["files"]["user"]["content"] == ""
