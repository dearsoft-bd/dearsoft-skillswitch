from __future__ import annotations

import json
import os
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
    (home / ".claude" / "skills" / "alpha").mkdir(parents=True)
    (home / ".claude" / "skills" / "alpha" / "SKILL.md").write_text(
        "---\nname: Alpha\ndescription: Alpha skill\n---\n# Alpha\n",
        encoding="utf-8",
    )
    (home / ".claude" / "skills" / "beta").mkdir(parents=True)
    (home / ".claude" / "skills" / "beta" / "SKILL.md").write_text(
        "---\nname: Beta\ndescription: Beta skill\n---\n# Beta\n",
        encoding="utf-8",
    )
    return FakeDaemon(store, vault, home, tmp_path)


def call(daemon, method, path, body=None, authed=True):
    handler = FakeHandler(body=body, authed=authed)
    handled = handle(daemon, handler, method, path)
    assert handled is True, f"{method} {path} not handled"
    return handler.last


def test_skills_routes_local_import_bindings_sync_backup_restore(tmp_path):
    daemon = make_daemon(tmp_path)
    home = daemon.home

    code, payload = call(daemon, "GET", "/api/skills", authed=False)
    assert code == 401
    code, payload = call(daemon, "GET", "/api/skills")
    assert code == 200
    assert payload["skills"] == []
    assert len(payload["apps"]) == 17
    assert payload["settings"]["master_location"] == "center"

    code, payload = call(daemon, "GET", "/api/skills/local?app=claude")
    assert code == 200
    local_names = [item["dir_name"] for item in payload["apps"]["claude"]["skills"]]
    assert local_names == ["alpha", "beta"]

    code, payload = call(
        daemon,
        "POST",
        "/api/skills/import-local",
        {"app_id": "claude", "names": ["alpha"]},
    )
    assert code == 200
    assert payload["ok"] is True
    assert len(payload["created"]) == 1
    skill_id = payload["created"][0]["id"]
    assert (home / ".claude" / "skills" / "alpha").is_symlink()

    code, payload = call(daemon, "GET", "/api/skills?app=claude&query=alpha")
    assert code == 200
    assert [item["id"] for item in payload["skills"]] == [skill_id]
    assert payload["skills"][0]["bindings"]["claude"]["enabled"] is True

    code, payload = call(
        daemon,
        "PUT",
        f"/api/skills/{skill_id}/bindings",
        {"app_id": "gemini", "enabled": True, "sync_method": "copy"},
    )
    assert code == 200
    assert payload["ok"] is True
    assert payload["bindings"]["gemini"]["enabled"] is True
    assert payload["bindings"]["gemini"]["sync_method"] == "copy"
    assert payload["sync"]["ok"] is True
    gemini_target = home / ".gemini" / "skills" / "alpha"
    assert gemini_target.is_dir() and not gemini_target.is_symlink()

    code, payload = call(
        daemon, "PUT", "/api/skills/sync-settings", {"sync_method": "copy"}
    )
    assert code == 200
    assert payload["sync_method"] == "copy"
    code, payload = call(daemon, "GET", "/api/skills/sync-settings")
    assert code == 200
    assert payload["sync_method"] == "copy"

    code, payload = call(daemon, "POST", f"/api/skills/{skill_id}/sync", {})
    assert code == 200
    assert payload["ok"] is True

    code, payload = call(daemon, "POST", "/api/skills/resync", {})
    assert code == 200
    assert payload["ok"] is True

    code, payload = call(daemon, "GET", "/api/skills/backups")
    assert code == 200
    assert payload["backups"]

    code, payload = call(daemon, "POST", f"/api/skills/{skill_id}/uninstall", {})
    assert code == 200
    assert payload["ok"] is True
    assert payload["backups"]
    code, payload = call(daemon, "GET", f"/api/skills/{skill_id}")
    assert code == 404

    code, backups_payload = call(daemon, "GET", "/api/skills/backups")
    gemini_backups = [
        item for item in backups_payload["backups"] if item["app_id"] == "gemini"
    ]
    assert gemini_backups
    code, payload = call(
        daemon,
        "POST",
        f"/api/skills/backups/{gemini_backups[0]['id']}/restore",
        {},
    )
    assert code == 200
    assert payload["ok"] is True
    assert gemini_target.is_dir()

    code, payload = call(daemon, "POST", f"/api/skills/{skill_id}/sync", {})
    assert code == 404
    code, payload = call(
        daemon, "PUT", f"/api/skills/{skill_id}/bindings", {"app_id": "nope", "enabled": True}
    )
    assert code == 404
    code, payload = call(daemon, "POST", "/api/skills/import-local", {"app_id": "nope"})
    assert code == 400
    code, payload = call(daemon, "POST", "/api/skills/backups/sb-missing/restore", {})
    assert code == 404
