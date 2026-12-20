from __future__ import annotations

import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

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


def make_daemon(tmp_path):
    store = Store(tmp_path / "db.sqlite")
    vault = MemoryVault()
    home = tmp_path / "home"
    home.mkdir(parents=True, exist_ok=True)
    return FakeDaemon(store, vault, home, tmp_path)


def call(daemon, method, path, body=None, authed=True):
    handler = FakeHandler(body=body, authed=authed)
    handled = handle(daemon, handler, method, path)
    assert handled is True, f"{method} {path} not handled"
    return handler.last


def test_mcp_crud_bindings_sync_scan_import_and_delete(tmp_path):
    daemon = make_daemon(tmp_path)
    home = daemon.home

    code, payload = call(daemon, "GET", "/api/mcp", authed=False)
    assert code == 401
    code, payload = call(daemon, "GET", "/api/mcp")
    assert code == 200
    assert payload["servers"] == []
    assert len(payload["templates"]) == 5
    assert {item["id"] for item in payload["apps"]} == {
        "claude",
        "codex",
        "gemini",
        "grokbuild",
        "opencode",
        "hermes",
        "pi",
        "mcode",
    }
    code, payload = call(daemon, "GET", "/api/mcp/templates")
    assert code == 200
    assert len(payload["templates"]) == 5

    code, payload = call(
        daemon,
        "POST",
        "/api/mcp",
        {
            "template_id": "fetch",
            "name": "fetch",
            "bindings": {"claude": True},
        },
    )
    assert code == 200
    assert payload["ok"] is True
    server_id = payload["server"]["id"]
    assert payload["server"]["command"] == "uvx"
    assert payload["server"]["bindings"]["claude"]["enabled"] is True
    assert payload["sync"]["ok"] is True
    claude_file = home / ".claude.json"
    assert "fetch" in json.loads(claude_file.read_text(encoding="utf-8"))["mcpServers"]

    code, payload = call(daemon, "GET", f"/api/mcp/{server_id}")
    assert code == 200
    assert payload["name"] == "fetch"

    code, payload = call(
        daemon,
        "PUT",
        f"/api/mcp/{server_id}",
        {"args": ["mcp-server-fetch", "--json"]},
    )
    assert code == 200
    assert payload["ok"] is True
    assert payload["server"]["args"] == ["mcp-server-fetch", "--json"]
    entry = json.loads(claude_file.read_text(encoding="utf-8"))["mcpServers"]["fetch"]
    assert entry["args"] == ["mcp-server-fetch", "--json"]

    code, payload = call(
        daemon,
        "PUT",
        f"/api/mcp/{server_id}/bindings",
        {"app_id": "gemini", "enabled": True},
    )
    assert code == 200
    assert payload["bindings"]["gemini"]["enabled"] is True
    assert payload["sync"]["ok"] is True
    gemini_file = home / ".gemini" / "settings.json"
    assert "fetch" in json.loads(gemini_file.read_text(encoding="utf-8"))["mcpServers"]

    code, payload = call(daemon, "GET", f"/api/mcp/{server_id}/bindings")
    assert code == 200
    assert payload["bindings"]["claude"]["enabled"] is True

    code, payload = call(
        daemon,
        "POST",
        "/api/mcp/parse",
        {
            "config": '[mcp_servers.parsed]\ncommand = "uvx"\nargs = ["parsed-mcp"]\n'
        },
    )
    assert code == 200
    assert payload["servers"][0]["name"] == "parsed"

    code, payload = call(daemon, "POST", "/api/mcp/sync", {})
    assert code == 200
    assert payload["ok"] is True
    assert len(payload["results"]) == 8

    # Add an unmanaged server to Claude's config and discover it.
    claude_data = json.loads(claude_file.read_text(encoding="utf-8"))
    claude_data["mcpServers"]["manual"] = {
        "command": "manual-cmd",
        "args": [],
    }
    claude_file.write_text(json.dumps(claude_data), encoding="utf-8")
    code, payload = call(daemon, "GET", "/api/mcp/scan?app=claude")
    assert code == 200
    names = [item["name"] for item in payload["unmanaged"]]
    assert names == ["manual"]
    assert "fetch" in payload["managed"]

    code, payload = call(
        daemon, "POST", "/api/mcp/import-scan", {"app_id": "claude"}
    )
    assert code == 200
    assert payload["unmanaged"][0]["name"] == "manual"

    code, payload = call(
        daemon,
        "POST",
        "/api/mcp/import",
        {"app_id": "claude", "names": ["manual"]},
    )
    assert code == 200
    assert len(payload["created"]) == 1
    assert payload["created"][0]["name"] == "manual"

    code, payload = call(daemon, "POST", f"/api/mcp/{server_id}/test", {})
    assert code == 200
    assert payload["id"] == server_id
    assert payload["transport"] == "stdio"
    assert isinstance(payload["ok"], bool)

    code, payload = call(daemon, "DELETE", f"/api/mcp/{server_id}")
    assert code == 200
    assert payload["ok"] is True
    code, payload = call(daemon, "GET", f"/api/mcp/{server_id}")
    assert code == 404
    claude_after = json.loads(claude_file.read_text(encoding="utf-8"))
    assert "fetch" not in claude_after["mcpServers"]
    assert "manual" in claude_after["mcpServers"]

    code, payload = call(daemon, "POST", "/api/mcp", {"name": "bad name"})
    assert code == 400
    code, payload = call(daemon, "GET", "/api/mcp/unknown-id")
    assert code == 404
