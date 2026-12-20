from __future__ import annotations

import json
import sqlite3
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from dearsoft_skillsd.app_registry import (  # noqa: E402
    APP_IDS,
    APP_SPECS,
    CAPABILITY_KEYS,
    app_to_dict,
    apps_payload,
    get_app,
    list_apps,
    resolve_app_config_dir,
)
from dearsoft_skillsd.migrations import (  # noqa: E402
    MIGRATIONS,
    SCHEMA_VERSION,
    _migration_1_create_v2_tables,
    _migration_2_backfill_app_providers,
    ensure_schema,
)
from dearsoft_skillsd.store import Store  # noqa: E402

LEGACY_SCHEMA = """
CREATE TABLE providers (
    id              TEXT PRIMARY KEY,
    display_name    TEXT NOT NULL,
    protocol        TEXT NOT NULL,
    tier            TEXT NOT NULL,
    base_url        TEXT NOT NULL,
    default_model   TEXT,
    models_json     TEXT,
    keyring_ref     TEXT,
    timeout_seconds INTEGER DEFAULT 60,
    daily_budget_usd  REAL DEFAULT 0,
    monthly_budget_usd REAL DEFAULT 0,
    enabled_apps_json TEXT,
    priority        INTEGER DEFAULT 100,
    enabled         INTEGER DEFAULT 1,
    created_at      REAL
);
CREATE TABLE app_bindings (
    provider_id TEXT NOT NULL,
    app         TEXT NOT NULL,
    enabled     INTEGER DEFAULT 1,
    PRIMARY KEY (provider_id, app)
);
"""

V2_TABLES = {
    "schema_migrations",
    "app_settings",
    "app_providers",
    "provider_endpoints",
    "model_mappings",
    "app_provider_state",
    "failover_queue",
    "app_route_config",
    "routing_intents",
    "custom_icons",
    "mcp_servers",
    "mcp_bindings",
    "prompts",
    "skills_center",
    "skill_app_bindings",
    "skill_repos",
    "skill_backups",
    "usage_events",
    "usage_rollups_daily",
    "model_pricing",
    "quota_configs",
    "accounts",
    "account_bindings",
    "projects",
    "backups",
    "app_tool_cache",
    "universal_providers",
}


def _table_names(db_path: Path) -> set[str]:
    conn = sqlite3.connect(str(db_path))
    try:
        return {row[0] for row in conn.execute("SELECT name FROM sqlite_master WHERE type='table'")}
    finally:
        conn.close()


def _make_legacy_db(db_path: Path) -> None:
    conn = sqlite3.connect(str(db_path))
    try:
        conn.executescript(LEGACY_SCHEMA)
        conn.executemany(
            """INSERT INTO providers (id, display_name, protocol, tier, base_url,
                default_model, models_json, keyring_ref, timeout_seconds,
                daily_budget_usd, monthly_budget_usd, enabled_apps_json, priority,
                enabled, created_at)
               VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)""",
            [
                (
                    "p1", "OpenRouter", "openai-compatible", "standard",
                    "https://openrouter.ai/api/v1", "gpt-x", '["m1","m2"]',
                    "keyring:p1", 45, 1.5, 20.0, '["claude","codex"]', 5, 1, 100.0,
                ),
                (
                    "p2", "Anthropic", "anthropic-compatible", "premium",
                    "https://api.anthropic.com", "claude-sonnet", '["claude-sonnet"]',
                    "keyring:p2", 60, 0, 0, "[]", 10, 1, 200.0,
                ),
                (
                    "p3", "Gemini", "gemini", "free",
                    "https://generativelanguage.googleapis.com", None, "[]",
                    None, 60, 0, 0, "[]", 20, 0, 300.0,
                ),
            ],
        )
        conn.executemany(
            "INSERT INTO app_bindings (provider_id, app, enabled) VALUES (?,?,?)",
            [("p2", "vscode", 1), ("p2", "gemini", 0), ("p3", "claude", 1)],
        )
        conn.commit()
    finally:
        conn.close()


# ------------------------------------------------------------- migrations


def test_fresh_store_creates_v2_schema_and_records_migrations(tmp_path):
    db_path = tmp_path / "fresh.db"
    store = Store(db_path)

    assert {v for v, _, _ in MIGRATIONS} == {1, 2, 3}
    assert SCHEMA_VERSION == 3

    tables = _table_names(db_path)
    assert V2_TABLES <= tables
    assert {"providers", "app_bindings", "guard_events", "daemon_settings"} <= tables

    rows = store._conn.execute(
        "SELECT version FROM schema_migrations ORDER BY version"
    ).fetchall()
    assert [row[0] for row in rows] == [1, 2, 3]
    # fresh db: no pre-migration backup should be produced
    assert list(tmp_path.glob("*.bak")) == []


def test_legacy_db_backfills_app_providers_and_creates_backup(tmp_path):
    db_path = tmp_path / "legacy.db"
    _make_legacy_db(db_path)

    store = Store(db_path)

    cards = store._conn.execute(
        "SELECT * FROM app_providers ORDER BY app_id, provider_id"
    ).fetchall()
    by_id = {row["id"]: row for row in cards}
    assert set(by_id) == {"claude:p1", "codex:p1", "vscode:p2", "claude:p3"}

    p1_card = by_id["claude:p1"]
    assert p1_card["app_id"] == "claude"
    assert p1_card["provider_id"] == "p1"
    assert p1_card["name"] == "OpenRouter"
    assert p1_card["upstream_format"] == "openai_chat"
    assert p1_card["sort_order"] == 5
    assert p1_card["enabled"] == 1
    settings = json.loads(p1_card["settings_json"])
    assert settings == {
        "legacy_protocol": "openai-compatible",
        "tier": "standard",
        "models": ["m1", "m2"],
        "default_model": "gpt-x",
        "timeout_seconds": 45,
        "daily_budget_usd": 1.5,
        "monthly_budget_usd": 20.0,
    }

    assert by_id["codex:p1"]["upstream_format"] == "openai_chat"
    assert by_id["vscode:p2"]["upstream_format"] == "anthropic_messages"
    assert by_id["vscode:p2"]["name"] == "Anthropic"
    assert by_id["claude:p3"]["upstream_format"] == "gemini_native"
    assert by_id["claude:p3"]["enabled"] == 0
    # disabled binding for p2/gemini must not create a card
    assert "gemini:p2" not in by_id

    # legacy data untouched
    providers = store._conn.execute("SELECT id, keyring_ref FROM providers ORDER BY id").fetchall()
    assert [(r["id"], r["keyring_ref"]) for r in providers] == [
        ("p1", "keyring:p1"), ("p2", "keyring:p2"), ("p3", None),
    ]

    backup = tmp_path / "legacy.db.pre-v0.bak"
    assert backup.exists()
    backup_conn = sqlite3.connect(str(backup))
    try:
        assert backup_conn.execute("SELECT COUNT(*) FROM providers").fetchone()[0] == 3
        assert backup_conn.execute(
            "SELECT COUNT(*) FROM sqlite_master WHERE name='app_providers'"
        ).fetchone()[0] == 0
    finally:
        backup_conn.close()

    # Re-opening the store must not duplicate anything or make a second backup.
    Store(db_path)
    assert store._conn.execute("SELECT COUNT(*) FROM app_providers").fetchone()[0] == 4
    assert len(list(tmp_path.glob("legacy.db.pre-v*.bak"))) == 1
    assert [
        r[0] for r in store._conn.execute("SELECT version FROM schema_migrations ORDER BY version")
    ] == [1, 2, 3]


def test_backfill_migration_is_idempotent(tmp_path):
    db_path = tmp_path / "legacy.db"
    _make_legacy_db(db_path)
    conn = sqlite3.connect(str(db_path))
    try:
        _migration_1_create_v2_tables(conn)
        conn.commit()
        _migration_2_backfill_app_providers(conn)
        _migration_2_backfill_app_providers(conn)
        conn.commit()
        assert conn.execute("SELECT COUNT(*) FROM app_providers").fetchone()[0] == 4
        # recorded migration is not re-applied by ensure_schema
        first = ensure_schema(conn, db_path)
        assert first == [1, 2, 3]
        assert ensure_schema(conn, db_path) == []
    finally:
        conn.close()


# ------------------------------------------------------------ app registry


def test_registry_has_all_19_apps():
    assert len(APP_IDS) == 19
    assert len(set(APP_IDS)) == 19
    assert list(APP_SPECS) == APP_IDS
    assert [spec.id for spec in list_apps()] == APP_IDS
    assert get_app("claude") is APP_SPECS["claude"]
    assert get_app("does-not-exist") is None
    for spec in APP_SPECS.values():
        assert spec.label
        assert spec.config_dir.startswith("~/")


def test_registry_capability_matrix_matches_cc_switch():
    claude = APP_SPECS["claude"]
    assert {key: getattr(claude, key) for key in CAPABILITY_KEYS} == {
        "local_proxy": True, "route_mode": True, "aggregation": True,
        "additive": False, "skills": True, "mcp": True, "prompts": True,
        "plugins": True, "managed_account": True, "pi_family": False,
        "editor_view": True, "official_subscription": True,
    }

    desktop = APP_SPECS["claude-desktop"]
    assert {key: getattr(desktop, key) for key in CAPABILITY_KEYS} == {
        "local_proxy": False, "route_mode": True, "aggregation": True,
        "additive": False, "skills": False, "mcp": False, "prompts": False,
        "plugins": False, "managed_account": True, "pi_family": False,
        "editor_view": False, "official_subscription": False,
    }

    codex = APP_SPECS["codex"]
    assert (codex.local_proxy, codex.route_mode, codex.aggregation, codex.additive) == (True, True, True, False)
    assert (codex.skills, codex.mcp, codex.prompts, codex.plugins) == (True, True, True, True)
    assert (codex.managed_account, codex.editor_view, codex.official_subscription) == (True, True, True)
    assert codex.pi_family is False

    gemini = APP_SPECS["gemini"]
    assert (gemini.local_proxy, gemini.route_mode, gemini.aggregation, gemini.additive) == (True, True, False, False)
    assert (gemini.skills, gemini.mcp, gemini.prompts, gemini.plugins) == (True, True, True, False)
    assert (gemini.managed_account, gemini.pi_family, gemini.editor_view, gemini.official_subscription) == (False, False, True, True)

    opencode = APP_SPECS["opencode"]
    assert (opencode.additive, opencode.local_proxy, opencode.route_mode, opencode.aggregation) == (True, False, False, False)
    assert (opencode.skills, opencode.mcp, opencode.prompts, opencode.plugins) == (True, True, True, False)

    openclaw = APP_SPECS["openclaw"]
    assert openclaw.additive is True and openclaw.plugins is True
    assert sum(getattr(openclaw, key) for key in CAPABILITY_KEYS) == 2

    agy = APP_SPECS["agy"]
    assert (agy.local_proxy, agy.route_mode, agy.aggregation, agy.additive) == (True, True, True, False)
    assert (agy.skills, agy.mcp, agy.prompts, agy.plugins, agy.managed_account, agy.editor_view, agy.official_subscription) == (
        True, True, True, True, True, True, True,
    )

    assert APP_SPECS["pi"].pi_family is True and APP_SPECS["pi"].plugins is True
    assert APP_SPECS["omp"].pi_family is True and APP_SPECS["omp"].plugins is False
    for app_id in ("copilot", "workbuddy", "codebuddy"):
        assert APP_SPECS[app_id].managed_account is True
        assert APP_SPECS[app_id].additive is True
    for app_id in ("qoder", "kimi", "dsh", "zcode", "hermes", "mcode"):
        assert APP_SPECS[app_id].additive is True
        assert APP_SPECS[app_id].local_proxy is False


def test_registry_config_dir_resolution(tmp_path):
    home = tmp_path / "home"
    base = dict(home=home, platform="linux", env={})
    assert resolve_app_config_dir("claude", **base) == home / ".claude"
    assert resolve_app_config_dir("codex", **base) == home / ".codex"
    assert resolve_app_config_dir("gemini", **base) == home / ".gemini"
    assert resolve_app_config_dir("pi", **base) == home / ".pi" / "agent"
    assert resolve_app_config_dir("mcode", **base) == home / ".minimax"
    assert resolve_app_config_dir("kimi", **base) == home / ".kimi-code"
    assert resolve_app_config_dir("omp", **base) == home / ".omp" / "agent"
    assert resolve_app_config_dir("claude-desktop", **base) == home / ".config" / "Claude-3p"
    assert resolve_app_config_dir("opencode", **base) == home / ".config" / "opencode"

    xdg = tmp_path / "xdg"
    assert resolve_app_config_dir(
        "claude-desktop", home=home, platform="linux", env={"XDG_CONFIG_HOME": str(xdg)}
    ) == xdg / "Claude-3p"
    assert resolve_app_config_dir(
        "claude-desktop", home=home, platform="darwin", env={}
    ) == home / "Library" / "Application Support" / "Claude-3p"
    win_dirs = resolve_app_config_dir(
        "claude-desktop", home=home, platform="win32", env={"LOCALAPPDATA": "C:/Users/t/AppData/Local"}
    )
    assert str(win_dirs).replace("\\", "/").endswith("AppData/Local/Claude-3p")
    assert resolve_app_config_dir(
        "opencode", home=home, platform="win32", env={"APPDATA": "C:/Users/t/AppData/Roaming"}
    ).name == "opencode"
    assert resolve_app_config_dir(
        "qoder", home=home, platform="linux", env={"QODER_EDITION": "cn"}
    ) == home / ".qoder-cn"
    with pytest.raises(KeyError):
        resolve_app_config_dir("unknown-app", **base)


def test_apps_payload_shape(tmp_path):
    payload = apps_payload(home=tmp_path / "h", platform="linux", env={})
    assert len(payload) == 19
    claude = next(item for item in payload if item["id"] == "claude")
    assert set(claude) == {"id", "label", "config_dir", "config_files", "capabilities"}
    assert claude["label"] == "Claude Code"
    assert claude["config_dir"] == str(tmp_path / "h" / ".claude")
    assert claude["config_files"] == ["settings.json"]
    assert set(claude["capabilities"]) == set(CAPABILITY_KEYS)
    assert claude["capabilities"]["route_mode"] is True
    assert app_to_dict("qoder", home=tmp_path / "h", platform="linux", env={})["label"] == "Qoder CLI"
