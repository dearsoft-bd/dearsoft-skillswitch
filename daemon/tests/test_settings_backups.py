from __future__ import annotations

import json
import sqlite3
import stat
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from dearsoft_skillsd.backup_service import BackupService  # noqa: E402
from dearsoft_skillsd.m0_routes import handle  # noqa: E402
from dearsoft_skillsd.settings import (  # noqa: E402
    FEATURE_FLAGS,
    SETTINGS_DEFAULTS,
    SettingsService,
)
from dearsoft_skillsd.store import Store  # noqa: E402


def _add_provider(store: Store, provider_id: str, name: str) -> None:
    store.upsert_provider(
        {
            "id": provider_id,
            "display_name": name,
            "protocol": "openai-compatible",
            "tier": "standard",
            "base_url": "https://api.example.test/v1",
            "default_model": "model-a",
            "models": ["model-a"],
        }
    )


# ------------------------------------------------------------------ settings


def test_settings_defaults_update_and_persist(tmp_path):
    db_path = tmp_path / "db.sqlite"
    store = Store(db_path)
    service = SettingsService(store)

    initial = service.payload()
    assert set(initial["settings"]) == set(SETTINGS_DEFAULTS)
    assert set(initial["feature_flags"]) == set(FEATURE_FLAGS)
    assert initial["settings"]["theme"] == "system"
    assert initial["settings"]["language"] == "en"
    assert initial["feature_flags"]["gateway_v2"] is False

    updated = service.update(
        {
            "settings": {
                "theme": "dark",
                "language": "bn",
                "backup_retention": 20,
                "backup_auto_interval_hours": 24,
                "record_request_usage": False,
                "sidebar_hidden_apps": ["qoder", "zcode"],
            },
            "feature_flags": {"gateway_v2": True, "accounts": True},
        }
    )
    assert updated["settings"]["theme"] == "dark"
    assert updated["settings"]["language"] == "bn"
    assert updated["settings"]["backup_retention"] == 20
    assert updated["settings"]["backup_auto_interval_hours"] == 24
    assert updated["settings"]["record_request_usage"] is False
    assert updated["settings"]["sidebar_hidden_apps"] == ["qoder", "zcode"]
    assert updated["feature_flags"]["gateway_v2"] is True
    assert updated["feature_flags"]["accounts"] is True
    assert updated["feature_flags"]["sessions"] is False

    reopened = SettingsService(Store(db_path)).payload()
    assert reopened["settings"]["theme"] == "dark"
    assert reopened["settings"]["language"] == "bn"
    assert reopened["feature_flags"]["gateway_v2"] is True


@pytest.mark.parametrize(
    "bad_body",
    [
        "not-a-dict",
        {"settings": {"theme": "neon"}},
        {"settings": {"language": "xx"}},
        {"settings": {"backup_retention": 2}},
        {"settings": {"backup_retention": 51}},
        {"settings": {"backup_auto_interval_hours": 7}},
        {"settings": {"close_to_tray": "yes"}},
        {"settings": {"backup_retention": True}},
        {"settings": {"sidebar_hidden_apps": ["ok", 5]}},
        {"settings": {"unknown_key": 1}},
        {"feature_flags": {"nope": True}},
        {"feature_flags": {"gateway_v2": "true"}},
        {"other": {}},
        {"settings": []},
        {"feature_flags": []},
    ],
)
def test_settings_validation_rejects_bad_input(tmp_path, bad_body):
    service = SettingsService(Store(tmp_path / "db.sqlite"))
    with pytest.raises(ValueError):
        service.update(bad_body)
    # rejected update must not partially persist
    assert service.get_settings()["theme"] == "system"
    assert service.get_feature_flags()["gateway_v2"] is False


# --------------------------------------------------------------- app settings


def test_app_list_and_settings_override(tmp_path):
    db_path = tmp_path / "db.sqlite"
    service = SettingsService(Store(db_path))
    home = tmp_path / "home"
    (home / ".claude").mkdir(parents=True)
    base = dict(home=home, platform="linux", env={})

    apps = service.list_apps(**base)
    assert len(apps) == 19
    claude = next(item for item in apps if item["id"] == "claude")
    codex = next(item for item in apps if item["id"] == "codex")
    assert claude["installed"] is True
    assert codex["installed"] is False
    assert claude["config_dir"] == str(home / ".claude")
    assert claude["default_config_dir"] == str(home / ".claude")
    assert claude["config_dir_overridden"] is False
    assert claude["config_files"] == [
        {
            "name": "settings.json",
            "path": str(home / ".claude" / "settings.json"),
            "exists": False,
        }
    ]
    assert claude["capabilities"]["route_mode"] is True

    custom = tmp_path / "custom-claude"
    custom.mkdir()
    updated = service.set_app_settings(
        "claude",
        {
            "config_dir": str(custom),
            "hidden": True,
            "sort_order": 3,
            "options": {"skipFirstRun": True, "syncExtension": False},
        },
        **base,
    )
    assert updated["config_dir"] == str(custom)
    assert updated["config_dir_overridden"] is True
    assert updated["installed"] is True
    assert updated["hidden"] is True
    assert updated["sort_order"] == 3
    assert updated["options"] == {"skipFirstRun": True, "syncExtension": False}

    reopened = SettingsService(Store(db_path))
    persisted = reopened.app_settings_payload("claude", **base)
    assert persisted["config_dir"] == str(custom)
    assert persisted["hidden"] is True
    assert persisted["options"] == {"skipFirstRun": True, "syncExtension": False}

    cleared = reopened.set_app_settings("claude", {"config_dir": None}, **base)
    assert cleared["config_dir"] == str(home / ".claude")
    assert cleared["config_dir_overridden"] is False
    assert cleared["hidden"] is True
    assert cleared["options"] == {"skipFirstRun": True, "syncExtension": False}
    assert cleared["sort_order"] == 3

    tilde = reopened.set_app_settings("codex", {"config_dir": "~/alt-codex"}, **base)
    assert tilde["config_dir"] == str(home / "alt-codex")
    assert tilde["config_dir_overridden"] is True


@pytest.mark.parametrize(
    "bad_body",
    [
        "not-a-dict",
        {"config_dir": "relative/path"},
        {"config_dir": 123},
        {"hidden": "yes"},
        {"sort_order": -1},
        {"sort_order": 1001},
        {"sort_order": True},
        {"options": ["not", "a", "dict"]},
        {"options": {"bad": object()}},
        {"unknown": 1},
    ],
)
def test_app_settings_validation_rejects_bad_input(tmp_path, bad_body):
    service = SettingsService(Store(tmp_path / "db.sqlite"))
    with pytest.raises(ValueError):
        service.set_app_settings(
            "claude", bad_body, home=tmp_path, platform="linux", env={}
        )


def test_app_settings_unknown_app_raises(tmp_path):
    service = SettingsService(Store(tmp_path / "db.sqlite"))
    with pytest.raises(KeyError):
        service.app_settings_payload("no-such-app")
    with pytest.raises(KeyError):
        service.set_app_settings("no-such-app", {"hidden": True})


# -------------------------------------------------------------------- backups


def test_backup_create_restore_delete(tmp_path):
    db_path = tmp_path / "db.sqlite"
    store = Store(db_path)
    _add_provider(store, "p1", "Original")
    service = BackupService(store)

    backup = service.create_db_backup("unit")
    assert backup["kind"] == "db"
    assert backup["exists"] is True
    path = Path(backup["path"])
    assert path.exists()
    assert path.parent == tmp_path / "backups" / "db"
    assert stat.S_IMODE(path.stat().st_mode) == 0o600
    assert stat.S_IMODE((tmp_path / "backups").stat().st_mode) == 0o700
    assert stat.S_IMODE((tmp_path / "backups" / "db").stat().st_mode) == 0o700
    assert backup["size_bytes"] == path.stat().st_size
    assert backup["meta"]["label"] == "unit"

    _add_provider(store, "p2", "Added after backup")
    assert {p["id"] for p in store.list_providers()} == {"p1", "p2"}

    result = service.restore_backup(backup["id"])
    assert result["ok"] is True
    assert result["restored"]["id"] == backup["id"]
    safety = result["safety_backup"]
    assert safety["id"] != backup["id"]
    assert {p["id"] for p in store.list_providers()} == {"p1"}

    safety_conn = sqlite3.connect(str(safety["path"]))
    try:
        count = safety_conn.execute("SELECT COUNT(*) FROM providers").fetchone()[0]
        assert count == 2
    finally:
        safety_conn.close()

    listed = service.list_backups()
    assert {item["id"] for item in listed} == {backup["id"], safety["id"]}
    assert [item["id"] for item in service.list_backups(kind="db")] == [
        item["id"] for item in listed
    ]

    assert service.delete_backup(backup["id"]) is True
    assert service.delete_backup(backup["id"]) is False
    assert not path.exists()
    assert [item["id"] for item in service.list_backups()] == [safety["id"]]


def test_backup_restore_missing_and_invalid(tmp_path):
    store = Store(tmp_path / "db.sqlite")
    service = BackupService(store)
    with pytest.raises(KeyError):
        service.restore_backup("backup-missing")

    backup = service.create_db_backup("corrupt")
    Path(backup["path"]).write_bytes(b"not a sqlite database")
    with pytest.raises(ValueError):
        service.restore_backup(backup["id"])


def test_backup_prune_keeps_newest(tmp_path):
    store = Store(tmp_path / "db.sqlite")
    service = BackupService(store)
    made = [service.create_db_backup(f"b{i}") for i in range(4)]
    assert service.prune(keep=2) == 2
    remaining = service.list_backups()
    assert len(remaining) == 2
    assert {item["id"] for item in remaining} == {made[-1]["id"], made[-2]["id"]}
    with pytest.raises(ValueError):
        service.prune(keep=0)


# --------------------------------------------------------------------- routes


class FakeHandler:
    def __init__(self, body=None, authed: bool = True):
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
        self._settings = SettingsService(store)
        self._backups = BackupService(store)

    def settings_service(self):
        return self._settings

    def backup_service(self):
        return self._backups


def test_route_dispatch_settings_apps_backups(tmp_path):
    store = Store(tmp_path / "db.sqlite")
    daemon = FakeDaemon(store)

    handler = FakeHandler(authed=False)
    assert handle(daemon, handler, "GET", "/api/settings") is True
    assert handler.last[0] == 401

    handler = FakeHandler()
    assert handle(daemon, handler, "GET", "/api/settings") is True
    assert handler.last[0] == 200
    assert handler.last[1]["settings"]["theme"] == "system"
    assert "feature_flags" in handler.last[1]

    handler = FakeHandler({"settings": {"theme": "dark"}})
    assert handle(daemon, handler, "PUT", "/api/settings") is True
    assert handler.last[0] == 200
    assert handler.last[1]["settings"]["theme"] == "dark"

    handler = FakeHandler({"settings": {"theme": "nope"}})
    assert handle(daemon, handler, "PUT", "/api/settings") is True
    assert handler.last[0] == 400

    handler = FakeHandler()
    assert handle(daemon, handler, "GET", "/api/apps") is True
    assert handler.last[0] == 200
    assert len(handler.last[1]["apps"]) == 19

    handler = FakeHandler()
    assert handle(daemon, handler, "GET", "/api/apps/claude/settings") is True
    assert handler.last[0] == 200
    assert handler.last[1]["id"] == "claude"

    handler = FakeHandler()
    assert handle(daemon, handler, "GET", "/api/apps/nope/settings") is True
    assert handler.last[0] == 404

    handler = FakeHandler({"hidden": True})
    assert handle(daemon, handler, "PUT", "/api/apps/claude/settings") is True
    assert handler.last[0] == 200
    assert handler.last[1]["hidden"] is True

    handler = FakeHandler({"label": "route-test"})
    assert handle(daemon, handler, "POST", "/api/backups") is True
    assert handler.last[0] == 200
    backup_id = handler.last[1]["backup"]["id"]

    handler = FakeHandler()
    assert handle(daemon, handler, "GET", "/api/backups") is True
    assert handler.last[0] == 200
    assert any(item["id"] == backup_id for item in handler.last[1]["backups"])

    handler = FakeHandler()
    assert handle(daemon, handler, "POST", f"/api/backups/{backup_id}/restore") is True
    assert handler.last[0] == 200
    assert handler.last[1]["ok"] is True

    handler = FakeHandler()
    assert handle(daemon, handler, "DELETE", f"/api/backups/{backup_id}") is True
    assert handler.last[0] == 200

    handler = FakeHandler()
    assert handle(daemon, handler, "DELETE", f"/api/backups/{backup_id}") is True
    assert handler.last[0] == 404

    handler = FakeHandler()
    assert handle(daemon, handler, "GET", "/api/nope") is False
    assert handle(daemon, handler, "PUT", "/api/nope") is False
    assert handle(daemon, handler, "POST", "/api/nope") is False
    assert handle(daemon, handler, "DELETE", "/api/nope") is False
