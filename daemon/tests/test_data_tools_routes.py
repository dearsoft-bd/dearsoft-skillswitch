from __future__ import annotations

import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from dearsoft_skillsd.data_tools_routes import handle  # noqa: E402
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
    def __init__(self, store):
        self.store = store
        self._data_clock = lambda: 1700000000.0


def call(daemon, method, path, body=None, authed=True):
    handler = FakeHandler(body=body, authed=authed)
    handled = handle(daemon, handler, method, path)
    assert handled is True, f"{method} {path} not handled"
    return handler.last


def test_data_routes_info_export_and_import(tmp_path):
    store = Store(tmp_path / "db.sqlite")
    store.upsert_provider(
        {
            "id": "p1",
            "display_name": "Relay",
            "protocol": "openai",
            "tier": "standard",
            "base_url": "https://api.example.com",
        }
    )
    daemon = FakeDaemon(store)

    assert call(daemon, "GET", "/api/data/info", authed=False) == (
        401,
        {"error": "missing_bearer"},
    )
    code, info = call(daemon, "GET", "/api/data/info")
    assert code == 200
    assert info["ok"] is True
    assert info["sql_export_secrets_redacted"] is True

    code, exported = call(daemon, "GET", "/api/data/sql/export?include_usage=1")
    assert code == 200
    assert exported["format"] == "sql"
    assert "providers" in exported["sql"]

    code, exported2 = call(daemon, "POST", "/api/data/sql/export", {"include_usage": False})
    assert code == 200
    assert exported2["ok"] is True
    assert exported2["secrets_redacted"] is True

    code, dry = call(daemon, "POST", "/api/data/sql/import", {"sql": exported["sql"], "dry_run": True})
    assert code == 200
    assert dry["dry_run"] is True
    assert dry["imported"] is False
    code, applied = call(daemon, "POST", "/api/data/sql/import", {"sql": exported["sql"]})
    assert code == 200
    assert applied["imported"] is True
    assert applied["safety_backup"] is not None

    assert call(daemon, "POST", "/api/data/sql/import", {"sql": "DROP TABLE providers;"})[0] == 400
    assert call(daemon, "POST", "/api/data/sql/import", {"sql": 123})[0] == 400
    assert call(daemon, "POST", "/api/data/sql/import", ["bad"])[0] == 400
    assert handle(daemon, FakeHandler(), "GET", "/api/data/unknown") is False


def test_data_routes_backup_crud_settings_and_restore(tmp_path):
    store = Store(tmp_path / "db.sqlite")
    store.upsert_provider(
        {
            "id": "p1",
            "display_name": "Before",
            "protocol": "openai",
            "tier": "standard",
            "base_url": "https://api.example.com",
        }
    )
    daemon = FakeDaemon(store)

    code, listing = call(daemon, "GET", "/api/data/db-backups")
    assert code == 200
    assert listing["backups"] == []
    assert listing["settings"]["retention_count"] == 10

    code, created = call(daemon, "POST", "/api/data/db-backups", {"label": "manual"})
    assert code == 200
    backup = created["backup"]
    assert backup["label"] == "manual"
    backup_id = backup["id"]

    code, listing = call(daemon, "GET", "/api/data/db-backups")
    assert len(listing["backups"]) == 1
    assert listing["backups"][0]["id"] == backup_id

    code, renamed = call(
        daemon,
        "POST",
        f"/api/data/db-backups/{backup_id}/rename",
        {"label": "renamed"},
    )
    assert code == 200
    renamed_id = renamed["backup"]["id"]
    assert renamed_id.endswith("-renamed.sqlite3")

    store.upsert_provider(
        {
            "id": "p1",
            "display_name": "After",
            "protocol": "openai",
            "tier": "standard",
            "base_url": "https://api.example.com",
        }
    )
    code, restored = call(daemon, "POST", f"/api/data/db-backups/{renamed_id}/restore")
    assert code == 200
    assert restored["restored"] == renamed_id
    assert restored["safety_backup"]["label"] == "pre-restore"
    assert store.list_providers()[0]["display_name"] == "Before"

    code, settings = call(
        daemon,
        "PUT",
        "/api/data/db-backups/settings",
        {"auto_interval_hours": 12, "retention_count": 5},
    )
    assert code == 200
    assert settings["auto_interval_hours"] == 12
    assert settings["retention_count"] == 5
    assert call(daemon, "PUT", "/api/data/db-backups/settings", {"retention_count": 0})[0] == 400
    assert call(daemon, "PUT", "/api/data/db-backups/settings", ["bad"])[0] == 400

    assert call(daemon, "DELETE", "/api/data/db-backups/20990101-000000-missing.sqlite3") == (
        404,
        {"error": "backup_not_found"},
    )
    assert call(daemon, "DELETE", "/api/data/db-backups/..%2Fescape.sqlite3")[0] == 400
    assert call(daemon, "POST", "/api/data/db-backups/20990101-000000-missing.sqlite3/restore") == (
        404,
        {"error": "backup_not_found"},
    )
    assert call(daemon, "POST", f"/api/data/db-backups/{renamed_id}/restore", authed=False)[0] == 401

    code, deleted = call(daemon, "DELETE", f"/api/data/db-backups/{renamed_id}")
    assert code == 200
    assert deleted["deleted"] == renamed_id
    assert handle(daemon, FakeHandler(), "PATCH", "/api/data/db-backups") is False
