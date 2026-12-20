from __future__ import annotations

import os
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from dearsoft_skillsd.data_tools import (  # noqa: E402
    DataToolsError,
    DataToolsService,
    split_sql_statements,
)
from dearsoft_skillsd.store import Store  # noqa: E402

import pytest  # noqa: E402


def seed_provider(store, provider_id="p1", name="Acme Relay"):
    store.upsert_provider(
        {
            "id": provider_id,
            "display_name": name,
            "protocol": "openai",
            "tier": "standard",
            "base_url": "https://api.example.com",
            "default_model": "gpt-5.2",
            "keyring_ref": "provider/p1",
            "enabled": True,
        }
    )


def test_sql_export_includes_schema_rows_and_redacts_secret_columns(tmp_path):
    store = Store(tmp_path / "db.sqlite")
    seed_provider(store, "p1", "O'Reilly Relay")
    store._conn.execute(
        "CREATE TABLE demo_secrets (id TEXT PRIMARY KEY, api_key TEXT, label TEXT)"
    )
    store._conn.execute(
        "INSERT INTO demo_secrets (id, api_key, label) VALUES ('d1', 'sk-raw-secret-999', 'Demo')"
    )
    store._conn.commit()
    service = DataToolsService(store, clock=lambda: 1700000000.0)
    result = service.export_sql()
    assert result["ok"] is True
    assert result["format"] == "sql"
    assert result["secrets_redacted"] is True
    assert result["filename"] == "dearsoft-skillswitch-export.sql"
    sql = result["sql"]
    assert "sk-raw-secret-999" not in sql
    assert "CREATE TABLE IF NOT EXISTS demo_secrets" in sql
    assert "O''Reilly Relay" in sql
    assert "INSERT OR REPLACE INTO \"demo_secrets\"" in sql
    assert "'Demo'" in sql
    assert "NULL" in sql
    assert {"table": "demo_secrets", "column": "api_key"} in result["redacted_columns"]
    assert "BEGIN TRANSACTION" not in sql and "COMMIT" not in sql
    assert result["size_bytes"] == len(sql.encode("utf-8"))
    assert result["row_count"] >= 2
    assert result["table_count"] >= 2
    assert isinstance(result["skipped_tables"], list)


def test_sql_import_dry_run_roundtrip_and_safety_backup(tmp_path):
    source = Store(tmp_path / "source" / "db.sqlite")
    seed_provider(source, "p1", "O'Reilly Relay")
    source._conn.execute("CREATE TABLE demo_secrets (id TEXT PRIMARY KEY, api_key TEXT, label TEXT)")
    source._conn.execute(
        "INSERT INTO demo_secrets (id, api_key, label) VALUES ('d1', 'sk-raw-secret-999', 'Demo')"
    )
    source._conn.commit()
    exported = DataToolsService(source, clock=lambda: 1700000000.0).export_sql()

    target = Store(tmp_path / "target" / "db.sqlite")
    service = DataToolsService(target, clock=lambda: 1700000100.0)
    dry = service.import_sql(exported["sql"], dry_run=True)
    assert dry["ok"] is True
    assert dry["dry_run"] is True
    assert dry["imported"] is False
    assert dry["statement_count"] >= 3
    assert "providers" in dry["tables"]
    assert "demo_secrets" in dry["tables"]
    assert dry["safety_backup"] is None
    assert target.list_providers() == []
    assert service.list_backups() == []

    applied = service.import_sql(exported["sql"])
    assert applied["ok"] is True
    assert applied["imported"] is True
    assert applied["dry_run"] is False
    assert applied["safety_backup"] is not None
    assert applied["safety_backup"]["label"] == "pre-sql-import"
    providers = target.list_providers()
    assert len(providers) == 1
    assert providers[0]["display_name"] == "O'Reilly Relay"
    row = target._conn.execute("SELECT api_key, label FROM demo_secrets WHERE id='d1'").fetchone()
    assert row["api_key"] is None
    assert row["label"] == "Demo"
    assert any(b["label"] == "pre-sql-import" for b in service.list_backups())


def test_sql_import_rejects_disallowed_statements_and_bad_sql(tmp_path):
    store = Store(tmp_path / "db.sqlite")
    service = DataToolsService(store)
    bad_scripts = [
        "DROP TABLE providers;",
        "DELETE FROM providers;",
        "UPDATE providers SET enabled=0;",
        "PRAGMA table_info(providers);",
        "ATTACH DATABASE '/tmp/x.db' AS x;",
        "BEGIN TRANSACTION;",
        "CREATE TRIGGER trg AFTER INSERT ON providers BEGIN SELECT 1; END;",
        "CREATE VIEW v AS SELECT 1;",
        "INSERT INTO providers (id) VALUES ('x'); DROP TABLE providers;",
        "INSERT INTO providers (id) VALUES ('unterminated);",
        "",
        "   -- only comment\n",
    ]
    for script in bad_scripts:
        with pytest.raises(DataToolsError):
            service.import_sql(script)
    with pytest.raises(DataToolsError):
        service.import_sql("INSERT INTO missing_table (x) VALUES (1);")
    with pytest.raises(DataToolsError):
        service.import_sql(None)
    with pytest.raises(DataToolsError):
        service.import_sql("x" * (10 * 1024 * 1024 + 1))

    statements = split_sql_statements(
        "INSERT INTO t VALUES ('a;b', \"c;d\"); -- trailing ; comment\n"
        "/* block ; comment */ INSERT INTO t VALUES ('it''s;ok');"
    )
    assert len(statements) == 2
    assert "a;b" in statements[0]
    assert "it''s;ok" in statements[1]


def test_db_backup_create_list_rename_delete_and_permissions(tmp_path):
    store = Store(tmp_path / "db.sqlite")
    seed_provider(store)
    now = [1700000000.0]
    service = DataToolsService(store, clock=lambda: now[0])
    first = service.create_backup("manual")["backup"]
    assert first["label"] == "manual"
    assert first["id"].endswith("-manual.sqlite3")
    assert first["size_bytes"] > 0
    backup_dir = tmp_path / "db-backups"
    assert backup_dir.is_dir()
    if os.name != "nt":
        assert (backup_dir.stat().st_mode & 0o777) == 0o700
        assert ((backup_dir / first["id"]).stat().st_mode & 0o777) == 0o600

    now[0] += 60
    second = service.create_backup("evening/save")["backup"]
    assert second["label"] == "evening-save"
    backups = service.list_backups()
    assert len(backups) == 2
    assert backups[0]["id"] == second["id"]
    assert backups[1]["id"] == first["id"]

    renamed = service.rename_backup(second["id"], "renamed backup")["backup"]
    assert renamed["label"] == "renamed-backup"
    assert renamed["id"].endswith("-renamed-backup.sqlite3")
    assert service.list_backups()[0]["id"] == renamed["id"]

    service.delete_backup(first["id"])
    assert [b["id"] for b in service.list_backups()] == [renamed["id"]]
    with pytest.raises(KeyError):
        service.delete_backup(first["id"])
    with pytest.raises(DataToolsError):
        service.delete_backup("../escape.sqlite3")
    with pytest.raises(DataToolsError):
        service.rename_backup(renamed["id"], "...")
    with pytest.raises(KeyError):
        service.restore_backup("20990101-000000-missing.sqlite3")


def test_db_backup_restore_retention_settings_and_info(tmp_path):
    store = Store(tmp_path / "db.sqlite")
    seed_provider(store, "p1", "Original Name")
    now = [1700000000.0]
    service = DataToolsService(store, clock=lambda: now[0])
    first = service.create_backup("before")["backup"]
    store.upsert_provider(
        {
            "id": "p1",
            "display_name": "Changed Name",
            "protocol": "openai",
            "tier": "standard",
            "base_url": "https://api.example.com",
        }
    )
    assert store.list_providers()[0]["display_name"] == "Changed Name"
    result = service.restore_backup(first["id"])
    assert result["ok"] is True
    assert result["restored"] == first["id"]
    assert result["safety_backup"]["label"] == "pre-restore"
    assert store.list_providers()[0]["display_name"] == "Original Name"
    assert any(b["label"] == "pre-restore" for b in service.list_backups())

    defaults = service.get_backup_settings()
    assert defaults["auto_interval_hours"] == 0
    assert defaults["retention_count"] == 10
    with pytest.raises(DataToolsError):
        service.update_backup_settings({"unknown": 1})
    with pytest.raises(DataToolsError):
        service.update_backup_settings({"auto_interval_hours": 999})
    with pytest.raises(DataToolsError):
        service.update_backup_settings({"retention_count": 0})
    updated = service.update_backup_settings({"auto_interval_hours": 24, "retention_count": 2})
    assert updated["ok"] is True
    assert updated["auto_interval_hours"] == 24
    assert updated["retention_count"] == 2

    svc2 = DataToolsService(store, clock=lambda: now[0])
    for index in range(4):
        now[0] += 60
        svc2.create_backup(f"b{index}")
    backups = svc2.list_backups()
    assert len(backups) == 2
    assert svc2.get_backup_settings()["retention_count"] == 2

    info = svc2.info()
    assert info["ok"] is True
    assert info["db_name"] == "db.sqlite"
    assert info["table_count"] >= 1
    assert info["backup_count"] == 2
    assert info["sql_export_secrets_redacted"] is True
    assert info["data_dir"] == str(tmp_path)
