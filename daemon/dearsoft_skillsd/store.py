"""Local SQLite store for dearsoft-skillsd.

Tables:
  * providers            — API provider definitions (no plaintext keys; keyring refs only)
  * app_bindings         — which apps each provider is exported to
  * guard_events         — config-guard repairs / rollbacks audit log
  * skill_usage_metrics  — 0-token hits vs provider calls (savings telemetry)
"""

from __future__ import annotations

import json
import sqlite3
import threading
import time
from pathlib import Path
from typing import Any, Dict, List, Optional

from .auth_vault import VAULT_DIR

DB_PATH = VAULT_DIR / "skillswitch.db"

_SCHEMA = """
CREATE TABLE IF NOT EXISTS providers (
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
CREATE TABLE IF NOT EXISTS app_bindings (
    provider_id TEXT NOT NULL,
    app         TEXT NOT NULL,
    enabled     INTEGER DEFAULT 1,
    PRIMARY KEY (provider_id, app)
);
CREATE TABLE IF NOT EXISTS guard_events (
    id         INTEGER PRIMARY KEY AUTOINCREMENT,
    ts         REAL NOT NULL,
    app        TEXT,
    action     TEXT,
    detail     TEXT
);
CREATE TABLE IF NOT EXISTS skill_usage_metrics (
    id           INTEGER PRIMARY KEY AUTOINCREMENT,
    ts           REAL NOT NULL,
    kind         TEXT NOT NULL,   -- 'zero_token_hit' | 'provider_call'
    task         TEXT,
    skill       TEXT,
    provider_id  TEXT,
    tokens_saved INTEGER DEFAULT 0
);
"""


class Store:
    def __init__(self, db_path: Path = DB_PATH) -> None:
        self.db_path = db_path
        self.db_path.parent.mkdir(parents=True, exist_ok=True)
        self._lock = threading.Lock()
        self._conn = sqlite3.connect(str(db_path), check_same_thread=False)
        self._conn.row_factory = sqlite3.Row
        self._conn.executescript(_SCHEMA)
        self._conn.commit()

    # -- providers -------------------------------------------------------
    def upsert_provider(self, p: Dict[str, Any]) -> None:
        p = dict(p)
        # accept either schema key for the keyring reference
        if "keyring_ref" not in p and "api_key_keyring_ref" in p:
            p["keyring_ref"] = p["api_key_keyring_ref"]
        with self._lock:
            self._conn.execute(
                """INSERT INTO providers (id, display_name, protocol, tier, base_url,
                        default_model, models_json, keyring_ref, timeout_seconds,
                        daily_budget_usd, monthly_budget_usd, enabled_apps_json, priority,
                        enabled, created_at)
                   VALUES (:id,:display_name,:protocol,:tier,:base_url,:default_model,
                        :models_json,:keyring_ref,:timeout_seconds,:daily_budget_usd,
                        :monthly_budget_usd,:enabled_apps_json,:priority,:enabled,:created_at)
                   ON CONFLICT(id) DO UPDATE SET
                        display_name=excluded.display_name, protocol=excluded.protocol,
                        tier=excluded.tier, base_url=excluded.base_url,
                        default_model=excluded.default_model, models_json=excluded.models_json,
                        keyring_ref=excluded.keyring_ref, timeout_seconds=excluded.timeout_seconds,
                        daily_budget_usd=excluded.daily_budget_usd,
                        monthly_budget_usd=excluded.monthly_budget_usd,
                        enabled_apps_json=excluded.enabled_apps_json, priority=excluded.priority,
                        enabled=excluded.enabled""",
                {
                    "id": p["id"],
                    "display_name": p["display_name"],
                    "protocol": p["protocol"],
                    "tier": p["tier"],
                    "base_url": p["base_url"],
                    "default_model": p.get("default_model"),
                    "keyring_ref": p.get("keyring_ref"),
                    "timeout_seconds": p.get("timeout_seconds", 60),
                    "daily_budget_usd": p.get("daily_budget_usd", 0),
                    "monthly_budget_usd": p.get("monthly_budget_usd", 0),
                    "priority": p.get("priority", 100),
                    "models_json": json.dumps(p.get("models", [])),
                    "enabled_apps_json": json.dumps(p.get("enabled_apps", [])),
                    "created_at": p.get("created_at", time.time()),
                    "enabled": 1 if p.get("enabled", True) else 0,
                },
            )
            self._conn.commit()

    def list_providers(self) -> List[Dict[str, Any]]:
        with self._lock:
            rows = self._conn.execute("SELECT * FROM providers ORDER BY priority").fetchall()
        return [self._row_provider(r) for r in rows]

    def delete_provider(self, provider_id: str) -> None:
        with self._lock:
            self._conn.execute("DELETE FROM providers WHERE id=?", (provider_id,))
            self._conn.execute("DELETE FROM app_bindings WHERE provider_id=?", (provider_id,))
            self._conn.commit()

    @staticmethod
    def _row_provider(r: sqlite3.Row) -> Dict[str, Any]:
        return {
            "id": r["id"],
            "display_name": r["display_name"],
            "protocol": r["protocol"],
            "tier": r["tier"],
            "base_url": r["base_url"],
            "default_model": r["default_model"],
            "models": json.loads(r["models_json"] or "[]"),
            "api_key_keyring_ref": r["keyring_ref"],
            "timeout_seconds": r["timeout_seconds"],
            "daily_budget_usd": r["daily_budget_usd"],
            "monthly_budget_usd": r["monthly_budget_usd"],
            "enabled_apps": json.loads(r["enabled_apps_json"] or "[]"),
            "priority": r["priority"],
            "enabled": bool(r["enabled"]),
        }

    # -- app bindings ----------------------------------------------------
    def set_binding(self, provider_id: str, app: str, enabled: bool) -> None:
        with self._lock:
            self._conn.execute(
                "INSERT OR REPLACE INTO app_bindings (provider_id, app, enabled) VALUES (?,?,?)",
                (provider_id, app, 1 if enabled else 0),
            )
            self._conn.commit()

    # -- guard events ----------------------------------------------------
    def log_guard_event(self, app: Optional[str], action: str, detail: str) -> None:
        with self._lock:
            self._conn.execute(
                "INSERT INTO guard_events (ts, app, action, detail) VALUES (?,?,?,?)",
                (time.time(), app, action, detail),
            )
            self._conn.commit()

    def recent_guard_events(self, limit: int = 50) -> List[Dict[str, Any]]:
        with self._lock:
            rows = self._conn.execute(
                "SELECT * FROM guard_events ORDER BY id DESC LIMIT ?", (limit,)
            ).fetchall()
        return [dict(r) for r in rows]

    # -- metrics ---------------------------------------------------------
    def record_metric(self, kind: str, task: str = "", skill: str = "", provider_id: str = "", tokens_saved: int = 0) -> None:
        with self._lock:
            self._conn.execute(
                "INSERT INTO skill_usage_metrics (ts, kind, task, skill, provider_id, tokens_saved)"
                " VALUES (?,?,?,?,?,?)",
                (time.time(), kind, task, skill, provider_id, tokens_saved),
            )
            self._conn.commit()

    def savings_summary(self) -> Dict[str, Any]:
        with self._lock:
            zero = self._conn.execute(
                "SELECT COUNT(*) c, COALESCE(SUM(tokens_saved),0) t FROM skill_usage_metrics WHERE kind='zero_token_hit'"
            ).fetchone()
            prov = self._conn.execute(
                "SELECT COUNT(*) c FROM skill_usage_metrics WHERE kind='provider_call'"
            ).fetchone()
        return {
            "zero_token_hits": zero["c"],
            "tokens_saved": zero["t"],
            "provider_calls": prov["c"],
        }