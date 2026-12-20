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


def test_prompt_routes_crud_enable_copy_import_and_current(tmp_path):
    daemon = make_daemon(tmp_path)
    home = daemon.home

    code, payload = call(daemon, "GET", "/api/prompts", authed=False)
    assert code == 401
    code, payload = call(daemon, "GET", "/api/prompts")
    assert code == 200
    assert payload["prompts"] == []
    assert len(payload["targets"]) == 17
    assert any(app["id"] == "claude" for app in payload["apps"])

    code, payload = call(
        daemon,
        "POST",
        "/api/prompts",
        {
            "app_id": "claude",
            "name": "Rules",
            "description": "Main",
            "content": "Be helpful and concise.",
        },
    )
    assert code == 200
    prompt = payload["prompt"]
    prompt_id = prompt["id"]
    assert prompt["enabled"] is False

    code, payload = call(
        daemon, "GET", f"/api/prompts?app=claude&query=concise"
    )
    assert code == 200
    assert [item["id"] for item in payload["prompts"]] == [prompt_id]

    code, payload = call(
        daemon, "GET", "/api/prompts/current?app=claude"
    )
    assert code == 200
    assert payload["exists"] is False

    code, payload = call(daemon, "POST", f"/api/prompts/{prompt_id}/enable", {})
    assert code == 200
    assert payload["ok"] is True
    claude_file = home / ".claude" / "CLAUDE.md"
    assert claude_file.read_text(encoding="utf-8") == "Be helpful and concise."

    code, payload = call(
        daemon, "GET", "/api/prompts/current?app=claude"
    )
    assert code == 200
    assert payload["exists"] is True
    assert payload["matches_managed"] is True
    assert payload["managed_prompt_id"] == prompt_id

    code, payload = call(
        daemon,
        "PUT",
        f"/api/prompts/{prompt_id}",
        {"content": "Updated rules."},
    )
    assert code == 200
    assert payload["ok"] is True
    assert claude_file.read_text(encoding="utf-8") == "Updated rules."

    code, payload = call(
        daemon,
        "POST",
        f"/api/prompts/{prompt_id}/copy",
        {"apps": ["codex", "gemini"]},
    )
    assert code == 200
    assert [item["app_id"] for item in payload["created"]] == ["codex", "gemini"]
    assert payload["created"][0]["source"] == "copy"

    codex_file = home / ".codex" / "AGENTS.md"
    codex_file.parent.mkdir(parents=True, exist_ok=True)
    codex_file.write_text("Existing codex prompt\n", encoding="utf-8")
    code, payload = call(
        daemon,
        "POST",
        "/api/prompts/import-current",
        {"app_id": "codex", "name": "Imported codex"},
    )
    assert code == 200
    assert payload["prompt"]["source"] == "imported"
    assert payload["prompt"]["content"] == "Existing codex prompt\n"

    code, payload = call(daemon, "POST", f"/api/prompts/{prompt_id}/disable", {})
    assert code == 200
    assert payload["removed_file"] is True
    assert claude_file.exists() is False

    code, payload = call(daemon, "GET", f"/api/prompts/{prompt_id}")
    assert code == 200
    assert payload["id"] == prompt_id
    code, payload = call(daemon, "DELETE", f"/api/prompts/{prompt_id}")
    assert code == 200
    assert payload["ok"] is True
    code, payload = call(daemon, "GET", f"/api/prompts/{prompt_id}")
    assert code == 404

    code, payload = call(
        daemon, "POST", "/api/prompts/import-current", {"app_id": "hermes"}
    )
    assert code == 404
    assert payload["error"] == "prompt_file_not_found"
    code, payload = call(
        daemon, "POST", "/api/prompts", {"app_id": "claude-desktop", "name": "x"}
    )
    assert code == 400
    code, payload = call(daemon, "GET", "/api/prompts/current")
    assert code == 400
    code, payload = call(daemon, "GET", "/api/prompts/current?app=nope")
    assert code == 404
