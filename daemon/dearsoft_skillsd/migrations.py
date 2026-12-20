"""Additive SQLite schema migrations for DearSoft SkillSwitch (M0-B).

The 1.8.x database is left untouched: every migration only creates new tables
or backfills rows into them. A pre-migration backup is written next to the
database before the first pending migration runs.
"""

from __future__ import annotations

import json
import os
import sqlite3
import time
from pathlib import Path
from typing import Any, Callable, Dict, Iterable, List, Optional, Sequence, Tuple

SCHEMA_VERSION = 3

SCHEMA_MIGRATIONS_SQL = """
CREATE TABLE IF NOT EXISTS schema_migrations (
    version    INTEGER PRIMARY KEY,
    name       TEXT NOT NULL,
    applied_at REAL NOT NULL
)
"""

# Migration 1: all v2 tables from the full CC Switch parity plan (section 6).
V2_TABLE_STATEMENTS: List[str] = [
    """
    CREATE TABLE IF NOT EXISTS app_settings (
        app_id      TEXT PRIMARY KEY,
        config_dir  TEXT,
        options_json TEXT NOT NULL DEFAULT '{}',
        hidden      INTEGER NOT NULL DEFAULT 0,
        sort_order  INTEGER NOT NULL DEFAULT 0,
        updated_at  REAL
    )
    """,
    """
    CREATE TABLE IF NOT EXISTS app_providers (
        id                 TEXT PRIMARY KEY,
        app_id             TEXT NOT NULL,
        provider_id        TEXT,
        kind               TEXT NOT NULL DEFAULT 'api_key',
        name               TEXT NOT NULL,
        notes              TEXT NOT NULL DEFAULT '',
        homepage           TEXT NOT NULL DEFAULT '',
        icon               TEXT,
        category           TEXT NOT NULL DEFAULT 'custom',
        preset_id          TEXT,
        preset_snapshot_json TEXT,
        sort_order         INTEGER NOT NULL DEFAULT 100,
        enabled            INTEGER NOT NULL DEFAULT 1,
        upstream_format    TEXT NOT NULL DEFAULT 'anthropic_messages',
        full_url           INTEGER NOT NULL DEFAULT 0,
        upstream_stream_mode TEXT NOT NULL DEFAULT 'inherit',
        settings_json      TEXT NOT NULL DEFAULT '{}',
        created_at         REAL,
        updated_at         REAL
    )
    """,
    "CREATE INDEX IF NOT EXISTS idx_app_providers_app ON app_providers(app_id, sort_order)",
    "CREATE UNIQUE INDEX IF NOT EXISTS idx_app_providers_app_provider "
    "ON app_providers(app_id, provider_id) WHERE provider_id IS NOT NULL",
    """
    CREATE TABLE IF NOT EXISTS provider_endpoints (
        id              TEXT PRIMARY KEY,
        provider_card_id TEXT NOT NULL,
        url             TEXT NOT NULL,
        is_default      INTEGER NOT NULL DEFAULT 0,
        position        INTEGER NOT NULL DEFAULT 0,
        last_latency_ms INTEGER
    )
    """,
    """
    CREATE TABLE IF NOT EXISTS model_mappings (
        id              TEXT PRIMARY KEY,
        provider_card_id TEXT NOT NULL,
        role            TEXT NOT NULL,
        display_name    TEXT NOT NULL DEFAULT '',
        requested_model TEXT NOT NULL DEFAULT '',
        supports_1m     INTEGER NOT NULL DEFAULT 0,
        extras_json     TEXT NOT NULL DEFAULT '{}',
        position        INTEGER NOT NULL DEFAULT 0
    )
    """,
    """
    CREATE TABLE IF NOT EXISTS app_provider_state (
        app_id          TEXT PRIMARY KEY,
        mode            TEXT NOT NULL DEFAULT 'direct',
        active_card_id  TEXT,
        direct_card_id  TEXT,
        failover_enabled INTEGER NOT NULL DEFAULT 0,
        updated_at      REAL
    )
    """,
    """
    CREATE TABLE IF NOT EXISTS failover_queue (
        app_id   TEXT NOT NULL,
        card_id  TEXT NOT NULL,
        position INTEGER NOT NULL DEFAULT 0,
        PRIMARY KEY (app_id, card_id)
    )
    """,
    """
    CREATE TABLE IF NOT EXISTS app_route_config (
        app_id        TEXT PRIMARY KEY,
        settings_json TEXT NOT NULL DEFAULT '{}'
    )
    """,
    """
    CREATE TABLE IF NOT EXISTS routing_intents (
        id           TEXT PRIMARY KEY,
        app_id       TEXT,
        kind         TEXT,
        payload_json TEXT,
        state        TEXT NOT NULL DEFAULT 'pending',
        created_at   REAL,
        updated_at   REAL
    )
    """,
    """
    CREATE TABLE IF NOT EXISTS custom_icons (
        id         TEXT PRIMARY KEY,
        name       TEXT NOT NULL,
        png_blob   BLOB NOT NULL,
        created_at REAL
    )
    """,
    """
    CREATE TABLE IF NOT EXISTS mcp_servers (
        id          TEXT PRIMARY KEY,
        name        TEXT NOT NULL,
        transport   TEXT NOT NULL DEFAULT 'stdio',
        config_json TEXT NOT NULL DEFAULT '{}',
        description TEXT NOT NULL DEFAULT '',
        tags_json   TEXT NOT NULL DEFAULT '[]',
        homepage    TEXT NOT NULL DEFAULT '',
        docs_url    TEXT NOT NULL DEFAULT '',
        created_at  REAL,
        updated_at  REAL
    )
    """,
    """
    CREATE TABLE IF NOT EXISTS mcp_bindings (
        server_id  TEXT NOT NULL,
        app_id     TEXT NOT NULL,
        enabled    INTEGER NOT NULL DEFAULT 0,
        sync_error TEXT,
        PRIMARY KEY (server_id, app_id)
    )
    """,
    """
    CREATE TABLE IF NOT EXISTS prompts (
        id          TEXT PRIMARY KEY,
        app_id      TEXT NOT NULL,
        name        TEXT NOT NULL,
        description TEXT NOT NULL DEFAULT '',
        content     TEXT NOT NULL DEFAULT '',
        enabled     INTEGER NOT NULL DEFAULT 0,
        source      TEXT NOT NULL DEFAULT 'user',
        created_at  REAL,
        updated_at  REAL
    )
    """,
    """
    CREATE TABLE IF NOT EXISTS skills_center (
        id           TEXT PRIMARY KEY,
        name         TEXT NOT NULL,
        dir_name     TEXT UNIQUE NOT NULL,
        source_repo  TEXT,
        source_path  TEXT,
        content_hash TEXT,
        description  TEXT NOT NULL DEFAULT '',
        master_path  TEXT,
        created_at   REAL,
        updated_at   REAL
    )
    """,
    """
    CREATE TABLE IF NOT EXISTS skill_app_bindings (
        skill_id      TEXT NOT NULL,
        app_id        TEXT NOT NULL,
        enabled       INTEGER NOT NULL DEFAULT 0,
        sync_method   TEXT NOT NULL DEFAULT 'auto',
        last_sync_error TEXT,
        PRIMARY KEY (skill_id, app_id)
    )
    """,
    """
    CREATE TABLE IF NOT EXISTS skill_repos (
        id         TEXT PRIMARY KEY,
        repo       TEXT NOT NULL,
        branch     TEXT NOT NULL DEFAULT 'main',
        subpath    TEXT,
        enabled    INTEGER NOT NULL DEFAULT 1,
        is_builtin INTEGER NOT NULL DEFAULT 0,
        updated_at REAL
    )
    """,
    """
    CREATE TABLE IF NOT EXISTS skill_backups (
        id         TEXT PRIMARY KEY,
        skill_name TEXT NOT NULL,
        path       TEXT NOT NULL,
        created_at REAL
    )
    """,
    """
    CREATE TABLE IF NOT EXISTS usage_events (
        id                  INTEGER PRIMARY KEY AUTOINCREMENT,
        ts                  REAL NOT NULL,
        app_id              TEXT,
        card_id             TEXT,
        provider_label      TEXT,
        model               TEXT,
        requested_model     TEXT,
        input_tokens        INTEGER DEFAULT 0,
        output_tokens       INTEGER DEFAULT 0,
        cache_read_tokens   INTEGER DEFAULT 0,
        cache_write_tokens  INTEGER DEFAULT 0,
        cost_usd            REAL DEFAULT 0,
        latency_ms          INTEGER,
        ttft_ms             INTEGER,
        speed_tps           REAL,
        status_code         INTEGER,
        source              TEXT NOT NULL DEFAULT 'gateway',
        request_id          TEXT,
        details_json        TEXT
    )
    """,
    "CREATE INDEX IF NOT EXISTS idx_usage_events_ts ON usage_events(ts)",
    "CREATE INDEX IF NOT EXISTS idx_usage_events_app ON usage_events(app_id, ts)",
    """
    CREATE TABLE IF NOT EXISTS usage_rollups_daily (
        day          TEXT NOT NULL,
        app_id       TEXT NOT NULL DEFAULT '',
        card_id      TEXT NOT NULL DEFAULT '',
        model        TEXT NOT NULL DEFAULT '',
        requests     INTEGER DEFAULT 0,
        input_tokens INTEGER DEFAULT 0,
        output_tokens INTEGER DEFAULT 0,
        cache_read_tokens INTEGER DEFAULT 0,
        cache_write_tokens INTEGER DEFAULT 0,
        cost_usd     REAL DEFAULT 0,
        PRIMARY KEY (day, app_id, card_id, model)
    )
    """,
    """
    CREATE TABLE IF NOT EXISTS model_pricing (
        model_id          TEXT PRIMARY KEY,
        display_name      TEXT NOT NULL DEFAULT '',
        input_per_m       REAL NOT NULL DEFAULT 0,
        output_per_m      REAL NOT NULL DEFAULT 0,
        cache_read_per_m  REAL NOT NULL DEFAULT 0,
        cache_write_per_m REAL NOT NULL DEFAULT 0,
        currency          TEXT NOT NULL DEFAULT 'USD',
        source            TEXT NOT NULL DEFAULT 'user',
        updated_at        REAL
    )
    """,
    """
    CREATE TABLE IF NOT EXISTS quota_configs (
        card_id           TEXT PRIMARY KEY,
        enabled           INTEGER NOT NULL DEFAULT 0,
        template          TEXT NOT NULL DEFAULT 'custom',
        script            TEXT,
        params_json       TEXT NOT NULL DEFAULT '{}',
        auto_interval_min INTEGER NOT NULL DEFAULT 0,
        timeout_s         INTEGER NOT NULL DEFAULT 10,
        last_result_json  TEXT,
        last_checked_at   REAL
    )
    """,
    """
    CREATE TABLE IF NOT EXISTS accounts (
        id             TEXT PRIMARY KEY,
        account_type   TEXT NOT NULL,
        label          TEXT NOT NULL DEFAULT '',
        credential_ref TEXT,
        metadata_json  TEXT NOT NULL DEFAULT '{}',
        is_default     INTEGER NOT NULL DEFAULT 0,
        status         TEXT NOT NULL DEFAULT 'active',
        created_at     REAL,
        updated_at     REAL
    )
    """,
    """
    CREATE TABLE IF NOT EXISTS account_bindings (
        card_id    TEXT NOT NULL,
        account_id TEXT NOT NULL,
        PRIMARY KEY (card_id, account_id)
    )
    """,
    """
    CREATE TABLE IF NOT EXISTS projects (
        id              TEXT PRIMARY KEY,
        name            TEXT NOT NULL,
        scope_apps_json TEXT NOT NULL DEFAULT '[]',
        state_json      TEXT NOT NULL DEFAULT '{}',
        created_at      REAL,
        updated_at      REAL
    )
    """,
    """
    CREATE TABLE IF NOT EXISTS backups (
        id         TEXT PRIMARY KEY,
        kind       TEXT NOT NULL,
        name       TEXT NOT NULL,
        path       TEXT NOT NULL,
        size_bytes INTEGER NOT NULL DEFAULT 0,
        created_at REAL,
        meta_json  TEXT NOT NULL DEFAULT '{}'
    )
    """,
    """
    CREATE TABLE IF NOT EXISTS app_tool_cache (
        tool_id        TEXT PRIMARY KEY,
        install_path   TEXT,
        version        TEXT,
        source         TEXT,
        latest_version TEXT,
        checked_at     REAL
    )
    """,
]

_PROTOCOL_TO_FORMAT = {
    "openai-compatible": "openai_chat",
    "anthropic-compatible": "anthropic_messages",
    "gemini": "gemini_native",
    "custom": "openai_chat",
}


def _rows_as_dicts(cursor: sqlite3.Cursor) -> List[Dict[str, Any]]:
    columns = [col[0] for col in cursor.description or []]
    return [dict(zip(columns, row)) for row in cursor.fetchall()]


def _migration_1_create_v2_tables(conn: sqlite3.Connection) -> None:
    for statement in V2_TABLE_STATEMENTS:
        conn.execute(statement)


def _migration_2_backfill_app_providers(conn: sqlite3.Connection) -> None:
    """Create one app_providers card per (legacy provider, enabled app)."""
    providers = _rows_as_dicts(conn.execute("SELECT * FROM providers"))
    now = time.time()
    for row in providers:
        provider_id = row.get("id")
        if not provider_id:
            continue
        apps: List[str] = []
        try:
            enabled_apps = json.loads(row.get("enabled_apps_json") or "[]")
        except (TypeError, ValueError):
            enabled_apps = []
        if isinstance(enabled_apps, list):
            for app in enabled_apps:
                if isinstance(app, str) and app and app not in apps:
                    apps.append(app)
        try:
            bindings = _rows_as_dicts(
                conn.execute(
                    "SELECT app, enabled FROM app_bindings WHERE provider_id=? AND enabled=1",
                    (provider_id,),
                )
            )
        except sqlite3.Error:
            bindings = []
        for binding in bindings:
            app = binding.get("app")
            if isinstance(app, str) and app and app not in apps:
                apps.append(app)

        try:
            models = json.loads(row.get("models_json") or "[]")
        except (TypeError, ValueError):
            models = []
        settings = {
            "legacy_protocol": row.get("protocol"),
            "tier": row.get("tier"),
            "models": models if isinstance(models, list) else [],
            "default_model": row.get("default_model"),
            "timeout_seconds": row.get("timeout_seconds", 60),
            "daily_budget_usd": row.get("daily_budget_usd", 0),
            "monthly_budget_usd": row.get("monthly_budget_usd", 0),
        }
        upstream_format = _PROTOCOL_TO_FORMAT.get(str(row.get("protocol")), "openai_chat")
        for app in apps:
            card_id = f"{app}:{provider_id}"
            conn.execute(
                """INSERT OR IGNORE INTO app_providers
                   (id, app_id, provider_id, kind, name, category, sort_order, enabled,
                    upstream_format, settings_json, created_at, updated_at)
                   VALUES (?,?,?,?,?,?,?,?,?,?,?,?)""",
                (
                    card_id,
                    app,
                    provider_id,
                    "api_key",
                    row.get("display_name") or provider_id,
                    "custom",
                    int(row.get("priority") or 100),
                    1 if row.get("enabled", 1) else 0,
                    upstream_format,
                    json.dumps(settings),
                    row.get("created_at") or now,
                    now,
                ),
            )


_UNIVERSAL_PROVIDERS_SQL = """
CREATE TABLE IF NOT EXISTS universal_providers (
    id              TEXT PRIMARY KEY,
    name            TEXT NOT NULL,
    provider_type   TEXT NOT NULL DEFAULT 'custom_gateway',
    apps_json       TEXT NOT NULL DEFAULT '{}',
    base_url        TEXT NOT NULL,
    credential_ref  TEXT,
    models_json     TEXT NOT NULL DEFAULT '{}',
    website_url     TEXT NOT NULL DEFAULT '',
    icon            TEXT,
    icon_color      TEXT,
    notes           TEXT NOT NULL DEFAULT '',
    created_at      REAL,
    updated_at      REAL
)
"""


def _migration_3_create_universal_providers(conn: sqlite3.Connection) -> None:
    conn.execute(_UNIVERSAL_PROVIDERS_SQL)


MigrationFn = Callable[[sqlite3.Connection], None]

MIGRATIONS: List[Tuple[int, str, MigrationFn]] = [
    (1, "v2 core tables", _migration_1_create_v2_tables),
    (2, "backfill app_providers from legacy providers", _migration_2_backfill_app_providers),
    (3, "universal providers", _migration_3_create_universal_providers),
]


def _backup_database(conn: sqlite3.Connection, db_path: Optional[Any], from_version: int) -> Optional[Path]:
    if not db_path:
        return None
    path = Path(db_path)
    if str(db_path) == ":memory:" or not path.exists():
        return None
    target = path.with_name(f"{path.name}.pre-v{from_version}.bak")
    if target.exists():
        target = path.with_name(f"{path.name}.pre-v{from_version}.{int(time.time())}.bak")
    destination = sqlite3.connect(str(target))
    try:
        conn.backup(destination)
        destination.commit()
    finally:
        destination.close()
    if os.name != "nt":
        try:
            os.chmod(target, 0o600)
        except OSError:
            pass
    return target


def _database_has_data(conn: sqlite3.Connection) -> bool:
    tables = [
        row[0]
        for row in conn.execute(
            "SELECT name FROM sqlite_master WHERE type='table' "
            "AND name NOT LIKE 'sqlite_%' AND name != 'schema_migrations'"
        ).fetchall()
    ]
    for table in tables:
        try:
            if conn.execute(f'SELECT 1 FROM "{table}" LIMIT 1').fetchone():
                return True
        except sqlite3.Error:
            continue
    return False


def pending_migrations(conn: sqlite3.Connection) -> List[Tuple[int, str, MigrationFn]]:
    conn.execute(SCHEMA_MIGRATIONS_SQL)
    applied = {row[0] for row in conn.execute("SELECT version FROM schema_migrations").fetchall()}
    return [migration for migration in MIGRATIONS if migration[0] not in applied]


def ensure_schema(conn: sqlite3.Connection, db_path: Optional[Any] = None) -> List[int]:
    """Apply every pending migration; returns the list of newly applied versions."""
    pending = pending_migrations(conn)
    if not pending:
        conn.commit()
        return []
    try:
        conn.commit()
    except sqlite3.Error:
        pass

    applied_before = conn.execute(
        "SELECT COALESCE(MAX(version), 0) FROM schema_migrations"
    ).fetchone()[0]
    if _database_has_data(conn):
        _backup_database(conn, db_path, int(applied_before))

    newly_applied: List[int] = []
    for version, name, migration in pending:
        try:
            migration(conn)
            conn.execute(
                "INSERT OR REPLACE INTO schema_migrations(version, name, applied_at) VALUES (?,?,?)",
                (version, name, time.time()),
            )
            conn.commit()
        except Exception:
            conn.rollback()
            raise
        newly_applied.append(version)
    return newly_applied
