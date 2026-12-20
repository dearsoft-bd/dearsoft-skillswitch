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
import uuid
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

from .auth_vault import VAULT_DIR

DB_PATH = VAULT_DIR / "skillswitch.db"
_ROUTING_MODES = {"direct", "routing", "aggregation"}
_SNAPSHOT_PROVIDER_KEYS = {"id", "display_name", "protocol", "tier", "base_url"}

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
CREATE TABLE IF NOT EXISTS configuration_profiles (
    id              TEXT PRIMARY KEY,
    display_name    TEXT NOT NULL,
    snapshot_json   TEXT NOT NULL,
    created_at      REAL NOT NULL,
    updated_at      REAL NOT NULL
);
CREATE TABLE IF NOT EXISTS daemon_settings (
    key   TEXT PRIMARY KEY,
    value TEXT NOT NULL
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
        from .migrations import ensure_schema

        ensure_schema(self._conn, self.db_path)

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
            self._conn.execute("DELETE FROM daemon_settings WHERE key='active_configuration_profile'")
            self._conn.commit()

    def list_providers(self) -> List[Dict[str, Any]]:
        with self._lock:
            rows = self._conn.execute("SELECT * FROM providers ORDER BY priority").fetchall()
        return [self._row_provider(r) for r in rows]

    def delete_provider(self, provider_id: str) -> None:
        with self._lock:
            self._conn.execute("DELETE FROM providers WHERE id=?", (provider_id,))
            self._conn.execute("DELETE FROM app_bindings WHERE provider_id=?", (provider_id,))
            self._conn.execute("DELETE FROM daemon_settings WHERE key='active_configuration_profile'")
            self._conn.execute("DELETE FROM daemon_settings WHERE key='active_provider_id' AND value=?", (provider_id,))
            self._conn.commit()

    def active_provider(self) -> Optional[Dict[str, Any]]:
        with self._lock:
            row = self._conn.execute(
                "SELECT p.* FROM providers p JOIN daemon_settings s ON s.value=p.id "
                "WHERE s.key='active_provider_id' AND p.enabled=1"
            ).fetchone()
        return self._row_provider(row) if row else None

    def routing_config(self) -> Dict[str, Any]:
        """Return the saved connection mode, failover queue, and aggregation roster."""
        with self._lock:
            rows = self._conn.execute("SELECT * FROM providers WHERE enabled=1 ORDER BY priority, id").fetchall()
            settings = {
                row["key"]: row["value"]
                for row in self._conn.execute(
                    "SELECT key, value FROM daemon_settings WHERE key IN "
                    "('connection_mode', 'routing_queue', 'aggregation_roster')"
                ).fetchall()
            }
            active = self._conn.execute(
                "SELECT value FROM daemon_settings WHERE key='active_provider_id'"
            ).fetchone()
        providers = [self._row_provider(row) for row in rows]
        valid_ids = {provider["id"] for provider in providers}
        try:
            queue = json.loads(settings.get("routing_queue", "[]"))
        except (TypeError, ValueError):
            queue = []
        try:
            roster = json.loads(settings.get("aggregation_roster", "[]"))
        except (TypeError, ValueError):
            roster = []
        queue = [pid for pid in queue if pid in valid_ids]
        roster = [pid for pid in roster if pid in valid_ids]
        queue.extend(provider["id"] for provider in providers if provider["id"] not in queue)
        return {
            "mode": settings.get("connection_mode", "routing"),
            "queue": queue,
            "aggregation": roster,
            "default_provider_id": active["value"] if active and active["value"] in valid_ids else None,
            "providers": providers,
        }


    def set_routing_config(self, data: Dict[str, Any]) -> Dict[str, Any]:
        """Persist mode/queue/aggregation order after validating provider references."""
        if not isinstance(data, dict):
            raise ValueError("routing settings must be an object")
        mode = str(data.get("mode", "")).strip()
        if mode not in ("direct", "routing", "aggregation"):
            raise ValueError("mode must be direct, routing, or aggregation")
        queue = data.get("queue", [])
        aggregation = data.get("aggregation", [])
        if not isinstance(queue, list) or len(queue) > 100:
            raise ValueError("queue must be a list of up to 100 provider ids")
        if not isinstance(aggregation, list) or len(aggregation) > 100:
            raise ValueError("aggregation must be a list of up to 100 provider ids")
        with self._lock:
            enabled = {
                row["id"] for row in self._conn.execute(
                    "SELECT id FROM providers WHERE enabled=1"
                ).fetchall()
            }
            if mode == "aggregation" and not aggregation:
                raise ValueError("aggregation mode requires at least one provider")
            for name, ids in (("queue", queue), ("aggregation", aggregation)):
                if any(not isinstance(pid, str) or pid not in enabled for pid in ids):
                    raise ValueError(f"{name} contains a missing or disabled provider")
                if len(set(ids)) != len(ids):
                    raise ValueError(f"{name} contains duplicate provider ids")
            self._conn.execute("BEGIN IMMEDIATE")
            try:
                for key, value in (
                    ("connection_mode", mode),
                    ("routing_queue", json.dumps(queue)),
                    ("aggregation_roster", json.dumps(aggregation)),
                ):
                    self._conn.execute(
                        "INSERT OR REPLACE INTO daemon_settings (key, value) VALUES (?, ?)",
                        (key, value),
                    )
                ordered_queue = list(queue) + [
                    row["id"] for row in self._conn.execute(
                        "SELECT id FROM providers WHERE enabled=1 ORDER BY priority, id"
                    ).fetchall() if row["id"] not in queue
                ]
                for index, provider_id in enumerate(ordered_queue, start=1):
                    self._conn.execute(
                        "UPDATE providers SET priority=? WHERE id=?",
                        (index * 10, provider_id),
                    )
                self._conn.execute(
                    "DELETE FROM daemon_settings WHERE key='active_configuration_profile'"
                )
                self._conn.commit()
            except Exception:
                self._conn.rollback()
                raise
        return self.routing_config()

    def activate_provider(self, provider_id: Optional[str], model: Optional[str] = None) -> Dict[str, Any]:
        """Select a preferred provider/model without disabling fallback providers."""
        clean_id = str(provider_id or "").strip()
        if not clean_id:
            with self._lock:
                self._conn.execute("DELETE FROM daemon_settings WHERE key='active_provider_id'")
                self._conn.commit()
            return {"ok": True, "id": None, "default_model": None}
        clean_model = str(model or "").strip()
        if not clean_model or len(clean_model) > 200 or any(c in clean_model for c in "\r\n\x00"):
            raise ValueError("model must be 1-200 safe characters")
        with self._lock:
            self._conn.execute("BEGIN IMMEDIATE")
            try:
                row = self._conn.execute("SELECT * FROM providers WHERE id=?", (clean_id,)).fetchone()
                if row is None:
                    raise KeyError("provider_not_found")
                if not row["enabled"]:
                    raise ValueError("provider_disabled")
                models = json.loads(row["models_json"] or "[]")
                if clean_model not in models:
                    models.append(clean_model)
                self._conn.execute(
                    "UPDATE providers SET default_model=?, models_json=? WHERE id=?",
                    (clean_model, json.dumps(models[:100]), clean_id),
                )
                self._conn.execute(
                    "INSERT OR REPLACE INTO daemon_settings (key, value) VALUES ('active_provider_id', ?)",
                    (clean_id,),
                )
                self._conn.execute(
                    "DELETE FROM daemon_settings WHERE key='active_configuration_profile'"
                )
                self._conn.commit()
            except Exception:
                self._conn.rollback()
                raise
        return {"ok": True, "id": clean_id, "default_model": clean_model}

    # -- configuration snapshots ---------------------------------------
    @staticmethod
    def _decode_configuration_snapshot(raw: str) -> Tuple[List[Dict[str, Any]], Optional[Dict[str, Any]]]:
        try:
            data = json.loads(raw or "[]")
        except (TypeError, ValueError) as exc:
            raise ValueError("configuration profile snapshot is invalid") from exc
        routing: Optional[Dict[str, Any]]
        if isinstance(data, list):
            providers, routing = data, None
        elif isinstance(data, dict) and isinstance(data.get("providers"), list):
            providers = data["providers"]
            routing = data.get("routing")
        else:
            raise ValueError("configuration profile snapshot is invalid")
        if len(providers) > 100:
            raise ValueError("configuration profile snapshot has too many providers")
        seen = set()
        for item in providers:
            if not isinstance(item, dict) or not _SNAPSHOT_PROVIDER_KEYS.issubset(item):
                raise ValueError("configuration profile snapshot contains an invalid provider")
            provider_id = item["id"]
            if not isinstance(provider_id, str) or not provider_id or provider_id in seen:
                raise ValueError("configuration profile snapshot contains duplicate or invalid provider ids")
            seen.add(provider_id)
        if routing is not None and not isinstance(routing, dict):
            raise ValueError("configuration profile routing settings must be an object")
        return providers, routing

    @staticmethod
    def _filter_provider_ids(value: Any, valid_ids: set[str]) -> List[str]:
        if not isinstance(value, list):
            return []
        result: List[str] = []
        for provider_id in value:
            if isinstance(provider_id, str) and provider_id in valid_ids and provider_id not in result:
                result.append(provider_id)
        return result

    @staticmethod
    def _parse_json_list(raw: Any) -> List[Any]:
        try:
            value = json.loads(raw or "[]")
        except (TypeError, ValueError):
            return []
        return value if isinstance(value, list) else []

    def create_configuration_profile(self, display_name: str) -> Dict[str, Any]:
        if not isinstance(display_name, str):
            raise ValueError("profile name must be a string")
        name = display_name.strip()
        if not name or len(name) > 100:
            raise ValueError("profile name must be 1-100 characters")
        now = time.time()
        profile_id = f"config-{uuid.uuid4().hex[:16]}"
        with self._lock:
            self._conn.execute("BEGIN IMMEDIATE")
            try:
                snapshot = []
                for row in self._conn.execute("SELECT * FROM providers ORDER BY priority, id").fetchall():
                    provider = self._row_provider(row)
                    # Credentials and Keyring references never enter profile snapshots.
                    snapshot.append({key: value for key, value in provider.items() if key != "api_key_keyring_ref"})
                settings = {
                    row["key"]: row["value"]
                    for row in self._conn.execute(
                        "SELECT key, value FROM daemon_settings WHERE key IN "
                        "('connection_mode', 'routing_queue', 'aggregation_roster', 'active_provider_id')"
                    ).fetchall()
                }
                enabled_order = [item["id"] for item in snapshot if item.get("enabled", True)]
                enabled_ids = set(enabled_order)
                mode = settings.get("connection_mode", "routing")
                if mode not in _ROUTING_MODES:
                    mode = "routing"
                queue = self._filter_provider_ids(self._parse_json_list(settings.get("routing_queue")), enabled_ids)
                queue.extend(provider_id for provider_id in enabled_order if provider_id not in queue)
                aggregation = self._filter_provider_ids(
                    self._parse_json_list(settings.get("aggregation_roster")), enabled_ids
                )
                if mode == "aggregation" and not aggregation:
                    aggregation = list(enabled_order)
                active_id = settings.get("active_provider_id")
                if active_id not in enabled_ids:
                    active_id = None
                routing = {
                    "mode": mode,
                    "queue": queue,
                    "aggregation": aggregation,
                    "active_provider_id": active_id,
                }
                payload = {"schema_version": 2, "providers": snapshot, "routing": routing}
                self._conn.execute(
                    "INSERT INTO configuration_profiles (id, display_name, snapshot_json, created_at, updated_at) VALUES (?,?,?,?,?)",
                    (profile_id, name, json.dumps(payload), now, now),
                )
                self._conn.commit()
            except Exception:
                self._conn.rollback()
                raise
        return {
            "id": profile_id,
            "display_name": name,
            "provider_count": len(snapshot),
            "connection_mode": mode,
            "created_at": now,
            "updated_at": now,
            "active": False,
        }

    def list_configuration_profiles(self) -> List[Dict[str, Any]]:
        with self._lock:
            rows = self._conn.execute(
                "SELECT id, display_name, snapshot_json, created_at, updated_at FROM configuration_profiles ORDER BY updated_at DESC"
            ).fetchall()
            active_row = self._conn.execute(
                "SELECT value FROM daemon_settings WHERE key='active_configuration_profile'"
            ).fetchone()
        active_id = active_row["value"] if active_row else None
        result = []
        for row in rows:
            try:
                providers, routing = self._decode_configuration_snapshot(row["snapshot_json"])
            except ValueError:
                providers, routing = [], None
            result.append({
                "id": row["id"],
                "display_name": row["display_name"],
                "provider_count": len(providers),
                "connection_mode": routing.get("mode") if routing else None,
                "created_at": row["created_at"],
                "updated_at": row["updated_at"],
                "active": row["id"] == active_id,
            })
        return result

    def export_configuration_profiles(self) -> List[Dict[str, Any]]:
        with self._lock:
            rows = self._conn.execute(
                "SELECT id, display_name, snapshot_json, created_at, updated_at FROM configuration_profiles ORDER BY updated_at DESC"
            ).fetchall()
        result = []
        for row in rows:
            providers, routing = self._decode_configuration_snapshot(row["snapshot_json"])
            item = {
                "id": row["id"],
                "display_name": row["display_name"],
                "providers": providers,
                "created_at": row["created_at"],
                "updated_at": row["updated_at"],
            }
            if routing is not None:
                item["routing"] = routing
            result.append(item)
        return result

    def import_configuration_profiles(self, profiles: List[Dict[str, Any]]) -> int:
        now = time.time()
        rows = []
        for profile in profiles:
            if not isinstance(profile, dict):
                raise ValueError("configuration profile must be an object")
            name = str(profile.get("display_name") or "").strip()
            if not name or len(name) > 100:
                raise ValueError("profile name must be 1-100 characters")
            providers = profile.get("providers")
            if not isinstance(providers, list) or len(providers) > 100:
                raise ValueError("profile providers must be a list of up to 100 entries")
            profile_id = f"config-{uuid.uuid4().hex[:16]}"
            if any(not isinstance(provider, dict) for provider in providers):
                raise ValueError("profile providers must be objects")
            safe_snapshot = [
                {key: value for key, value in provider.items() if key not in {"api_key_keyring_ref", "keyring_ref", "api_key"}}
                for provider in providers
            ]
            self._decode_configuration_snapshot(json.dumps(safe_snapshot))
            routing = profile.get("routing")
            if routing is not None:
                if not isinstance(routing, dict):
                    raise ValueError("configuration profile routing settings must be an object")
                mode = routing.get("mode")
                if mode not in _ROUTING_MODES:
                    raise ValueError("routing mode must be direct, routing, or aggregation")
                enabled_ids = {
                    item["id"] for item in safe_snapshot if item.get("enabled", True)
                }
                normalized_routing: Dict[str, Any] = {"mode": mode}
                for field in ("queue", "aggregation"):
                    value = routing.get(field, [])
                    if (
                        not isinstance(value, list)
                        or len(value) > 100
                        or any(not isinstance(provider_id, str) for provider_id in value)
                        or len(set(value)) != len(value)
                    ):
                        raise ValueError(f"{field} must be a list of unique provider ids")
                    if any(provider_id not in enabled_ids for provider_id in value):
                        raise ValueError(f"{field} contains a missing or disabled provider")
                    normalized_routing[field] = list(value)
                active_id = routing.get("active_provider_id")
                if active_id is not None and (not isinstance(active_id, str) or active_id not in enabled_ids):
                    raise ValueError("active_provider_id must name an enabled provider")
                normalized_routing["active_provider_id"] = active_id
                if mode == "aggregation" and not normalized_routing["aggregation"]:
                    raise ValueError("aggregation mode requires at least one provider")
                payload: Any = {
                    "schema_version": 2,
                    "providers": safe_snapshot,
                    "routing": normalized_routing,
                }
            else:
                payload = {"schema_version": 2, "providers": safe_snapshot}
            rows.append((profile_id, name, json.dumps(payload), now, now))
        with self._lock:
            self._conn.execute("BEGIN IMMEDIATE")
            try:
                self._conn.executemany(
                    "INSERT INTO configuration_profiles (id, display_name, snapshot_json, created_at, updated_at) VALUES (?,?,?,?,?)",
                    rows,
                )
                self._conn.commit()
            except Exception:
                self._conn.rollback()
                raise
        return len(rows)

    def activate_configuration_profile(self, profile_id: str) -> Dict[str, Any]:
        with self._lock:
            self._conn.execute("BEGIN IMMEDIATE")
            try:
                row = self._conn.execute(
                    "SELECT snapshot_json FROM configuration_profiles WHERE id=?", (profile_id,)
                ).fetchone()
                if row is None:
                    raise KeyError("configuration_profile_not_found")
                snapshot, routing = self._decode_configuration_snapshot(row["snapshot_json"])
                settings = {
                    item["key"]: item["value"]
                    for item in self._conn.execute(
                        "SELECT key, value FROM daemon_settings WHERE key IN "
                        "('connection_mode', 'routing_queue', 'aggregation_roster', 'active_provider_id')"
                    ).fetchall()
                }
                current_refs = {
                    item["id"]: item["keyring_ref"]
                    for item in self._conn.execute("SELECT id, keyring_ref FROM providers").fetchall()
                }
                self._conn.execute("UPDATE providers SET enabled=0")
                for item in snapshot:
                    self._conn.execute(
                        """INSERT INTO providers (id, display_name, protocol, tier, base_url,
                               default_model, models_json, keyring_ref, timeout_seconds,
                               daily_budget_usd, monthly_budget_usd, enabled_apps_json, priority,
                               enabled, created_at)
                           VALUES (:id,:display_name,:protocol,:tier,:base_url,:default_model,
                               :models_json,:keyring_ref,:timeout_seconds,:daily_budget_usd,
                               :monthly_budget_usd,:enabled_apps_json,:priority,:enabled,:created_at)
                           ON CONFLICT(id) DO UPDATE SET display_name=excluded.display_name,
                               protocol=excluded.protocol,tier=excluded.tier,base_url=excluded.base_url,
                               default_model=excluded.default_model,models_json=excluded.models_json,
                               keyring_ref=excluded.keyring_ref,timeout_seconds=excluded.timeout_seconds,
                               daily_budget_usd=excluded.daily_budget_usd,monthly_budget_usd=excluded.monthly_budget_usd,
                               enabled_apps_json=excluded.enabled_apps_json,priority=excluded.priority,
                               enabled=excluded.enabled""",
                        {
                            "id": item["id"], "display_name": item["display_name"],
                            "protocol": item["protocol"], "tier": item["tier"],
                            "base_url": item["base_url"], "default_model": item.get("default_model"),
                            "models_json": json.dumps(item.get("models", [])),
                            "keyring_ref": current_refs.get(item["id"]),
                            "timeout_seconds": item.get("timeout_seconds", 60),
                            "daily_budget_usd": item.get("daily_budget_usd", 0),
                            "monthly_budget_usd": item.get("monthly_budget_usd", 0),
                            "enabled_apps_json": json.dumps(item.get("enabled_apps", [])),
                            "priority": item.get("priority", 100),
                            "enabled": 1 if item.get("enabled", True) else 0,
                            "created_at": item.get("created_at", time.time()),
                        },
                    )
                ordered_enabled = [
                    item["id"] for item in sorted(
                        snapshot, key=lambda provider: (provider.get("priority", 100), provider["id"])
                    ) if item.get("enabled", True)
                ]
                enabled_ids = set(ordered_enabled)
                existing_mode = settings.get("connection_mode", "routing")
                if existing_mode not in _ROUTING_MODES:
                    existing_mode = "routing"
                if routing is not None:
                    requested_mode = routing.get("mode")
                    if requested_mode not in _ROUTING_MODES:
                        raise ValueError("configuration profile routing mode is invalid")
                    mode = requested_mode
                    queue = self._filter_provider_ids(routing.get("queue", []), enabled_ids)
                    aggregation = self._filter_provider_ids(routing.get("aggregation", []), enabled_ids)
                    active_id = routing.get("active_provider_id")
                    if active_id not in enabled_ids:
                        active_id = None
                else:
                    mode = existing_mode
                    queue = list(ordered_enabled)
                    aggregation = self._filter_provider_ids(
                        self._parse_json_list(settings.get("aggregation_roster")), enabled_ids
                    )
                    active_id = settings.get("active_provider_id")
                    if active_id not in enabled_ids:
                        active_id = None
                queue.extend(provider_id for provider_id in ordered_enabled if provider_id not in queue)
                if mode == "aggregation" and not aggregation:
                    aggregation = list(ordered_enabled)
                for key, value in (
                    ("connection_mode", mode),
                    ("routing_queue", json.dumps(queue)),
                    ("aggregation_roster", json.dumps(aggregation)),
                ):
                    self._conn.execute(
                        "INSERT OR REPLACE INTO daemon_settings (key, value) VALUES (?, ?)",
                        (key, value),
                    )
                if active_id:
                    self._conn.execute(
                        "INSERT OR REPLACE INTO daemon_settings (key, value) VALUES ('active_provider_id', ?)",
                        (active_id,),
                    )
                else:
                    self._conn.execute("DELETE FROM daemon_settings WHERE key='active_provider_id'")
                self._conn.execute(
                    "INSERT OR REPLACE INTO daemon_settings (key, value) VALUES ('active_configuration_profile', ?)",
                    (profile_id,),
                )
                self._conn.commit()
            except Exception:
                self._conn.rollback()
                raise
            count = len(snapshot)
        return {"ok": True, "id": profile_id, "provider_count": count, "connection_mode": mode}

    def delete_configuration_profile(self, profile_id: str) -> None:
        with self._lock:
            active = self._conn.execute(
                "SELECT value FROM daemon_settings WHERE key='active_configuration_profile'"
            ).fetchone()
            if active and active["value"] == profile_id:
                self._conn.execute("DELETE FROM daemon_settings WHERE key='active_configuration_profile'")
            self._conn.execute("DELETE FROM configuration_profiles WHERE id=?", (profile_id,))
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
        since = time.time() - 30 * 86400
        with self._lock:
            zero = self._conn.execute(
                "SELECT COUNT(*) c, COALESCE(SUM(tokens_saved),0) t FROM skill_usage_metrics WHERE kind='zero_token_hit'"
            ).fetchone()
            prov = self._conn.execute(
                "SELECT COUNT(*) c FROM skill_usage_metrics WHERE kind='provider_call'"
            ).fetchone()
            recent = self._conn.execute(
                "SELECT COUNT(*) c FROM skill_usage_metrics WHERE kind='provider_call' AND ts>=?", (since,)
            ).fetchone()
            by_provider = self._conn.execute(
                "SELECT provider_id, COUNT(*) requests FROM skill_usage_metrics "
                "WHERE kind='provider_call' GROUP BY provider_id ORDER BY requests DESC"
            ).fetchall()
        return {
            "zero_token_hits": zero["c"],
            "tokens_saved": zero["t"],
            "provider_calls": prov["c"],
            "provider_calls_30d": recent["c"],
            "provider_breakdown": [{"provider_id": row["provider_id"] or "unknown", "requests": row["requests"]} for row in by_provider],
            "token_usage_available": False,
            "cost_tracking_available": False,
        }
